"""Faltou estoque no envio: a recusa traz a folha de alternativas pronta (#2687).

Até aqui a recusa ``insufficient_supply`` do ``POST /api/v1/checkout/`` dizia só
o item e a tela mandava a cliente à sacola. A folha de alternativas, que a
sacola abre no 409, precisa do teto da linha, dos substitutos e de saber se dá
para pedir o aviso de volta. A recusa do envio agora traz esse mesmo corpo em
``stock_issue``, lido da linha recusada sem mexer em reserva nenhuma, e o
checkout abre a folha sem sair da tela.

O caso de verdade: a reserva da sacola venceu, outra cliente levou parte do pão,
e a primeira tenta enviar.
"""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal

import pytest
from django.test import Client
from django.utils import timezone

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("service_hours_clock")]

SKU = "TABAT"


def _world(*, on_shelf: str = "5"):
    from shopman.offerman.models import Listing, ListingItem, Product
    from shopman.stockman import stock
    from shopman.stockman.models import Position, PositionKind

    from shopman.shop.models import Channel, Shop

    Shop.objects.create(name="Casa", brand_name="Casa", short_name="Casa", phone="554333231997")
    Channel.objects.create(ref="web", name="Loja online", is_active=True)
    listing = Listing.objects.create(ref="web", name="Web", is_active=True, priority=10)
    product = Product.objects.create(
        sku=SKU, name="Tabatière", base_price_q=600, is_published=True, is_sellable=True,
    )
    ListingItem.objects.create(listing=listing, product=product, price_q=600, is_published=True, is_sellable=True)
    position, _ = Position.objects.get_or_create(
        ref="loja", defaults={"name": "Loja", "kind": PositionKind.PHYSICAL, "is_saleable": True},
    )
    stock.receive(
        quantity=Decimal(on_shelf), sku=SKU, position=position, target_date=None,
        reason="pronta-entrega (teste das alternativas no checkout)",
    )
    return product


def _set_qty(client, qty, sku=SKU):
    resp = client.put(f"/api/v1/cart/skus/{sku}/", data=json.dumps({"qty": qty}), content_type="application/json")
    assert resp.status_code in (200, 201), resp.content[:400]
    return resp


def _session_key(client) -> str:
    return client.session["cart_session_key"]


def _holds(client):
    from shopman.stockman.models import Hold

    return Hold.objects.filter(metadata__reference=_session_key(client))


def _lapse(client):
    """A reserva da sacola vence e a varredura a solta."""
    from shopman.stockman.services.holds import StockHolds

    _holds(client).filter(expires_at__isnull=False).update(expires_at=timezone.now() - timedelta(minutes=5))
    assert StockHolds.release_expired() >= 1


def _another_customer_takes(qty):
    _set_qty(Client(), qty)


def _shortage(client):
    from shopman.shop.services.cart import line_shortage

    return line_shortage(session_key=_session_key(client), channel_ref="web", sku=SKU)


def _line(client) -> dict:
    body = client.get("/api/v1/storefront/cart/").json()
    [line] = (body.get("cart") or body)["items"]
    return line


# ── a leitura da linha recusada ─────────────────────────────────────────


class TestLineShortage:
    def test_says_how_many_are_left_for_the_line(self):
        _world(on_shelf="5")
        client = Client()
        _set_qty(client, 4)
        _lapse(client)
        _another_customer_takes(3)

        shortage = _shortage(client)

        assert shortage.sku == SKU
        assert shortage.requested_qty == 4
        assert shortage.available_qty == 2
        assert shortage.line_qty is None
        assert shortage.line_id == _line(client)["line_id"]
        assert shortage.error_code == "insufficient_supply"
        assert shortage.is_paused is False

    def test_nothing_left_offers_no_quantity(self):
        _world(on_shelf="4")
        client = Client()
        _set_qty(client, 4)
        _lapse(client)
        _another_customer_takes(4)

        assert _shortage(client).available_qty == 0

    def test_the_live_reservation_of_the_bag_counts(self):
        # A reserva viva é da própria cliente: sem contá-la, o teto seria só o
        # livre (1) e a folha mandaria encolher uma linha que cabe inteira.
        _world(on_shelf="5")
        client = Client()
        _set_qty(client, 4)

        assert _shortage(client).available_qty == 4

    def test_only_reads(self):
        _world(on_shelf="5")
        client = Client()
        _set_qty(client, 4)
        _lapse(client)
        _another_customer_takes(3)
        holds_before = sorted(_holds(client).values_list("pk", "status"))
        line_before = _line(client)

        _shortage(client)

        assert sorted(_holds(client).values_list("pk", "status")) == holds_before
        assert _line(client)["qty"] == line_before["qty"]

    def test_passes_the_missing_quantity_and_the_bag_date_to_the_substitutes(self, monkeypatch):
        from shopman.shop.services import substitutes

        calls = []
        offer = [{"sku": "CROIS", "name": "Croissant", "price_q": 800, "available_qty": 9, "can_order": True}]

        def fake_find(sku, **kwargs):
            calls.append((sku, kwargs))
            return offer

        monkeypatch.setattr(substitutes, "find", fake_find)
        _world(on_shelf="5")
        client = Client()
        _set_qty(client, 4)
        _lapse(client)
        _another_customer_takes(3)

        shortage = _shortage(client)

        assert shortage.substitutes == offer
        [(sku, kwargs)] = calls
        assert sku == SKU
        assert kwargs["qty"] == Decimal("4")
        assert kwargs["channel"] == "web"
        assert "target_date" in kwargs

    def test_no_line_no_shortage(self):
        _world(on_shelf="5")
        client = Client()
        _set_qty(client, 1, sku=SKU)
        from shopman.shop.services.cart import line_shortage

        assert line_shortage(session_key=_session_key(client), channel_ref="web", sku="OUTRO") is None
        assert line_shortage(session_key="sem-sacola", channel_ref="web", sku=SKU) is None


# ── a recusa do envio, ponta a ponta ────────────────────────────────────


def _checkout(client):
    from shopman.storefront.tests._checkout_baseline import with_baseline
    from shopman.storefront.tests._pickup_today import today_pickup_slot

    payload = with_baseline(client, {
        "name": "Ana", "phone": "+5543999990001",
        "fulfillment_type": "pickup",
        "delivery_date": timezone.localdate().isoformat(),
        "delivery_time_slot": today_pickup_slot(),
        "payment_method": "cash",
    })
    return client.post("/api/v1/checkout/", data=payload, content_type="application/json")


def _customer_client():
    from shopman.guestman.models import Customer

    from shopman.storefront.tests.security.conftest import login_as_customer

    client = Client()
    login_as_customer(client, Customer.objects.create(ref="CUST-ANA", first_name="Ana", phone="+5543999990001"))
    return client


class TestCheckoutRefusalCarriesTheSheet:
    def test_the_refusal_brings_what_the_bag_409_brings(self):
        _world(on_shelf="5")
        client = _customer_client()
        _set_qty(client, 4)
        line_id = _line(client)["line_id"]
        _lapse(client)
        _another_customer_takes(3)

        resp = _checkout(client)

        assert resp.status_code == 400, resp.content[:600]
        body = resp.json()
        assert body["error_code"] == "insufficient_supply"
        assert body["context"]["sku"] == SKU
        issue = body["stock_issue"]
        assert issue["sku"] == SKU
        assert issue["name"] == "Tabatière"
        assert issue["requested_qty"] == 4
        assert issue["available_qty"] == 2
        assert issue["line_qty"] is None
        assert issue["line_id"] == line_id
        assert issue["is_notifiable"] is True
        assert issue["shortage_title"]
        # A frase que leva à lista já vem com o nome do item (#2907).
        assert issue["substitutes_intro"] == "Que tal um destes no lugar de Tabatière?"
        assert isinstance(issue["substitutes"], list)
        refs = [action["ref"] for action in issue["actions"]]
        assert "set_available_qty" in refs
        assert "notify_when_available" in refs

    def test_the_bag_is_left_as_she_left_it(self):
        _world(on_shelf="5")
        client = _customer_client()
        _set_qty(client, 4)
        _lapse(client)
        _another_customer_takes(3)

        _checkout(client)

        assert _line(client)["qty"] == 4

    def test_nothing_left_still_brings_the_way_back(self):
        _world(on_shelf="4")
        client = _customer_client()
        _set_qty(client, 4)
        _lapse(client)
        _another_customer_takes(4)

        issue = _checkout(client).json()["stock_issue"]

        assert issue["available_qty"] == 0
        assert issue["is_notifiable"] is True
        refs = [action["ref"] for action in issue["actions"]]
        assert "set_available_qty" not in refs
        assert "notify_when_available" in refs


# ── a recusa acima do plano da data oferece a próxima data (#3686) ───────


PLANNED = "CROISP"
OTHER = "BRIOP"


def _planned_world():
    from shopman.offerman.models import AvailabilityPolicy, Listing, ListingItem, Product
    from shopman.stockman.models import Position, PositionKind

    from shopman.shop.models import Channel, Shop

    Shop.objects.create(name="Casa", brand_name="Casa", short_name="Casa", phone="554333231997")
    Channel.objects.create(ref="web", name="Loja online", is_active=True)
    listing = Listing.objects.create(ref="web", name="Web", is_active=True, priority=10)
    for sku, name in ((PLANNED, "Croissant"), (OTHER, "Brioche")):
        product = Product.objects.create(
            sku=sku, name=name, base_price_q=900, is_published=True, is_sellable=True,
            availability_policy=AvailabilityPolicy.PLANNED_OK, shelf_life_days=0,
        )
        ListingItem.objects.create(listing=listing, product=product, price_q=900, is_published=True, is_sellable=True)
    position, _ = Position.objects.get_or_create(
        ref="producao", defaults={"name": "Produção", "kind": PositionKind.PHYSICAL, "is_saleable": True},
    )
    return position


def _day(offset):
    return timezone.localdate() + timedelta(days=offset)


def _plan(position, sku, offset, qty):
    from shopman.stockman import stock
    from shopman.stockman.models import Move

    stock.receive(Decimal(qty), sku, position, target_date=_day(offset), reason="lote planejado (teste)", kind=Move.Kind.MAKE)


def _planned_bag(lines, *, offset=2, extra=()):
    from shopman.orderman.models import Session

    data = {"delivery_date": _day(offset).isoformat()} if offset is not None else {}
    Session.objects.create(
        session_key="ENCOMENDA", channel_ref="web", state="open", rev=1, data=data,
        items=[
            {"line_id": f"L{n}-{sku}", "sku": sku, "name": sku, "qty": qty, "unit_price_q": 900}
            for n, (sku, qty) in enumerate(lines)
        ] + list(extra),
    )


def _planned_shortage(sku=PLANNED):
    from shopman.shop.services.cart import line_shortage

    return line_shortage(session_key="ENCOMENDA", channel_ref="web", sku=sku)


class TestNextDayOffer:
    def test_offers_the_next_day_where_the_bag_fits(self):
        position = _planned_world()
        _plan(position, PLANNED, 2, "42")
        _plan(position, PLANNED, 4, "80")
        _planned_bag([(PLANNED, 60)])

        shortage = _planned_shortage()

        assert shortage.cart_date == _day(2)
        assert shortage.next_date == _day(4)

    def test_no_day_that_fits_offers_none(self):
        position = _planned_world()
        _plan(position, PLANNED, 2, "42")
        _planned_bag([(PLANNED, 60)])

        shortage = _planned_shortage()

        assert shortage.cart_date == _day(2)
        assert shortage.next_date is None

    def test_the_whole_bag_has_to_fit(self):
        position = _planned_world()
        _plan(position, PLANNED, 2, "42")
        _plan(position, PLANNED, 4, "80")
        _plan(position, PLANNED, 5, "80")
        _plan(position, OTHER, 2, "10")
        _plan(position, OTHER, 5, "10")
        _planned_bag([(PLANNED, 60), (OTHER, 5)])

        assert _planned_shortage().next_date == _day(5)

    def test_a_bag_without_a_date_offers_no_day(self):
        position = _planned_world()
        _plan(position, PLANNED, 0, "42")
        _plan(position, PLANNED, 4, "80")
        _planned_bag([(PLANNED, 60)], offset=None)

        shortage = _planned_shortage()

        assert shortage.cart_date is None
        assert shortage.next_date is None

    def test_two_lines_of_the_same_item_count_together(self):
        position = _planned_world()
        _plan(position, PLANNED, 2, "42")
        _plan(position, PLANNED, 4, "61")
        _plan(position, PLANNED, 5, "80")
        _planned_bag([(PLANNED, 2), (PLANNED, 60)])

        assert _planned_shortage().next_date == _day(5)

    def test_a_lot_line_never_changes_day(self):
        position = _planned_world()
        _plan(position, PLANNED, 2, "42")
        _plan(position, PLANNED, 4, "80")
        lot_line = {
            "line_id": "L-LOTE", "sku": OTHER, "name": OTHER, "qty": 1, "unit_price_q": 450,
            "meta": {"_disc": {"type": "lot_discount"}},
        }
        _planned_bag([(PLANNED, 60)], extra=[lot_line])

        assert _planned_shortage().next_date is None

    def test_the_delivery_fee_is_not_an_item(self):
        position = _planned_world()
        _plan(position, PLANNED, 2, "42")
        _plan(position, PLANNED, 4, "80")
        fees = [
            {"line_id": "L-FEE", "sku": "__DELIVERY_FEE__", "name": "Entrega", "qty": 1, "unit_price_q": 800},
            {"line_id": "L-FEE2", "sku": "TAXA", "name": "Entrega", "qty": 1, "unit_price_q": 800,
             "meta": {"type": "delivery_fee"}},
        ]
        _planned_bag([(PLANNED, 60)], extra=fees)

        assert _planned_shortage().next_date == _day(4)

    def test_a_day_past_the_house_limit_is_not_offered(self):
        from shopman.shop.services.preorder_dates import max_preorder_days

        position = _planned_world()
        _plan(position, PLANNED, 2, "42")
        _plan(position, PLANNED, max_preorder_days() + 1, "80")
        _planned_bag([(PLANNED, 60)])

        assert _planned_shortage().next_date is None

    def test_a_closed_day_is_skipped(self):
        from shopman.shop.models import Shop

        position = _planned_world()
        _plan(position, PLANNED, 2, "42")
        _plan(position, PLANNED, 4, "80")
        _plan(position, PLANNED, 5, "80")
        shop = Shop.load()
        shop.defaults = {**(shop.defaults or {}), "closed_dates": [{"date": _day(4).isoformat(), "label": "Folga"}]}
        shop.save()
        _planned_bag([(PLANNED, 60)])

        assert _planned_shortage().next_date == _day(5)

    def test_a_day_inside_the_lead_time_of_an_item_is_skipped(self):
        from shopman.offerman.models import AvailabilityPolicy, Listing, ListingItem, Product

        position = _planned_world()
        _plan(position, PLANNED, 2, "42")
        _plan(position, PLANNED, 3, "80")
        _plan(position, PLANNED, 7, "80")
        cake = Product.objects.create(
            sku="BOLOP", name="Bolo", base_price_q=9000, is_published=True, is_sellable=True,
            availability_policy=AvailabilityPolicy.DEMAND_OK, metadata={"lead_time_hours": 96},
        )
        ListingItem.objects.create(listing=Listing.objects.get(ref="web"), product=cake, price_q=9000, is_published=True, is_sellable=True)
        _planned_bag([(PLANNED, 60), ("BOLOP", 1)])

        assert _planned_shortage().next_date == _day(7)

    def test_a_bag_with_a_combo_offers_no_day(self):
        from shopman.offerman.models import Product, ProductComponent

        position = _planned_world()
        _plan(position, PLANNED, 2, "42")
        _plan(position, PLANNED, 4, "80")
        _plan(position, OTHER, 4, "10")
        combo = Product.objects.create(sku="COMBOP", name="Combo", base_price_q=1500, is_published=True, is_sellable=True)
        ProductComponent.objects.create(parent=combo, component=Product.objects.get(sku=OTHER), qty=Decimal("1"))
        _planned_bag([(PLANNED, 60), ("COMBOP", 1)])

        assert _planned_shortage().next_date is None

    def test_reading_the_next_day_holds_nothing(self):
        from shopman.stockman.models import Hold

        from shopman.shop.services import availability

        position = _planned_world()
        _plan(position, PLANNED, 2, "42")
        _plan(position, PLANNED, 4, "80")
        _planned_bag([(PLANNED, 60)])
        assert availability.reserve(
            PLANNED, Decimal("42"), session_key="ENCOMENDA", channel_ref="web", target_date=_day(2),
        )["ok"]
        before = sorted(Hold.objects.values_list("pk", "status", "quantity"))

        assert _planned_shortage().next_date == _day(4)
        assert sorted(Hold.objects.values_list("pk", "status", "quantity")) == before

    def test_the_sheet_says_both_days_and_moves_the_bag(self):
        from shopman.shop.projections.ready_promise import day_label_for
        from shopman.storefront.api.surface import _stock_error_payload

        position = _planned_world()
        _plan(position, PLANNED, 2, "42")
        _plan(position, PLANNED, 4, "80")
        _planned_bag([(PLANNED, 60)])

        body = _stock_error_payload(_planned_shortage(), name="Croissant")

        today = timezone.localdate()
        assert body["cart_date"] == _day(2).isoformat()
        assert body["cart_date_display"] == day_label_for(_day(2), today=today)
        assert body["next_date"] == _day(4).isoformat()
        assert body["next_date_display"] == day_label_for(_day(4), today=today)
        refs = [action["ref"] for action in body["actions"]]
        assert refs[:2] == ["set_available_qty", "move_cart_day"]
        move = body["actions"][1]
        assert move["label"] == f"Pedir 60 unidades para {day_label_for(_day(4), today=today)}"
        assert move["priority"] == "secondary"
        assert move["kind"] == "mutation"
        assert move["method"] == "PUT"
        assert move["href"] == "/api/v1/cart/day/"
        assert move["payload_schema"]["properties"]["date"]["const"] == _day(4).isoformat()

    def test_without_a_next_day_the_sheet_is_the_same(self):
        from shopman.storefront.api.surface import _stock_error_payload

        position = _planned_world()
        _plan(position, PLANNED, 2, "42")
        _planned_bag([(PLANNED, 60)])

        body = _stock_error_payload(_planned_shortage(), name="Croissant")

        keys = ("cart_date", "cart_date_display", "next_date", "next_date_display")
        assert [body[key] for key in keys] == [None] * 4
        assert "move_cart_day" not in [action["ref"] for action in body["actions"]]

    def test_a_paused_line_offers_no_next_day(self):
        from shopman.offerman.models import ListingItem

        position = _planned_world()
        _plan(position, PLANNED, 2, "42")
        _plan(position, PLANNED, 4, "80")
        _planned_bag([(PLANNED, 60)])
        ListingItem.objects.filter(listing__ref="web", product__sku=PLANNED).update(is_sellable=False)

        shortage = _planned_shortage()

        assert shortage.is_paused is True
        assert shortage.cart_date is None
        assert shortage.next_date is None

    def test_a_refusal_that_is_not_shortage_offers_no_next_day(self):
        from shopman.offerman.models import ListingItem

        position = _planned_world()
        _plan(position, PLANNED, 2, "42")
        _plan(position, PLANNED, 4, "80")
        _planned_bag([(PLANNED, 60)])
        ListingItem.objects.filter(listing__ref="web", product__sku=PLANNED).delete()

        shortage = _planned_shortage()

        assert shortage.error_code == "not_in_listing"
        assert shortage.cart_date is None
        assert shortage.next_date is None
