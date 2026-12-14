"""Pedido de cancelamento do cliente chega ao celular de quem atende (DEV-2026-1164, #5099).

A negociação do iFood (``HANDSHAKE_DISPUTE``) só interrompia a tela do Gestor de
pedidos. Quem atende pelo celular não recebia nada: o prazo corria e o iFood
decidia sozinho. Estes testes provam que a negociação aberta vira aviso pessoal
crítico pela mesma via do pedido novo (sino, SSE e Web Push), para quem tem
``shop.manage_orders``, e que ele fecha quando o operador responde, o iFood
decide ou o prazo vence.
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
from shopman.utils.formatting import format_clock

from shopman.shop.models import (
    NotificationLifecycle,
    NotificationSeverity,
    PushSubscription,
    UserNotification,
)
from shopman.shop.services import ifood_events, ifood_handshake, order_acceptance_alerts

pytestmark = pytest.mark.django_db

# Literal de propósito: no main de antes a condição não existe, e o aceite tem de
# falhar por assertion (prova vermelho-verde), não por erro de import.
CONDITION = "ifood_negotiation_open"
ACTIVE = (
    NotificationLifecycle.UNSEEN,
    NotificationLifecycle.SEEN,
    NotificationLifecycle.ACKNOWLEDGED,
)


@pytest.fixture(autouse=True)
def ifood_channel():
    with override_settings(SHOPMAN_IFOOD={"merchant_id": "test-store"}):
        yield


@pytest.fixture
def attendant():
    user = get_user_model().objects.create_user(username="atende-negociacao", password="x", is_staff=True)
    user.user_permissions.add(Permission.objects.get(content_type__app_label="shop", codename="manage_orders"))
    return user


def _order(status="accepted"):
    return Order.objects.create(
        ref="IFOOD-261214-7001",
        channel_ref="ifood",
        external_ref="remote-order-7001",
        status=status,
        data={"ifood": {"display_id": "7001"}},
    )


def _event(*, event_id="evt-dispute", dispute_id="dispute-1", settlement=None, **metadata):
    if settlement is not None:
        return {
            "id": event_id, "code": "HSS", "orderId": "remote-order-7001", "merchantId": "test-store",
            "metadata": {"id": f"settlement-{dispute_id}", "disputeId": dispute_id, "status": settlement},
        }
    raw = {
        "id": dispute_id,
        "action": "CANCELLATION",
        "handshakeType": "AFTER_DELIVERY",
        "message": "O cliente pediu o cancelamento do pedido.",
        "expiresAt": (timezone.now() + timedelta(minutes=10)).isoformat(),
        "timeoutAction": "ACCEPT_CANCELLATION",
        "acceptCancellationReasons": ["CUSTOMER_SATISFACTION"],
    }
    raw.update(metadata)
    return {
        "id": event_id, "code": "HSD", "orderId": "remote-order-7001", "merchantId": "test-store",
        "metadata": raw,
    }


def _ingest(event, capture):
    with capture(execute=True), patch.object(ifood_events, "acknowledge", return_value=True):
        return ifood_events.process_events([event])


def _alerts(attendant, *, active=True):
    qs = UserNotification.objects.filter(user=attendant, source_condition=CONDITION)
    return qs.filter(lifecycle__in=ACTIVE) if active else qs


def _one_alert(attendant, *, active=True):
    alerts = list(_alerts(attendant, active=active))
    assert len(alerts) == 1, f"esperava um aviso de negociação, achei {len(alerts)}"
    return alerts[0]


def test_pedido_de_cancelamento_do_cliente_chega_ao_celular(attendant, django_capture_on_commit_callbacks):
    order = _order()
    PushSubscription.objects.create(
        user=attendant, endpoint="https://fcm.googleapis.com/fcm/send/balcao", p256dh="k", auth="a",
        surface_ref="orders", device_label="Celular do balcão", categories=["order"],
    )
    evt = _event()

    _ingest(evt, django_capture_on_commit_callbacks)

    notice = _one_alert(attendant)
    deadline = timezone.datetime.fromisoformat(evt["metadata"]["expiresAt"])
    clock = format_clock(deadline)
    assert notice.severity == NotificationSeverity.CRITICAL
    assert notice.category == "order"
    # Push de pedido vai sem corpo: o título diz o assunto, o prazo e o gesto.
    assert notice.title == f"Pedido iFood 7001: cliente pediu cancelamento, responda até {clock}"
    assert notice.message == (
        f"O cliente pediu o cancelamento deste pedido. Se ninguém responder até {clock}, "
        "o iFood cancela. Abra o Gestor de pedidos e responda."
    )
    assert notice.action_url == f"/{order.ref}"
    assert notice.expires_at == deadline
    assert Directive.objects.filter(
        topic="notification.push", payload__notification_id=notice.pk,
    ).exists(), "o aviso de negociação não foi enfileirado para o celular"


def test_operador_responde_e_o_aviso_fecha(attendant, django_capture_on_commit_callbacks):
    order = _order()
    _ingest(_event(), django_capture_on_commit_callbacks)
    _one_alert(attendant)

    with django_capture_on_commit_callbacks(execute=True):
        ifood_handshake.enqueue_response(
            order, dispute_id="dispute-1", decision="accept", reason="CUSTOMER_SATISFACTION", actor="operator:1",
        )

    assert not _alerts(attendant).exists()
    closed = _one_alert(attendant, active=False)
    assert closed.lifecycle == NotificationLifecycle.RESOLVED
    assert closed.lifecycle_events.filter(outcome_code="operator_answered").exists()


def test_ifood_decide_e_o_aviso_fecha(attendant, django_capture_on_commit_callbacks):
    _order()
    _ingest(_event(), django_capture_on_commit_callbacks)
    _one_alert(attendant)

    _ingest(_event(event_id="evt-settlement", settlement="ACCEPTED"), django_capture_on_commit_callbacks)

    assert not _alerts(attendant).exists()
    closed = _one_alert(attendant, active=False)
    assert closed.lifecycle == NotificationLifecycle.RESOLVED
    assert closed.lifecycle_events.filter(outcome_code="ifood_decided").exists()


def test_prazo_vencido_fecha_o_aviso_na_leitura_do_sino(attendant, django_capture_on_commit_callbacks):
    order = _order()
    _ingest(_event(), django_capture_on_commit_callbacks)
    notice = _one_alert(attendant)

    # O prazo venceu, mas nenhum evento chegou para fechar o aviso: a leitura do sino reconcilia.
    order.refresh_from_db()
    order.data["ifood"]["handshakes"]["dispute-1"]["raw"]["expiresAt"] = (
        timezone.now() - timedelta(minutes=1)
    ).isoformat()
    order.save(update_fields=["data", "updated_at"])

    source = order_acceptance_alerts.source_ref(order.ref)
    assert order_acceptance_alerts.reconcile(CONDITION, source) == 1

    notice.refresh_from_db()
    assert notice.lifecycle == NotificationLifecycle.EXPIRED
    assert notice.lifecycle_events.filter(outcome_code="negotiation_expired").exists()


def test_negociacao_vencida_nao_avisa(attendant, django_capture_on_commit_callbacks):
    evt = _event(expiresAt="2020-01-01T12:00:00Z")

    _ingest(evt, django_capture_on_commit_callbacks)

    assert not _alerts(attendant, active=False).exists()


def test_replay_do_evento_nao_duplica_o_aviso(attendant, django_capture_on_commit_callbacks):
    _order()
    evt = _event()
    _ingest(evt, django_capture_on_commit_callbacks)
    _ingest(evt, django_capture_on_commit_callbacks)

    _one_alert(attendant)


def test_cancelamento_parcial_diz_parcial_no_titulo(attendant, django_capture_on_commit_callbacks):
    _order()

    _ingest(
        _event(handshakeType="AFTER_DELIVERY_PARTIALLY", action="PARTIAL_CANCELLATION"),
        django_capture_on_commit_callbacks,
    )

    notice = _one_alert(attendant)
    assert "cliente pediu cancelamento parcial" in notice.title
    assert "cancelamento parcial deste pedido" in notice.message


def test_nova_negociacao_depois_de_fechada_abre_aviso_novo(attendant, django_capture_on_commit_callbacks):
    _order()
    _ingest(_event(), django_capture_on_commit_callbacks)
    first = _one_alert(attendant)
    _ingest(_event(event_id="evt-settlement", settlement="ACCEPTED"), django_capture_on_commit_callbacks)
    first.refresh_from_db()
    assert first.lifecycle == NotificationLifecycle.RESOLVED

    _ingest(_event(event_id="evt-dispute-2", dispute_id="dispute-2"), django_capture_on_commit_callbacks)

    second = _one_alert(attendant)
    assert second.pk != first.pk
    assert second.source_version != first.source_version


def test_aviso_muda_para_a_negociacao_que_continua_aberta(attendant, django_capture_on_commit_callbacks):
    _order()
    first_deadline = timezone.now() + timedelta(minutes=5)
    second_deadline = timezone.now() + timedelta(minutes=20)
    _ingest(_event(dispute_id="dispute-1", expiresAt=first_deadline.isoformat()),
            django_capture_on_commit_callbacks)
    _ingest(_event(event_id="evt-dispute-2", dispute_id="dispute-2", expiresAt=second_deadline.isoformat()),
            django_capture_on_commit_callbacks)
    first = _one_alert(attendant)

    _ingest(_event(event_id="evt-settlement-1", dispute_id="dispute-1", settlement="ACCEPTED"),
            django_capture_on_commit_callbacks)

    notice = _one_alert(attendant)
    assert notice.expires_at == second_deadline
    assert format_clock(second_deadline) in notice.title
    first.refresh_from_db()
    assert first.lifecycle == NotificationLifecycle.RESOLVED
    assert first.lifecycle_events.filter(outcome_code="ifood_decided").exists()


def test_troca_de_negociacao_nao_usa_hash_no_id(attendant, django_capture_on_commit_callbacks):
    # Estes dois ids colidiam no CRC32 da versão anterior: a troca não pode depender do id.
    _order()
    first_deadline = timezone.now() + timedelta(minutes=5)
    second_deadline = timezone.now() + timedelta(minutes=20)
    _ingest(_event(dispute_id="WIbHNjL8lgGE", expiresAt=first_deadline.isoformat()),
            django_capture_on_commit_callbacks)
    _ingest(_event(event_id="evt-dispute-2", dispute_id="TJPKrYwRXTsy", expiresAt=second_deadline.isoformat()),
            django_capture_on_commit_callbacks)

    _ingest(_event(event_id="evt-settlement-1", dispute_id="WIbHNjL8lgGE", settlement="ACCEPTED"),
            django_capture_on_commit_callbacks)

    assert _one_alert(attendant).expires_at == second_deadline


def test_decisao_da_negociacao_nova_nao_vira_vencimento_da_antiga(
    attendant, django_capture_on_commit_callbacks
):
    _order()
    _ingest(_event(dispute_id="dispute-1", expiresAt="2020-01-01T12:00:00Z"),
            django_capture_on_commit_callbacks)
    _ingest(_event(event_id="evt-dispute-2", dispute_id="dispute-2"), django_capture_on_commit_callbacks)
    notice = _one_alert(attendant)

    _ingest(_event(event_id="evt-settlement-2", dispute_id="dispute-2", settlement="ACCEPTED"),
            django_capture_on_commit_callbacks)

    notice.refresh_from_db()
    assert notice.lifecycle == NotificationLifecycle.RESOLVED
    assert notice.lifecycle_events.filter(outcome_code="ifood_decided").exists()
