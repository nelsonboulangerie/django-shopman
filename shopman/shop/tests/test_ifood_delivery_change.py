"""Aceite pendente DEV-2026-312, tarefa 3: endereço e telefone do iFood.

No ``main`` de hoje os quatro códigos caem em ``ifood_event_unhandled`` e o
pedido não muda. O aceite fixa o endereço aplicado, o telefone atualizado, o
fato na trilha, o alerta acionável e o ACK só depois do efeito.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from shopman.orderman.models import Order

from shopman.backstage.models import OperatorAlert
from shopman.backstage.projections.order_queue import _EVENT_LABELS
from shopman.shop.adapters import alert as alert_adapter
from shopman.shop.services import ifood_events, ifood_orders


def _address(**overrides):
    data = {
        "streetName": "Rua Nova", "streetNumber": "99", "neighborhood": "Bairro Novo",
        "city": "Cidade", "state": "SP", "complement": "Casa",
        "reference": "Portão verde", "postalCode": "86000-001",
    }
    data.update(overrides)
    return data


def _event(code="DELIVERY_ADDRESS_CHANGE_REQUESTED", *, event_id="evt-1", address=None, **extra):
    metadata = {"address": address} if address is not None else {}
    event = {"id": event_id, "code": code, "fullCode": code, "orderId": "ifood-order", "metadata": metadata}
    event.update(extra)
    return event


def _order(*, status="preparing", **overrides):
    data = {
        "fulfillment_type": "delivery",
        "delivery_address": "Rua Velha, 10, Centro, Cidade, SP",
        "delivery_address_structured": {
            "complement": "Apto 1", "delivery_instructions": "Portão azul",
            "postal_code": "86000-000", "route": "Rua Velha", "street_number": "10",
            "neighborhood": "Centro", "city": "Cidade", "state_code": "SP",
        },
        "customer": {
            "name": "Ana", "phone": "0800 000", "phone_localizer": "111",
            "phone_localizer_expiration": "2026-12-11T00:00:00+00:00",
        },
        "ifood": {"delivered_by": "MERCHANT"},
    }
    data.update(overrides)
    return Order.objects.create(
        ref="IFD-CHANGE", channel_ref="ifood", external_ref="ifood-order",
        status=status, total_q=1000, data=data,
    )


def _fresh(phone="0800 222", localizer="222", expiration="2026-12-12T00:00:00+00:00"):
    return {
        "id": "ifood-order",
        "createdAt": "2026-12-10T12:00:00Z",
        "customer": {
            "id": "cliente-1",
            "name": "Ana",
            "phone": {"number": phone, "localizer": localizer, "localizerExpiration": expiration},
        },
    }


def _process(events):
    with patch.object(ifood_events, "acknowledge", return_value=True) as ack:
        summary = ifood_events.process_events(events)
    return summary, ack


_ADDRESS_FIELDS = {
    "complement": "Casa", "delivery_instructions": "Portão verde", "postal_code": "86000-001",
    "route": "Rua Nova", "street_number": "99", "neighborhood": "Bairro Novo",
    "city": "Cidade", "state_code": "SP",
}


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["DELIVERY_ADDRESS_CHANGE_REQUESTED", "DELIVERY_ADDRESS_CHANGE", "DAR"])
def test_address_change_updates_the_order_and_the_trail(code):
    order = _order()
    summary, ack = _process([_event(code, address=_address())])

    assert summary["ingested"] == 1
    ack.assert_called_once_with(["evt-1"])
    order.refresh_from_db()
    assert order.data["delivery_address"] == "Rua Nova, 99, Bairro Novo, Cidade, SP"
    assert order.data["delivery_address_structured"] == _ADDRESS_FIELDS
    event = order.events.get(type="ifood_delivery_change")
    assert event.actor == "system:ifood:evt-1"
    assert event.payload["reason"] == "Endereço atualizado"
    assert "Rua Velha" in event.payload["note"] and "Rua Nova" in event.payload["note"]
    alert = OperatorAlert.objects.get(type="ifood_delivery_address_changed", order_ref=order.ref)
    # A ação é o tipo do alerta; a copy é revisada na ficha.
    assert alert.message.strip()
    assert alert.audience == "orders"
    assert not OperatorAlert.objects.filter(type="ifood_event_unhandled").exists()


@pytest.mark.django_db
def test_two_address_changes_keep_the_chain():
    order = _order()
    _process([_event(address=_address(streetName="Rua B", streetNumber="20"), event_id="evt-b")])
    _process([_event(address=_address(streetName="Rua C", streetNumber="30"), event_id="evt-c")])

    order.refresh_from_db()
    assert order.data["delivery_address"] == "Rua C, 30, Bairro Novo, Cidade, SP"
    notes = [e.payload["note"] for e in order.events.filter(type="ifood_delivery_change").order_by("seq")]
    assert len(notes) == 2
    assert "Rua Velha" in notes[0] and "Rua B" in notes[0]
    assert "Rua B" in notes[1] and "Rua C" in notes[1]


@pytest.mark.django_db
@pytest.mark.parametrize("missing", ["streetName", "streetNumber", "neighborhood", "city", "state"])
def test_incomplete_address_is_not_applied_and_not_acked(missing):
    order = _order()
    address = _address()
    address.pop(missing)
    summary, ack = _process([_event(address=address)])

    assert summary["failed"] == 1
    ack.assert_not_called()
    order.refresh_from_db()
    assert order.data["delivery_address"] == "Rua Velha, 10, Centro, Cidade, SP"
    assert order.data["delivery_address_structured"]["city"] == "Cidade"
    assert not order.events.filter(type="ifood_delivery_change").exists()


@pytest.mark.django_db
@pytest.mark.parametrize("event", [
    {"oldPhone": "0800 000"},
    {"oldPhone": "0800 000", "phone": "0800 000"},
])
def test_phone_change_fetches_the_new_relay(event):
    order = _order()
    with patch.object(ifood_orders, "fetch_order", return_value=_fresh()) as fetch:
        summary, ack = _process([_event("DELIVERY_PHONE_CHANGE", event_id="evt-phone-1", **event)])

    assert summary["ingested"] == 1
    ack.assert_called_once_with(["evt-phone-1"])
    fetch.assert_called_once_with("ifood-order")
    order.refresh_from_db()
    assert order.data["customer"]["phone"] == "0800 222"
    assert order.data["customer"]["phone_localizer"] == "222"
    assert order.data["customer"]["phone_localizer_expiration"] == "2026-12-12T00:00:00+00:00"
    trail = order.events.get(type="ifood_delivery_change")
    assert trail.payload["reason"] == "Telefone atualizado"
    assert "0800 000" in trail.payload["note"] and "0800 222" in trail.payload["note"]
    alert = OperatorAlert.objects.get(type="ifood_delivery_phone_changed", order_ref=order.ref)
    assert alert.message.strip()
    assert alert.audience == "orders"
    assert not OperatorAlert.objects.filter(type="ifood_event_unhandled").exists()


@pytest.mark.django_db
@pytest.mark.parametrize(("event", "phone"), [
    ({"oldPhone": "0800 000", "phone": "0800 000", "newPhone": "0800 333"}, "0800 333"),
    ({"oldPhone": "0800 000", "phone": "0800 444"}, "0800 444"),
])
def test_direct_phone_wins_and_does_not_fetch(event, phone):
    order = _order()
    with patch.object(ifood_orders, "fetch_order") as fetch:
        summary, _ack = _process([_event("DELIVERY_PHONE_CHANGE", event_id="evt-phone-2", **event)])

    assert summary["ingested"] == 1
    fetch.assert_not_called()
    order.refresh_from_db()
    assert order.data["customer"]["phone"] == phone


@pytest.mark.django_db
def test_phone_fetch_returning_the_old_number_is_not_acked():
    order = _order()
    with patch.object(ifood_orders, "fetch_order", return_value=_fresh("0800 000", "111")):
        summary, ack = _process([_event("DELIVERY_PHONE_CHANGE", event_id="evt-phone-old", oldPhone="0800 000")])

    assert summary["failed"] == 1
    ack.assert_not_called()
    order.refresh_from_db()
    assert order.data["customer"]["phone"] == "0800 000"
    assert not order.events.filter(type="ifood_delivery_change").exists()


@pytest.mark.django_db
@pytest.mark.parametrize("status", ["dispatched", "delivered", "completed", "cancelled", "returned"])
def test_frozen_phone_change_records_before_and_after(status):
    order = _order(status=status)
    with patch.object(ifood_orders, "fetch_order", return_value=_fresh()) as fetch:
        summary, _ack = _process([_event("DELIVERY_PHONE_CHANGE", event_id="evt-phone-frozen", oldPhone="0800 000")])

    assert summary["ingested"] == 1
    fetch.assert_called_once_with("ifood-order")
    order.refresh_from_db()
    assert order.data["customer"]["phone"] == "0800 000"
    trail = order.events.filter(type="ifood_delivery_change").first()
    assert trail is not None
    assert trail.payload["reason"] == "Telefone não trocado: pedido já saiu"
    assert "0800 000" in trail.payload["note"] and "0800 222" in trail.payload["note"]


def _bank_blinks_once():
    """A primeira gravação de aviso falha de verdade (o banco piscou); as outras gravam."""
    real_create, state = alert_adapter.create, {"broken": True}

    def create(*args, **kwargs):
        if state.pop("broken", False):
            raise RuntimeError("banco piscou")
        return real_create(*args, **kwargs)

    return patch("shopman.shop.adapters.alert.create", side_effect=create)


@pytest.mark.django_db
def test_alert_failure_is_retried_before_ack():
    order = _order()
    with _bank_blinks_once():
        summary, ack = _process([_event(address=_address())])

    # O aviso que não gravou deixa o evento sem ACK e vira o aviso do evento que falhou (#5661).
    assert summary["failed"] == 1
    ack.assert_not_called()
    assert not OperatorAlert.objects.filter(type="ifood_delivery_address_changed").exists()
    assert OperatorAlert.objects.filter(type="ifood_event_failed", order_ref=order.ref, resolved_at=None).exists()

    summary, ack = _process([_event(address=_address())])

    assert summary["deduped"] == 1
    ack.assert_called_once_with(["evt-1"])
    assert OperatorAlert.objects.filter(type="ifood_delivery_address_changed", order_ref=order.ref).count() == 1
    assert not OperatorAlert.objects.filter(type="ifood_event_failed", resolved_at=None).exists()


@pytest.mark.django_db
def test_two_phone_changes_keep_the_chain():
    order = _order()
    with patch.object(ifood_orders, "fetch_order", side_effect=[_fresh("0800 222", "222"), _fresh("0800 333", "333")]):
        _process([_event("DELIVERY_PHONE_CHANGE", event_id="evt-phone-a", oldPhone="0800 000")])
        _process([_event("DELIVERY_PHONE_CHANGE", event_id="evt-phone-b", oldPhone="0800 222")])

    order.refresh_from_db()
    assert order.data["customer"]["phone"] == "0800 333"
    notes = [e.payload["note"] for e in order.events.filter(type="ifood_delivery_change").order_by("seq")]
    assert len(notes) == 2
    assert "0800 000" in notes[0] and "0800 222" in notes[0]
    assert "0800 222" in notes[1] and "0800 333" in notes[1]


@pytest.mark.django_db
def test_the_same_event_is_applied_once():
    order = _order()
    first, _ = _process([_event(address=_address())])
    second, _ = _process([_event(address=_address())])

    assert first["ingested"] == 1 and second["deduped"] == 1
    assert order.events.filter(type="ifood_delivery_change").count() == 1
    assert OperatorAlert.objects.filter(type="ifood_delivery_address_changed", order_ref=order.ref).count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("status", ["dispatched", "delivered", "completed", "cancelled", "returned"])
def test_address_after_leaving_is_recorded_but_not_applied(status):
    order = _order(status=status)
    summary, _ack = _process([_event(address=_address())])

    assert summary["ingested"] == 1
    order.refresh_from_db()
    assert order.data["delivery_address"] == "Rua Velha, 10, Centro, Cidade, SP"
    event = order.events.get(type="ifood_delivery_change")
    assert event.payload["reason"] == "Endereço não trocado: pedido já saiu"
    alert = OperatorAlert.objects.get(type="ifood_delivery_address_changed", order_ref=order.ref)
    # A ação é o tipo do alerta; a copy é revisada na ficha.
    assert alert.message.strip()


@pytest.mark.django_db
def test_unknown_order_is_not_acked():
    summary, ack = _process([{**_event(address=_address()), "orderId": "pedido-que-nao-existe"}])

    assert summary["failed"] == 1
    ack.assert_not_called()


def test_reason_and_note_are_scrubbed_on_anonymization():
    from shopman.shop.services.account import _ORDER_EVENT_PII_KEYS, _scrub_closed_payload_keys

    clean, changed = _scrub_closed_payload_keys(
        {"reason": "Endereço atualizado", "note": "De Rua A, 10 para Rua B, 20"}, _ORDER_EVENT_PII_KEYS,
    )

    assert changed
    assert "reason" not in clean and "note" not in clean


def test_alert_types_and_history_label_are_registered():
    types = {slug for slug, _label in OperatorAlert.TYPE_CHOICES}
    assert "ifood_delivery_address_changed" in types
    assert "ifood_delivery_phone_changed" in types
    assert "ifood_delivery_change" in _EVENT_LABELS
