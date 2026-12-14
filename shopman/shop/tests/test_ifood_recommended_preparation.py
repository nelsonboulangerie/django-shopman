"""Aceite DEV-2026-1166 (#2343): o ``RECOMMENDED_PREPARATION_START`` vira fato no pedido.

No ``main`` de antes o código estava em ``_INERT_CODES``: ACK calado e a sugestão do
Preparo Inteligente se perdia. Agora ela fica em ``data["ifood"]["recommended_preparation_start"]``,
com o ``metadata`` do evento, e o preparo continua abrindo pelo ``preparationStartDateTime``.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from django.test import override_settings
from shopman.orderman.models import Order

from shopman.shop.services import ifood_events

IFOOD_CFG = {"client_id": "x", "client_secret": "y", "merchant_id": ""}
_CODE = "RECOMMENDED_PREPARATION_START"
_START = "2026-12-15T12:30:00.000Z"


def _order():
    return Order.objects.create(
        ref="IFD-SUGESTAO", channel_ref="ifood", external_ref="ifood-sugestao",
        status="new", total_q=1000,
        data={"ifood": {"order_timing": "SCHEDULED", "schedule": {"preparation_start_at": _START}}},
    )


def _event(event_id="evt-rps-1", *, order_id="ifood-sugestao", metadata=None, created_at="2026-12-15T11:00:00.000Z"):
    return {
        "id": event_id, "code": _CODE, "fullCode": _CODE, "orderId": order_id,
        "createdAt": created_at, "metadata": metadata if metadata is not None else {},
    }


def _run(events):
    with patch.object(ifood_events, "acknowledge", return_value=True) as ack:
        summary = ifood_events.process_events(events)
    return summary, ack


@pytest.mark.django_db
@override_settings(SHOPMAN_IFOOD=IFOOD_CFG)
def test_recommendation_is_recorded_on_the_order_and_acked():
    order = _order()
    metadata = {"recommendedPreparationStart": "2026-12-15T12:10:00.000Z", "customerPhone": "0800"}

    summary, ack = _run([_event(metadata=metadata)])

    order.refresh_from_db()
    fact = (order.data.get("ifood") or {}).get("recommended_preparation_start")
    assert fact is not None, "a sugestão do Preparo Inteligente se perdeu"
    assert fact["event_id"] == "evt-rps-1"
    assert fact["created_at"] == "2026-12-15T11:00:00.000Z"
    assert fact["metadata"] == {"recommendedPreparationStart": "2026-12-15T12:10:00.000Z"}
    assert fact["observed_at"]
    # A regra do preparo não muda: o agendamento do pedido continua intacto.
    assert order.data["ifood"]["schedule"] == {"preparation_start_at": _START}
    assert summary["failed"] == 0
    ack.assert_called_once_with(["evt-rps-1"])


@pytest.mark.django_db
@override_settings(SHOPMAN_IFOOD=IFOOD_CFG)
def test_newest_recommendation_wins_and_redelivery_does_not_rewrite():
    order = _order()
    _run([_event("evt-rps-1", metadata={"v": 1})])
    _run([_event("evt-rps-2", metadata={"v": 2}, created_at="2026-12-15T11:05:00.000Z")])
    summary, ack = _run([_event("evt-rps-2", metadata={"v": 3})])
    # Fora de ordem: a sugestão mais velha que chega depois não passa por cima.
    _run([_event("evt-rps-0", metadata={"v": 0}, created_at="2026-12-15T10:00:00.000Z")])

    order.refresh_from_db()
    fact = order.data["ifood"].get("recommended_preparation_start") or {}
    assert fact.get("event_id") == "evt-rps-2"
    assert fact.get("metadata") == {"v": 2}
    ack.assert_called_once_with(["evt-rps-2"])


@pytest.mark.django_db
@override_settings(SHOPMAN_IFOOD=IFOOD_CFG)
def test_recommendation_for_unknown_order_is_not_acked():
    summary, ack = _run([_event(order_id="pedido-que-nao-chegou")])

    assert summary["failed"] == 1
    ack.assert_not_called()


@pytest.mark.django_db
@override_settings(SHOPMAN_IFOOD=IFOOD_CFG)
def test_newer_instant_wins_whatever_the_iso_spelling():
    order = _order()
    _run([_event("evt-rps-1", metadata={"v": 1}, created_at="2026-12-15T11:00:00Z")])
    _run([_event("evt-rps-2", metadata={"v": 2}, created_at="2026-12-15T11:00:00.500Z")])
    _run([_event("evt-rps-3", metadata={"v": 3}, created_at="2026-12-15T08:00:01-03:00")])
    # Sem data legível, não prova ser mais nova: a datada fica.
    _run([_event("evt-rps-4", metadata={"v": 4}, created_at="sem-data")])

    order.refresh_from_db()
    fact = order.data["ifood"].get("recommended_preparation_start") or {}
    assert fact.get("event_id") == "evt-rps-3"


@pytest.mark.django_db
@override_settings(SHOPMAN_IFOOD=IFOOD_CFG)
def test_event_without_metadata_still_records_the_key():
    order = _order()
    event = _event()
    event.pop("metadata")
    _run([event])

    order.refresh_from_db()
    fact = order.data["ifood"].get("recommended_preparation_start") or {}
    assert fact.get("metadata") == {}


@pytest.mark.django_db
@override_settings(SHOPMAN_IFOOD=IFOOD_CFG)
def test_gestor_detail_reads_the_suggested_hour_and_the_gate_stays():
    from shopman.backstage.projections.ifood import operation_summary
    from shopman.shop.services import ifood_schedule

    order = _order()
    order.data["ifood"]["schedule"].update({
        "delivery_start_at": "2026-12-15T13:00:00.000Z", "delivery_end_at": "2026-12-15T13:30:00.000Z",
    })
    order.save(update_fields=["data"])
    before = ifood_schedule.preparation_start(order)
    _run([_event(metadata={"recommendedPreparationStart": "2026-12-15T12:10:00.000Z"})])

    order.refresh_from_db()
    lines = operation_summary(order)
    assert "Preparo sugerido pelo iFood: 15/12/2026 às 9h10" in lines, lines
    assert ifood_schedule.preparation_start(order) == before


@pytest.mark.django_db
@override_settings(SHOPMAN_IFOOD=IFOOD_CFG)
def test_gestor_detail_is_silent_without_a_readable_hour():
    from shopman.backstage.projections.ifood import operation_summary

    order = _order()
    _run([_event(metadata={"motivo": "sem hora"})])

    order.refresh_from_db()
    assert not any(line.startswith("Preparo sugerido") for line in operation_summary(order))
