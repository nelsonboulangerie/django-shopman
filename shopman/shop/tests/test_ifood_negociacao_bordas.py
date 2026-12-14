"""Bordas do aviso da negociação do iFood (DEV-2026-1171, revisão do #5122).

1. O iFood cancela o pedido (``CAN``) sem mandar o resultado da negociação
   (``HSS``): o aviso "responda até" seguia ativo até o prazo, pedindo resposta
   para um pedido que não existe mais.
2. Corrida: quem sincroniza o aviso com o pedido lido antes de a negociação nova
   ser gravada fechava o aviso dela.
3. A resposta do operador fecha o aviso na hora; se o envio ao iFood termina sem
   confirmação, ou o prazo vence antes do envio, ninguém ficava sabendo.
4. O ``CAN`` que chega com a negociação já respondida e ainda sem o resultado do
   iFood (resposta sem confirmação, não enviada, na fila, enviada): o aviso de
   conferir no Portal ficava aberto para sempre e o pedido seguia pendente; e a
   negociação que chega depois do ``CAN`` pedia resposta (DEV-2026-1183, #5154).
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import Mock, patch

import pytest
import requests
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import override_settings
from django.utils import timezone
from shopman.orderman.models import Directive, Order
from shopman.utils.formatting import format_clock

from shopman.backstage.models import OperatorAlert
from shopman.shop.config import ChannelConfig
from shopman.shop.models import NotificationLifecycle, UserNotification
from shopman.shop.services import ifood_events, ifood_handshake, order_acceptance_alerts

pytestmark = pytest.mark.django_db

# Literais de propósito: no main de antes estes nomes não existem, e o aceite tem de
# falhar por assertion (prova vermelho-verde), não por erro de import.
NEGOTIATION = "ifood_negotiation_open"
UNCONFIRMED = "ifood_negotiation_response_unconfirmed"
ACTIVE = (
    NotificationLifecycle.UNSEEN,
    NotificationLifecycle.SEEN,
    NotificationLifecycle.ACKNOWLEDGED,
)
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
    user = get_user_model().objects.create_user(username="atende-bordas", password="x", is_staff=True)
    user.user_permissions.add(Permission.objects.get(content_type__app_label="shop", codename="manage_orders"))
    return user


def _order(status="accepted"):
    return Order.objects.create(
        ref="IFOOD-261214-7002", channel_ref="ifood", external_ref="remote-order-7002", status=status,
        data={
            "fulfillment_type": "delivery",
            "ifood": {"delivered_by": "IFOOD", "display_id": "7002"},
            "payment": {"method": "external", "gateway": "ifood", "status": "paid"},
        },
    )


def _dispute(dispute_id="dispute-1", *, event_id="evt-dispute", expires=None):
    return {
        "id": event_id, "code": "HSD", "orderId": "remote-order-7002", "merchantId": "test-store",
        "metadata": {
            "id": dispute_id, "action": "CANCELLATION", "handshakeType": "PREPARATION_TIME",
            "message": "O cliente pediu o cancelamento do pedido.",
            "expiresAt": (expires or timezone.now() + timedelta(minutes=10)).isoformat(),
            "timeoutAction": "ACCEPT_CANCELLATION",
            "acceptCancellationReasons": ["CUSTOMER_SATISFACTION"],
        },
    }


def _settlement(dispute_id="dispute-1"):
    return {
        "id": "evt-settlement", "code": "HSS", "orderId": "remote-order-7002", "merchantId": "test-store",
        "metadata": {"id": f"settlement-{dispute_id}", "disputeId": dispute_id, "status": "ACCEPTED"},
    }


def _can():
    return {
        "id": "can-7002", "code": "CAN", "orderId": "remote-order-7002", "merchantId": "test-store",
        "metadata": {"CANCEL_CODE": "501", "CANCEL_ORIGIN": "CONSUMER", "CANCEL_REASON": "O cliente desistiu"},
    }


def _ingest(event, capture):
    with capture(execute=True), patch.object(ifood_events, "acknowledge", return_value=True):
        return ifood_events.process_events([event])


def _notices(user, *, active=True):
    qs = UserNotification.objects.filter(user=user, source_condition=NEGOTIATION)
    return qs.filter(lifecycle__in=ACTIVE) if active else qs


def _screen_alerts(order, alert_type, *, active=True):
    qs = OperatorAlert.objects.filter(type=alert_type, order_ref=order.ref)
    return qs.filter(resolved_at__isnull=True) if active else qs


def _record(order):
    order.refresh_from_db()
    return order.data["ifood"]["handshakes"]["dispute-1"]


def _answer(order, capture):
    # A resposta fica na fila: o envio é do worker, e cada teste o roda quando quer.
    with patch("shopman.shop.handlers.ifood_handshake.deliver_response"), capture(execute=True):
        ifood_handshake.enqueue_response(
            order, dispute_id="dispute-1", decision="accept", reason="CUSTOMER_SATISFACTION", actor="operator:1",
        )
    return Directive.objects.get(topic="ifood.handshake_response").payload


def _deliver(payload, capture, **post):
    with (
        patch.object(ifood_handshake.ifood_auth, "headers_with_reason", return_value=({"Authorization": "t"}, "")),
        patch.object(ifood_handshake.requests, "post", **post) as sent,
        capture(execute=True),
    ):
        ifood_handshake.deliver_response(payload)
    return sent


# ── 1. O iFood cancela o pedido sem mandar o resultado da negociação ──────────


def test_ifood_cancela_o_pedido_e_o_aviso_da_negociacao_fecha_com_o_fato(
    attendant, django_capture_on_commit_callbacks
):
    order = _order()
    _ingest(_dispute(), django_capture_on_commit_callbacks)
    assert _notices(attendant).count() == 1
    assert _screen_alerts(order, NEGOTIATION).count() == 1

    _ingest(_can(), django_capture_on_commit_callbacks)

    order.refresh_from_db()
    assert order.status == "cancelled"
    assert not _notices(attendant).exists(), "o aviso segue pedindo resposta para um pedido cancelado"
    closed = _notices(attendant, active=False).get()
    assert closed.lifecycle == NotificationLifecycle.RESOLVED
    assert closed.lifecycle_events.filter(outcome_code="order_cancelled").exists()
    assert not _screen_alerts(order, NEGOTIATION).exists(), "o Gestor segue pedindo resposta"
    # O fato fica no pedido, e a tela não oferece mais a resposta.
    record = _record(order)
    assert record["state"] == "order_cancelled"
    assert record["closed"]["event_id"] == "can-7002"
    assert order.data["ifood"]["handshake_pending"] is False
    (row,) = ifood_handshake.projection(order)
    assert row["can_respond"] is False
    assert row["response_notice"] == "O iFood cancelou o pedido. Não há mais o que responder."
    with pytest.raises(ifood_handshake.HandshakeValidationError):
        ifood_handshake.enqueue_response(
            order, dispute_id="dispute-1", decision="accept", reason="CUSTOMER_SATISFACTION", actor="operator:1",
        )


def test_resultado_que_chega_depois_do_cancelamento_fica_registrado(
    attendant, django_capture_on_commit_callbacks
):
    order = _order()
    _ingest(_dispute(), django_capture_on_commit_callbacks)
    _ingest(_can(), django_capture_on_commit_callbacks)

    _ingest(_settlement(), django_capture_on_commit_callbacks)

    record = _record(order)
    assert record["state"] == "settled"
    assert record.get("closed", {}).get("event_id") == "can-7002"
    assert not _notices(attendant).exists()


def test_cancelamento_nao_apaga_a_negociacao_gravada_depois_da_leitura(
    attendant, django_capture_on_commit_callbacks
):
    order = _order()
    # O CAN leu o pedido aqui; a negociação entra antes de ele gravar o cancelamento.
    stale = Order.objects.get(pk=order.pk)
    _ingest(_dispute(), django_capture_on_commit_callbacks)

    facts = ifood_events.cancellation_facts(_can()["metadata"])
    ifood_events._record_cancellation_facts(stale, facts, "can-7002")

    assert "dispute-1" in (stale.data["ifood"].get("handshakes") or {}), "o CAN apagou a negociação"
    order.refresh_from_db()
    assert "dispute-1" in (order.data["ifood"].get("handshakes") or {}), "o CAN apagou a negociação"
    assert order.data["ifood"]["remote_cancelled"]["event_id"] == "can-7002"


# ── 2. Corrida: o pedido lido antes não fecha o aviso da negociação nova ──────


def test_pedido_lido_antes_nao_fecha_o_aviso_da_negociacao_nova(
    attendant, django_capture_on_commit_callbacks
):
    order = _order()
    _ingest(_dispute(), django_capture_on_commit_callbacks)
    _answer(order, django_capture_on_commit_callbacks)
    # O web leu o pedido aqui, com a negociação 1 respondida e mais nada.
    stale = Order.objects.get(pk=order.pk)
    # O poll worker grava a negociação 2 e o aviso dela nasce.
    second_deadline = timezone.now() + timedelta(minutes=20)
    _ingest(
        _dispute("dispute-2", event_id="evt-dispute-2", expires=second_deadline),
        django_capture_on_commit_callbacks,
    )
    assert _notices(attendant).get().expires_at == second_deadline

    # O web termina a sincronização dele com o pedido que tinha lido.
    with django_capture_on_commit_callbacks(execute=True):
        order_acceptance_alerts.sync_negotiation(stale)

    notice = _notices(attendant).first()
    assert notice is not None, "a sincronização atrasada fechou o aviso da negociação nova"
    assert notice.expires_at == second_deadline
    assert notice.action_data["dispute_id"] == "dispute-2"


# ── 3. A resposta do operador que não chegou ao iFood ────────────────────────


def test_envio_sem_confirmacao_avisa_no_gestor(attendant, django_capture_on_commit_callbacks):
    order = _order()
    evt = _dispute()
    _ingest(evt, django_capture_on_commit_callbacks)
    payload = _answer(order, django_capture_on_commit_callbacks)
    assert not _notices(attendant).exists()

    _deliver(payload, django_capture_on_commit_callbacks, side_effect=requests.Timeout)

    assert _record(order)["state"] == "unknown"
    alerts = list(_screen_alerts(order, UNCONFIRMED))
    assert len(alerts) == 1, f"esperava um aviso de resposta sem confirmação, achei {len(alerts)}"
    clock = format_clock(timezone.datetime.fromisoformat(evt["metadata"]["expiresAt"]))
    assert alerts[0].severity == "error"
    assert alerts[0].message.startswith(
        f"A resposta à negociação do pedido {order.ref} (iFood #7002) pode não ter chegado ao iFood: "
        "o envio ficou sem confirmação. Não responda de novo por aqui. "
        f"Confira a negociação no Portal do iFood até {clock}."
    )


def test_resultado_do_ifood_fecha_o_aviso_de_resposta_sem_confirmacao(
    attendant, django_capture_on_commit_callbacks
):
    order = _order()
    _ingest(_dispute(), django_capture_on_commit_callbacks)
    payload = _answer(order, django_capture_on_commit_callbacks)
    _deliver(payload, django_capture_on_commit_callbacks, side_effect=requests.Timeout)
    assert _screen_alerts(order, UNCONFIRMED).count() == 1

    _ingest(_settlement(), django_capture_on_commit_callbacks)

    assert not _screen_alerts(order, UNCONFIRMED).exists()
    assert _screen_alerts(order, UNCONFIRMED, active=False).get().resolved_by == "ifood_handshake"


def test_resultado_de_uma_negociacao_nao_deixa_o_aviso_dela_preso_pela_outra(
    attendant, django_capture_on_commit_callbacks
):
    order = _order()
    expiry = (timezone.now() + timedelta(minutes=5)).isoformat()
    pending = {"state": "unknown", "raw": {"expiresAt": expiry}, "settlements": {}}
    with django_capture_on_commit_callbacks(execute=True):
        ifood_handshake._save(order, {"dispute-1": dict(pending), "dispute-10": dict(pending)})
    assert _screen_alerts(order, UNCONFIRMED).count() == 2

    with django_capture_on_commit_callbacks(execute=True):
        ifood_handshake._save(
            order, {"dispute-1": {**pending, "state": "settled"}, "dispute-10": dict(pending)},
        )

    (still,) = _screen_alerts(order, UNCONFIRMED)
    assert f":{order.ref}:dispute-10:" in still.message


def test_aviso_de_resposta_sem_confirmacao_leva_ao_portal(attendant):
    from shopman.backstage.projections.alerts import alert_context_href

    alert = OperatorAlert(
        type=UNCONFIRMED, severity="error", order_ref="IFOOD-261214-7002",
        message="Confira a negociação no Portal do iFood.",
    )
    assert alert_context_href(alert, surface="orders") == ("https://portal.ifood.com.br/", "Abrir o Portal")


def test_aviso_de_ia_sem_saldo_leva_as_conexoes_de_ia():
    # Achado da revisão deste PR num vizinho do mesmo arquivo (#5134): o aviso de
    # erro não tinha botão. O destino é o que a própria mensagem dele ensina.
    from django.urls import reverse

    from shopman.backstage.projections.alerts import alert_context_href

    alert = OperatorAlert(type="ai_no_balance", severity="error", message="A conexão está sem saldo.")
    with override_settings(SHOPMAN_ADMIN_HOST="admin.test"):
        href, label = alert_context_href(alert, surface="")
    assert (href, label) != ("", ""), "o aviso de IA sem saldo não leva a lugar nenhum"
    assert href.endswith(reverse("admin:shop_aiconnection_changelist"))
    assert label == "Abrir conexões de IA"


def test_prazo_vencido_antes_do_envio_avisa_no_gestor(attendant, django_capture_on_commit_callbacks):
    order = _order()
    _ingest(_dispute(), django_capture_on_commit_callbacks)
    payload = _answer(order, django_capture_on_commit_callbacks)
    # A fila atrasou: quando o envio roda, o prazo do iFood já passou.
    order.refresh_from_db()
    order.data["ifood"]["handshakes"]["dispute-1"]["raw"]["expiresAt"] = (
        timezone.now() - timedelta(minutes=1)
    ).isoformat()
    order.save(update_fields=["data", "updated_at"])

    sent = _deliver(payload, django_capture_on_commit_callbacks)

    sent.assert_not_called()
    assert _record(order)["state"] == "expired"
    alerts = list(_screen_alerts(order, UNCONFIRMED))
    assert len(alerts) == 1, f"esperava um aviso de resposta não enviada, achei {len(alerts)}"
    assert alerts[0].message.startswith(
        f"A resposta à negociação do pedido {order.ref} (iFood #7002) não foi enviada: "
        "o prazo do iFood venceu antes do envio. O iFood decidiu sozinho. "
        "Confira a negociação no Portal do iFood."
    )


def test_resposta_que_chega_ao_ifood_nao_avisa(attendant, django_capture_on_commit_callbacks):
    order = _order()
    _ingest(_dispute(), django_capture_on_commit_callbacks)
    payload = _answer(order, django_capture_on_commit_callbacks)

    _deliver(
        payload, django_capture_on_commit_callbacks,
        return_value=Mock(status_code=201, json=lambda: {"status": "ACCEPTED"}),
    )

    assert _record(order)["state"] == "sent"
    assert not _screen_alerts(order, UNCONFIRMED, active=False).exists()


# ── 4. O iFood cancela o pedido com a negociação já respondida, sem resultado ─


def _unconfirmed(order, capture, state):
    """Deixa a resposta do operador sem chegar ao iFood: ``unknown`` ou ``expired``."""
    payload = _answer(order, capture)
    if state == "expired":
        order.refresh_from_db()
        order.data["ifood"]["handshakes"]["dispute-1"]["raw"]["expiresAt"] = (
            timezone.now() - timedelta(minutes=1)
        ).isoformat()
        order.save(update_fields=["data", "updated_at"])
        _deliver(payload, capture)
    else:
        _deliver(payload, capture, side_effect=requests.Timeout)
    assert _record(order)["state"] == state


@pytest.mark.parametrize("state", ["unknown", "expired"])
def test_ifood_cancela_o_pedido_e_o_aviso_de_resposta_sem_confirmacao_fecha(
    state, attendant, django_capture_on_commit_callbacks
):
    order = _order()
    _ingest(_dispute(), django_capture_on_commit_callbacks)
    _unconfirmed(order, django_capture_on_commit_callbacks, state)
    assert _screen_alerts(order, UNCONFIRMED).count() == 1

    _ingest(_can(), django_capture_on_commit_callbacks)

    order.refresh_from_db()
    assert order.status == "cancelled"
    assert not _screen_alerts(order, UNCONFIRMED).exists(), (
        "o Gestor segue pedindo para conferir a negociação de um pedido cancelado"
    )
    assert _screen_alerts(order, UNCONFIRMED, active=False).get().resolved_by == "ifood_handshake"
    # O fato fica no registro, com o estado em que a negociação estava.
    record = _record(order)
    assert record["state"] == "order_cancelled"
    assert record["closed"]["reason"] == "order_cancelled"
    assert record["closed"]["event_id"] == "can-7002"
    assert record["closed"]["state_before"] == state
    assert record["response"]["decision"] == "accept"
    assert order.data["ifood"]["handshake_pending"] is False
    (row,) = ifood_handshake.projection(order)
    assert row["can_respond"] is False
    assert row["response_notice"] == "O iFood cancelou o pedido. Não há mais o que responder."


def test_resultado_que_chega_depois_do_cancelamento_sem_confirmacao_fica_registrado(
    attendant, django_capture_on_commit_callbacks
):
    order = _order()
    _ingest(_dispute(), django_capture_on_commit_callbacks)
    _unconfirmed(order, django_capture_on_commit_callbacks, "unknown")
    _ingest(_can(), django_capture_on_commit_callbacks)
    assert _record(order)["state"] == "order_cancelled"

    _ingest(_settlement(), django_capture_on_commit_callbacks)

    record = _record(order)
    assert record["state"] == "settled"
    assert record["settlements"]["settlement-dispute-1"]["status"] == "ACCEPTED"
    assert record["closed"]["event_id"] == "can-7002"
    assert not _screen_alerts(order, UNCONFIRMED).exists()


def test_resposta_enviada_nao_deixa_o_pedido_cancelado_pendente(attendant, django_capture_on_commit_callbacks):
    order = _order()
    _ingest(_dispute(), django_capture_on_commit_callbacks)
    payload = _answer(order, django_capture_on_commit_callbacks)
    _deliver(
        payload, django_capture_on_commit_callbacks,
        return_value=Mock(status_code=201, json=lambda: {"status": "ACCEPTED"}),
    )
    assert _record(order)["state"] == "sent"

    _ingest(_can(), django_capture_on_commit_callbacks)

    record = _record(order)
    assert order.data["ifood"]["handshake_pending"] is False, "o pedido cancelado segue esperando o iFood"
    assert record["state"] == "order_cancelled"
    assert record["closed"]["state_before"] == "sent"


def test_resposta_na_fila_nao_sai_depois_do_cancelamento(attendant, django_capture_on_commit_callbacks):
    order = _order()
    _ingest(_dispute(), django_capture_on_commit_callbacks)
    payload = _answer(order, django_capture_on_commit_callbacks)
    assert _record(order)["state"] == "queued"

    _ingest(_can(), django_capture_on_commit_callbacks)
    sent = _deliver(payload, django_capture_on_commit_callbacks)

    assert sent.call_count == 0, "a resposta saiu para o iFood depois de o pedido ser cancelado"
    record = _record(order)
    assert record["state"] == "order_cancelled"
    assert record["closed"]["state_before"] == "queued"
    assert order.data["ifood"]["handshake_pending"] is False
    assert not _screen_alerts(order, UNCONFIRMED, active=False).exists()


def test_cancelamento_nao_mexe_na_negociacao_que_o_ifood_ja_decidiu(attendant, django_capture_on_commit_callbacks):
    order = _order()
    _ingest(_dispute(), django_capture_on_commit_callbacks)
    _ingest(_settlement(), django_capture_on_commit_callbacks)
    before = _record(order)
    assert before["state"] == "settled"

    _ingest(_can(), django_capture_on_commit_callbacks)

    assert _record(order) == before


def test_negociacao_que_chega_depois_do_cancelamento_nao_pede_resposta(
    attendant, django_capture_on_commit_callbacks
):
    order = _order()
    _ingest(_can(), django_capture_on_commit_callbacks)
    order.refresh_from_db()
    assert order.status == "cancelled"

    _ingest(_dispute(), django_capture_on_commit_callbacks)

    assert not _screen_alerts(order, NEGOTIATION).exists(), "o Gestor pede resposta para um pedido cancelado"
    assert not _notices(attendant).exists(), "o celular pede resposta para um pedido cancelado"
    # A negociação fica gravada como veio, já encerrada pelo cancelamento.
    record = _record(order)
    assert record["raw"]["id"] == "dispute-1"
    assert record["state"] == "order_cancelled"
    assert record["closed"]["event_id"] == "can-7002"
    assert record["closed"]["state_before"] == "open"
    assert order.data["ifood"]["handshake_pending"] is False
    (row,) = ifood_handshake.projection(order)
    assert row["can_respond"] is False
