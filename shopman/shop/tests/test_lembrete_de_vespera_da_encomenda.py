"""O lembrete de véspera espera dias na fila — e confere a encomenda antes de falar.

"Sua encomenda é amanhã" para quem cancelou (ou já buscou) é mentira dita na voz
da casa. O lembrete nasce no commit (orderman) e só é lido pelo handler na
véspera: é ali, na última leitura antes do envio, que o estado atual decide.
"""
from datetime import datetime, time, timedelta
from unittest.mock import patch

import pytest
from django.utils import timezone
from shopman.orderman.models import Directive, Order

from shopman.shop.handlers.notification import NotificationSendHandler
from shopman.shop.services import notification

pytestmark = pytest.mark.django_db


def _amanha() -> str:
    return (timezone.localdate() + timedelta(days=1)).isoformat()


def _lembrete(order: Order, *, nasceu: datetime | None = None) -> Directive:
    """O lembrete na fila, nascido há três dias (ou em ``nasceu``)."""
    directive = Directive.objects.create(
        topic="notification.send",
        payload={
            "order_ref": order.ref,
            "template": "preorder_reminder",
            "context": {"customer_name": "Ana", "delivery_date": order.data["delivery_date"], "delivery_time_slot": "slot-09"},
        },
    )
    Directive.objects.filter(pk=directive.pk).update(created_at=nasceu or timezone.now() - timedelta(days=3))
    directive.refresh_from_db()
    return directive


def _enviar(directive: Directive) -> tuple[bool, str]:
    """(saiu?, motivo gravado quando não saiu)"""
    with patch.object(notification, "deliver_order_notification", return_value=(True, None)) as deliver:
        NotificationSendHandler().handle(message=directive, ctx={})
    directive.refresh_from_db()
    return deliver.called, (directive.payload.get("notification_delivery") or {}).get("reason", "")


@pytest.mark.parametrize("status", ["cancelled", "returned", "dispatched", "delivered", "completed"])
def test_encomenda_que_morreu_ou_ja_saiu_nao_recebe_lembrete(status):
    order = Order.objects.create(ref=f"ENC-{status}", status=status, total_q=1000, data={"delivery_date": _amanha()})
    directive = _lembrete(order)

    with patch.object(notification, "deliver_order_notification", return_value=(True, None)) as deliver:
        NotificationSendHandler().handle(message=directive, ctx={})
        deliver.assert_not_called()

    directive.refresh_from_db()
    assert directive.payload["notification_delivery"]["status"] == "skipped"
    assert directive.payload["notification_delivery"]["reason"] == "preorder_not_awaiting"


@pytest.mark.parametrize("status", ["new", "accepted", "preparing", "ready"])
def test_encomenda_viva_recebe_o_lembrete(status):
    order = Order.objects.create(ref=f"ENC-VIVA-{status}", status=status, total_q=1000, data={"delivery_date": _amanha()})
    directive = _lembrete(order)

    with patch.object(notification, "deliver_order_notification", return_value=(True, None)) as deliver:
        NotificationSendHandler().handle(message=directive, ctx={})
        deliver.assert_called_once()


@pytest.mark.parametrize(("hora", "sai"), [(time(8, 0), True), (time(9, 0), False), (time(20, 0), False)])
def test_encomenda_combinada_depois_das_9h_da_vespera_nao_recebe_lembrete_na_hora(hora, sai):
    order = Order.objects.create(ref="ENC-HOJE", status="accepted", total_q=1000, data={"delivery_date": _amanha()})
    nasceu = timezone.make_aware(datetime.combine(timezone.localdate(), hora))

    saiu, motivo = _enviar(_lembrete(order, nasceu=nasceu))

    assert saiu is sai
    assert motivo == ("" if sai else "preorder_just_arranged")


@pytest.mark.parametrize("dias", [0, 2])
def test_lembrete_que_atrasou_ou_adiantou_nao_diz_amanha(dias):
    dia = (timezone.localdate() + timedelta(days=dias)).isoformat()
    order = Order.objects.create(ref="ENC-DIA", status="accepted", total_q=1000, data={"delivery_date": dia})

    assert _enviar(_lembrete(order)) == (False, "preorder_not_tomorrow")


@pytest.mark.parametrize(
    ("metodo", "capturado", "sai"), [("pix", False, False), ("pix", True, True), ("cash", False, True)],
)
def test_encomenda_que_ainda_deve_o_pagamento_antecipado_nao_recebe_lembrete(metodo, capturado, sai):
    order = Order.objects.create(
        ref="ENC-PAGA", status="accepted", total_q=1000,
        data={"delivery_date": _amanha(), "payment": {"method": metodo}},
    )
    with patch("shopman.shop.services.payment.has_sufficient_captured_payment", return_value=capturado):
        saiu, motivo = _enviar(_lembrete(order))

    assert saiu is sai
    assert motivo == ("" if sai else "preorder_not_paid")


def test_a_hora_do_lembrete_e_a_que_o_agendamento_usa():
    from shopman.shop.handlers import notification as handler
    from shopman.shop.services.reschedule import schedule_preorder_reminder

    order = Order.objects.create(
        ref="ENC-HORA", status="accepted", total_q=1000,
        data={"delivery_date": (timezone.localdate() + timedelta(days=5)).isoformat()},
    )
    agendado = timezone.localtime(schedule_preorder_reminder(order).available_at).time()
    assert agendado == getattr(handler, "PREORDER_REMINDER_TIME", None)
