"""O iFood cancelou o pedido: quem atende fica sabendo na hora (DEV-2026-1154, #5100).

Em 12/12/2026 o pedido 6868 caiu por falta de aceite (``CANCEL_CODE 902``,
``SCHEDULER``). O ``CAN`` fechou os avisos de aceite em silêncio e nenhum aviso
disse que o pedido tinha sido cancelado: o balcão só soube depois. Estes testes
provam que o cancelamento vindo do iFood vira aviso pessoal crítico com o motivo
do iFood, que os avisos de aceite fecham com motivo declarado e que o pedido que
a própria loja mandou cancelar não avisa ninguém.
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import override_settings
from django.utils import timezone
from shopman.orderman.models import Directive, Order

from shopman.shop.config import ChannelConfig
from shopman.shop.models import (
    NotificationLifecycle,
    NotificationSeverity,
    PushSubscription,
    UserNotification,
    UserNotificationEvent,
)
from shopman.shop.services import ifood_cancellation, ifood_events, order_acceptance_alerts

pytestmark = pytest.mark.django_db

# Literais de propósito: no main de antes estes nomes não existem, e o aceite tem de
# falhar por assertion (prova vermelho-verde), não por erro de import.
CANCELLED = "order_cancelled_by_marketplace"
TTL = timedelta(hours=12)
NOT_CONFIRMED = {
    "CANCEL_CODE": "902",
    "CANCEL_ORIGIN": "SCHEDULER",
    "CANCEL_STAGE": "[PRE_CONFIRMED]",
    "CANCEL_REASON": "O pedido não foi confirmado pela loja",
}
IFOOD_CONFIG = ChannelConfig(
    payment=ChannelConfig.Payment(method="external", timing="external"),
    fulfillment=ChannelConfig.Fulfillment(prep_start="operator"),
    confirmation=ChannelConfig.Confirmation(mode="manual", stale_new_alert_minutes=5, external_sla_minutes=8),
)


@pytest.fixture(autouse=True)
def ifood_channel():
    with (
        override_settings(SHOPMAN_IFOOD={"merchant_id": "test-store"}),
        patch.object(ChannelConfig, "for_channel", return_value=IFOOD_CONFIG),
    ):
        yield


@pytest.fixture
def attendant():
    user = get_user_model().objects.create_user(username="atende-ifood", password="x", is_staff=True)
    user.user_permissions.add(Permission.objects.get(content_type__app_label="shop", codename="manage_orders"))
    return user


def _order(status="new", **data):
    return Order.objects.create(
        ref="IFOOD-261212-6868", channel_ref="ifood", external_ref="remote-order", status=status,
        data={
            "fulfillment_type": "delivery",
            "ifood": {
                "delivered_by": "IFOOD", "display_id": "6868",
                "confirm_by": (timezone.now() + timedelta(minutes=8)).isoformat(),
            },
            "payment": {"method": "external", "gateway": "ifood", "status": "paid"},
            **data,
        },
    )


def _can(metadata):
    return {"id": "can-6868", "code": "CAN", "orderId": "remote-order", "merchantId": "test-store",
            "metadata": metadata}


def _process(event, capture):
    with capture(execute=True), patch.object(ifood_events, "acknowledge", return_value=True):
        return ifood_events.process_events([event])


def _cancel_notices(user):
    return list(UserNotification.objects.filter(user=user, source_condition=CANCELLED))


def _one_notice(user):
    notices = _cancel_notices(user)
    assert len(notices) == 1, f"esperava um aviso de cancelamento, achei {len(notices)}"
    return notices[0]


def test_ifood_cancela_por_falta_de_aceite_e_quem_atende_recebe_o_motivo(
    attendant, django_capture_on_commit_callbacks
):
    order = _order()
    with django_capture_on_commit_callbacks(execute=True):
        order_acceptance_alerts.notify_new_order(order, IFOOD_CONFIG)
    awaiting = UserNotification.objects.get(
        user=attendant, source_condition=order_acceptance_alerts.ORDER_NEW_AWAITING_ACCEPTANCE,
    )

    _process(_can(NOT_CONFIRMED), django_capture_on_commit_callbacks)

    order.refresh_from_db()
    assert order.status == "cancelled"
    notice = _one_notice(attendant)
    assert notice.severity == NotificationSeverity.CRITICAL
    assert notice.category == "order"
    # Push de pedido vai sem corpo: o título diz o que houve e por quê.
    assert notice.title == "Pedido iFood 6868 cancelado: o pedido não foi confirmado pela loja"
    assert "Não prepare nem entregue" in notice.message
    assert notice.action_url == "/IFOOD-261212-6868"
    # O aviso de aceite não some calado: fecha com o motivo do fechamento.
    awaiting.refresh_from_db()
    assert awaiting.lifecycle == NotificationLifecycle.RESOLVED
    assert UserNotificationEvent.objects.filter(
        notification=awaiting, to_state=NotificationLifecycle.RESOLVED, outcome_code="order_cancelled",
    ).exists()


@override_settings(
    VAPID_PRIVATE_KEY="private-key-long-enough-for-tests-123456",
    VAPID_PUBLIC_KEY="public-key-long-enough-for-tests-1234567",
    VAPID_CLAIMS_EMAIL="ops@example.com",
)
def test_aviso_de_cancelamento_vai_ao_celular(attendant, django_capture_on_commit_callbacks):
    PushSubscription.objects.create(
        user=attendant, endpoint="https://fcm.googleapis.com/fcm/send/balcao", p256dh="k", auth="a",
        surface_ref="orders", device_label="Celular do balcão", categories=["order"],
    )
    _order()

    _process(_can(NOT_CONFIRMED), django_capture_on_commit_callbacks)

    notice = _one_notice(attendant)
    assert Directive.objects.filter(
        topic="notification.push", payload__notification_id=notice.pk,
    ).exists()


def test_cancelamento_pedido_pela_propria_loja_nao_avisa(attendant, django_capture_on_commit_callbacks):
    order = _order("accepted", **{ifood_cancellation.KEY: {
        "id": "req-1", "state": "sent", "reason": "Loja cheia", "code": "501",
    }})
    assert ifood_cancellation.is_pending(order)

    _process(_can({"CANCEL_ORIGIN": "RESTAURANT", "CANCEL_REASON": "Loja cheia"}), django_capture_on_commit_callbacks)

    order.refresh_from_db()
    assert order.status == "cancelled"
    assert _cancel_notices(attendant) == []


def test_ifood_cancela_pedido_que_ja_saiu_avisa_para_nao_entregar(attendant, django_capture_on_commit_callbacks):
    _order("dispatched")

    summary = _process(_can({"CANCEL_ORIGIN": "CONSUMER", "CANCEL_REASON": "Desisti do pedido"}),
                       django_capture_on_commit_callbacks)

    assert summary["failed"] == 1  # sem ACK: o iFood reentrega, e o aviso não duplica
    notice = _one_notice(attendant)
    assert notice.title == "Pedido iFood 6868 cancelado: desisti do pedido"
    assert "Não entregue" in notice.message


def test_aviso_de_cancelamento_fica_no_sino_pelo_turno_e_depois_expira(
    attendant, django_capture_on_commit_callbacks
):
    order = _order()
    _process(_can(NOT_CONFIRMED), django_capture_on_commit_callbacks)
    order.refresh_from_db()
    source = order_acceptance_alerts.source_ref(order.ref)

    # A transição de fase não fecha o aviso de cancelamento: ele é o fato, não a espera.
    assert order_acceptance_alerts.resolve(order) == 0
    assert order_acceptance_alerts.reconcile(CANCELLED, source) == 0
    notice = _one_notice(attendant)
    assert notice.lifecycle == NotificationLifecycle.UNSEEN

    # Conta de quando o aviso nasceu: o pedido mexido depois não estica o turno.
    UserNotification.objects.filter(pk=notice.pk).update(created_at=timezone.now() - TTL - timedelta(minutes=1))
    Order.objects.filter(pk=order.pk).update(updated_at=timezone.now())
    assert order_acceptance_alerts.reconcile(CANCELLED, source) == 1
    notice.refresh_from_db()
    assert notice.lifecycle == NotificationLifecycle.EXPIRED


def test_ifood_cancela_pedido_ja_concluido_aqui_tambem_avisa(attendant, django_capture_on_commit_callbacks):
    _order("completed")

    summary = _process(_can({"CANCEL_ORIGIN": "CONSUMER", "CANCEL_REASON": "Não recebi o pedido"}),
                       django_capture_on_commit_callbacks)

    assert summary["failed"] == 0
    notice = _one_notice(attendant)
    assert notice.title == "Pedido iFood 6868 cancelado: não recebi o pedido"
    assert "já estava concluído" in notice.message


def test_motivo_longo_do_ifood_cabe_no_titulo(attendant, django_capture_on_commit_callbacks):
    _order()

    reason = "Motivo " + "muito longo " * 20 + "chargeback confirmado"  # 268: passa do título (200), cabe no fato (300)
    _process(_can({"CANCEL_ORIGIN": "IFOOD", "CANCEL_REASON": reason}), django_capture_on_commit_callbacks)

    notice = _one_notice(attendant)
    assert len(notice.title) <= 200
    assert notice.title.startswith("Pedido iFood 6868 cancelado: motivo muito longo")
    # O corte é só do título: a mensagem leva o motivo inteiro, inclusive o fim.
    assert "chargeback confirmado" in notice.message
