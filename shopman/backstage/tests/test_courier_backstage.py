"""Backstage: bloco courier na projection do pedido + ações do operador.

Cobre a superfície REST que o Gestor de Pedidos (orders-nuxt) consome:
GET orders/<ref>/ (bloco ``courier``) e as ações courier-dispatch /
courier-cancel / courier-quote. Usa o adapter mock — sem rede.
"""

from __future__ import annotations

import pytest
from django.contrib.auth.models import Permission, User
from django.contrib.contenttypes.models import ContentType
from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse
from shopman.orderman.models import Directive, Order, OrderItem

from shopman.shop.adapters import courier_mock
from shopman.shop.directives import COURIER_DISPATCH
from shopman.shop.models import Shop
from shopman.shop.services import courier

pytestmark = [pytest.mark.django_db, pytest.mark.channels("ifood", "pdv", "web")]

MOCK_ADAPTER = "shopman.shop.adapters.courier_mock"


@pytest.fixture(autouse=True)
def _clean_state():
    courier_mock.reset()
    cache.clear()
    yield
    courier_mock.reset()


@pytest.fixture
def shop(db):
    return Shop.objects.create(
        name="Loja",
        route="Rua da Loja",
        street_number="10",
        city="Londrina",
        state_code="PR",
        latitude=-23.34,
        longitude=-51.15,
    )


@pytest.fixture
def operator(db, shop):
    perm = Permission.objects.get(
        content_type=ContentType.objects.get(app_label="shop", model="shop"),
        codename="manage_orders",
    )
    user = User.objects.create_user("courier-op", password="pw", is_staff=True)
    user.user_permissions.add(perm)
    return user


def _delivery_order(ref="CRB-1", status=Order.Status.READY, channel_ref="web", **data_extra) -> Order:
    data = {
        "fulfillment_type": "delivery",
        "customer": {"name": "Ana", "phone": "5543999990000"},
        "payment": {"method": "cash"},
        "delivery_address_structured": {
            "route": "Rua das Flores",
            "street_number": "123",
            "city": "Londrina",
            "state_code": "PR",
            "formatted_address": "Rua das Flores 123",
            "latitude": -23.31,
            "longitude": -51.16,
        },
    }
    data.update(data_extra)
    order = Order.objects.create(
        ref=ref, channel_ref=channel_ref, session_key=f"S-{ref}", status=status,
        snapshot={"items": []}, total_q=1500, data=data,
    )
    OrderItem.objects.create(
        order=order, line_id="1", sku="SKU", name="Produto", qty=1,
        unit_price_q=1500, line_total_q=1500,
    )
    return order


def _detail(client, ref):
    return client.get(reverse("api-backstage-order-detail", args=[ref])).json()["order"]


# ── Projection ──────────────────────────────────────────────────────


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_detail_shows_courier_block_with_dispatch_available(client, operator, shop):
    order = _delivery_order()
    client.force_login(operator)
    block = _detail(client, order.ref)["courier"]
    assert block["can_quote"] is True
    assert block["can_dispatch"] is True
    assert block["can_cancel"] is False
    assert block["status"] == ""
    assert block["attempts_count"] == 0


def test_detail_courier_none_without_adapter_or_ride(client, operator, shop):
    order = _delivery_order()
    client.force_login(operator)
    assert _detail(client, order.ref)["courier"] is None


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_detail_courier_none_for_pickup(client, operator, shop):
    order = _delivery_order(ref="CRB-P", fulfillment_type="pickup")
    client.force_login(operator)
    assert _detail(client, order.ref)["courier"] is None


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_detail_active_ride_shows_driver_and_labels(client, operator, shop):
    order = _delivery_order()
    courier.request_dispatch(order, actor="test")
    from shopman.shop.handlers.courier_dispatch import CourierDispatchHandler

    directive = Directive.objects.get(topic=COURIER_DISPATCH)
    CourierDispatchHandler().handle(message=directive, ctx={})
    order.refresh_from_db()
    courier.apply_status(order, "A", source="poll")

    client.force_login(operator)
    block = _detail(client, order.ref)["courier"]
    assert block["status"] == "A"
    # A tela lê o estado da casa, não a letra (M1b-b2, #3117), e o nome do serviço vem pronto.
    assert block["ride_state"] == "assigned"
    assert isinstance(block["service_name"], str)
    assert block["status_label"] == "Entregador a caminho da loja"
    assert block["active"] is True
    assert block["driver"]["name"] == "Entregador Mock"
    assert block["tracking_url"].startswith("https://rastreio.mock/")
    assert block["estimate_display"].startswith("R$ 12,50")
    assert block["can_cancel"] is True
    assert block["can_dispatch"] is False


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_detail_carries_the_ride_progress_and_the_reading_gap(client, operator, shop):
    """A tela recebe a previsão em instantes e diz quando a TaOn parou de informar."""
    from shopman.shop.handlers.courier_dispatch import CourierDispatchHandler

    order = _delivery_order()
    courier.request_dispatch(order, actor="test")
    CourierDispatchHandler().handle(message=Directive.objects.get(topic=COURIER_DISPATCH), ctx={})
    order.refresh_from_db()
    ride = courier.get_block(order)["ride_ref"]
    courier_mock.set_status(ride, "A")
    courier_mock.set_progress(ride, {"pickup_eta_at": "2026-10-13T18:49:00+00:00", "trip_minutes": 9})
    courier.apply_snapshot(order, courier_mock.read_ride(ride), source="poll")

    client.force_login(operator)
    block = _detail(client, order.ref)["courier"]
    assert block["pickup_eta_at"] == "2026-10-13T18:49:00+00:00"
    assert block["delivery_eta_at"].startswith("2026-10-13T18:58:00")
    assert block["sync_since"] == ""

    courier_mock.set_progress(ride, {"arrived_pickup_at": "2026-10-13T18:50:00+00:00"})
    courier.apply_snapshot(order, courier_mock.read_ride(ride), source="poll")
    block = _detail(client, order.ref)["courier"]
    assert block["status_label"] == "Entregador na loja"

    from shopman.shop.adapters.courier_machine import CourierError

    order.refresh_from_db()
    courier.record_sync_failure(order, CourierError("[67] recusado", transient=False), ride_id=ride)
    assert _detail(client, order.ref)["courier"]["sync_since"]


def test_on_hold_is_not_at_the_shop():
    """S é "em espera" (termina outra entrega antes), não "na loja"."""
    from shopman.backstage.projections.order_queue import courier_state_label

    assert "loja" not in courier_state_label({"status": "S"})


def test_a_frase_vem_do_estado_e_a_nuance_do_servico():
    """O Gestor lê o ``RideState`` (M1b-b2, #3117); a letra só acrescenta o que o
    serviço sabe a mais ("Aguardando aceite"), e letra estranha não vira frase."""
    from shopman.backstage.projections.order_queue import courier_state_label

    assert courier_state_label({"status": "D"}) == "Procurando entregador"
    assert courier_state_label({"status": "G"}) == "Aguardando aceite"
    assert courier_state_label({"status": "A"}) == "Entregador a caminho da loja"
    assert courier_state_label({"status": "E"}) == "Saiu para entrega"
    assert courier_state_label({"status": "Z"}) == ""
    assert courier_state_label({}) == ""


# ── Ações ───────────────────────────────────────────────────────────


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_courier_dispatch_action_queues_directive(client, operator, shop):
    order = _delivery_order()
    client.force_login(operator)
    from shopman.shop.services.courier import dispatch_revision

    resp = client.post(reverse("api-backstage-order-courier-dispatch", args=[order.ref]),
        {"expected_actor_id": operator.pk, "base_revision": dispatch_revision(order)},
        content_type="application/json", HTTP_IDEMPOTENCY_KEY="dispatch-test")
    assert resp.status_code == 200
    assert Directive.objects.filter(topic=COURIER_DISPATCH, payload__order_ref=order.ref).exists()


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_courier_dispatch_blocked_for_wrong_status(client, operator, shop):
    # Desde o aceite a casa pode chamar; o pedido ainda não aceito, não.
    order = _delivery_order(status=Order.Status.NEW)
    client.force_login(operator)
    from shopman.shop.services.courier import dispatch_revision

    resp = client.post(reverse("api-backstage-order-courier-dispatch", args=[order.ref]),
        {"expected_actor_id": operator.pk, "base_revision": dispatch_revision(order)},
        content_type="application/json", HTTP_IDEMPOTENCY_KEY="dispatch-test")
    assert resp.status_code == 400
    assert "depois de aceitar o pedido" in resp.json()["detail"]


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
@pytest.mark.parametrize("status", [Order.Status.ACCEPTED, Order.Status.PREPARING])
def test_pdv_delivery_in_preparation_offers_call_and_mark_ready(client, operator, shop, status):
    """Caso do alpha (13/10): encomenda do PDV, entrega, em preparo.

    O Gestor oferece "Chamar entregador" (e o servidor aceita) e, no preparo,
    o "Marcar pronto" fica à vista: na entrega quem decide o pronto é o operador.
    """
    order = _delivery_order(ref=f"PDV-{status}", status=status, channel_ref="pdv")
    client.force_login(operator)
    detail = _detail(client, order.ref)
    assert detail["courier"]["can_dispatch"] is True
    dispatch = next(a for a in detail["actions"] if a["ref"] == "courier-dispatch")
    assert dispatch["enabled"] is True
    if status == Order.Status.PREPARING:
        advance = next(a for a in detail["actions"] if a["ref"] == "advance")
        assert advance["label"] == "Marcar pronto"
        assert advance["priority"] == "primary"

    from shopman.shop.services.courier import dispatch_revision

    resp = client.post(reverse("api-backstage-order-courier-dispatch", args=[order.ref]),
        {"expected_actor_id": operator.pk, "base_revision": dispatch_revision(order)},
        content_type="application/json", HTTP_IDEMPOTENCY_KEY=f"dispatch-{status}")
    assert resp.status_code == 200, resp.content
    assert Directive.objects.filter(topic=COURIER_DISPATCH, payload__order_ref=order.ref).exists()


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_courier_cancel_action(client, operator, shop):
    order = _delivery_order()
    courier.request_dispatch(order, actor="test")
    from shopman.shop.handlers.courier_dispatch import CourierDispatchHandler

    CourierDispatchHandler().handle(message=Directive.objects.get(topic=COURIER_DISPATCH), ctx={})
    order.refresh_from_db()

    client.force_login(operator)
    resp = client.post(reverse("api-backstage-order-courier-cancel", args=[order.ref]),
        {"expected_actor_id": operator.pk, "base_revision": courier.dispatch_revision(order)},
        content_type="application/json", HTTP_IDEMPOTENCY_KEY="cancel-test")
    assert resp.status_code == 200
    assert resp.json()["status"] == "queued"
    order.refresh_from_db()
    assert courier.has_active_ride(order)
    from shopman.shop.handlers.courier_cancel import CourierCancelHandler

    CourierCancelHandler().handle(message=Directive.objects.get(pk=resp.json()["directive_id"]), ctx={})
    order.refresh_from_db()
    assert not courier.has_active_ride(order)


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_courier_cancel_without_active_ride_fails(client, operator, shop):
    order = _delivery_order()
    client.force_login(operator)
    resp = client.post(reverse("api-backstage-order-courier-cancel", args=[order.ref]),
        {"expected_actor_id": operator.pk, "base_revision": courier.dispatch_revision(order)},
        content_type="application/json", HTTP_IDEMPOTENCY_KEY="cancel-test")
    assert resp.status_code == 400


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_courier_quote_action_returns_and_stores_estimate(client, operator, shop):
    order = _delivery_order()
    client.force_login(operator)
    resp = client.post(reverse("api-backstage-order-courier-quote", args=[order.ref]),
        {"expected_actor_id": operator.pk, "base_revision": courier.dispatch_revision(order)},
        content_type="application/json", HTTP_IDEMPOTENCY_KEY="quote-test")
    assert resp.status_code == 200
    quote = resp.json()["quote"]
    assert quote["value_q"] == 1250
    assert quote["value_display"] == "R$ 12,50"
    order.refresh_from_db()
    assert courier.get_block(order)["estimate"]["value_q"] == 1250


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_courier_quote_unavailable_without_coordinates(client, operator, shop):
    order = _delivery_order(delivery_address_structured={"city": "Londrina"})
    client.force_login(operator)
    resp = client.post(reverse("api-backstage-order-courier-quote", args=[order.ref]),
        {"expected_actor_id": operator.pk, "base_revision": courier.dispatch_revision(order)},
        content_type="application/json", HTTP_IDEMPOTENCY_KEY="quote-test")
    assert resp.status_code == 400


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_courier_actions_require_manage_orders(client, shop):
    order = _delivery_order()
    plain = User.objects.create_user("plain", password="pw", is_staff=True)
    client.force_login(plain)
    for name in ("courier-dispatch", "courier-cancel", "courier-quote"):
        resp = client.post(reverse(f"api-backstage-order-{name}", args=[order.ref]))
        assert resp.status_code == 403, name


# ── Card do board ───────────────────────────────────────────────────


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_board_card_carries_courier_badge(client, operator, shop):
    order = _delivery_order(
        courier={"provider": "machine", "ride_ref": "1", "status": "E"},
    )
    Order.objects.filter(pk=order.pk).update(status=Order.Status.DISPATCHED)
    client.force_login(operator)
    resp = client.get(reverse("api-backstage-orders"))
    cards = resp.json()["queue"]["expedition_delivery_transit"]
    assert cards[0]["courier_status_label"] == "Saiu para entrega"


# ── Entrega do marketplace: nunca Chamar/Cotar (falha fechado) ──────


def _ifood_order(ref, ifood_block):
    order = _delivery_order(ref=ref)
    data = dict(order.data)
    if ifood_block is not None:
        data["ifood"] = ifood_block
    Order.objects.filter(pk=order.pk).update(channel_ref="ifood", data=data)
    order.refresh_from_db()
    return order


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
@pytest.mark.parametrize("ifood_block", [{"delivered_by": "IFOOD"}, {"delivered_by": ""}, None],
    ids=["ifood", "nao-informado", "sem-bloco"])
def test_ifood_delivery_never_offers_or_accepts_courier(client, operator, shop, ifood_block):
    order = _ifood_order("CRB-IF-1", ifood_block)
    client.force_login(operator)
    detail = _detail(client, order.ref)
    assert detail["courier"] is None
    assert not {"courier-dispatch", "courier-quote"} & {a["ref"] for a in detail["actions"]}

    from shopman.shop.services.courier import dispatch_revision

    resp = client.post(reverse("api-backstage-order-courier-dispatch", args=[order.ref]),
        {"expected_actor_id": operator.pk, "base_revision": dispatch_revision(order)},
        content_type="application/json", HTTP_IDEMPOTENCY_KEY="dispatch-ifood")
    assert resp.status_code == 400
    assert "iFood" in resp.json()["detail"]
    assert courier.request_dispatch(order, actor="lifecycle.on_ready") is None
    assert not courier.can_quote(order)
    assert not Directive.objects.filter(topic=COURIER_DISPATCH).exists()
    assert not courier_mock.rides()


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_ifood_delivered_by_the_house_can_call_courier(client, operator, shop):
    order = _ifood_order("CRB-IF-M", {"delivered_by": "MERCHANT"})
    client.force_login(operator)
    assert _detail(client, order.ref)["courier"]["can_dispatch"] is True


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER, SHOPMAN_MACHINE={"company_name": "TaOn"})
def test_dispatch_action_asks_in_words_before_calling(client, operator, shop):
    order = _delivery_order(ref="NB-261013-A47")
    client.force_login(operator)
    action = next(a for a in _detail(client, order.ref)["actions"] if a["ref"] == "courier-dispatch")
    assert action["confirmation"] == {
        "required": True,
        "description": "Chamar um entregador da TaOn para o pedido A47? A corrida é cobrada da casa.",
    }


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_queued_dispatch_for_ifood_delivery_never_reaches_the_central(shop):
    """Tarefa já na fila quando a marca IFOOD chega: o worker não abre corrida."""
    from shopman.shop.handlers.courier_dispatch import CourierDispatchHandler

    order = _delivery_order(ref="CRB-IF-Q")
    task = courier.request_dispatch(order, actor="test")
    Order.objects.filter(pk=order.pk).update(channel_ref="ifood", data={**order.data, "ifood": {"delivered_by": "IFOOD"}})
    CourierDispatchHandler().handle(message=task, ctx={})
    task.refresh_from_db()
    assert task.payload["dispatch_attempt"]["state"] == "not_applied"
    assert not courier_mock.rides()


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_detail_says_the_ride_carries_the_old_charge(client, operator, shop):
    """P2-28: o pedido mudou depois da chamada; a tela mostra o que a corrida leva e o de agora."""
    from shopman.shop.handlers.courier_dispatch import CourierDispatchHandler
    from shopman.shop.services.order_helpers import merge_order_data

    order = _delivery_order(payment={"method": "cash", "collection": "on_delivery", "change_for_q": 2000})
    courier.request_dispatch(order, actor="test")
    CourierDispatchHandler().handle(message=Directive.objects.get(topic=COURIER_DISPATCH), ctx={})
    order.refresh_from_db()
    client.force_login(operator)
    assert _detail(client, order.ref)["courier"]["charge_outdated"] is None

    merge_order_data(order, {"payment": {"method": "credit", "collection": "on_delivery"}})
    block = _detail(client, order.ref)["courier"]
    assert block["charge_outdated"] == {
        "sent": "Cobrar R$ 15,00 em dinheiro · troco para R$ 20,00",
        "current": "Cobrar R$ 15,00 no cartão (maquininha)",
        "collected": False,
    }
    assert block["can_cancel"] is True


# ── Uma corrida para várias entregas ────────────────────────────────


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_board_offers_one_ride_for_ready_deliveries_and_calls_it(client, operator, shop):
    paid = {"method": "pix", "status": "captured"}
    first = _delivery_order(ref="CRB-R1", payment=paid)
    second = _delivery_order(ref="CRB-R2", payment=paid)
    client.force_login(operator)

    queue = client.get(reverse("api-backstage-orders")).json()["queue"]
    assert [row["ref"] for row in queue["ride_candidates"]] == ["CRB-R1", "CRB-R2"]

    # A fila entrega a ação pronta: quem a tela leu e a revisão de cada candidato.
    action = queue["ride_action"]
    assert action["ref"] == "courier-ride" and action["enabled"]
    assert set(action["payload_schema"]["base_revisions"]) == {"CRB-R1", "CRB-R2"}
    body = {**action["payload_schema"], "refs": ["CRB-R1", "CRB-R2"]}

    response = client.post(reverse("api-backstage-order-courier-ride"), body,
                           content_type="application/json", HTTP_IDEMPOTENCY_KEY="ride-1")
    assert response.status_code == 200, response.content
    task = Directive.objects.get(pk=response.json()["directive_id"])
    assert task.payload["order_refs"] == ["CRB-R1", "CRB-R2"]
    assert (response.json()["ride_number"], response.json()["ride_letter"]) == (1, "A")

    # A mesma corrida pedida de novo (outra chave, em outra ordem) já existe: é
    # feito, não recusa, e nenhuma segunda tarefa nasce.
    again = client.post(reverse("api-backstage-order-courier-ride"), {**body, "refs": [second.ref, first.ref]},
                        content_type="application/json", HTTP_IDEMPOTENCY_KEY="ride-2")
    assert again.status_code == 200, again.content
    assert again.json()["already_called"] is True
    assert again.json()["ride_letter"] == "A"
    assert Directive.objects.filter(topic=COURIER_DISPATCH).count() == 1


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_one_ride_refuses_the_order_with_the_card_machine_by_name(client, operator, shop):
    _delivery_order(ref="CRB-R1", payment={"method": "pix", "status": "captured"})
    _delivery_order(ref="CRB-R3", payment={"method": "credit", "collection": "on_delivery"})
    client.force_login(operator)
    revisions = {ref: courier.dispatch_revision(Order.objects.get(ref=ref)) for ref in ("CRB-R1", "CRB-R3")}
    response = client.post(reverse("api-backstage-order-courier-ride"),
                           {"refs": ["CRB-R1", "CRB-R3"], "base_revisions": revisions, "expected_actor_id": operator.pk},
                           content_type="application/json", HTTP_IDEMPOTENCY_KEY="ride-machine")
    assert response.status_code == 400
    assert response.json()["outcome"] == "not_applied"
    assert "maquininha" in response.json()["detail"]
    assert not Directive.objects.filter(topic=COURIER_DISPATCH).exists()


@pytest.mark.parametrize("ride_status", ["F", "C", "N"])
@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_ended_ride_keeps_local_status_without_expired_tracking(client, operator, shop, ride_status):
    order = _delivery_order(status=Order.Status.COMPLETED, courier={"provider": "machine", "ride_ref": 123, "status": ride_status, "tracking_url": "https://rastreio.mock/ended"})
    before = order.data.copy()
    client.force_login(operator)
    block = _detail(client, order.ref)["courier"]
    assert block["tracking_url"] == ""
    assert block["status_label"]
    order.refresh_from_db()
    assert order.data == before


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER, SHOPMAN_MACHINE={"company_name": "TaOn"})
def test_the_timeline_says_the_taon_joined_and_split_the_ride(client, operator, shop):
    order = _delivery_order(ref="CRB-N02")
    payload = {"ride_ref": "802562465", "grouped_into": "802562401"}
    order.emit_event(event_type="courier_ride_grouped", actor="courier:sync", payload=payload)
    order.emit_event(event_type="courier_ride_ungrouped", actor="courier:sync", payload=payload)
    client.force_login(operator)
    labels = {e["event_type"]: e["label"] for e in _detail(client, order.ref)["timeline"]}
    assert labels["courier_ride_grouped"] == "A TaOn juntou com outra corrida"
    assert labels["courier_ride_ungrouped"] == "A TaOn separou da outra corrida"

# ── Corrida juntada pela TaOn (#2497) ───────────────────────────────


def _dispatched(ref):
    from shopman.shop.handlers.courier_dispatch import CourierDispatchHandler

    order = _delivery_order(ref=ref)
    courier.request_dispatch(order, actor="test")
    directive = Directive.objects.get(topic=COURIER_DISPATCH, payload__order_ref=ref)
    CourierDispatchHandler().handle(message=directive, ctx={})
    order.refresh_from_db()
    return order


def _set_block(order, **changes):
    order.refresh_from_db()
    order.data = {**order.data, "courier": {**courier.get_block(order), **changes}}
    order.save(update_fields=["data"])


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_grouped_ride_says_with_which_order_it_rides(client, operator, shop):
    lead, joined = _dispatched("NB-261208-Z83"), _dispatched("NB-261208-N02")
    lead_ride = courier.get_block(lead)["ride_ref"]
    _set_block(joined, status="U", grouped_into=lead_ride)
    _set_block(lead, grouped_orders=[joined.ref])
    client.force_login(operator)

    block = _detail(client, joined.ref)["courier"]
    assert block["status_label"] == f"A {block['service_name']} juntou com a corrida do Z83"

    for order in (lead, joined):
        _set_block(order, status="E")
    assert _detail(client, joined.ref)["courier"]["status_label"] == "Saiu para entrega, junto com o Z83"
    assert _detail(client, lead.ref)["courier"]["status_label"] == "Saiu para entrega, junto com o N02"

    other = _dispatched("NB-261208-K11")
    _set_block(lead, grouped_orders=[joined.ref, other.ref])
    assert _detail(client, lead.ref)["courier"]["status_label"] == "Saiu para entrega, junto com o N02 e o K11"


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_grouped_into_a_ride_the_house_does_not_have(client, operator, shop):
    joined = _dispatched("NB-261208-N02")
    _set_block(joined, status="U", grouped_into="999999")
    client.force_login(operator)
    block = _detail(client, joined.ref)["courier"]
    assert block["status_label"] == f"A {block['service_name']} juntou com outra corrida"
    _set_block(joined, status="E")
    assert _detail(client, joined.ref)["courier"]["status_label"] == "Saiu para entrega, junto com outra corrida"


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_a_ride_nobody_joined_keeps_its_sentence(client, operator, shop):
    order = _dispatched("NB-261208-A01")
    _set_block(order, status="U")
    client.force_login(operator)
    assert _detail(client, order.ref)["courier"]["status_label"] == "Junto com outra corrida"
    _set_block(order, status="E")
    assert _detail(client, order.ref)["courier"]["status_label"] == "Saiu para entrega"


# ── Linha do tempo da corrida: uma linha por fato (#4561) ───────────


def _ride_of_two(client, operator):
    """D71 e T95 em preparo, numa corrida só, do jeito do teste real de 08/12.

    A cotação da rota fica só no D71 (o que abriu a corrida); o T95 tinha a
    cotação sozinha dele. A letra G chega pela leitura, A, E e F pelo aviso, e a
    coleta sobe os dois pedidos de Em preparo até a saída. O valor final chega
    só no aviso do D71.
    """
    from shopman.shop.handlers.courier_dispatch import CourierDispatchHandler

    paid = {"method": "pix", "status": "captured"}
    d71 = _delivery_order(ref="PDV-261208-D71", status=Order.Status.PREPARING, payment=paid)
    t95 = _delivery_order(ref="PDV-261208-T95", status=Order.Status.PREPARING, payment=paid)
    courier.store_estimate(t95, {"value_q": 700, "minutes": 3, "km": 1.2, "with_return": False},
                           expected_revision=courier.dispatch_revision(t95))
    courier.request_group_dispatch([d71, t95], actor=f"gestor:{operator.username}")
    CourierDispatchHandler().handle(message=Directive.objects.get(topic=COURIER_DISPATCH), ctx={})
    for letter, source in (("G", "poll"), ("A", "webhook"), ("E", "webhook"), ("F", "webhook")):
        for order in (d71, t95):
            order.refresh_from_db()
            details = {"final_value_q": 970} if letter == "F" and order is d71 else None
            courier.apply_status(order, letter, source=source, details=details)
    client.force_login(operator)
    return d71, t95


def _lines(client, ref):
    return [(e["event_type"], e["label"], e["actor"], e["detail"]) for e in _detail(client, ref)["timeline"]]


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER, SHOPMAN_MACHINE={"company_name": "TaOn"})
def test_a_corrida_da_taon_conta_cada_fato_uma_vez_na_ordem(client, operator, shop):
    d71, t95 = _ride_of_two(client, operator)
    for order in (d71, t95):
        assert _lines(client, order.ref) == [
            ("courier_ride_opened", "Corrida aberta na TaOn", operator.username, ""),
            ("courier_status", "TaOn: Procurando entregador", "", ""),
            ("courier_status", "TaOn: Entregador a caminho da loja", "", ""),
            ("status_changed", "Saiu para entrega", "TaOn", "Coletado antes de ser marcado pronto"),
            ("status_changed", "Entregue", "TaOn", ""),
        ]


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER, SHOPMAN_MACHINE={"company_name": "TaOn"})
def test_a_chamada_que_abriu_a_corrida_e_uma_linha_so(client, operator, shop):
    d71, _t95 = _ride_of_two(client, operator)
    kinds = [kind for kind, *_ in _lines(client, d71.ref)]
    assert kinds.count("courier_ride_opened") == 1
    assert "courier_dispatch_requested" not in kinds
    # A chamada que não abriu corrida segue como fato próprio.
    waiting = _delivery_order(ref="PDV-261208-W01")
    courier.request_dispatch(waiting, actor=f"gestor:{operator.username}")
    assert [label for _, label, *_ in _lines(client, waiting.ref)] == ["Entregador da TaOn chamado"]


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER, SHOPMAN_MACHINE={"company_name": "TaOn"})
def test_a_letra_da_taon_e_o_status_que_ela_causa_sao_uma_linha(client, operator, shop):
    d71, _t95 = _ride_of_two(client, operator)
    labels = [label for _, label, *_ in _lines(client, d71.ref)]
    assert "TaOn: Saiu para entrega" not in labels and "TaOn: Entregue" not in labels
    assert labels.count("Saiu para entrega") == 1 and labels.count("Entregue") == 1


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER, SHOPMAN_MACHINE={"company_name": "TaOn"})
def test_o_pronto_da_coleta_nao_vem_depois_da_saida(client, operator, shop):
    d71, _t95 = _ride_of_two(client, operator)
    labels = [label for _, label, *_ in _lines(client, d71.ref)]
    assert "Pronto" not in labels
    assert labels.index("Saiu para entrega") < labels.index("Entregue")


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER, SHOPMAN_MACHINE={"company_name": "TaOn"})
def test_a_fonte_tecnica_da_letra_nao_vai_para_a_tela(client, operator, shop):
    d71, _t95 = _ride_of_two(client, operator)
    lone = _dispatched("PDV-261208-Z83")
    courier.apply_status(lone, "G", source="poll")
    for ref in (d71.ref, lone.ref):
        text = " ".join(" ".join(line[1:]) for line in _lines(client, ref)).lower()
        assert "webhook" not in text and "poll" not in text


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER, SHOPMAN_MACHINE={"company_name": "TaOn"})
def test_toda_parada_mostra_o_mesmo_resumo_da_corrida_inteira(client, operator, shop):
    d71, t95 = _ride_of_two(client, operator)
    blocks = [_detail(client, order.ref)["courier"] for order in (d71, t95)]
    assert blocks[0]["estimate_display"] == blocks[1]["estimate_display"] == "R$ 16,50 · 24 min · 5,7 km · corrida inteira"
    assert blocks[0]["final_value_display"] == blocks[1]["final_value_display"] == "R$ 9,70 · corrida inteira"
    # Sem a cotação da rota em nenhuma parada, a cotação sozinha do T95 não vale.
    _set_block(d71, estimate={"value_q": 1250, "minutes": 18, "km": 4.2})
    assert _detail(client, t95.ref)["courier"]["estimate_display"] == ""


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER, SHOPMAN_MACHINE={"company_name": "TaOn"})
def test_duas_cotacoes_da_rota_toda_parada_mostra_a_da_primeira(client, operator, shop):
    d71, t95 = _ride_of_two(client, operator)
    stops = courier.get_block(d71)["ride_orders"]
    # O T95 guarda a cotação da rota de uma corrida anterior, com as mesmas paradas.
    _set_block(t95, estimate={"value_q": 970, "minutes": 9, "km": 2.6, "stops": list(reversed(stops))})
    first = Order.objects.get(ref=stops[0])
    expected = courier.get_block(first)["estimate"]
    shown = {_detail(client, order.ref)["courier"]["estimate_display"] for order in (d71, t95)}
    from shopman.backstage.projections.order_queue import courier_estimate_display

    assert shown == {courier_estimate_display(expected) + " · corrida inteira"}


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER, SHOPMAN_MACHINE={"company_name": "TaOn"})
def test_o_pronto_da_casa_fica_e_a_saida_nao_ganha_o_detalhe_da_coleta(client, operator, shop):
    order = _dispatched("PDV-261208-R01")
    order.emit_event(event_type="status_changed", actor=f"gestor:{operator.username}",
                     payload={"old_status": "preparing", "new_status": "ready"})
    courier.apply_status(order, "E", source="webhook")
    client.force_login(operator)
    lines = [(label, actor, detail) for kind, label, actor, detail in _lines(client, order.ref)
             if kind == "status_changed"]
    assert lines == [("Pronto", operator.username, ""), ("Saiu para entrega", "TaOn", "")]


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER, SHOPMAN_MACHINE={"company_name": "TaOn"})
def test_a_letra_sem_o_status_do_pedido_segue_na_linha_da_taon(client, operator, shop):
    order = _delivery_order(ref="PDV-261208-L01")
    for letter in ("E", "F"):
        order.emit_event(event_type="courier_status", actor="webhook", payload={"status": letter, "ride_ref": "1"})
    client.force_login(operator)
    assert [label for _, label, *_ in _lines(client, order.ref)] == ["TaOn: Saiu para entrega", "TaOn: Entregue"]


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_a_corrida_de_uma_parada_mostra_o_valor_sem_sufixo(client, operator, shop):
    order = _dispatched("PDV-261208-S01")
    _set_block(order, final_value_q=1234, estimate={"value_q": 1250, "minutes": 18, "km": 4.2})
    client.force_login(operator)
    block = _detail(client, order.ref)["courier"]
    assert (block["estimate_display"], block["final_value_display"]) == ("R$ 12,50 · 18 min · 4,2 km", "R$ 12,34")


def _emit(order, *events):
    for event_type, actor, payload in events:
        order.emit_event(event_type=event_type, actor=actor, payload=payload)


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER, SHOPMAN_MACHINE={"company_name": "TaOn"})
def test_a_chamada_sem_resposta_fica_e_so_a_que_abriu_vira_a_corrida(client, operator, shop):
    order = _delivery_order(ref="PDV-261208-C01")
    who = f"gestor:{operator.username}"
    _emit(order, ("courier_dispatch_requested", who, {}), ("courier_dispatch_released", who, {}),
          ("courier_dispatch_requested", who, {}), ("courier_ride_opened", who, {"ride_ref": "9"}))
    client.force_login(operator)
    assert [kind for kind, *_ in _lines(client, order.ref)] == [
        "courier_dispatch_requested", "courier_dispatch_released", "courier_ride_opened"]


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER, SHOPMAN_MACHINE={"company_name": "TaOn"})
def test_a_letra_de_uma_corrida_antiga_nao_some_no_status_da_nova(client, operator, shop):
    order = _delivery_order(ref="PDV-261208-C02")
    _emit(order, ("courier_status", "webhook", {"status": "E", "ride_ref": "1"}),
          ("courier_status", "webhook", {"status": "N", "ride_ref": "1"}),
          ("courier_status", "webhook", {"status": "E", "ride_ref": "2"}),
          ("status_changed", "courier:machine", {"old_status": "ready", "new_status": "dispatched"}))
    client.force_login(operator)
    assert [label for _, label, *_ in _lines(client, order.ref)][0] == "TaOn: Saiu para entrega"
    assert [label for _, label, *_ in _lines(client, order.ref)].count("TaOn: Saiu para entrega") == 1


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER, SHOPMAN_MACHINE={"company_name": "TaOn"})
def test_a_saida_dada_pela_casa_antes_da_coleta_fica_ao_lado_da_letra(client, operator, shop):
    order = _delivery_order(ref="PDV-261208-C03")
    _emit(order, ("status_changed", f"gestor:{operator.username}", {"old_status": "ready", "new_status": "dispatched"}),
          ("courier_status", "webhook", {"status": "E", "ride_ref": "1"}))
    client.force_login(operator)
    assert [(label, actor) for _, label, actor, _ in _lines(client, order.ref)] == [
        ("Saiu para entrega", operator.username), ("TaOn: Saiu para entrega", "")]


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER, SHOPMAN_MACHINE={"company_name": "TaOn"})
def test_a_saida_dada_pela_casa_depois_da_coleta_fica_ao_lado_da_letra(client, operator, shop):
    order = _delivery_order(ref="PDV-261208-C06")
    _emit(order, ("courier_status", "webhook", {"status": "E", "ride_ref": "1"}),
          ("status_changed", f"gestor:{operator.username}", {"old_status": "ready", "new_status": "dispatched"}))
    client.force_login(operator)
    assert [(label, actor) for _, label, actor, _ in _lines(client, order.ref)] == [
        ("TaOn: Saiu para entrega", ""), ("Saiu para entrega", operator.username)]


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER, SHOPMAN_MACHINE={"company_name": "TaOn"})
def test_a_coleta_que_so_anda_depois_do_fim_conta_as_duas_letras_uma_vez(client, operator, shop):
    order = _delivery_order(ref="PDV-261208-C07")
    _emit(order, ("courier_status", "webhook", {"status": "E", "ride_ref": "1"}),
          ("courier_status", "webhook", {"status": "F", "ride_ref": "1"}),
          ("status_changed", "courier:machine", {"old_status": "ready", "new_status": "dispatched"}),
          ("status_changed", "courier:machine", {"old_status": "dispatched", "new_status": "delivered"}))
    client.force_login(operator)
    assert [label for _, label, *_ in _lines(client, order.ref)] == ["Saiu para entrega", "Entregue"]


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER, SHOPMAN_MACHINE={"company_name": "TaOn"})
def test_a_letra_antiga_nao_some_quando_outra_corrida_comeca(client, operator, shop):
    order = _delivery_order(ref="PDV-261208-C09")
    # A corrida nova abre (ou manda a primeira letra) sem a antiga ter dito N ou C.
    _emit(order, ("courier_status", "webhook", {"status": "E", "ride_ref": "1"}),
          ("courier_ride_opened", "gestor:x", {"ride_ref": "2"}),
          ("status_changed", "courier:machine", {"old_status": "ready", "new_status": "dispatched"}))
    other = _delivery_order(ref="PDV-261208-C10")
    _emit(other, ("courier_status", "webhook", {"status": "E", "ride_ref": "1"}),
          ("courier_status", "webhook", {"status": "A", "ride_ref": "2"}),
          ("status_changed", "courier:machine", {"old_status": "ready", "new_status": "dispatched"}))
    client.force_login(operator)
    for ref in (order.ref, other.ref):
        assert "TaOn: Saiu para entrega" in [label for _, label, *_ in _lines(client, ref)]


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER, SHOPMAN_MACHINE={"company_name": "TaOn"})
def test_cada_status_esconde_so_a_ultima_letra(client, operator, shop):
    order = _delivery_order(ref="PDV-261208-C08")
    _emit(order, ("courier_status", "webhook", {"status": "E", "ride_ref": "1"}),
          ("courier_status", "poll", {"status": "E", "ride_ref": "1"}),
          ("status_changed", "courier:machine", {"old_status": "ready", "new_status": "dispatched"}))
    client.force_login(operator)
    assert [label for _, label, *_ in _lines(client, order.ref)] == ["TaOn: Saiu para entrega", "Saiu para entrega"]


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER, SHOPMAN_MACHINE={"company_name": "TaOn"})
def test_cotacao_de_outra_rota_e_parada_de_outra_corrida_nao_valem(client, operator, shop):
    d71, t95 = _ride_of_two(client, operator)
    stops = courier.get_block(d71)["ride_orders"]
    first, second = (Order.objects.get(ref=ref) for ref in stops)
    # A cotação da primeira parada é de outra rota: não vale como a da corrida.
    _set_block(first, estimate={"value_q": 1250, "minutes": 18, "km": 4.2, "stops": [first.ref, "PDV-OUTRO"]})
    _set_block(second, estimate={"value_q": 900, "minutes": 9, "km": 2.6, "stops": list(stops)})
    assert _detail(client, first.ref)["courier"]["estimate_display"] == "R$ 9,00 · 9 min · 2,6 km · corrida inteira"
    # A segunda parada já está noutra corrida: o valor dela não é desta.
    _set_block(first, final_value_q=None)
    _set_block(second, ride_ref="OUTRA", final_value_q=1234)
    assert _detail(client, first.ref)["courier"]["final_value_display"] == ""


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER, SHOPMAN_MACHINE={"company_name": "TaOn"})
def test_o_valor_final_zero_da_primeira_parada_vale(client, operator, shop):
    d71, _t95 = _ride_of_two(client, operator)
    stops = courier.get_block(d71)["ride_orders"]
    _set_block(Order.objects.get(ref=stops[0]), final_value_q=0)
    _set_block(Order.objects.get(ref=stops[1]), final_value_q=1234)
    assert {_detail(client, ref)["courier"]["final_value_display"] for ref in stops} == {"R$ 0,00 · corrida inteira"}


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER, SHOPMAN_MACHINE={"company_name": "TaOn"})
def test_o_degrau_da_coleta_interrompido_pela_casa_fica_como_esta(client, operator, shop):
    order = _delivery_order(ref="PDV-261208-C04")
    _emit(order, ("status_changed", "courier:machine", {"old_status": "accepted", "new_status": "preparing"}),
          ("status_changed", f"gestor:{operator.username}", {"old_status": "preparing", "new_status": "ready"}),
          ("status_changed", "courier:machine", {"old_status": "ready", "new_status": "dispatched"}))
    client.force_login(operator)
    assert [(label, detail) for _, label, _, detail in _lines(client, order.ref)] == [
        ("Em preparo", ""), ("Pronto", ""), ("Saiu para entrega", "")]


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER, SHOPMAN_MACHINE={"company_name": "TaOn"})
def test_o_status_sem_new_status_nao_interrompe_os_degraus(client, operator, shop):
    order = _delivery_order(ref="PDV-261208-C05")
    _emit(order, ("status_changed", "courier:machine", {"old_status": "preparing", "new_status": "ready"}),
          ("status_change", "importado", {}),
          ("status_changed", "courier:machine", {"old_status": "ready", "new_status": "dispatched"}))
    client.force_login(operator)
    labels = [(label, detail) for kind, label, _, detail in _lines(client, order.ref) if kind == "status_changed"]
    assert labels == [("Saiu para entrega", "Coletado antes de ser marcado pronto")]


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER, SHOPMAN_MACHINE={"company_name": "TaOn"})
def test_o_resumo_da_corrida_e_o_mesmo_nos_dois_casos_extremos(client, operator, shop):
    d71, t95 = _ride_of_two(client, operator)
    stops = courier.get_block(d71)["ride_orders"]
    # Valores finais diferentes nas paradas: vale o da primeira, nas duas.
    first, second = (Order.objects.get(ref=ref) for ref in stops)
    _set_block(first, final_value_q=970)
    _set_block(second, final_value_q=1234)
    assert {_detail(client, ref)["courier"]["final_value_display"] for ref in stops} == {"R$ 9,70 · corrida inteira"}
    # Só cotações sozinhas: nenhuma parada mostra custo.
    for order in (d71, t95):
        _set_block(order, estimate={"value_q": 1250, "minutes": 18, "km": 4.2})
    assert {_detail(client, ref)["courier"]["estimate_display"] for ref in stops} == {""}
