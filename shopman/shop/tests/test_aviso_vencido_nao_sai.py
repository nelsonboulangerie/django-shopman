"""O aviso que ficou na fila confere o pedido de agora antes de falar.

"Está pronto e esperando por você no balcão" para um pedido já cancelado, ou
"confirme a sua vaga" depois do prazo, é mentira dita na voz da casa. O aviso pode
sair minutos (a régua de tentativas) ou horas (worker parado) depois da etapa que conta.
"""
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.utils import timezone
from shopman.orderman.models import Directive, Order

from shopman.shop.handlers.notification import NotificationSendHandler
from shopman.shop.services import notification

pytestmark = pytest.mark.django_db


def _send(status: str, template: str, *, data: dict | None = None) -> tuple[dict, bool]:
    """(registro do envio, o transporte foi chamado?)"""
    order = Order.objects.create(ref="AVISO-1", status=status, total_q=1000, data=data or {})
    directive = Directive.objects.create(
        topic="notification.send", payload={"order_ref": order.ref, "template": template},
    )
    with patch.object(notification, "deliver_order_notification", return_value=(True, None)) as deliver:
        NotificationSendHandler().handle(message=directive, ctx={})
    directive.refresh_from_db()
    return directive.payload.get("notification_delivery") or {}, deliver.called


@pytest.mark.parametrize(
    ("template", "status"),
    [
        ("order_received", "cancelled"),
        ("order_accepted", "cancelled"),
        ("order_accepted", "completed"),
        ("order_preparing", "ready"),
        ("order_ready", "cancelled"),
        ("order_ready", "dispatched"),
        ("order_ready", "completed"),
        ("order_dispatched", "delivered"),
        ("order_delivered", "returned"),
        ("order_rescheduled", "cancelled"),
        ("order_updated", "cancelled"),
        ("order_delayed", "completed"),
        ("order_item_missing", "cancelled"),
        ("order_reschedule_needed", "delivered"),
        ("payment_confirmed", "cancelled"),
        ("payment_failed", "cancelled"),
    ],
)
def test_aviso_de_etapa_que_passou_nao_sai_e_diz_por_que(template, status):
    delivery, sent = _send(status, template)

    assert sent is False
    assert (delivery.get("status"), delivery.get("reason")) == ("skipped", "order_moved_on")


@pytest.mark.parametrize(
    ("template", "status"),
    [
        ("order_received", "new"),
        ("order_received", "accepted"),
        ("order_accepted", "preparing"),
        ("order_accepted", "ready"),
        ("order_preparing", "preparing"),
        ("order_ready", "ready"),
        # A Cozinha chamou de volta: o aviso é um só por pedido, e pulá-lo o perderia.
        ("order_ready", "preparing"),
        # O despacho avisa antes de o pedido mudar de estado, e o entregue segue ao fechar.
        ("order_dispatched", "ready"),
        ("order_dispatched", "dispatched"),
        ("order_delivered", "completed"),
        ("payment_confirmed", "completed"),
        ("payment_failed", "accepted"),
        # O fim do pedido e o dinheiro devolvido continuam verdade depois.
        ("order_cancelled", "cancelled"),
        ("order_rejected", "cancelled"),
        ("order_returned", "returned"),
        ("payment_refunded", "cancelled"),
        ("waitlist_released", "cancelled"),
        ("fiscal_note_ready", "completed"),
    ],
)
def test_aviso_que_ainda_e_verdade_sai(template, status):
    _delivery, sent = _send(status, template)

    assert sent is True


def test_cobranca_que_falhou_e_depois_foi_paga_nao_pede_para_tentar_de_novo():
    with patch("shopman.shop.services.payment.has_sufficient_captured_payment", return_value=True):
        delivery, sent = _send("accepted", "payment_failed")

    assert sent is False
    assert delivery.get("reason") == "payment_not_pending"


@pytest.mark.parametrize(
    ("state", "minutes", "goes_out"),
    [("confirming", 10, True), ("confirming", -1, False), ("confirmed", 10, False), ("released", -1, False)],
)
def test_chamado_da_fila_so_sai_com_a_janela_aberta(state, minutes, goes_out):
    deadline = (timezone.now() + timedelta(minutes=minutes)).isoformat()

    delivery, sent = _send(
        "accepted", "waitlist_available", data={"waitlist": {"state": state, "deadline": deadline}},
    )

    assert sent is goes_out
    if not goes_out:
        assert delivery.get("reason") == "waitlist_call_over"


def test_o_gestor_le_o_motivo_em_portugues():
    from shopman.backstage.projections.notification_receipts import _SKIP_FALLBACK, _skip_reason

    for reason in (
        "order_moved_on", "waitlist_call_over",
        "preorder_not_tomorrow", "preorder_just_arranged", "preorder_not_paid",
    ):
        assert _skip_reason(reason) != _SKIP_FALLBACK
