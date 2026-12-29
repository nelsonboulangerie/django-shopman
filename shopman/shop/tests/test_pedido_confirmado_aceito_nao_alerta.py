"""O "Pedido confirmado" que algum canal aceitou não vira alerta (DEV-2026-1710).

WhatsApp e SMS nunca devolvem comprovante. Alertar pela falta dele fazia toda entrega do PDV
nascer com "confirme com o cliente", e o aviso que importa sumia no meio.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from shopman.orderman.exceptions import DirectiveTerminalError
from shopman.orderman.models import Directive, Order

from shopman.backstage.models import OperatorAlert
from shopman.shop.handlers.notification import NotificationSendHandler
from shopman.shop.models import Shop
from shopman.shop.services import notification

LOST = TimeoutError("resposta perdida")


@pytest.fixture
def run(db, monkeypatch):
    Shop.objects.create(name="Casa de teste")
    monkeypatch.setattr("shopman.orderman.dispatch._on_commit_callback", lambda *args: None)
    order = Order.objects.create(
        ref="PDV-1", status="accepted", total_q=1500,
        data={"fulfillment_type": "delivery", "payment": {"method": "cash"}},
    )
    monkeypatch.setattr(notification, "_resolve_backend_chain", lambda order: ["manychat", "email", "sms"])
    monkeypatch.setattr(notification, "_filter_backend_chain", lambda order, chain, **kwargs: chain)
    monkeypatch.setattr(notification, "_resolve_recipient", lambda order, backend: f"synthetic-{backend}")
    monkeypatch.setattr(notification, "_build_context", lambda *args: {})
    monkeypatch.setattr(notification, "payment_link_resend_refusal", lambda order, **kwargs: None)

    def _run(template, *, attempts=1, **outcomes):
        def adapter(outcome):
            def send(**kwargs):
                if isinstance(outcome, Exception):
                    raise outcome
                return outcome

            return SimpleNamespace(send=send)

        monkeypatch.setattr("shopman.shop.notifications.get_backend", lambda name: adapter(outcomes[name]))
        directive = Directive.objects.create(
            topic=notification.TOPIC, attempts=attempts, payload={
                "order_ref": order.ref, "template": template,
                # Tentativa anterior recusada: a régua pode tentar de novo.
                **({"notification_delivery": {"status": "failed", "outcome": "not_applied"}} if attempts > 1 else {}),
            },
        )
        try:
            NotificationSendHandler().handle(message=directive, ctx={})
        except DirectiveTerminalError:
            pass
        directive.refresh_from_db()
        return directive.payload["notification_delivery"], list(OperatorAlert.objects.values_list("message", flat=True))

    return _run


@pytest.mark.parametrize("manychat", [True, False, LOST])
def test_aceito_por_algum_canal_nao_alerta_e_o_pedido_guarda_que_falta_comprovante(run, manychat):
    delivery, alerts = run("order_accepted", manychat=manychat, email=False, sms=True)

    assert alerts == []
    assert (delivery["status"], delivery["backend"], delivery["proof"]) == ("accepted", "sms", "no_receipt")


def test_ninguem_aceitou_ou_aceite_incerto_continua_alertando(run):
    _, alerts = run("order_accepted", manychat=LOST, email=False, sms=False)
    assert len(alerts) == 1 and "Não dá para saber" in alerts[0]


def test_todos_recusaram_alerta_no_fim_das_tentativas(run):
    _, alerts = run(
        "order_accepted", attempts=NotificationSendHandler().max_attempts, manychat=False, email=False, sms=False
    )
    assert len(alerts) == 1 and "não chegou ao cliente" in alerts[0]


def test_link_de_pagamento_sem_comprovante_continua_alertando(run):
    _, alerts = run("payment_link_sent", manychat=False, email=False, sms=True)
    assert len(alerts) == 1 and "nenhum canal devolveu comprovante" in alerts[0]
