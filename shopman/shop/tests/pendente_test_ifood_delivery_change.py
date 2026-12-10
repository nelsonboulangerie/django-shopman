"""Aceite pendente DEV-2026-312, tarefa 3: endereço e telefone do iFood.

Roda contra o ``main`` de hoje e falha por asserção: os códigos
``DELIVERY_ADDRESS_CHANGE_REQUESTED`` (DAR), ``DELIVERY_ADDRESS_CHANGE`` e
``DELIVERY_PHONE_CHANGE`` caem no ramo de código sem processador, viram
``ifood_event_unhandled`` e o pedido local não muda.

O aceite fixa o que o conserto entrega: endereço aplicado com as oito chaves
canônicas, telefone atualizado pela precedência ``newPhone`` > ``phone`` >
releitura, fato na trilha ``OrderEvent`` com ``reason`` acionável e ``note`` do
antes/depois, alerta específico, dedupe por evento, nada aplicado depois da
saída e nada de ACK quando a mudança não é legível.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from shopman.orderman.models import Order

from shopman.backstage.models import OperatorAlert
from shopman.backstage.projections.order_queue import _EVENT_LABELS
from shopman.shop.services import ifood_events, ifood_orders


def _address(**overrides):
    data = {
        "streetName": "Rua Nova",
        "streetNumber": "99",
        "neighborhood": "Bairro Novo",
        "city": "Cidade",
        "state": "SP",
        "complement": "Casa",
        "reference": "Portão verde",
        "postalCode": "86000-001",
    }
    data.update(overrides)
    return data


def _event(code="DELIVERY_ADDRESS_CHANGE_REQUESTED", *, event_id="evt-change-1", address=None, **extra):
    metadata = {}
    if address is not None:
        metadata["address"] = address
    event = {
        "id": event_id,
        "code": code,
        "fullCode": code,
        "orderId": "ifood-order",
        "metadata": metadata,
    }
    event.update(extra)
    return event


def _order(*, status="preparing", **overrides):
    data = {
        "fulfillment_type": "delivery",
        "delivery_address": "Rua Velha, 10, Centro, Cidade, SP",
        "delivery_address_structured": {
            "complement": "Apto 1",
            "delivery_instructions": "Portão azul",
            "postal_code": "86000-000",
            "route": "Rua Velha",
            "street_number": "10",
            "neighborhood": "Centro",
            "city": "Cidade",
            "state_code": "SP",
        },
        "customer": {
            "name": "Ana",
            "phone": "0800 000",
            "phone_localizer": "111",
            "phone_localizer_expiration": "2026-12-11T00:00:00+00:00",
        },
        "ifood": {"delivered_by": "MERCHANT"},
    }
    data.update(overrides)
    return Order.objects.create(
        ref="IFD-CHANGE",
        channel_ref="ifood",
        external_ref="ifood-order",
        status=status,
        total_q=1000,
        data=data,
    )


def _fresh_order(*, phone="0800 222", localizer="222", expiration="2026-12-12T00:00:00+00:00"):
    return {
        "id": "ifood-order",
        "createdAt": "2026-12-10T12:00:00Z",
        "customer": {
            "id": "cliente-1",
            "name": "Ana",
            "phone": {
                "number": phone,
                "localizer": localizer,
                "localizerExpiration": expiration,
            },
        },
        "delivery": {
            "deliveryAddress": {
                "formattedAddress": "Rua Nova, 99 - Bairro Novo",
                "streetName": "Rua Nova",
                "streetNumber": "99",
                "neighborhood": "Bairro Novo",
                "city": "Cidade",
                "state": "SP",
                "postalCode": "86000-001",
                "complement": "Casa",
                "reference": "Portão verde",
            },
        },
        "items": [
            {"id": "linha-1", "name": "Pão", "externalCode": "PAO", "quantity": 1, "unitPrice": 10.0, "totalPrice": 10.0},
        ],
        "total": {"orderAmount": 10.0, "subTotal": 10.0, "deliveryFee": 0.0, "benefits": 0.0},
        "payments": {},
    }


def _process(events):
    with patch.object(ifood_events, "acknowledge", return_value=True) as ack:
        summary = ifood_events.process_events(events)
    return summary, ack


@pytest.mark.django_db
def test_address_change_updates_the_order_and_the_trail():
    order = _order()
    summary, ack = _process([_event(address=_address())])

    assert summary["ingested"] == 1
    assert summary["failed"] == 0
    ack.assert_called_once_with(["evt-change-1"])
    order.refresh_from_db()
    assert order.data["delivery_address"] == "Rua Nova, 99, Bairro Novo, Cidade, SP"
    structured = order.data["delivery_address_structured"]
    assert structured == {
        "complement": "Casa",
        "delivery_instructions": "Portão verde",
        "postal_code": "86000-001",
        "route": "Rua Nova",
        "street_number": "99",
        "neighborhood": "Bairro Novo",
        "city": "Cidade",
        "state_code": "SP",
    }
    event = order.events.get(type="ifood_delivery_change")
    assert event.actor == "system:ifood:evt-change-1"
    assert event.payload["reason"] == "Endereço atualizado"
    assert "Rua Velha" in event.payload["note"]
    assert "Rua Nova" in event.payload["note"]
    alert = OperatorAlert.objects.get(type="ifood_delivery_address_changed", order_ref=order.ref)
    assert order.ref in alert.message
    assert "entregador" in alert.message
    assert not OperatorAlert.objects.filter(type="ifood_event_unhandled").exists()


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["DELIVERY_ADDRESS_CHANGE", "DAR"])
def test_legacy_address_codes_are_handled(code):
    order = _order()
    summary, _ack = _process([_event(code, event_id=f"evt-{code}", address=_address())])

    assert summary["ingested"] == 1
    order.refresh_from_db()
    assert order.data["delivery_address"] == "Rua Nova, 99, Bairro Novo, Cidade, SP"
    assert not OperatorAlert.objects.filter(type="ifood_event_unhandled").exists()


@pytest.mark.django_db
def test_two_address_changes_keep_the_chain():
    order = _order()
    _process([_event(address=_address(streetName="Rua B", streetNumber="20"), event_id="evt-b")])
    _process([_event(address=_address(streetName="Rua C", streetNumber="30"), event_id="evt-c")])

    order.refresh_from_db()
    assert order.data["delivery_address"] == "Rua C, 30, Bairro Novo, Cidade, SP"
    notes = [event.payload["note"] for event in order.events.filter(type="ifood_delivery_change").order_by("seq")]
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
def test_phone_change_fetches_the_new_relay():
    order = _order()
    event = _event("DELIVERY_PHONE_CHANGE", event_id="evt-phone-1", oldPhone="0800 000")
    with patch.object(ifood_orders, "fetch_order", return_value=_fresh_order()) as fetch:
        summary, ack = _process([event])

    assert summary["ingested"] == 1
    ack.assert_called_once_with(["evt-phone-1"])
    fetch.assert_called_once_with("ifood-order")
    order.refresh_from_db()
    assert order.data["customer"]["phone"] == "0800 222"
    assert order.data["customer"]["phone_localizer"] == "222"
    assert order.data["customer"]["phone_localizer_expiration"] == "2026-12-12T00:00:00+00:00"
    trail = order.events.get(type="ifood_delivery_change")
    assert trail.payload["reason"] == "Telefone atualizado"
    assert "0800 000" in trail.payload["note"]
    assert "0800 222" in trail.payload["note"]
    alert = OperatorAlert.objects.get(type="ifood_delivery_phone_changed", order_ref=order.ref)
    assert order.ref in alert.message
    assert "contato" in alert.message
    assert not OperatorAlert.objects.filter(type="ifood_event_unhandled").exists()


@pytest.mark.django_db
def test_new_phone_wins_and_does_not_fetch():
    order = _order()
    event = _event(
        "DELIVERY_PHONE_CHANGE",
        event_id="evt-phone-new",
        oldPhone="0800 000",
        phone="0800 000",
        newPhone="0800 333",
    )
    with patch.object(ifood_orders, "fetch_order") as fetch:
        summary, _ack = _process([event])

    assert summary["ingested"] == 1
    fetch.assert_not_called()
    order.refresh_from_db()
    assert order.data["customer"]["phone"] == "0800 333"


@pytest.mark.django_db
def test_phone_equal_to_old_phone_fetches_the_new_contact():
    order = _order()
    event = _event("DELIVERY_PHONE_CHANGE", event_id="evt-phone-equal", oldPhone="0800 000", phone="0800 000")
    with patch.object(ifood_orders, "fetch_order", return_value=_fresh_order()) as fetch:
        summary, _ack = _process([event])

    assert summary["ingested"] == 1
    fetch.assert_called_once_with("ifood-order")
    order.refresh_from_db()
    assert order.data["customer"]["phone"] == "0800 222"




@pytest.mark.django_db
def test_phone_different_from_old_is_used_without_fetch():
    order = _order()
    event = _event("DELIVERY_PHONE_CHANGE", event_id="evt-phone-diff", oldPhone="0800 000", phone="0800 444")
    with patch.object(ifood_orders, "fetch_order") as fetch:
        summary, _ack = _process([event])

    assert summary["ingested"] == 1
    fetch.assert_not_called()
    order.refresh_from_db()
    assert order.data["customer"]["phone"] == "0800 444"


@pytest.mark.django_db
def test_two_phone_changes_keep_the_chain():
    order = _order()
    with patch.object(ifood_orders, "fetch_order", side_effect=[
        _fresh_order(phone="0800 222", localizer="222"),
        _fresh_order(phone="0800 333", localizer="333"),
    ]):
        _process([_event("DELIVERY_PHONE_CHANGE", event_id="evt-phone-a", oldPhone="0800 000")])
        _process([_event("DELIVERY_PHONE_CHANGE", event_id="evt-phone-b", oldPhone="0800 222")])

    order.refresh_from_db()
    assert order.data["customer"]["phone"] == "0800 333"
    notes = [event.payload["note"] for event in order.events.filter(type="ifood_delivery_change").order_by("seq")]
    assert len(notes) == 2
    assert "0800 000" in notes[0] and "0800 222" in notes[0]
    assert "0800 222" in notes[1] and "0800 333" in notes[1]


@pytest.mark.django_db
def test_the_same_event_is_applied_once():
    order = _order()
    event = _event(address=_address())

    first, _ = _process([event])
    second, _ = _process([event])

    assert first["ingested"] == 1
    assert second["deduped"] == 1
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
    assert order.ref in alert.message
    assert "portal" in alert.message


@pytest.mark.django_db
def test_unknown_order_is_not_acked():
    summary, ack = _process([{**_event(address=_address()), "orderId": "pedido-que-nao-existe"}])

    assert summary["failed"] == 1
    ack.assert_not_called()


@pytest.mark.django_db
def test_the_trail_has_no_pii_in_the_reason():
    order = _order()
    summary, _ack = _process([_event(address=_address())])
    assert summary["ingested"] == 1
    order.refresh_from_db()

    event = order.events.get(type="ifood_delivery_change")
    assert "Rua" not in event.payload["reason"]
    assert "telefone" not in event.payload["reason"].lower()
    assert "Rua Nova" in event.payload["note"]




def test_reason_and_note_are_scrubbed_on_anonymization():
    from shopman.shop.services.account import _ORDER_EVENT_PII_KEYS, _scrub_closed_payload_keys

    payload = {"reason": "Endereço atualizado", "note": "De Rua A, 10 para Rua B, 20"}
    clean, changed = _scrub_closed_payload_keys(payload, _ORDER_EVENT_PII_KEYS)

    assert changed
    assert "reason" not in clean
    assert "note" not in clean


def test_alert_types_and_history_label_are_registered():
    types = {slug for slug, _label in OperatorAlert.TYPE_CHOICES}
    assert "ifood_delivery_address_changed" in types
    assert "ifood_delivery_phone_changed" in types
    assert "ifood_delivery_change" in _EVENT_LABELS
