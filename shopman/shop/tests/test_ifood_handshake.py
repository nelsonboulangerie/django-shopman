"""Hermetic dispute receipts and explicit decisions; never mutate order lifecycle."""
from datetime import timedelta
from unittest.mock import Mock, patch

import pytest
import requests
from django.test import override_settings
from django.utils import timezone
from shopman.orderman.models import Directive, Order

from shopman.shop.directives import IFOOD_HANDSHAKE_RESPONSE
from shopman.shop.services import ifood_events
from shopman.shop.services import ifood_handshake as hs

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def config():
    with override_settings(SHOPMAN_IFOOD={"merchant_id": "test-store"}):
        yield


@pytest.fixture
def order():
    return Order.objects.create(ref="HS-ORDER", external_ref="external-order", channel_ref="ifood", status="completed")


def event(code="HSD", event_id="evt-dispute"):
    metadata = {
        "id": "dispute-1", "action": "CANCELLATION", "handshakeType": "AFTER_DELIVERY",
        "message": "Item incorreto", "expiresAt": (timezone.now() + timedelta(minutes=10)).isoformat(),
        "timeoutAction": "ACCEPT_CANCELLATION", "acceptCancellationReasons": ["CUSTOMER_SATISFACTION"],
    } if code == "HSD" else {"id": "settlement-1", "disputeId": "dispute-1", "status": "ACCEPTED"}
    return {"id": event_id, "code": code, "orderId": "external-order", "merchantId": "test-store", "metadata": metadata}


def ingest(evt):
    with patch.object(ifood_events, "acknowledge", return_value=True):
        return ifood_events.process_events([evt])


def queued(order):
    ingest(event())
    hs.enqueue_response(order, dispute_id="dispute-1", decision="accept", reason="CUSTOMER_SATISFACTION", actor="operator:1")
    return Directive.objects.get(topic=IFOOD_HANDSHAKE_RESPONSE).payload


def record(order):
    order.refresh_from_db()
    return order.data["ifood"]["handshakes"]["dispute-1"]


def test_event_before_order_retries_and_persists_before_ack():
    evt = event()
    with patch.object(ifood_events, "acknowledge", return_value=True) as ack:
        assert ifood_events.process_events([evt])["failed"] == 1
        ack.assert_not_called()
        order = Order.objects.create(ref="HS-ORDER", external_ref="external-order", channel_ref="ifood")
        assert ifood_events.process_events([evt])["ingested"] == 1
        assert record(order)["raw"]["id"] == "dispute-1"
        assert ifood_events.process_events([evt])["deduped"] == 1
    assert not Directive.objects.filter(topic=IFOOD_HANDSHAKE_RESPONSE).exists()


def test_settlement_before_dispute_never_reopens_or_cancels(order):
    assert ingest(event("HSS", "evt-settlement"))["ingested"] == 1
    assert ingest(event())["ingested"] == 1
    assert record(order)["state"] == "settled"
    assert order.status == "completed"
    assert order.data["ifood"]["handshake_pending"] is False
    assert hs.projection(order)[0]["can_respond"] is False


def test_enqueue_commits_only_operator_intention_and_blocks_second_decision(order):
    payload = queued(order)
    assert record(order)["state"] == "queued"
    assert payload["dispute_id"] == "dispute-1"
    with pytest.raises(hs.HandshakeValidationError):
        hs.enqueue_response(order, dispute_id="dispute-1", decision="reject", reason="WRONG_ORDER", actor="operator:2")
    assert Directive.objects.filter(topic=IFOOD_HANDSHAKE_RESPONSE).count() == 1
    assert order.status == "completed"


@pytest.mark.parametrize("decision,reason,detail", [("accept", "", ""), ("reject", "INVALID", ""),
    ("alternative", "", ""), ("accept", "CUSTOMER_SATISFACTION", "x" * 251)])
def test_invalid_decisions_never_enqueue(order, decision, reason, detail):
    ingest(event())
    with pytest.raises(hs.HandshakeValidationError):
        hs.enqueue_response(order, dispute_id="dispute-1", decision=decision, reason=reason, detail_reason=detail, actor="op")
    assert not Directive.objects.filter(topic=IFOOD_HANDSHAKE_RESPONSE).exists()


def test_delivery_uses_dispute_id_and_only_once_until_hss(order):
    payload = queued(order)
    with patch.object(hs.ifood_auth, "headers_with_reason", return_value=({"Authorization": "local-test"}, "")), patch.object(
        hs.requests, "post", return_value=Mock(status_code=201, json=lambda: {"status": "ACCEPTED"}),
    ) as post:
        hs.deliver_response(payload)
        hs.deliver_response(payload)
    post.assert_called_once_with("https://merchant-api.ifood.com.br/order/v1.0/disputes/dispute-1/accept",
        headers={"Authorization": "local-test"}, json={"reason": "CUSTOMER_SATISFACTION"}, timeout=30)
    assert record(order)["state"] == "sent"
    ingest(event("HSS", "settlement-event"))
    assert record(order)["state"] == "settled"
    assert order.status == "completed"


def test_timeout_is_ambiguous_and_never_resends_financial_decision(order):
    payload = queued(order)
    with patch.object(hs.ifood_auth, "headers_with_reason", return_value=({"Authorization": "local-test"}, "")), patch.object(
        hs.requests, "post", side_effect=requests.Timeout,
    ) as post:
        hs.deliver_response(payload)
        hs.deliver_response(payload)
    assert post.call_count == 1
    assert record(order)["state"] == "unknown"


def test_hss_during_send_is_not_overwritten(order):
    payload = queued(order)
    def reply(*args, **kwargs):
        ingest(event("HSS", "settlement-in-flight"))
        return Mock(status_code=201, json=lambda: {})
    with patch.object(hs.ifood_auth, "headers_with_reason", return_value=({"Authorization": "local-test"}, "")), patch.object(hs.requests, "post", side_effect=reply):
        hs.deliver_response(payload)
    assert record(order)["state"] == "settled"


@pytest.mark.parametrize("expiry", ["2026-13-99T19:00:00Z", "", "2020-01-01T12:00:00Z"])
def test_invalid_or_expired_dispute_is_visible_but_cannot_be_answered(order, expiry):
    evt = event()
    evt["metadata"]["expiresAt"] = expiry
    ingest(evt)
    order.refresh_from_db()
    assert hs.projection(order)[0]["can_respond"] is False
    assert order.data["ifood"]["handshake_pending"] is True


def test_persistence_failure_never_acknowledges(order):
    with patch.object(hs, "_save", side_effect=RuntimeError("storage failed")), patch.object(ifood_events, "acknowledge") as ack:
        assert ifood_events.process_events([event()])["failed"] == 1
    ack.assert_not_called()
    order.refresh_from_db()
    assert not order.data.get("ifood", {}).get("handshakes")


def test_revision_and_unsupported_scenario_fail_closed(order):
    from shopman.shop.services.operator_orders import operational_revision
    stale = operational_revision(order)
    ingest(event())
    with pytest.raises(hs.HandshakeValidationError):
        hs.enqueue_response(order, dispute_id="dispute-1", decision="accept", reason="CUSTOMER_SATISFACTION", actor="op", expected_revision=stale)
    other = event(event_id="unsupported")
    other["metadata"].update(id="dispute-other", action="PROPOSED_AMOUNT_REFUND")
    ingest(other)
    with pytest.raises(hs.HandshakeValidationError):
        hs.enqueue_response(order, dispute_id="dispute-other", decision="accept", reason="CUSTOMER_SATISFACTION", actor="op")
    assert not Directive.objects.filter(topic=IFOOD_HANDSHAKE_RESPONSE).exists()


def test_worker_expiry_does_not_send_or_execute_timeout_action(order):
    payload = queued(order)
    future = timezone.now() + timedelta(hours=1)
    with patch.object(hs.timezone, "now", return_value=future), patch.object(hs.requests, "post") as post:
        hs.deliver_response(payload)
    post.assert_not_called()
    assert record(order)["state"] == "expired"
    assert order.status == "completed"


def test_accept_without_reason_options_sends_empty_body_and_reject_requires_enum(order):
    evt = event()
    evt["metadata"].pop("acceptCancellationReasons")
    ingest(evt)
    hs.enqueue_response(order, dispute_id="dispute-1", decision="accept", actor="op")
    assert record(order)["response"]["body"] == {}


def test_projection_filters_unsafe_evidence_links(order):
    evt = event()
    evt["metadata"]["evidences"] = [{"url": value} for value in ["javascript:alert(1)", "https://user:password@example.com", "https://[", "https://example.com/evidence"]]
    evt["metadata"]["item"] = {"id": "food-1", "quantity": 2}
    evt["metadata"]["alternatives"] = [{"type": "REFUND"}]
    ingest(evt)
    order.refresh_from_db()
    projected = hs.projection(order)[0]
    assert projected["evidence_urls"] == ["https://example.com/evidence"]
    assert projected["items"] == ["2 × food-1"]
    assert projected["alternatives_available"] is True


@pytest.mark.parametrize("metadata", [
    {"id": "settlement-1", "disputeId": "dispute-1", "status": "INVALID"},
    {"id": "settlement-1", "status": "ACCEPTED"},
])
def test_malformed_settlement_cannot_hide_pending_dispute(order, metadata):
    ingest(event())
    evt = event("HSS", "bad-settlement")
    evt["metadata"] = metadata
    with patch.object(ifood_events, "acknowledge") as ack:
        assert ifood_events.process_events([evt])["failed"] == 1
    ack.assert_not_called()
    assert record(order)["state"] == "open"
    assert order.data["ifood"]["handshake_pending"] is True


def test_delivery_explicit_rejection_uses_official_body(order):
    ingest(event())
    hs.enqueue_response(order, dispute_id="dispute-1", decision="reject", reason="WRONG_ORDER", actor="op")
    payload = Directive.objects.get(topic=IFOOD_HANDSHAKE_RESPONSE).payload
    with patch.object(hs.ifood_auth, "headers_with_reason", return_value=({"Authorization": "local-test"}, "")), patch.object(hs.requests, "post", return_value=Mock(status_code=201, json=lambda: {})) as post:
        hs.deliver_response(payload)
    assert post.call_args.args[0].endswith("/disputes/dispute-1/reject")
    assert post.call_args.kwargs["json"] == {"reason": "WRONG_ORDER"}


def test_enqueue_rolls_back_state_if_durable_queue_fails(order):
    ingest(event())
    with patch.object(hs, "create_deduped", side_effect=RuntimeError("queue unavailable")), pytest.raises(RuntimeError):
        hs.enqueue_response(order, dispute_id="dispute-1", decision="reject", reason="WRONG_ORDER", actor="op")
    assert record(order)["state"] == "open"


def test_official_hss_example_without_metadata_id_is_durable(order):
    ingest(event())
    evt = event("HSS", "official-settlement-event")
    evt["metadata"].pop("id")
    assert ingest(evt)["ingested"] == 1
    assert "official-settlement-event" in record(order)["settlements"]
    assert ingest(evt)["deduped"] == 1
    assert record(order)["state"] == "settled"


def test_intermediate_alternative_stays_visible_and_late_replay_never_reopens_final(order):
    ingest(event())
    alternative = event("HSS", "alternative-event")
    alternative["metadata"].update(id="alternative-1", status="ALTERNATIVE_REPLIED")
    ingest(alternative)
    assert record(order)["state"] == "awaiting_customer"
    assert order.data["ifood"]["handshake_pending"] is True
    assert not hs.projection(order)[0]["can_respond"]
    ingest(event("HSS", "final-event"))
    assert record(order)["state"] == "settled"
    alternative["id"] = "late-alternative-event"
    alternative["metadata"]["id"] = "alternative-late"
    ingest(alternative)
    assert record(order)["state"] == "settled"
    assert order.data["ifood"]["handshake_pending"] is False


@pytest.mark.parametrize("failure", ["timeout", "invalid_json", "http_error", "no_auth"])
def test_send_failures_are_observable_without_exposing_provider_content(order, caplog, failure):
    payload = queued(order)
    response = Mock(status_code=500 if failure == "http_error" else 201)
    response.json.side_effect = ValueError("sensitive provider response")
    with patch.object(hs.logger, "handlers", [caplog.handler]), patch.object(hs.ifood_auth, "headers_with_reason", return_value=({}, hs.ifood_auth.DENIED_EDGE) if failure == "no_auth" else ({"Authorization": "private-token"}, "")), patch.object(
        hs.requests, "post", return_value=response,
        side_effect=requests.Timeout("private-token in exception") if failure == "timeout" else None,
    ):
        hs.deliver_response(payload)
    assert "ifood_handshake:" in caplog.text
    assert "dispute-1" in caplog.text
    assert "private-token" not in caplog.text
    assert "sensitive provider response" not in caplog.text
    assert record(order)["state"] == ("sent" if failure == "invalid_json" else "unknown")


# ── O aviso do Gestor acompanha a negociação (decisão do dono, 07/10/2026) ──


def _negotiation_alerts(order, *, active=True):
    from shopman.backstage.models import OperatorAlert

    qs = OperatorAlert.objects.filter(type=hs.ALERT_TYPE, order_ref=order.ref)
    return qs.filter(resolved_at__isnull=True) if active else qs


def test_open_dispute_raises_one_alert_with_ifood_deadline(order, django_capture_on_commit_callbacks):
    evt = event()
    with django_capture_on_commit_callbacks(execute=True):
        ingest(evt)
    with django_capture_on_commit_callbacks(execute=True):
        ingest(evt)  # replay: o mesmo aviso, não outro
    alerts = list(_negotiation_alerts(order))
    assert len(alerts) == 1
    alert = alerts[0]
    assert alert.severity == "error"  # tem prazo, mas não é caso de e-mail para a TI
    assert alert.audience == "orders"
    expires = timezone.datetime.fromisoformat(evt["metadata"]["expiresAt"])
    assert alert.respond_by == expires
    # Num relance (dono, 08/10/2026): quem e o quê, depois a consequência.
    assert alert.message == f"Pedido {order.ref.rsplit('-', 1)[-1]} · sem resposta, o iFood cancela."
    assert record(order)["received_at"]


def test_operator_answer_resolves_the_alert(order, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        ingest(event())
    with django_capture_on_commit_callbacks(execute=True):
        hs.enqueue_response(order, dispute_id="dispute-1", decision="accept", reason="CUSTOMER_SATISFACTION", actor="operator:1")
    assert not _negotiation_alerts(order).exists()
    resolved = _negotiation_alerts(order, active=False).get()
    assert resolved.resolved_by == "ifood_handshake"


def test_ifood_settlement_resolves_the_alert(order, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        ingest(event())
    with django_capture_on_commit_callbacks(execute=True):
        ingest(event("HSS", "evt-settlement"))
    assert not _negotiation_alerts(order).exists()


def test_dispute_whose_alert_was_not_recorded_is_not_acknowledged(order, django_capture_on_commit_callbacks):
    """Sem o aviso do Gestor no banco, a negociação se desfaz e o evento fica para a reentrega (#5673)."""
    from shopman.backstage.models import OperatorAlert
    from shopman.shop.tests.test_ifood_delivery_change import _bank_blinks_once

    evt = event()
    with _bank_blinks_once(), django_capture_on_commit_callbacks(execute=True):
        with patch.object(ifood_events, "acknowledge", return_value=True) as ack:
            summary = ifood_events.process_events([evt])

    assert summary["failed"] == 1
    ack.assert_not_called()
    assert not _negotiation_alerts(order, active=False).exists()
    order.refresh_from_db()
    assert not (order.data.get("ifood") or {}).get("handshakes")
    assert OperatorAlert.objects.filter(type="ifood_event_failed", resolved_at=None).exists()

    with django_capture_on_commit_callbacks(execute=True):
        with patch.object(ifood_events, "acknowledge", return_value=True) as ack:
            summary = ifood_events.process_events([evt])

    assert summary["ingested"] == 1
    ack.assert_called_once_with(["evt-dispute"])
    assert _negotiation_alerts(order).count() == 1
    assert record(order)["state"] == "open"


def test_expired_dispute_raises_no_alert(order, django_capture_on_commit_callbacks):
    evt = event()
    evt["metadata"]["expiresAt"] = "2020-01-01T12:00:00Z"
    with django_capture_on_commit_callbacks(execute=True):
        ingest(evt)
    assert not _negotiation_alerts(order, active=False).exists()


def test_open_deadline_is_the_shortest_open_window(order):
    ingest(event())
    order.refresh_from_db()
    received, expires = hs.open_deadline(order)
    assert received <= timezone.now() < expires


# ── Contraproposta (Plataforma de Negociação, issue #2329) ──

ALTERNATIVES = [
    {"id": "alt-refund", "type": "REFUND", "metadata": {"maxAmount": {"value": "1500", "currency": "BRL"}}},
    {"id": "alt-time", "type": "ADDITIONAL_TIME", "metadata": {
        "allowedsAdditionalTimeInMinutes": [10, 20], "allowedsAdditionalTimeReasons": ["HIGH_STORE_DEMAND"]}},
    {"id": "alt-new", "type": "SOMETHING_NEW", "metadata": {}},
]


def with_alternatives(order):
    evt = event()
    evt["metadata"]["alternatives"] = ALTERNATIVES
    ingest(evt)
    order.refresh_from_db()


def deliver(payload):
    with patch.object(hs.ifood_auth, "headers_with_reason", return_value=({"Authorization": "local-test"}, "")), patch.object(
        hs.requests, "post", return_value=Mock(status_code=201, json=lambda: {}),
    ) as post:
        hs.deliver_response(payload)
    return post


def test_refund_counterproposal_posts_to_alternative_with_amount_as_string(order):
    with_alternatives(order)
    hs.enqueue_response(order, dispute_id="dispute-1", decision="alternative", alternative_id="alt-refund", amount_q=1500, actor="op")
    post = deliver(Directive.objects.get(topic=IFOOD_HANDSHAKE_RESPONSE).payload)
    post.assert_called_once_with(
        "https://merchant-api.ifood.com.br/order/v1.0/disputes/dispute-1/alternatives/alt-refund",
        headers={"Authorization": "local-test"},
        json={"type": "REFUND", "metadata": {"amount": {"value": "1500", "currency": "BRL"}}}, timeout=30)
    assert record(order)["state"] == "sent"
    assert hs.projection(order)[0]["response_notice"] == "Contraproposta enviada (reembolso de R$ 15,00); aguardando a decisão do cliente no iFood."


def test_additional_time_counterproposal_body(order):
    with_alternatives(order)
    hs.enqueue_response(order, dispute_id="dispute-1", decision="alternative", alternative_id="alt-time",
                        minutes=20, reason="HIGH_STORE_DEMAND", actor="op")
    post = deliver(Directive.objects.get(topic=IFOOD_HANDSHAKE_RESPONSE).payload)
    assert post.call_args.args[0].endswith("/disputes/dispute-1/alternatives/alt-time")
    assert post.call_args.kwargs["json"] == {"type": "ADDITIONAL_TIME", "metadata": {
        "additionalTimeInMinutes": 20, "additionalTimeReason": "HIGH_STORE_DEMAND"}}


@pytest.mark.parametrize("kwargs,field", [
    ({"alternative_id": "alt-refund", "amount_q": 1501}, "amount_q"),
    ({"alternative_id": "alt-refund", "amount_q": 0}, "amount_q"),
    ({"alternative_id": "alt-refund"}, "amount_q"),
    ({"alternative_id": "alt-refund", "amount_q": 500, "minutes": 10}, "minutes"),
    ({"alternative_id": "alt-time", "minutes": 15, "reason": "HIGH_STORE_DEMAND"}, "minutes"),
    ({"alternative_id": "alt-time", "minutes": 10, "reason": "TRAFFIC"}, "reason"),
    ({"alternative_id": "alt-time", "minutes": 10, "reason": "HIGH_STORE_DEMAND", "amount_q": 100}, "amount_q"),
    ({"alternative_id": "missing", "amount_q": 100}, "alternative_id"),
    ({"alternative_id": "alt-new"}, "alternative_id"),
    ({}, "alternative_id"),
])
def test_invalid_counterproposal_never_enqueues(order, kwargs, field):
    with_alternatives(order)
    with pytest.raises(hs.HandshakeValidationError) as exc:
        hs.enqueue_response(order, dispute_id="dispute-1", decision="alternative", actor="op", **kwargs)
    assert exc.value.field == field
    assert record(order)["state"] == "open"
    assert not Directive.objects.filter(topic=IFOOD_HANDSHAKE_RESPONSE).exists()


def test_unknown_alternative_type_is_refused_with_its_name(order):
    with_alternatives(order)
    with pytest.raises(hs.HandshakeValidationError, match="SOMETHING_NEW"):
        hs.enqueue_response(order, dispute_id="dispute-1", decision="alternative", alternative_id="alt-new", actor="op")


def test_accept_refuses_counterproposal_fields(order):
    with_alternatives(order)
    with pytest.raises(hs.HandshakeValidationError):
        hs.enqueue_response(order, dispute_id="dispute-1", decision="accept", reason="CUSTOMER_SATISFACTION", amount_q=100, actor="op")


def test_projection_normalizes_only_sendable_alternatives(order):
    evt = event()
    evt["metadata"]["alternatives"] = ALTERNATIVES + [
        {"id": "alt-bad-max", "type": "BENEFIT", "metadata": {"maxAmount": {"value": "12.50"}}},
        {"type": "REFUND", "metadata": {"maxAmount": {"value": "100"}}},
        {"id": "alt-no-minutes", "type": "ADDITIONAL_TIME", "metadata": {"allowedsAdditionalTimeReasons": ["X"]}},
    ]
    ingest(evt)
    order.refresh_from_db()
    projected = hs.projection(order)[0]
    assert projected["alternatives"] == [
        {"id": "alt-refund", "type": "REFUND", "max_amount_q": 1500},
        {"id": "alt-time", "type": "ADDITIONAL_TIME", "minutes": [10, 20], "reasons": ["HIGH_STORE_DEMAND"]},
    ]
    assert projected["alternatives_available"] is True


def test_accepted_counterproposal_shows_what_the_customer_chose(order):
    with_alternatives(order)
    settled = event("HSS", "settled-alternative")
    settled["metadata"]["selectedDisputeAlternative"] = {"type": "ADDITIONAL_TIME", "metadata": {"additionalTimeInMinutes": 20}}
    ingest(settled)
    order.refresh_from_db()
    assert hs.projection(order)[0]["response_notice"].startswith("O cliente aceitou a contraproposta: mais 20 minutos.")
