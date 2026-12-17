"""O prazo de aceite que falha em definitivo deixa o fato e diz o gesto (DEV-2026-1381).

O ``confirmation.timeout`` resolve o pedido novo no fim do prazo: aceita sozinho
(``auto_confirm``) ou cancela e devolve o dinheiro (``auto_cancel``). Quando ele
esgotava as tentativas, a Directive ficava ``failed`` e ninguém sabia: o pedido
seguia em ``new``, o cliente esperando, e o aviso de pedido parado (se havia)
continuava prometendo um cancelamento que não ia mais acontecer.

O aceite passa pelo despacho de verdade (``_process_directive``): é ele que chama
o ``on_terminal_failure`` quando a última tentativa falha.
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

import pytest
from django.utils import timezone
from shopman.orderman.dispatch import MAX_ATTEMPTS, _process_directive
from shopman.orderman.models import Directive, Order

from shopman.backstage.models import OperatorAlert

pytestmark = pytest.mark.django_db

ALERT_TYPE = "acceptance_deadline_failed"
CANCEL = "shopman.shop.handlers.confirmation._cancel_if_still_new"
CONFIRM = "shopman.shop.lifecycle.ensure_payment_captured"


def _order(ref: str) -> Order:
    return Order.objects.create(
        ref=ref, channel_ref="web", status=Order.Status.NEW, total_q=1500, data={"payment": {"method": "pix"}},
    )


def _last_attempt(order: Order, action: str, *, attempts: int = MAX_ATTEMPTS - 1) -> Directive:
    """O prazo vencido na última tentativa da régua: a próxima falha é a definitiva."""
    return Directive.objects.create(
        topic="confirmation.timeout",
        payload={
            "order_ref": order.ref,
            "action": action,
            "expires_at": (timezone.now() - timedelta(minutes=1)).isoformat(),
        },
        attempts=attempts,
    )


def _fail(directive: Directive, target: str, side_effect=None) -> Directive:
    with patch(target, side_effect=side_effect or RuntimeError("conexão com o banco caiu")):
        _process_directive(directive)
    directive.refresh_from_db()
    return directive


def _alerts(order: Order):
    return OperatorAlert.objects.filter(type=ALERT_TYPE, order_ref=order.ref)


def _the_alert(order: Order) -> OperatorAlert:
    alerts = list(_alerts(order))
    assert len(alerts) == 1, f"esperava um aviso {ALERT_TYPE} do pedido {order.ref}, achei {len(alerts)}"
    return alerts[0]


def test_cancelamento_automatico_que_falha_avisa_com_o_gesto():
    order = _order("WEB-PRAZO-1")
    directive = _fail(_last_attempt(order, "cancel"), CANCEL)

    assert directive.status == "failed"
    order.refresh_from_db()
    assert order.status == Order.Status.NEW
    alert = _the_alert(order)
    assert alert.severity == "critical"
    assert alert.audience == "orders"
    # O que houve, o efeito e o que fazer, sem travessão.
    assert order.ref in alert.message
    assert "cancelamento automático" in alert.message
    assert "Aceite ou recuse" in alert.message
    assert "—" not in alert.message and "–" not in alert.message
    # O rastro técnico fica no campo dele, fora da frase da operação.
    assert "conexão com o banco caiu" in alert.technical_detail
    assert "conexão com o banco caiu" not in alert.message


def test_aceite_automatico_que_falha_avisa_com_o_gesto():
    order = _order("WEB-PRAZO-2")
    directive = _fail(_last_attempt(order, "confirm"), CONFIRM)

    assert directive.status == "failed"
    alert = _the_alert(order)
    assert "aceite automático" in alert.message
    assert "Aceite ou recuse" in alert.message


def test_pedido_que_saiu_de_novo_nao_avisa():
    order = _order("WEB-PRAZO-3")

    def accepted_meanwhile(*args, **kwargs):
        Order.objects.filter(pk=order.pk).update(status=Order.Status.ACCEPTED)
        raise RuntimeError("conexão com o banco caiu")

    directive = _fail(_last_attempt(order, "cancel"), CANCEL, side_effect=accepted_meanwhile)

    assert directive.status == "failed"
    assert not _alerts(order).exists()


def test_tentativa_que_ainda_tem_volta_nao_avisa():
    order = _order("WEB-PRAZO-4")
    directive = _fail(_last_attempt(order, "cancel", attempts=0), CANCEL)

    assert directive.status == "queued"
    assert not _alerts(order).exists()


def test_o_aviso_fecha_quando_alguem_decide_o_pedido():
    from shopman.shop.handlers import alert_resolution

    order = _order("WEB-PRAZO-5")
    _fail(_last_attempt(order, "cancel"), CANCEL)
    assert _alerts(order).filter(resolved_at__isnull=True).exists()

    alert_resolution.resolve(order.ref, alert_resolution.RESOLVED_BY_LEAVING_NEW, actor="test")

    assert not _alerts(order).filter(resolved_at__isnull=True).exists()


def test_o_aviso_leva_ao_pedido_para_aceitar_ou_recusar():
    from shopman.backstage.projections.alerts import alert_context_href

    order = _order("WEB-PRAZO-6")
    _fail(_last_attempt(order, "cancel"), CANCEL)

    href, label = alert_context_href(_the_alert(order), surface="")
    assert href == f"/{order.ref}"
    assert label == "Aceitar ou recusar"


def test_o_aviso_de_pedido_parado_que_prometia_o_cancelamento_fecha():
    order = _order("WEB-PRAZO-7")
    OperatorAlert.objects.create(
        type="stale_new_order", severity="warning", order_ref=order.ref,
        message=f"O pedido {order.ref} espera aceite. Se ninguém aceitar até 12:00, ele é cancelado sozinho.",
    )

    _fail(_last_attempt(order, "cancel"), CANCEL)

    assert not OperatorAlert.objects.filter(
        type="stale_new_order", order_ref=order.ref, resolved_at__isnull=True,
    ).exists()
    assert _the_alert(order).resolved_at is None


def test_pedido_decidido_entre_a_leitura_e_o_aviso_nao_deixa_aviso_aberto():
    """Achado do revisor (rodada 1): a resolução da mudança de estado passa antes de o aviso existir."""
    from shopman.shop.services.observability import create_operator_alert as real_create

    order = _order("WEB-PRAZO-8")

    def decide_then_create(**kwargs):
        Order.objects.filter(pk=order.pk).update(status=Order.Status.ACCEPTED)
        return real_create(**kwargs)

    with patch("shopman.shop.services.observability.create_operator_alert", side_effect=decide_then_create):
        _fail(_last_attempt(order, "cancel"), CANCEL)

    assert not _alerts(order).filter(resolved_at__isnull=True).exists()
