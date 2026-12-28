"""Courier (Machine): despacho async, funil de status e transições derivadas.

Usa o adapter mock (``courier_mock``) — sem rede. O funil ``apply_status`` é o
mesmo para webhook e polling, então estes testes cobrem as duas vias.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from django.core.cache import cache
from django.db import connection
from django.test import override_settings
from shopman.orderman.models import Directive, Order

from shopman.backstage.models import OperatorAlert
from shopman.shop.adapters import courier_mock
from shopman.shop.directives import COURIER_DISPATCH, COURIER_SYNC, DELIVERY_AUTO_COMPLETE
from shopman.shop.handlers.courier_dispatch import CourierDispatchHandler
from shopman.shop.handlers.courier_sync import CourierSyncHandler
from shopman.shop.models import Shop
from shopman.shop.services import courier, courier_position
from shopman.shop.services.operator_orders import short_ref
from shopman.shop.tests._carimbo import carimbo, conteudo

requires_postgres = pytest.mark.skipif(
    connection.vendor != "postgresql", reason="Requires PostgreSQL"
)

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web", "pdv")]

MOCK_ADAPTER = "shopman.shop.adapters.courier_mock"


@pytest.fixture(autouse=True)
def _clean_state():
    courier_mock.reset()
    cache.clear()
    yield
    courier_mock.reset()


@pytest.fixture
def shop():
    return Shop.objects.create(
        name="Nelson Boulangerie",
        route="Av. Madre Leônia Milito",
        street_number="446",
        neighborhood="Bela Suíça",
        city="Londrina",
        state_code="PR",
        formatted_address="Av. Madre Leônia Milito, 446 - Bela Suíça, Londrina - PR",
        latitude=-23.3405,
        longitude=-51.1580,
    )


def _delivery_order(ref="CR-1", status=Order.Status.READY, channel_ref="web", **data_overrides) -> Order:
    data = {
        "fulfillment_type": "delivery",
        "customer": {"name": "Ana Lima", "phone": "5543999990000"},
        "delivery_address_structured": {
            "route": "Rua das Flores",
            "street_number": "123",
            "neighborhood": "Centro",
            "city": "Londrina",
            "state_code": "PR",
            "formatted_address": "Rua das Flores 123 - Centro - Londrina",
            "delivery_instructions": "Portão azul",
            "latitude": -23.31,
            "longitude": -51.16,
        },
        "delivery_fee_q": 800,
    }
    data.update(data_overrides)
    return Order.objects.create(
        ref=ref,
        channel_ref=channel_ref,
        session_key=f"S-{ref}",
        status=status,
        snapshot={"items": []},
        data=data,
        total_q=5000,
    )


def _run_dispatch(order) -> None:
    directive = Directive.objects.filter(topic=COURIER_DISPATCH, payload__order_ref=order.ref).first()
    assert directive is not None, "despacho não foi enfileirado"
    CourierDispatchHandler().handle(message=directive, ctx={})
    order.refresh_from_db()


# ── request_dispatch ────────────────────────────────────────────────


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_request_dispatch_queues_directive_once(shop):
    order = _delivery_order()
    d1 = courier.request_dispatch(order, actor="test")
    d2 = courier.request_dispatch(order, actor="test")
    assert d1 is not None
    assert d2 is not None and d2.pk == d1.pk  # idempotente: reusa o enfileirado
    assert d1.dedupe_key == f"courier.dispatch:{order.ref}:1"


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_request_dispatch_noop_for_pickup_and_wrong_status(shop):
    pickup = _delivery_order(ref="CR-P", fulfillment_type="pickup")
    assert courier.request_dispatch(pickup, actor="test") is None

    new = _delivery_order(ref="CR-W", status=Order.Status.NEW)
    assert courier.request_dispatch(new, actor="test") is None


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
@pytest.mark.parametrize("status", [Order.Status.ACCEPTED, Order.Status.PREPARING])
def test_house_delivery_calls_courier_from_acceptance_on_pdv_channel(shop, status):
    """O operador chama na hora, desde o aceite (decisão do dono, 13/10/2026).

    Caso do alpha: encomenda do PDV, entrega, em preparo (o KDS mandou) e o
    Gestor só oferecia "Cotar entrega".
    """
    order = _delivery_order(ref=f"PDV-{status}", status=status, channel_ref="pdv")
    assert courier.request_dispatch(order, actor="test") is not None
    _run_dispatch(order)
    assert courier.get_block(order)["ride_ref"] == f"MOCK-{order.ref}"


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
@pytest.mark.parametrize("status", [Order.Status.ACCEPTED, Order.Status.PREPARING])
def test_collection_before_ready_takes_the_order_out(shop, status):
    """Chamou antes do pronto e o entregador coletou: o pedido sai, não fica no preparo."""
    order = _delivery_order(ref=f"CR-EARLY-{status}", status=status)
    courier.request_dispatch(order, actor="test")
    _run_dispatch(order)
    courier.apply_status(order, "E", source="webhook")
    order.refresh_from_db()
    assert order.status == Order.Status.DISPATCHED
    courier.apply_status(order, "F", source="webhook")
    order.refresh_from_db()
    assert order.status in (Order.Status.DELIVERED, Order.Status.COMPLETED)


def test_request_dispatch_noop_without_adapter(shop):
    order = _delivery_order()
    assert courier.request_dispatch(order, actor="test") is None
    assert not Directive.objects.filter(topic=COURIER_DISPATCH).exists()


# ── handler de despacho ─────────────────────────────────────────────


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_dispatch_handler_opens_ride_and_schedules_sync(shop):
    order = _delivery_order()
    courier.request_dispatch(order, actor="test")
    _run_dispatch(order)

    block = courier.get_block(order)
    assert block["ride_ref"] == f"MOCK-{order.ref}"
    assert block["provider"] == "machine"
    assert block["service"] == "taon"  # o serviço padrão do Admin (DEV-2026-030, M1)
    assert block["status"] == "D"
    assert block["estimate"] == {"value_q": 1250, "minutes": 18.0, "km": 4.2, "with_return": False}
    assert Directive.objects.filter(topic=COURIER_SYNC, payload__order_ref=order.ref).exists()

    # payload enviado à Machine: partida = loja, parada = cliente
    ride = courier_mock.rides()[block["ride_ref"]]
    payload = ride["payload"]
    assert payload["partida"]["endereco"] == "Av. Madre Leônia Milito 446"
    assert payload["paradas"][0]["id_externo"] == order.ref
    assert payload["paradas"][0]["nome_cliente_parada"] == "Ana Lima"
    assert payload["paradas"][0]["telefone_cliente_parada"] == "5543999990000"


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_dispatch_handler_replay_is_noop(shop):
    order = _delivery_order()
    courier.request_dispatch(order, actor="test")
    _run_dispatch(order)
    first_id = courier.get_block(order)["ride_ref"]

    directive = Directive.objects.filter(topic=COURIER_DISPATCH).first()
    CourierDispatchHandler().handle(message=directive, ctx={})  # replay at-least-once
    order.refresh_from_db()
    assert courier.get_block(order)["ride_ref"] == first_id
    assert len(courier_mock.rides()) == 1


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_dispatch_handler_skips_cancelled_order(shop):
    order = _delivery_order()
    courier.request_dispatch(order, actor="test")
    Order.objects.filter(pk=order.pk).update(status=Order.Status.CANCELLED)
    order.refresh_from_db()
    directive = Directive.objects.filter(topic=COURIER_DISPATCH).first()
    CourierDispatchHandler().handle(message=directive, ctx={})
    order.refresh_from_db()
    assert "ride_ref" not in courier.get_block(order)
    assert not courier_mock.rides()


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_dispatch_handler_terminal_failure_records_error_and_alerts(shop, monkeypatch):
    from shopman.orderman.exceptions import DirectiveTerminalError

    from shopman.shop.adapters.courier_machine import CourierError

    def _refuse(payload):
        raise CourierError("Machine recusou (400): [2] Atributo obrigatório.", transient=False)

    monkeypatch.setattr(courier_mock, "dispatch", _refuse)
    order = _delivery_order()
    courier.request_dispatch(order, actor="test")
    directive = Directive.objects.filter(topic=COURIER_DISPATCH).first()
    with pytest.raises(DirectiveTerminalError):
        CourierDispatchHandler().handle(message=directive, ctx={})

    order.refresh_from_db()
    assert "recusou" in courier.get_block(order)["error"]["message"]
    alert = OperatorAlert.objects.get(type="courier_dispatch_failed")
    assert alert.order_ref == order.ref
    assert alert.severity == "critical"


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_dispatch_handler_unknown_failure_requires_verification(shop, monkeypatch):
    from shopman.orderman.exceptions import DirectiveTerminalError

    from shopman.shop.adapters.courier_machine import CourierError

    def _timeout(payload):
        raise CourierError("Machine indisponível: timeout", transient=True)

    monkeypatch.setattr(courier_mock, "dispatch", _timeout)
    order = _delivery_order()
    courier.request_dispatch(order, actor="test")
    directive = Directive.objects.filter(topic=COURIER_DISPATCH).first()
    with pytest.raises(DirectiveTerminalError):
        CourierDispatchHandler().handle(message=directive, ctx={})
    order.refresh_from_db()
    assert "sem resultado confirmado" in courier.get_block(order)["error"]["message"]
    assert OperatorAlert.objects.filter(type="courier_dispatch_failed").exists()
    directive.refresh_from_db()
    assert directive.payload["dispatch_attempt"]["state"] == "unknown"


# ── apply_status: transições derivadas ──────────────────────────────


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def _dispatched_order(shop, ref="CR-1") -> Order:
    order = _delivery_order(ref=ref)
    courier.request_dispatch(order, actor="test")
    _run_dispatch(order)
    return order


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_accepted_ride_enriches_driver_and_tracking(shop):
    order = _dispatched_order(shop)
    courier.apply_status(order, "A", source="poll")
    block = courier.get_block(order)
    assert block["status"] == "A"
    assert block["driver"]["name"] == "Entregador Mock"
    assert block["tracking_url"].startswith("https://rastreio.mock/")
    assert block["tracking_match"] == "single"
    assert order.status == Order.Status.READY  # aceite ainda não é coleta


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_pickup_by_courier_advances_order_to_dispatched(shop):
    order = _dispatched_order(shop)
    courier.apply_status(order, "E", source="webhook")
    order.refresh_from_db()
    assert order.status == Order.Status.DISPATCHED
    block = courier.get_block(order)
    assert block["status"] == "E"
    assert block["dispatched_at"]
    # rede de segurança por ETA agendada como sempre
    assert Directive.objects.filter(topic=DELIVERY_AUTO_COMPLETE, payload__order_ref=order.ref).exists()


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_finished_ride_marks_delivered(shop):
    order = _dispatched_order(shop)
    courier.apply_status(order, "E", source="webhook")
    order.refresh_from_db()
    courier.apply_status(order, "F", source="webhook")
    order.refresh_from_db()
    assert order.status in (Order.Status.DELIVERED, Order.Status.COMPLETED)
    assert courier.get_block(order)["finished_at"]


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_finished_without_observed_pickup_still_delivers(shop):
    # Webhook perdido/polling largo: F chega com o pedido ainda READY.
    order = _dispatched_order(shop)
    courier.apply_status(order, "F", source="poll")
    order.refresh_from_db()
    assert order.status in (Order.Status.DELIVERED, Order.Status.COMPLETED)


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_not_attended_archives_ride_and_alerts(shop):
    order = _dispatched_order(shop)
    ride_id = courier.get_block(order)["ride_ref"]
    courier.apply_status(order, "N", source="poll")
    order.refresh_from_db()

    block = courier.get_block(order)
    assert not courier.has_active_ride(order)
    assert block["attempts"][0]["ride_ref"] == ride_id
    assert block["attempts"][0]["status"] == "N"
    assert OperatorAlert.objects.filter(type="courier_not_attended", order_ref=order.ref).exists()
    assert order.status == Order.Status.READY  # pedido não trava por causa da corrida


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_apply_status_is_idempotent_and_ignores_late_events(shop):
    order = _dispatched_order(shop)
    courier.apply_status(order, "E", source="webhook")
    order.refresh_from_db()
    courier.apply_status(order, "E", source="poll")  # replay: no-op
    courier.apply_status(order, "F", source="webhook")
    order.refresh_from_db()
    events_before = order.events.filter(type="courier_status").count()
    courier.apply_status(order, "E", source="poll")  # atrasado pós-terminal: no-op
    assert order.events.filter(type="courier_status").count() == events_before


# ── redispatch / cancel_ride ────────────────────────────────────────


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_redispatch_after_not_attended_queues_new_attempt(shop):
    order = _dispatched_order(shop)
    courier.apply_status(order, "N", source="poll")
    order.refresh_from_db()
    Directive.objects.filter(topic=COURIER_DISPATCH).delete()

    courier.redispatch(order, actor="operator:maria")
    directive = Directive.objects.get(topic=COURIER_DISPATCH, payload__order_ref=order.ref)
    assert directive.dedupe_key == f"courier.dispatch:{order.ref}:2"

    CourierDispatchHandler().handle(message=directive, ctx={})
    order.refresh_from_db()
    assert courier.has_active_ride(order)
    assert len(courier.get_block(order)["attempts"]) == 1


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_redispatch_blocked_with_active_ride(shop):
    order = _dispatched_order(shop)
    with pytest.raises(ValueError, match="corrida ativa"):
        courier.redispatch(order, actor="operator:maria")


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_cancel_ride_before_pickup(shop):
    order = _dispatched_order(shop)
    courier.apply_status(order, "A", source="poll")
    task = courier.cancel_ride(order, actor="maria")
    from shopman.shop.handlers.courier_cancel import CourierCancelHandler

    CourierCancelHandler().handle(message=task, ctx={})
    order.refresh_from_db()
    assert not courier.has_active_ride(order)
    # cancelamento pelo operador não gera alerta (ele mesmo agiu)
    assert not OperatorAlert.objects.filter(type="courier_ride_cancelled").exists()


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_cancel_ride_blocked_after_pickup(shop):
    order = _dispatched_order(shop)
    courier.apply_status(order, "E", source="webhook")
    order.refresh_from_db()
    with pytest.raises(ValueError, match="em rota"):
        courier.cancel_ride(order, actor="maria")


# ── pedido cancelado: a corrida não segue aberta ────────────────────


def _cancel_order(order) -> None:
    """O pedido vira cancelado e a fase on_cancelled do lifecycle roda."""
    from shopman.shop.lifecycle import dispatch

    Order.objects.filter(pk=order.pk).update(status=Order.Status.CANCELLED)
    order.refresh_from_db()
    dispatch(order, "on_cancelled")


def _cancelled_order_alerts(order):
    return OperatorAlert.objects.filter(order_ref=order.ref, type="integration_failed", severity="critical")


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
@pytest.mark.parametrize("ride_status", ["D", "A"])
def test_cancelling_order_before_pickup_cancels_the_ride_once(shop, ride_status):
    from shopman.shop.directives import COURIER_CANCEL
    from shopman.shop.handlers.courier_cancel import CourierCancelHandler

    order = _dispatched_order(shop)
    ride = courier.get_block(order)["ride_ref"]
    if ride_status != "D":
        courier.apply_status(order, ride_status, source="poll")
    _cancel_order(order)
    tasks = Directive.objects.filter(topic=COURIER_CANCEL, payload__order_ref=order.ref)
    assert tasks.count() == 1  # enfileirado pela fase on_cancelled do lifecycle
    courier.on_order_cancelled(order)  # replay da fase: idempotente
    assert tasks.count() == 1
    assert tasks.get().payload["courier_ref"] == ride
    CourierCancelHandler().handle(message=tasks.get(), ctx={})
    order.refresh_from_db()
    assert courier_mock.rides()[ride]["status"] == "C"
    assert not courier.has_active_ride(order)
    courier.on_order_cancelled(order)  # corrida já cancelada: nada a fazer
    assert tasks.count() == 1
    assert not _cancelled_order_alerts(order).exists()


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_cancelling_order_after_pickup_warns_operator_once(shop):
    from shopman.shop.directives import COURIER_CANCEL

    order = _dispatched_order(shop, ref="NB-261013-A47")
    block = {**courier.get_block(order), "status": "E"}
    Order.objects.filter(pk=order.pk).update(data={**order.data, "courier": block})
    order.refresh_from_db()
    _cancel_order(order)
    assert _cancelled_order_alerts(order).count() == 1  # aviso da fase on_cancelled
    courier.on_order_cancelled(order)
    courier.apply_status(order, "E", source="webhook")  # replay do fato

    alert = _cancelled_order_alerts(order).get()
    assert alert.message == "O entregador já coletou o pedido A47, que foi cancelado: fale com a central."
    assert not Directive.objects.filter(topic=COURIER_CANCEL).exists()
    assert courier_mock.rides()[block["ride_ref"]]["status"] != "C"


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_pickup_arriving_after_cancellation_warns_operator(shop):
    """A coleta chega antes de o worker cancelar a corrida: o aviso sai do fato."""
    from shopman.shop.directives import COURIER_CANCEL
    from shopman.shop.handlers.courier_cancel import CourierCancelHandler

    order = _dispatched_order(shop)
    courier.apply_status(order, "A", source="poll")
    _cancel_order(order)
    courier.apply_status(order, "E", source="webhook")
    CourierCancelHandler().handle(message=Directive.objects.get(topic=COURIER_CANCEL), ctx={})
    order.refresh_from_db()
    assert order.status == Order.Status.CANCELLED
    assert _cancelled_order_alerts(order).count() == 1


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_cancelling_order_without_ride_is_silent(shop):
    order = _delivery_order(ref="CR-SEM")
    _cancel_order(order)
    assert not _cancelled_order_alerts(order).exists()


# ── polling (courier.sync) ──────────────────────────────────────────


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_sync_handler_applies_status_and_reschedules(shop):
    order = _dispatched_order(shop)
    courier_mock.set_status(courier.get_block(order)["ride_ref"], "A")
    directive = Directive.objects.get(topic=COURIER_SYNC, payload__order_ref=order.ref)
    Directive.objects.filter(pk=directive.pk).update(status=Directive.Status.DONE)

    CourierSyncHandler().handle(message=directive, ctx={})
    order.refresh_from_db()
    assert courier.get_block(order)["status"] == "A"
    assert Directive.objects.filter(
        topic=COURIER_SYNC, payload__order_ref=order.ref, status=Directive.Status.QUEUED
    ).exists()


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_sync_handler_stops_on_terminal_status(shop):
    order = _dispatched_order(shop)
    ride_id = courier.get_block(order)["ride_ref"]
    courier_mock.set_status(ride_id, "E")
    courier.apply_status(order, "E", source="webhook")
    order.refresh_from_db()
    courier_mock.set_status(ride_id, "F")

    directive = Directive.objects.get(topic=COURIER_SYNC, payload__order_ref=order.ref)
    Directive.objects.filter(pk=directive.pk).update(status=Directive.Status.DONE)
    CourierSyncHandler().handle(message=directive, ctx={})
    order.refresh_from_db()

    assert order.status in (Order.Status.DELIVERED, Order.Status.COMPLETED)
    assert not Directive.objects.filter(
        topic=COURIER_SYNC, payload__order_ref=order.ref, status=Directive.Status.QUEUED
    ).exists()


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_poll_disabled_still_keeps_a_slow_heartbeat(shop):
    """ENT-07: só webhook não é "nunca perguntar". A batida fica lenta, mas existe.

    Antes, com ``courier_poll_seconds = 0`` o despacho não agendava leitura
    nenhuma: um aviso perdido deixava a corrida aberta na tela para sempre.
    """
    from django.utils import timezone

    shop.defaults = {"delivery": {"courier_poll_seconds": 0}}
    shop.save()
    from shopman.shop.models.shop import SHOP_CACHE_KEY

    cache.delete(SHOP_CACHE_KEY)

    order = _delivery_order()
    courier.request_dispatch(order, actor="test")
    _run_dispatch(order)
    beat = Directive.objects.get(topic=COURIER_SYNC, payload__order_ref=order.ref)
    assert courier.sync_interval(courier.get_block(order)) == courier.SLOW_POLL_SECONDS
    assert beat.available_at > timezone.now()


def _beat(order):
    """Uma batida do polling, do jeito que o worker roda."""
    directive = Directive.objects.filter(
        topic=COURIER_SYNC, payload__order_ref=order.ref, status=Directive.Status.QUEUED
    ).first()
    Directive.objects.filter(pk=directive.pk).update(status=Directive.Status.DONE)
    CourierSyncHandler().handle(message=directive, ctx={})
    order.refresh_from_db()


def _sync_alerts(order):
    return OperatorAlert.objects.filter(type="integration_failed", order_ref=order.ref,
                                        message__contains=f"número {courier.get_block(order).get('ride_ref')} na central")


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_sync_failure_is_not_silent(shop, django_capture_on_commit_callbacks):
    """13/10/2026: a leitura recusou a cada minuto e nem o pedido nem o operador souberam."""
    order = _dispatched_order(shop)
    ride = courier.get_block(order)["ride_ref"]
    courier_mock.fail_reads(ride)

    _beat(order)
    block = courier.get_block(order)
    assert block["status"] == "D"
    assert block["sync"]["failing_since"]
    assert "[67]" in block["sync"]["last_error"]
    assert not _sync_alerts(order).exists()

    revision = courier.dispatch_revision(order)
    _beat(order)
    assert courier.dispatch_revision(order) == revision  # a batida que falha de novo não gira a revisão
    _beat(order)
    assert _sync_alerts(order).filter(resolved_at__isnull=True).count() == 1
    # O aviso chama a corrida pela letra; o id da TaOn vai só como referência do painel.
    message = _sync_alerts(order).get().message
    assert f"da corrida A do pedido {short_ref(order.ref)} (número {ride} na central)" in message
    assert f"corrida {ride}" not in message
    assert courier.progress_view(courier.get_block(order))["sync_since"]

    _beat(order)
    assert _sync_alerts(order).count() == 1  # um aviso por corrida

    # A central voltou a responder: a tela se corrige e o aviso sai sozinho.
    courier_mock.rides()[ride].pop("read_error")
    courier_mock.set_status(ride, "A")
    with django_capture_on_commit_callbacks(execute=True):
        _beat(order)
    block = courier.get_block(order)
    assert block["status"] == "A"
    assert "sync" not in block
    assert not _sync_alerts(order).filter(resolved_at__isnull=True).exists()


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_sync_stores_the_ride_progress_and_the_screen_view(shop):
    order = _dispatched_order(shop)
    ride = courier.get_block(order)["ride_ref"]
    courier_mock.set_status(ride, "A")
    courier_mock.set_progress(ride, {
        "accepted_at": "2026-10-13T18:42:00+00:00",
        "pickup_eta_at": "2026-10-13T18:49:00+00:00",
        "pickup_eta_minutes": 7,
        "trip_minutes": 9,
    })
    _beat(order)
    block = courier.get_block(order)
    assert block["progress"]["pickup_eta_at"] == "2026-10-13T18:49:00+00:00"
    view = courier.progress_view(block)
    assert view["pickup_eta_at"] == "2026-10-13T18:49:00+00:00"
    assert view["delivery_eta_at"].startswith("2026-10-13T18:58:00")  # chegada à loja + viagem

    courier_mock.set_progress(ride, {"arrived_pickup_at": "2026-10-13T18:50:00+00:00"})
    _beat(order)
    assert courier.progress_view(courier.get_block(order))["arrived_pickup_at"] == "2026-10-13T18:50:00+00:00"

    courier_mock.set_status(ride, "E")
    courier_mock.set_progress(ride, {"picked_up_at": "2026-10-13T18:52:00+00:00"})
    _beat(order)
    view = courier.progress_view(courier.get_block(order))
    assert view["pickup_eta_at"] == ""  # já coletou: a chegada à loja sai da tela
    assert view["delivery_eta_at"].startswith("2026-10-13T19:01:00")  # coleta + viagem


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_progress_advances_the_status_when_the_letter_lags(shop):
    """13/10/2026, PDV-261013-L34: a letra ficou em D e o progresso já dizia aceite, coleta e fim."""
    order = _dispatched_order(shop)
    ride = courier.get_block(order)["ride_ref"]
    courier_mock.set_status(ride, "D")  # a letra não sai de D na corrida inteira

    courier_mock.set_progress(ride, {"accepted_at": "2026-10-13T19:42:38Z"})
    _beat(order)
    assert courier.get_block(order)["status"] == "A"
    assert order.status == Order.Status.READY

    courier_mock.set_progress(ride, {"arrived_pickup_at": "2026-10-13T19:44:24Z",
                                     "picked_up_at": "2026-10-13T19:45:52Z"})
    _beat(order)
    block = courier.get_block(order)
    assert block["status"] == "E"
    assert block["status_at"]["E"] == "2026-10-13T19:45:52Z"
    assert "door_charge" in block
    assert order.status == Order.Status.DISPATCHED

    courier_mock.set_progress(ride, {"finished_at": "2026-10-13T19:55:36Z"})
    _beat(order)
    block = courier.get_block(order)
    assert block["status"] == "F"
    assert block["status_at"] == {
        "D": block["status_at"]["D"],
        "A": "2026-10-13T19:42:38Z",
        "E": "2026-10-13T19:45:52Z",
        "F": "2026-10-13T19:55:36Z",
    }
    assert order.status in (Order.Status.DELIVERED, Order.Status.COMPLETED)
    assert not Directive.objects.filter(
        topic=COURIER_SYNC, payload__order_ref=order.ref, status=Directive.Status.QUEUED
    ).exists()


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_finish_read_in_one_beat_passes_through_the_collection(shop):
    """Só o fim apareceu numa batida: a coleta pulada entra antes, com a cobrança da porta."""
    order = _dispatched_order(shop)
    ride = courier.get_block(order)["ride_ref"]
    courier_mock.set_status(ride, "D")
    courier_mock.set_progress(ride, {"accepted_at": "2026-10-13T19:42:38Z",
                                     "picked_up_at": "2026-10-13T19:45:52Z",
                                     "finished_at": "2026-10-13T19:55:36Z"})
    _beat(order)
    block = courier.get_block(order)
    assert block["status"] == "F"
    assert set(block["status_at"]) == {"D", "A", "E", "F"}
    assert block["dispatched_at"]
    assert "door_charge" in block


def test_reading_never_moves_the_status_back():
    progress = {"accepted_at": "2026-10-13T19:42:38Z"}
    assert courier.statuses_from_reading("A", "D", progress) == []
    assert courier.statuses_from_reading("A", "S", progress) == [("S", None)]
    assert courier.statuses_from_reading("D", "D", {}) == [("D", None)]
    assert courier.statuses_from_reading("D", "N", progress) == [("N", None)]


def test_reading_only_concludes_cancelled_when_the_letter_is_c():
    """``cancellation[]`` traz a desistência de um entregador; a corrida segue viva.

    Concluir "cancelada" pela presença de ``cancelled_at`` arquivava a corrida
    que a TaOn já redistribuía e mandava chamar de novo: duas corridas pagas.
    """
    withdrawn = {"accepted_at": "2026-10-13T19:42:38Z", "cancelled_at": "2026-10-13T19:50:00Z"}
    assert courier.statuses_from_reading("A", "", withdrawn) == []
    assert courier.statuses_from_reading("A", "D", withdrawn) == []
    assert courier.statuses_from_reading("D", "D", {"cancelled_at": "2026-10-13T19:50:00Z"}) == [("D", None)]
    assert courier.statuses_from_reading("A", "C", withdrawn) == [("C", "2026-10-13T19:50:00Z")]
    assert courier.statuses_from_reading("A", "C", {}) == [("C", None)]


def test_a_bare_letter_never_proves_the_ride_went_back():
    """A via que só devolve a letra pode estar atrasada: não desfaz um aceite."""
    assert courier.statuses_from_reading("A", "D", {}, letter_only=True) == []
    assert courier.statuses_from_reading("A", "D", {}) == [("D", None)]
    assert courier.statuses_from_reading("D", "A", {}, letter_only=True) == [("A", None)]


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_unchanged_reading_does_not_rewrite_the_order(shop):
    order = _dispatched_order(shop)
    ride = courier.get_block(order)["ride_ref"]
    courier_mock.set_status(ride, "A")
    _beat(order)
    revision = courier.dispatch_revision(order)
    _beat(order)
    assert courier.dispatch_revision(order) == revision


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_sync_slows_down_on_a_ride_older_than_the_cap(shop):
    """ENT-07: a corrida antiga não perde a batida, só a pressa (antes ela parava de vez)."""
    from datetime import timedelta

    from django.utils import timezone

    order = _dispatched_order(shop)
    block = dict(courier.get_block(order))
    block["requested_at"] = (timezone.now() - timedelta(hours=courier.MAX_POLL_HOURS + 1)).isoformat()
    courier._save_block(order, block)
    _beat(order)
    beat = Directive.objects.get(topic=COURIER_SYNC, payload__order_ref=order.ref, status=Directive.Status.QUEUED)
    assert beat.available_at >= timezone.now() + timedelta(seconds=courier.SLOW_POLL_SECONDS - 5)


# ── cotação ─────────────────────────────────────────────────────────


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_estimate_for_order_caches_and_stores(shop):
    order = _delivery_order()
    est = courier.estimate_for_order(order)
    courier.store_estimate(order, est, expected_revision=courier.dispatch_revision(order))
    assert est == {"value_q": 1250, "minutes": 18.0, "km": 4.2, "with_return": False}
    order.refresh_from_db()
    assert courier.get_block(order)["estimate"] == est
    # segunda chamada vem do cache (adapter não é consultado)
    import unittest.mock as mock

    with mock.patch.object(courier_mock, "estimate", side_effect=AssertionError("cache miss")):
        assert courier.estimate_for_order(order) == est


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_estimate_for_order_sends_both_addresses(shop):
    """A cotação leva o endereço da loja e o do cliente (obrigatórios na API de entregas)."""
    import unittest.mock as mock

    order = _delivery_order()
    with mock.patch.object(courier_mock, "estimate", wraps=courier_mock.estimate) as spy:
        courier.estimate_for_order(order)
    kwargs = spy.call_args.kwargs
    assert kwargs["pickup"] == {
        "lat": "-23.3405000", "lng": "-51.1580000", "street": "Av. Madre Leônia Milito 446",
        "neighborhood": "Bela Suíça", "city": "Londrina", "state": "PR",
    }
    assert kwargs["dropoff"] == {
        "lat": "-23.31", "lng": "-51.16", "street": "Rua das Flores 123",
        "neighborhood": "Centro", "city": "Londrina", "state": "PR",
    }


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_estimate_for_order_none_without_coordinates(shop):
    order = _delivery_order(delivery_address_structured={"city": "Londrina"})
    assert courier.estimate_for_order(order) is None


# ── gancho do lifecycle (_on_ready) ─────────────────────────────────


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_on_ready_with_courier_auto_queues_dispatch(shop):
    from shopman.shop.config import ChannelConfig
    from shopman.shop.lifecycle import _on_ready

    config = ChannelConfig.from_dict(
        {"fulfillment": {"timing": "external", "courier": "auto"}}
    )
    order = _delivery_order()
    _on_ready(order, config)
    assert Directive.objects.filter(topic=COURIER_DISPATCH, payload__order_ref=order.ref).exists()


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_on_ready_with_courier_none_does_not_dispatch(shop):
    from shopman.shop.config import ChannelConfig
    from shopman.shop.lifecycle import _on_ready

    config = ChannelConfig.from_dict({"fulfillment": {"timing": "external"}})
    order = _delivery_order()
    _on_ready(order, config)
    assert not Directive.objects.filter(topic=COURIER_DISPATCH).exists()


# ── notificação: link de rastreio do entregador ─────────────────────


def test_notification_context_includes_courier_tracking(shop):
    from shopman.shop.services.notification import _build_context

    order = _delivery_order(
        courier={
            "provider": "machine",
            "ride_ref": "1",
            "status": "E",
            "tracking_url": "https://rastreio.mock/pedido/x",
            "tracking_match": "single",
        }
    )
    ctx = _build_context(order, {"order_ref": order.ref}, "order_dispatched")
    assert ctx["courier_tracking_url"] == "https://rastreio.mock/pedido/x"
    assert ctx["courier_tracking_suffix"] == "\nAcompanhe o entregador: https://rastreio.mock/pedido/x"


def test_notification_context_drops_a_link_recorded_without_proof(shop):
    """Link sem ``tracking_match`` pode ser o da parada de outro cliente: o sufixo some."""
    from shopman.shop.services.notification import _build_context

    order = _delivery_order(
        ref="CR-UNPROVEN",
        courier={
            "provider": "machine", "ride_ref": "1", "status": "E",
            "ride_orders": ["CR-OTHER", "CR-UNPROVEN"],
            "tracking_url": "https://rastreio.mock/pedido/de-outro",
        },
    )
    ctx = _build_context(order, {"order_ref": order.ref}, "order_dispatched")
    assert ctx["courier_tracking_url"] == ""
    assert ctx["courier_tracking_suffix"] == ""


def test_notification_context_suppresses_suffix_without_ride(shop):
    from shopman.shop.services.notification import _build_context

    order = _delivery_order(ref="CR-NO-RIDE")
    ctx = _build_context(order, {"order_ref": order.ref}, "order_dispatched")
    assert ctx["courier_tracking_url"] == ""
    assert ctx["courier_tracking_suffix"] == ""


def test_channel_config_validates_courier_values():
    from shopman.shop.config import ChannelConfig

    config = ChannelConfig.from_dict({"fulfillment": {"courier": "sempre"}})
    with pytest.raises(ValueError, match="fulfillment.courier"):
        config.validate()


@pytest.mark.parametrize("status", ["E", "F"])
def test_collection_dispatches_with_cash_at_the_door_without_inventing_custody(status):
    """Decisão do dono (13/10/2026): a coleta da TaOn despacha também com cobrança na porta."""
    from shopman.cashman.models import Entry

    order = _delivery_order(payment={"method": "cash", "collection": "on_delivery", "change_for_q": 10000},
                            courier={"ride_ref": "LAB-RIDE", "status": "A"})
    courier.apply_status(order, status, source="poll")
    courier.apply_status(order, status, source="poll")  # replay: no-op
    order.refresh_from_db()
    # O F não diz que o cliente recebeu: com a porta por conferir, o pedido segue na rua.
    assert order.status == "dispatched"
    assert order.data["dispatch"]["collector"] == "courier_partner"
    # Fato externo não lança troco da gaveta.
    assert not Entry.objects.filter(kind=Entry.Kind.COURIER_OUT, order_ref=order.ref).exists()
    assert order.events.filter(type="courier_status").count() == 1
    if status == "E":
        assert courier.get_block(order)["door_charge"] == {"cash_q": 5000, "change_for_q": 10000, "card_q": 0}


def test_collection_dispatches_card_at_the_door_without_reserving_a_house_machine():
    order = _delivery_order(payment={"method": "credit", "collection": "on_delivery"},
                            courier={"ride_ref": "LAB-CARD", "status": "A"})
    courier.apply_status(order, "E", source="webhook")
    order.refresh_from_db()
    assert order.status == "dispatched"
    assert "device_ref" not in order.data["dispatch"]
    assert courier.get_block(order)["door_charge"] == {"cash_q": 0, "change_for_q": 0, "card_q": 5000}


def test_operator_dispatch_before_collection_keeps_drawer_change(django_user_model):
    """Troco da gaveta que vai com o entregador da TaOn: despacha no Gestor antes da coleta."""
    from shopman.cashman import services as cash

    from shopman.shop.services import operator_orders

    order = _delivery_order(payment={"method": "cash", "collection": "on_delivery", "change_for_q": 5500},
                            courier={"ride_ref": "LAB-RIDE", "status": "A"})
    user = django_user_model.objects.create_user(username="custodian")
    shift = cash.open_shift(operator=user, float_q=1000)
    operator_orders.advance_order(order, actor=user.username, change_out_q=500, cash_shift=shift)
    courier.apply_status(order, "E", source="poll")
    order.refresh_from_db()
    assert order.status == "dispatched"
    assert "collector" not in order.data.get("dispatch", {})
    assert operator_orders.courier_change(order).out_q == 500


@pytest.mark.parametrize(("payment", "expected"), [
    ({"method": "cash", "collection": "on_delivery", "change_for_q": 10000},
     "Pedido 1 · Cobrar R$ 50,00 em dinheiro · troco para R$ 100,00"),
    ({"method": "cash", "collection": "on_delivery"},
     "Pedido 1 · Cobrar R$ 50,00 em dinheiro · sem troco"),
    ({"method": "debit", "collection": "on_delivery"},
     "Pedido 1 · Cobrar R$ 50,00 no cartão (maquininha)"),
    ({"method": "mixed", "collection": "on_delivery", "change_for_q": 5000, "tenders": [
        {"method": "cash", "amount_q": 3000, "collection": "on_delivery", "status": "pending"},
        {"method": "credit", "amount_q": 2000, "collection": "on_delivery", "status": "pending"}]},
     "Pedido 1 · Cobrar R$ 30,00 em dinheiro · troco para R$ 50,00 · Cobrar R$ 20,00 no cartão (maquininha)"),
    ({"method": "pix", "status": "captured"}, "Pedido 1 · Pago, não cobrar"),
    ({"method": "cash", "collection": "on_delivery", "cod_settled_at": "2026-10-13T12:00:00+00:00"},
     "Pedido 1 · Pago, não cobrar"),
])
def test_ride_observation_says_what_to_charge_at_the_door(shop, payment, expected):
    order = _delivery_order(ref="CR-1", payment=payment)
    body = courier.build_machine_payload(order)
    assert body["paradas"][0]["observacao_parada"] == expected
    assert body["paradas"][0]["id_externo"] == "CR-1"


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_auto_call_on_ready_waits_for_the_operator_when_the_card_machine_goes(shop):
    """A maquininha só sai escolhida pelo operador: o pronto automático avisa, não chama."""
    card = _delivery_order(ref="CR-CARD", payment={"method": "credit", "collection": "on_delivery"})
    assert courier.request_auto_dispatch(card) is None
    assert not Directive.objects.filter(topic=COURIER_DISPATCH, payload__order_ref="CR-CARD").exists()
    alert = OperatorAlert.objects.get(order_ref="CR-CARD", type="courier_dispatch_failed")
    assert "maquininha" in alert.message

    paid = _delivery_order(ref="CR-PAID", payment={"method": "pix", "status": "captured"})
    assert courier.request_auto_dispatch(paid) is not None


@pytest.mark.parametrize(("payment", "dispatch", "expected"), [
    ({"method": "cash", "collection": "on_delivery", "change_for_q": 10000}, {}, True),
    ({"method": "cash", "collection": "on_delivery"}, {}, True),
    ({"method": "credit", "collection": "on_delivery"}, {}, True),
    ({"method": "pix", "status": "captured"}, {}, False),
    ({"method": "cash", "collection": "on_delivery", "cod_settled_at": "2026-10-13T12:00:00+00:00"}, {}, False),
    # Pago, mas a maquininha da casa saiu com ele: ela tem de voltar.
    ({"method": "pix", "status": "captured"}, {"equipment": ["card_machine"]}, True),
])
def test_ride_asks_return_when_courier_brings_something_back(shop, payment, dispatch, expected):
    order = _delivery_order(ref="CR-1", payment=payment, dispatch=dispatch)
    assert courier.needs_return(order) is expected
    assert courier.build_machine_payload(order)["retorno"] is expected


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_quote_asks_the_same_return_the_ride_will_ask(shop, monkeypatch):
    seen = []
    real = courier_mock.estimate

    def spy(**kwargs):
        seen.append(kwargs["with_return"])
        return real(**kwargs)

    monkeypatch.setattr(courier_mock, "estimate", spy)
    paid = _delivery_order(ref="CR-PAID", payment={"method": "pix", "status": "captured"})
    door = _delivery_order(ref="CR-DOOR", payment={"method": "cash", "collection": "on_delivery"})
    assert courier.estimate_for_order(paid)["with_return"] is False
    # Mesmo destino, outro retorno: o cache não serve a cotação só de ida.
    assert courier.estimate_for_order(door)["with_return"] is True
    assert seen == [False, True]


def test_terminal_fact_recovers_local_failure_without_polling_provider(monkeypatch):
    from shopman.shop.services import operator_orders

    order = _delivery_order(status="dispatched", courier={"ride_ref": "LAB-F", "status": "E"})
    real = operator_orders.confirm_received
    monkeypatch.setattr(operator_orders, "confirm_received", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("local failure")))
    with pytest.raises(RuntimeError, match="local failure"):
        courier.apply_status(order, "F", source="poll")
    order.refresh_from_db()
    assert courier.get_block(order)["status"] == "F"
    monkeypatch.setattr(operator_orders, "confirm_received", real)
    directive = Directive.objects.create(topic=COURIER_SYNC, payload={"order_ref": order.ref})
    CourierSyncHandler().handle(message=directive, ctx={})
    order.refresh_from_db()
    assert order.status in {"delivered", "completed"}
    assert order.events.filter(type="courier_status").count() == 1


def test_old_ride_response_does_not_modify_replacement():
    order = _delivery_order(courier={"ride_ref": "OLD", "status": "A"})
    stale = Order.objects.get(pk=order.pk)
    courier._save_block(order, {"ride_ref": "NEW", "status": "A"})
    courier.apply_status(stale, "F", source="webhook")
    order.refresh_from_db()
    assert courier.get_block(order) == {"ride_ref": "NEW", "status": "A"}
    assert order.status == "ready"
    assert not order.events.filter(type="courier_status").exists()


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_remote_accept_with_lost_response_never_repeats_dispatch_blindly(shop, monkeypatch):
    from shopman.orderman.exceptions import DirectiveTerminalError, DirectiveTransientError

    from shopman.shop.adapters.courier_machine import CourierDispatchResult, CourierError

    accepted = []

    def accepted_but_response_lost(payload):
        accepted.append(payload)
        if len(accepted) == 1:
            raise CourierError("Resposta perdida após aceite remoto sintético", transient=True)
        return CourierDispatchResult(courier_ref="SECOND-REMOTE-RIDE")

    monkeypatch.setattr(courier_mock, "dispatch", accepted_but_response_lost)
    order = _delivery_order(ref="LOST-REMOTE-RESPONSE")
    task = courier.request_dispatch(order, actor="lab")
    for _ in range(2):
        try:
            CourierDispatchHandler().handle(message=task, ctx={})
        except (DirectiveTransientError, DirectiveTerminalError):
            pass
    assert len(accepted) == 1


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_known_acceptance_recovers_local_failure_without_remote_retry(shop, monkeypatch):
    order = _delivery_order(ref="KNOWN-ACCEPTANCE")
    task = courier.request_dispatch(order, actor="lab")
    original = courier._save_block

    def fail_adoption(order, block, **kwargs):
        if block.get("ride_ref"):
            raise RuntimeError("local adoption failed")
        return original(order, block, **kwargs)

    monkeypatch.setattr(courier, "_save_block", fail_adoption)
    with pytest.raises(RuntimeError, match="local adoption failed"):
        CourierDispatchHandler().handle(message=task, ctx={})
    task.refresh_from_db()
    assert task.payload["dispatch_attempt"]["state"] == "accepted"
    assert len(courier_mock.rides()) == 1
    monkeypatch.setattr(courier, "_save_block", original)
    CourierDispatchHandler().handle(message=task, ctx={})
    order.refresh_from_db()
    assert courier.has_active_ride(order)
    assert len(courier_mock.rides()) == 1
    assert order.events.filter(type="courier_ride_opened").count() == 1


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_lost_acceptance_receipt_blocks_new_remote_attempt(shop, monkeypatch):
    from shopman.orderman.exceptions import DirectiveTerminalError

    order = _delivery_order(ref="LOST-ACCEPTANCE-RECEIPT")
    task = courier.request_dispatch(order, actor="lab")
    handler = CourierDispatchHandler()
    original = handler._set_attempt

    def fail_receipt(message, state, **values):
        if state == "accepted":
            raise RuntimeError("receipt storage failed")
        return original(message, state, **values)

    monkeypatch.setattr(handler, "_set_attempt", fail_receipt)
    with pytest.raises(RuntimeError, match="receipt storage failed"):
        handler.handle(message=task, ctx={})
    task.refresh_from_db()
    assert task.payload["dispatch_attempt"]["state"] == "started"
    with pytest.raises(DirectiveTerminalError, match="sem resultado confirmado"):
        handler.handle(message=task, ctx={})
    with pytest.raises(ValueError, match="resultado"):
        courier.redispatch(order, actor="lab")
    assert len(courier_mock.rides()) == 1


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_legacy_retried_attempt_without_receipt_requires_verification(shop):
    from shopman.orderman.exceptions import DirectiveTerminalError

    order = _delivery_order(ref="LEGACY-UNCONFIRMED")
    task = Directive.objects.create(topic=COURIER_DISPATCH, attempts=2, payload={"order_ref": order.ref})
    with pytest.raises(DirectiveTerminalError, match="sem resultado confirmado"):
        CourierDispatchHandler().handle(message=task, ctx={})
    assert not courier_mock.rides()


@requires_postgres
@pytest.mark.django_db(transaction=True)
@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_two_dispatch_workers_do_not_open_two_remote_rides(shop, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from django.db import connections
    from shopman.orderman.exceptions import DirectiveTerminalError

    monkeypatch.setattr("shopman.orderman.dispatch._on_commit_callback", lambda *a: None)
    order = _delivery_order(ref="TWO-DISPATCH-WORKERS")
    tasks = [Directive.objects.create(topic=COURIER_DISPATCH, payload={"order_ref": order.ref}) for _ in range(2)]
    entered, release = Event(), Event()
    original = courier_mock.dispatch
    calls = []

    def delayed_remote(body):
        calls.append(body)
        entered.set()
        assert release.wait(10)
        return original(body)

    monkeypatch.setattr(courier_mock, "dispatch", delayed_remote)

    def worker(task):
        try:
            CourierDispatchHandler().handle(message=task, ctx={})
            return "accepted"
        except DirectiveTerminalError:
            return "verification"
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(worker, tasks[0])
        try:
            assert entered.wait(10)
            second = pool.submit(worker, tasks[1])
            assert second.result(timeout=10) == "verification"
        finally:
            release.set()
        assert first.result(timeout=10) == "accepted"
    assert len(calls) == 1
    order.refresh_from_db()
    assert courier.has_active_ride(order)


# ── ensaio a seco: o caminho inteiro do lifecycle, com o adapter mock ─────


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_ensaio_a_seco_despacho_status_e_cancelamento(shop):
    """Pedido pronto → despacho → aceite por polling → cancelamento, pelo caminho real.

    Mesmas peças que o worker usa em produção: ``lifecycle._on_ready`` enfileira,
    os handlers de Directive executam, e o adapter é o mock no lugar da Machine.
    """
    from shopman.shop.config import ChannelConfig
    from shopman.shop.handlers.courier_cancel import CourierCancelHandler
    from shopman.shop.lifecycle import _on_ready

    order = _delivery_order(ref="ENSAIO-1")
    _on_ready(order, ChannelConfig.from_dict({"fulfillment": {"timing": "external", "courier": "auto"}}))

    _run_dispatch(order)  # despacho: POST /abrirSolicitacao
    ride = courier.get_block(order)["ride_ref"]
    assert ride == "MOCK-ENSAIO-1"
    assert courier.get_block(order)["status"] == "D"

    courier_mock.set_status(ride, "A")  # a central aceitou
    sync = Directive.objects.get(topic=COURIER_SYNC, payload__order_ref=order.ref)
    Directive.objects.filter(pk=sync.pk).update(status=Directive.Status.DONE)
    CourierSyncHandler().handle(message=sync, ctx={})  # status: GET /solicitacaoStatus
    order.refresh_from_db()
    block = courier.get_block(order)
    assert block["status"] == "A"
    assert block["driver"]["name"] == "Entregador Mock"  # detalhes: GET /v1/request/{id}
    assert block["tracking_url"] == f"https://rastreio.mock/pedido/{ride}"  # GET /obterLinkRastreio/{id}

    task = courier.cancel_ride(order, actor="ensaio")
    CourierCancelHandler().handle(message=task, ctx={})  # cancelamento: POST /cancelar
    order.refresh_from_db()
    assert courier_mock.rides()[ride]["status"] == "C"
    assert not courier.has_active_ride(order)


# ── Edição depois da chamada (P2-28) ────────────────────────────────


def _cod_order(ref="CR-EDIT") -> Order:
    order = _delivery_order(ref=ref, status=Order.Status.PREPARING, payment={
        "method": "cash", "collection": "on_delivery", "change_for_q": 10000})
    courier.request_dispatch(order, actor="test")
    _run_dispatch(order)
    return order


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_ride_keeps_the_observation_it_carried(shop):
    """A corrida guarda a observação que foi à TaOn: é com ela que o entregador cobra."""
    order = _cod_order()
    block = courier.get_block(order)
    sent = courier_mock.rides()[block["ride_ref"]]["payload"]["paradas"][0]["observacao_parada"]
    assert block["door_charge_note"] == sent
    assert "troco para R$ 100,00" in sent
    assert courier.charge_outdated(order) is None


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_editing_the_charge_after_the_call_flags_the_ride(shop):
    """Troco ou forma de pagar mudou com a corrida aberta: a TaOn não altera a
    observação, e a tela precisa dizer que o entregador vai cobrar o antigo."""
    from shopman.shop.services.order_helpers import merge_order_data

    order = _cod_order()
    merge_order_data(order, {"payment": {"method": "cash", "collection": "on_delivery", "change_for_q": 5000}})
    order.refresh_from_db()
    assert courier.charge_outdated(order) == {
        "sent": "Cobrar R$ 50,00 em dinheiro · troco para R$ 100,00",
        "current": "Cobrar R$ 50,00 em dinheiro · sem troco",
        "collected": False,
    }

    merge_order_data(order, {"payment": {"method": "debit", "collection": "on_delivery"}})
    order.refresh_from_db()
    assert courier.charge_outdated(order)["current"] == "Cobrar R$ 50,00 no cartão (maquininha)"

    # Coletou: cancelar já não serve, a tela pede o telefone.
    courier.apply_status(order, "E", source="webhook")
    order.refresh_from_db()
    assert courier.charge_outdated(order)["collected"] is True


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_new_call_after_cancel_carries_the_new_charge(shop):
    """Cancelar e chamar de novo: a corrida nova leva a cobrança de agora."""
    from shopman.shop.handlers.courier_cancel import CourierCancelHandler
    from shopman.shop.services.order_helpers import merge_order_data

    order = _cod_order()
    merge_order_data(order, {"payment": {"method": "cash", "collection": "on_delivery", "change_for_q": 5000}})
    order.refresh_from_db()
    CourierCancelHandler().handle(message=courier.cancel_ride(order, actor="maria"), ctx={})
    order.refresh_from_db()
    assert courier.charge_outdated(order) is None
    assert "door_charge_note" not in courier.get_block(order)

    Directive.objects.filter(topic=COURIER_DISPATCH).update(status=Directive.Status.DONE)
    CourierDispatchHandler().handle(message=courier.redispatch(order, actor="operator:maria"), ctx={})
    order.refresh_from_db()
    block = courier.get_block(order)
    assert block["door_charge_note"].endswith("Cobrar R$ 50,00 em dinheiro · sem troco")
    assert courier.charge_outdated(order) is None


def test_ride_letter_names_the_ride_as_the_operator_says_it():
    """Corrida é letra na tela e na mensagem; o número só grava e escolhe a cor."""
    assert [courier.ride_letter(n) for n in (1, 2, 6, 26)] == ["A", "B", "F", "Z"]
    assert courier.ride_letter(27) == "A"
    assert [courier.ride_letter(v) for v in (0, -1, None, "2", True, 1.0)] == [""] * 6


# ── desistência do entregador (a TaOn reabre a mesma corrida) ───────


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_reopen_keeps_the_ride_and_forgets_only_the_driver(shop):
    order = _dispatched_order(shop)
    ride = courier.get_block(order)["ride_ref"]
    courier_mock.set_progress(ride, {"accepted_at": "2026-10-13T19:42:38Z", "pickup_eta_at": "2026-10-13T19:49:00Z"})
    courier_mock.set_status(ride, "A")
    _beat(order)
    assert courier.get_block(order)["progress"]["accepted_at"]

    assert courier.record_reopen(order, at="2026-10-13T19:50:00Z") == "applied"
    order.refresh_from_db()
    block = courier.get_block(order)
    assert (block["ride_ref"], block["status"]) == (ride, "D")
    assert "driver" not in block
    assert "accepted_at" not in block.get("progress", {}) and "pickup_eta_at" not in block.get("progress", {})
    assert block["reopens"][0]["driver"] == "Entregador Mock"
    assert block["reopens"][0]["accepted_at"] == "2026-10-13T19:42:38Z"
    assert not OperatorAlert.objects.filter(order_ref=order.ref).exists()
    # A mesma desistência, entregue duas vezes, conta uma.
    assert courier.record_reopen(order, at="2026-10-13T19:50:00Z") == "noop"
    order.refresh_from_db()
    assert len(courier.get_block(order)["reopens"]) == 1


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_reopen_forgets_the_link_and_the_caches_of_the_driver_who_left(shop):
    """O entregador novo pode ter link novo: o próximo aceite busca de novo."""
    order = _dispatched_order(shop)
    ride = courier.get_block(order)["ride_ref"]
    courier.apply_status(order, "A", source="poll")
    order.refresh_from_db()
    assert courier.proven_tracking(courier.get_block(order))["url"]
    assert courier_position.store_position(ride, "-23.3", "-51.1", source=courier_position.SOURCE_WEBHOOK)
    assert cache.get(f"courier:tracking_links:{ride}") is not None

    courier.record_reopen(order, at="2026-10-13T19:50:00Z")
    order.refresh_from_db()
    block = courier.get_block(order)
    assert not {"tracking_url", "confirmation_code", "tracking_match"} & set(block)
    assert cache.get(f"courier:tracking_links:{ride}") is None
    assert courier_position.read(ride) is None

    courier.apply_status(order, "A", source="poll")
    order.refresh_from_db()
    assert courier.proven_tracking(courier.get_block(order))["url"]


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_reading_after_the_withdrawal_does_not_bring_the_old_driver_back(shop):
    """A leitura segue trazendo o aceite e a desistência de quem saiu, com a letra em D."""
    order = _dispatched_order(shop)
    ride = courier.get_block(order)["ride_ref"]
    courier.apply_status(order, "A", source="poll")
    courier.record_reopen(order, at="2026-10-13T19:50:00Z")
    courier_mock.set_status(ride, "D")
    courier_mock.set_progress(ride, {"accepted_at": "2026-10-13T19:42:38Z", "arrived_pickup_at": "2026-10-13T19:46:00Z",
                                     "cancelled_at": "2026-10-13T19:50:00Z", "cancelled_reason": "Desistência"})
    _beat(order)
    block = courier.get_block(order)
    assert block["status"] == "D"  # nem "aceita" pelo aceite velho, nem "cancelada" pela desistência
    assert block["ride_ref"] == ride
    assert "driver" not in block
    assert "accepted_at" not in block.get("progress", {}) and "arrived_pickup_at" not in block.get("progress", {})

    # O entregador novo aceita: a hora dele é mais nova que a desistência e vale.
    courier_mock.set_status(ride, "A")
    courier_mock.set_progress(ride, {"accepted_at": "2026-10-13T19:58:00Z", "arrived_pickup_at": ""})
    _beat(order)
    block = courier.get_block(order)
    assert block["status"] == "A"
    assert block["status_at"]["A"] == "2026-10-13T19:58:00Z"
    assert block["progress"]["accepted_at"] == "2026-10-13T19:58:00Z"
    assert block["driver"]["name"] == "Entregador Mock"


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_polling_sees_the_withdrawal_when_the_webhook_did_not_come(shop):
    """Leitura completa, em D e sem aceite, depois de aceita: o entregador saiu."""
    order = _dispatched_order(shop)
    ride = courier.get_block(order)["ride_ref"]
    courier_mock.set_status(ride, "A")
    _beat(order)
    assert courier.get_block(order)["driver"]["name"] == "Entregador Mock"

    courier_mock.set_status(ride, "D")
    with patch("shopman.shop.services.courier._return_custody") as returned:
        _beat(order)
    block = courier.get_block(order)
    assert (block["ride_ref"], block["status"]) == (ride, "D")
    assert "driver" not in block
    assert block["reopens"][-1]["driver"] == "Entregador Mock"
    assert courier.reopen_view(block)["driver"] == "Entregador Mock"
    returned.assert_not_called()
    assert not OperatorAlert.objects.filter(order_ref=order.ref).exists()


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_status_never_goes_back_after_pickup(shop):
    order = _dispatched_order(shop)
    courier.apply_status(order, "A", source="poll")
    assert courier.apply_status(order, "E", source="poll") == "applied"
    assert courier.apply_status(order, "A", source="webhook") == "stale"
    assert courier.apply_status(order, "D", source="poll") == "stale"
    assert courier.record_reopen(order) == "stale"
    order.refresh_from_db()
    block = courier.get_block(order)
    assert block["status"] == "E"
    assert "reopens" not in block
    assert courier.apply_status(order, "E", source="poll") == "noop"


# ── HTTP 429: a TaOn limitou as chamadas ────────────────────────────


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_rate_limited_reading_is_not_a_sync_failure(shop):
    """Limite de chamadas não é "a TaOn parou de informar": sem aviso, e a batida espera o que ela pediu."""
    from django.utils import timezone

    from shopman.shop.adapters.courier_machine import CourierRateLimited

    order = _dispatched_order(shop)
    limited = CourierRateLimited("A TaOn limitou as chamadas (HTTP 429).", retry_after=180)
    before = timezone.now()
    for _ in range(courier.SYNC_ALERT_AFTER + 1):
        with patch.object(courier_mock, "read_ride", side_effect=limited):
            _beat(order)
    assert "sync" not in courier.get_block(order)
    assert not _sync_alerts(order).exists()
    sync = Directive.objects.get(topic=COURIER_SYNC, payload__order_ref=order.ref, status=Directive.Status.QUEUED)
    assert (sync.available_at - before).total_seconds() >= 179


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_rate_limited_dispatch_waits_and_opens_the_ride_once(shop):
    """429 na abertura: nada foi aberto. A mesma tarefa espera e abre UMA corrida, sem falha na tela."""
    from django.utils import timezone

    from shopman.shop.adapters.courier_machine import CourierRateLimited

    order = _delivery_order()
    courier.request_dispatch(order, actor="test")
    directive = Directive.objects.get(topic=COURIER_DISPATCH, payload__order_ref=order.ref)
    limited = CourierRateLimited("A TaOn limitou as chamadas (HTTP 429).", retry_after=45)
    before = timezone.now()
    with patch.object(courier_mock, "dispatch", side_effect=limited):
        CourierDispatchHandler().handle(message=directive, ctx={})

    directive.refresh_from_db()
    order.refresh_from_db()
    assert directive.status == Directive.Status.QUEUED
    assert (directive.available_at - before).total_seconds() >= 44
    assert directive.payload["dispatch_attempt"]["state"] == "deferred"
    assert "error" not in courier.get_block(order)
    assert not OperatorAlert.objects.filter(order_ref=order.ref).exists()
    assert courier.unresolved_dispatch(order) is None  # nada a conferir na central

    Directive.objects.filter(pk=directive.pk).update(attempts=2)
    directive.refresh_from_db()
    CourierDispatchHandler().handle(message=directive, ctx={})
    order.refresh_from_db()
    assert courier.has_active_ride(order)
    assert len(courier_mock.rides()) == 1


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_rate_limited_dispatch_gives_up_loudly_after_too_many_waits(shop):
    from shopman.orderman.exceptions import DirectiveTerminalError

    from shopman.shop.adapters.courier_machine import CourierRateLimited
    from shopman.shop.handlers.courier_dispatch import MAX_RATE_LIMIT_DEFERRALS

    order = _delivery_order()
    courier.request_dispatch(order, actor="test")
    directive = Directive.objects.get(topic=COURIER_DISPATCH, payload__order_ref=order.ref)
    limited = CourierRateLimited("A TaOn limitou as chamadas (HTTP 429).", retry_after=1)
    with patch.object(courier_mock, "dispatch", side_effect=limited):
        for _ in range(MAX_RATE_LIMIT_DEFERRALS):
            CourierDispatchHandler().handle(message=directive, ctx={})
            directive.refresh_from_db()
        with pytest.raises(DirectiveTerminalError):
            CourierDispatchHandler().handle(message=directive, ctx={})
    assert OperatorAlert.objects.filter(type="courier_dispatch_failed", order_ref=order.ref).exists()
    assert len(courier_mock.rides()) == 0




# ── ENT-LIM-15: encomenda de outro dia não se chama hoje ─────────────────────


def _future(order, days=1):
    from datetime import timedelta

    from django.utils import timezone

    day = timezone.localdate() + timedelta(days=days)
    order.data = {**order.data, "delivery_date": day.isoformat()}
    order.save(update_fields=["data"])
    return day


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_a_preorder_for_tomorrow_is_refused_with_the_day(shop):
    from shopman.shop.services.operator_orders import short_ref

    order = _delivery_order(ref="ENC-1")
    day = _future(order)
    code = short_ref(order.ref)

    expected = f"A encomenda {code} é para amanhã, {day:%d/%m}. O entregador se chama no dia."
    assert courier.not_today_refusal(order) == expected
    assert courier.group_refusal(order) == expected
    # O lifecycle não chama; a chamada manual recusa com a frase.
    assert courier.request_dispatch(order, actor="lifecycle.on_ready") is None
    with pytest.raises(ValueError, match="O entregador se chama no dia"):
        courier.redispatch(order, actor="operator:ana")


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_a_preorder_further_away_names_only_the_date(shop):
    order = _delivery_order(ref="ENC-2")
    day = _future(order, days=3)
    assert courier.not_today_refusal(order).endswith(f"é para {day:%d/%m}. O entregador se chama no dia.")


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_an_order_for_today_or_without_date_is_callable(shop):
    order = _delivery_order(ref="ENC-3")
    assert courier.not_today_refusal(order) == ""
    _future(order, days=0)
    assert courier.not_today_refusal(order) == ""


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_the_order_panel_refuses_calling_a_preorder_with_the_same_phrase(shop):
    from shopman.backstage.projections.order_queue import _courier_block

    order = _delivery_order(ref="ENC-4")
    _future(order)
    block = _courier_block(order)
    assert block["can_dispatch"] is False
    assert block["not_today"] == courier.not_today_refusal(order)


# ── Corrida juntada pela TaOn (#2497, medido em 08/12/2026) ─────────


def _grouped_pair(shop):
    """O Z83 e o N02 de 08/12: cada um na sua corrida, e a do N02 juntada na do Z83."""
    lead = _dispatched_order(shop, ref="CR-Z83")
    joined = _dispatched_order(shop, ref="CR-N02")
    lead_ride, joined_ride = courier.get_block(lead)["ride_ref"], courier.get_block(joined)["ride_ref"]
    courier.apply_status(joined, "U", source="webhook")
    courier_mock.fail_reads(joined_ride, "[97] Solicitação foi agrupada, realize o filtro pela solicitação agrupadora",
                            grouped_into=lead_ride)
    return lead, joined, lead_ride, joined_ride


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_grouped_ride_follows_the_grouper_without_a_reading_failure(shop):
    lead, joined, lead_ride, joined_ride = _grouped_pair(shop)
    courier_mock.set_status(lead_ride, "A")

    _beat(joined)
    block = courier.get_block(joined)
    assert block["grouped_into"] == lead_ride
    assert block["ride_ref"] == joined_ride  # a corrida do pedido não muda
    assert "sync" not in block
    assert block["status"] == "A"
    assert block["driver"]["name"] == "Entregador Mock"
    assert not OperatorAlert.objects.filter(type="integration_failed", order_ref=joined.ref).exists()
    lead.refresh_from_db()
    assert courier.get_block(lead)["grouped_orders"] == [joined.ref]

    courier_mock.set_status(lead_ride, "E")
    _beat(joined)
    assert joined.status == Order.Status.DISPATCHED
    courier_mock.set_status(lead_ride, "F")
    _beat(joined)
    assert joined.status in (Order.Status.DELIVERED, Order.Status.COMPLETED)
    assert "sync" not in courier.get_block(joined)


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_taon_undoing_the_grouping_returns_the_order_to_its_own_ride(shop):
    lead, joined, lead_ride, joined_ride = _grouped_pair(shop)
    _beat(joined)
    assert courier.get_block(joined)["grouped_into"] == lead_ride

    courier_mock.clear_read_failure(joined_ride)
    courier_mock.set_status(joined_ride, "A")
    _beat(joined)
    assert "grouped_into" not in courier.get_block(joined)
    assert courier.get_block(joined)["status"] == "A"
    lead.refresh_from_db()
    assert "grouped_orders" not in courier.get_block(lead)


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_grouper_ending_and_coming_back_takes_the_joined_order_along(shop):
    from shopman.shop.webhooks.machine import _revive_archived

    lead, joined, lead_ride, joined_ride = _grouped_pair(shop)
    _beat(joined)
    for order in (lead, joined):
        order.refresh_from_db()
        courier.apply_status(order, "C", source="poll")
    joined.refresh_from_db()
    assert "ride_ref" not in courier.get_block(joined)
    assert courier.get_block(joined)["attempts"][-1]["grouped_into"] == lead_ride

    archived = courier.orders_with_archived_ride(lead_ride)
    assert {order.ref for order in archived} == {lead.ref, joined.ref}
    restored, kind = _revive_archived(archived, lead_ride, "A", at=None)
    assert kind == "restored"
    joined.refresh_from_db()
    block = courier.get_block(joined)
    assert block["ride_ref"] == joined_ride
    assert block["grouped_into"] == lead_ride
    lead.refresh_from_db()
    assert courier.get_block(lead)["grouped_orders"] == [joined.ref]


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_arrival_at_a_customer_is_not_pinned_on_a_grouped_ride(shop):
    lead, joined, lead_ride, joined_ride = _grouped_pair(shop)
    _beat(joined)
    for order in (lead, joined):
        order.refresh_from_db()
        courier.apply_status(order, "E", source="poll")
        order.refresh_from_db()
        courier.record_arrival(order)
        order.refresh_from_db()
        assert "arrived_dropoff_at" not in (courier.get_block(order).get("progress") or {})


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_own_ride_still_reading_u_keeps_following_the_grouper(shop):
    lead, joined, lead_ride, joined_ride = _grouped_pair(shop)
    _beat(joined)
    courier_mock.clear_read_failure(joined_ride)
    courier_mock.set_status(joined_ride, "U")
    _beat(joined)
    assert courier.get_block(joined)["grouped_into"] == lead_ride
    lead.refresh_from_db()
    assert courier.get_block(lead)["grouped_orders"] == [joined.ref]


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_a_new_grouper_takes_the_order_out_of_the_old_one(shop):
    lead, joined, lead_ride, joined_ride = _grouped_pair(shop)
    other = _dispatched_order(shop, ref="CR-K11")
    other_ride = courier.get_block(other)["ride_ref"]
    _beat(joined)
    assert courier.record_grouped(joined, other_ride) is True
    lead.refresh_from_db()
    other.refresh_from_db()
    assert "grouped_orders" not in courier.get_block(lead)
    assert courier.get_block(other)["grouped_orders"] == [joined.ref]


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_the_grouper_order_learns_the_joined_one_at_the_next_beat(shop):
    lead, joined, lead_ride, joined_ride = _grouped_pair(shop)
    block = dict(courier.get_block(lead))
    Order.objects.filter(pk=lead.pk).update(data={**lead.data, "courier": {**block, "ride_ref": ""}})
    _beat(joined)  # a agrupadora ainda não tem pedido na casa
    Order.objects.filter(pk=lead.pk).update(data={**lead.data, "courier": block})
    _beat(joined)
    lead.refresh_from_db()
    assert courier.get_block(lead)["grouped_orders"] == [joined.ref]


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_grouping_and_its_undoing_each_leave_one_event(shop):
    lead, joined, lead_ride, joined_ride = _grouped_pair(shop)
    expected = {"ride_ref": joined_ride, "grouped_into": lead_ride}

    _beat(joined)
    _beat(joined)  # a mesma agrupadora na segunda batida não é fato novo
    grouped = list(joined.events.filter(type="courier_ride_grouped"))
    assert [(e.actor, conteudo(e.payload)) for e in grouped] == [("courier:sync", expected)]
    assert all(carimbo(e.payload)["causation_ref"].startswith("directive:") for e in grouped)

    courier_mock.clear_read_failure(joined_ride)
    courier_mock.set_status(joined_ride, "A")
    _beat(joined)
    ungrouped = list(joined.events.filter(type="courier_ride_ungrouped"))
    assert [(e.actor, conteudo(e.payload)) for e in ungrouped] == [("courier:sync", expected)]
    assert all(carimbo(e.payload)["causation_ref"].startswith("directive:") for e in ungrouped)


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_record_grouped_leaves_alone_what_it_cannot_join(shop):
    lead, joined, lead_ride, joined_ride = _grouped_pair(shop)
    assert courier.record_grouped(joined, "") is False
    assert courier.record_grouped(joined, joined_ride) is False
    bare = _dispatched_order(shop, ref="CR-B01")
    Order.objects.filter(pk=bare.pk).update(data={**bare.data, "courier": {}})
    bare.refresh_from_db()
    assert courier.record_grouped(bare, lead_ride) is False
    courier.apply_status(joined, "F", source="webhook")
    joined.refresh_from_db()
    assert courier.record_grouped(joined, lead_ride) is False

    for order in (joined, bare, lead):
        order.refresh_from_db()
        assert "grouped_into" not in courier.get_block(order)
        assert "grouped_orders" not in courier.get_block(order)
    assert not joined.events.filter(type="courier_ride_grouped").exists()


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_own_ride_answering_u_still_reads_the_grouper(shop):
    lead, joined, lead_ride, joined_ride = _grouped_pair(shop)
    courier_mock.set_status(lead_ride, "G")
    _beat(joined)
    courier_mock.clear_read_failure(joined_ride)
    courier_mock.set_status(joined_ride, "U")
    courier_mock.set_status(lead_ride, "A")
    _beat(joined)
    block = courier.get_block(joined)
    assert block["grouped_into"] == lead_ride
    assert block["status"] == "A"
    assert block["driver"]["name"] == "Entregador Mock"
