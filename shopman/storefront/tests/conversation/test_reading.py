"""A loja que a conversa lê é a do site: o mesmo valor nas duas portas, nenhum dado da pessoa e nenhuma gravação."""

from __future__ import annotations

import ast
import json
from datetime import date, timedelta
from pathlib import Path

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from shopman.buyman.models import Material
from shopman.guestman.models import PriceTier, PriceTierAdvantage
from shopman.offerman.models import Collection, CollectionItem, Product
from shopman.orderman.models import Order, Session

from shopman.shop.attribute_defaults import ALERGENOS_CANONICOS
from shopman.shop.conversational.kernel.contracts import Call, Inbound, Party, Profile, Say
from shopman.shop.conversational.kernel.contracts import Conversation as Talk
from shopman.shop.conversational.kernel.turn import turn
from shopman.shop.models import Conversation
from shopman.shop.policies.preorder_date import chosen_day
from shopman.shop.projections.cart import build_cart
from shopman.shop.projections.order_tracking import build_tracking
from shopman.shop.services import attributes
from shopman.shop.services.business_calendar import DAY_ORDER
from shopman.storefront.conversation import reading
from shopman.storefront.conversation.reading import UNAVAILABLE, ShopReading
from shopman.storefront.tests.e2e import _journey as journey

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("service_hours_clock")]

WRITES = ("INSERT", "UPDATE", "DELETE", "REPLACE")
NOTICE = "Nossa cozinha é compartilhada, então pode haver contato com outros ingredientes."
ADDRESS = {"postal_code": "86050-270", "neighborhood": "Bairro Plantado", "route": "Rua Plantada", "street_number": "987"}
#: O que a loja guarda da pessoa e da equipe, plantado em cada campo. Nada disto pode estar no que a IA lê.
PLANTED = {
    "nome": "Zuleica", "sobrenome": "Quaresma", "telefone": "43991234567", "email": "zuleica@plantado.com",
    "rua": "Rua Plantada", "bairro": "Bairro Plantado", "numero": "987", "cep": "86050", "complemento": "Fundos Plantados",
    "documento": "39053344705", "presenteado": "Eustáquio", "recado": "Parabéns Plantado", "observação": "Portão Plantado",
    "observação do item": "Fatiado Plantado", "pix": "00020126PLANTADO", "entregador": "Diego", "página": "gateway.plantado",
}
GIFT = {"is_gift": True, "recipient": {"name": PLANTED["presenteado"], "phone": PLANTED["telefone"]},
        "gift_message": PLANTED["recado"]}


@pytest.fixture
def world(client):
    """Uma loja pequena, uma cliente com sacola de entrega e a conversa dela."""
    from django.core.cache import cache

    cache.clear()
    shop = journey.seed_shop()
    shop.opening_hours = {day: {"open": "08:00", "close": "19:00"} for day in DAY_ORDER}
    shop.food_safety_notice = NOTICE
    shop.save()
    journey.seed_web_channel()
    breads = journey.seed_collection()
    journey.seed_product("PAO", "Pão de campanha", 2500, collection=breads, stock_qty=20, ingredients_text="farinha e água",
                         short_description="Casca grossa e miolo úmido")
    journey.seed_product("BOLO", "Bolo de fubá", 1200, collection=breads, plan_qty=5, plan_date=_in(1))
    journey.seed_product("FORA", "Torta", 1800, collection=breads, plan_qty=5, plan_date=_in(20))
    journey.seed_promotion(skus=["BOLO"], value=20)
    journey.seed_delivery_zone(shop, match_value="860", fee_q=600)
    customer = journey.make_customer(first_name=PLANTED["nome"], last_name=PLANTED["sobrenome"],
                                     phone=f"+55{PLANTED['telefone']}", email=PLANTED["email"])
    journey.authenticate(client, customer)
    journey.set_cart_qty(client, "PAO", 2)
    journey.checkout_draft(client, structured=ADDRESS)
    talk = Conversation.objects.create(
        phone=customer.phone, customer_ref=customer.ref, customer_name=PLANTED["nome"], channel_ref="web",
        session_key=Session.objects.get(state="open").session_key,
    )
    return World(client, shop, customer, talk)


class World:
    def __init__(self, client, shop, customer, talk):
        self.client, self.shop, self.customer, self.talk = client, shop, customer, talk

    def look(self, ref="", assurance="verified", **args):
        """Toda consulta de todo teste passa por aqui, e nenhuma grava."""
        with CaptureQueriesContext(connection) as asked:
            view = ShopReading().look(Party(str(self.talk.pk), assurance, 1), ref, args)
        assert [query["sql"] for query in asked if query["sql"].lstrip().upper().startswith(WRITES)] == []
        return view

    def api(self, path):
        return self.client.get(f"/api/v1/{path}").json()

    def buy(self, **changes):
        status, body = journey.checkout(self.client, **{
            "name": f"{PLANTED['nome']} {PLANTED['sobrenome']}", "phone": self.customer.phone,
            "fulfillment_type": "delivery", "payment_method": "pix", "delivery_address": "Rua Plantada, 987",
            "delivery_address_structured": ADDRESS, "delivery_date": _in(0).isoformat(), **changes})
        assert status == 201, body
        return Order.objects.get(ref=body["order_ref"])


def _in(days: int) -> date:
    return timezone.localdate() + timedelta(days=days)


def _money(display: str) -> str:
    return display.replace("\u00a0", " ")


def _price(item: dict) -> str:
    """O preço da tela: a API manda os centavos, e o app escreve em reais."""
    reais, cents = divmod(item["quote"]["final_unit_price_q"], 100)
    return f"R$ {reais},{cents:02d}"


def _table(view) -> str:
    """Tudo o que o núcleo entrega à IA: a leitura da vista e dos blocos, e as ofertas."""
    offers = [(offer.ref, offer.what, offer.args, offer.reason) for offer in view.offers]
    return "\n".join([view.read, *(block.read for block in view.blocks), json.dumps(offers, ensure_ascii=False)])


# ── o mesmo valor nas duas portas ────────────────────────────────────────────


@pytest.mark.parametrize("day", [0, 1])
def test_the_menu_is_the_one_of_the_site(world, day):
    query = f"?date={_in(day).isoformat()}" if day else ""
    site = {item["sku"]: item for item in world.api(f"storefront/menu/{query}")["catalog"]["items"]}
    facts, suffix = world.look("menu", group="tudo", day=_in(day).isoformat()).facts, f".{_in(day)}" if day else ""
    assert set(site) == {"PAO", "BOLO", "FORA"}
    for sku, item in site.items():
        assert facts[f"price.{sku}{suffix}"] == _price(item)
        assert (facts[f"when.{sku}{suffix}"] == UNAVAILABLE) is not item["can_add_to_cart"]
        if item["can_add_to_cart"] and item["promise"] and item["promise"]["text"]:
            assert facts[f"when.{sku}{suffix}"] == item["promise"]["text"]


def test_an_item_in_two_groups_is_listed_once(world):
    CollectionItem.objects.create(collection=journey.seed_collection("festa", "Festa", 2), product=Product.objects.get(sku="PAO"))
    menu = world.look("menu", group="tudo", day=_in(0).isoformat())
    assert sorted(line.split(" | ")[0] for line in menu.read.splitlines()[1:]) == ["BOLO", "FORA", "PAO"]
    assert "PAO" in world.look("menu", group="festa", day=_in(0).isoformat()).read
    assert world.look().read.count("PAO | Pão de campanha") == 1


def test_a_promotion_says_the_two_prices(world):
    view = world.look("menu", group="paes", day=_in(1).isoformat())
    assert (view.facts[f"price.BOLO.{_in(1)}"], view.facts[f"was.BOLO.{_in(1)}"]) == ("R$ 9,60", "R$ 12,00")


def test_the_product_is_the_one_of_the_site(world):
    site, view = world.api("storefront/products/PAO/")["product"], world.look("product", sku="PAO")
    assert view.facts["price.PAO"] == _price(site)
    assert view.facts["when.PAO"] == site["promise"]["text"]
    assert view.facts["most.PAO"] == str(site["available_qty"])
    assert site["short_description"] in view.read and site["ingredients_text"] in view.read


def test_what_is_not_for_sale_now_says_only_that(world):
    view = world.look("product", sku="FORA")
    assert view.facts["when.FORA"] == UNAVAILABLE
    assert not any(word in view.read.lower() for word in ("esgotado", "estoque", "pausa", "acabou"))


def test_the_cart_is_the_one_of_the_site(world):
    site, view = world.api("storefront/cart/")["cart"], world.look()
    assert view.facts["cart.total"] == _money(site["grand_total_display"])
    assert view.facts["cart.fee"] == _money(site["delivery_fee_display"]) == "R$ 6,00"
    assert view.facts["cart.1"] == "2 Pão de campanha"


def _cart_facts(world) -> tuple[dict, list[str], str]:
    view = world.look()
    return view.facts, [value for ref, value in view.facts.items() if ref.startswith("cart.discount.")], view.read


def test_a_promotion_is_in_the_line_and_not_again_in_the_summary(world):
    journey.seed_promotion(name="Semana do pão", skus=["PAO"], value=10)
    journey.set_cart_qty(world.client, "PAO", 3)
    site, (facts, discounts, _read) = world.api("storefront/cart/")["cart"], _cart_facts(world)
    assert facts["cart.1.total"] == _money(site["items"][0]["line_total_display"]) == "R$ 67,50"
    assert discounts == [_money(row["amount_display"]) for row in site["order_discount_lines"]] == []


def test_a_coupon_is_named_and_another_reason_is_only_a_discount(world):
    journey.seed_coupon("BEMVINDO", value=10)
    journey.apply_coupon(world.client, "BEMVINDO")
    site, (_facts, discounts, read) = world.api("storefront/cart/")["cart"], _cart_facts(world)
    assert "Cupom BEMVINDO" in read and discounts == [_money(row["amount_display"]) for row in site["order_discount_lines"]]
    cart = Session.objects.get(state="open")
    cart.pricing = {**cart.pricing, "manual_discount": {"total_discount_q": 500, "label": "Atraso com a dona Zuleica"}}
    cart.save(update_fields=["pricing"])
    view = world.look()
    assert "Zuleica" not in _table(view) + str(view.facts) and "desconto: {cart.discount." in view.read


def test_without_an_address_the_fee_is_not_said(world):
    Session.objects.update(data={"fulfillment_type": "delivery"})
    view = world.look()
    assert "cart.fee" not in view.facts and "endereço a informar" in view.read


def test_the_questions_are_the_ones_of_the_site(world):
    site = {item["ref"]: item["answer"] for item in world.api("storefront/home/")["home"]["faq"] if item["ref"] != "hours"}
    offered = next(offer for offer in world.look().offers if offer.ref == "question").args["about"]["enum"]
    assert offered == list(site)
    for ref, answer in site.items():
        assert world.look("question", about=ref).facts[f"answer.{ref}"] == answer


def test_the_order_is_the_one_of_its_page(world):
    order = world.buy()
    page, view = world.api(f"tracking/{order.ref}/"), world.look("order", order=order.ref)
    said = view.blocks[0].text
    assert page["promise"]["title"] in said and page["promise"]["message"] in said and f"/pedido/{order.ref}" in said
    assert page["status_label"] in view.read
    assert view.facts[f"order.{order.ref}.total"] == _money(page["total_display"])
    assert view.blocks[0].read.count("/pedido/") == 0        # o link abre o pedido: a IA não o vê


def test_the_map_goes_as_a_link_of_the_house(world):
    world.shop.formatted_address = "Avenida Central, 10, Londrina"
    world.shop.save()
    link = world.look("question", about="location").blocks[0]
    assert world.shop.maps_url in link.text and "http" not in link.read


def test_what_is_missing_brings_one_other_item_that_can_be_ordered(world, monkeypatch):
    rows = [{"sku": "BOLO", "name": "Bolo de fubá", "can_order": False}, {"sku": "PAO", "name": "Pão de campanha", "can_order": True}]
    asked = []
    monkeypatch.setattr(reading.substitutes, "find", lambda sku, **where: asked.append(where) or rows)
    assert "No lugar, a casa tem Pão de campanha (PAO)" in world.look("product", sku="FORA").read
    Session.objects.filter(state="open").update(data={"delivery_date": _in(1).isoformat()})
    monkeypatch.setattr("shopman.shop.services.availability.session_hold_dates", lambda key: [])        # sem reserva de hoje
    world.look("product", sku="FORA")
    assert [where["target_date"] for where in asked] == [None, _in(1)]        # o lote do dia da sacola, e não a sobra de hoje


# ── o que é de quem está identificado ─────────────────────────────────────────


@pytest.fixture
def member(world):
    """A cliente num grupo com promoção, coleção exclusiva e frete grátis mais cedo."""
    tier = PriceTier.objects.create(ref="alianca", name="Aliança")
    world.customer.price_tiers.set([tier])
    secret = journey.seed_collection("reservados", "Reservados", 2)
    journey.seed_product("SECRETO", "Pão do grupo", 3000, collection=secret, stock_qty=5)
    for kind, config in (("exclusive_collections", {"collection_refs": ["reservados"]}), ("free_shipping", {"min_order_q": 7000})):
        PriceTierAdvantage.objects.create(tier=tier, kind=kind, config=config)
    journey.seed_promotion(name="Do grupo", skus=["PAO"], value=10, customer_segments=["alianca"])
    world.shop.defaults = {**(world.shop.defaults or {}), "rules": {"free_delivery_above_q": 15000}}
    world.shop.save()
    return world


def test_who_is_in_a_group_gets_the_price_and_the_menu_of_the_group(member):
    site = {item["sku"]: item for item in member.api("storefront/menu/")["catalog"]["items"]}
    menu, item = member.look("menu", group="tudo", day=_in(0).isoformat()), member.look("product", sku="PAO")
    assert menu.facts["price.PAO"] == item.facts["price.PAO"] == _price(site["PAO"]) == "R$ 22,50"
    assert menu.facts["price.SECRETO"] == member.look("product", sku="SECRETO").facts["price.SECRETO"] == _price(site["SECRETO"])
    assert "SECRETO" in member.look().read


@pytest.mark.parametrize("assurance", ["anonymous", "transported"])
def test_who_did_not_prove_the_identity_gets_the_open_menu(member, assurance):
    menu = member.look("menu", assurance, group="tudo", day=_in(0).isoformat())
    assert menu.facts["price.PAO"] == "R$ 25,00" and "price.SECRETO" not in menu.facts


def test_the_free_delivery_is_the_one_of_the_group(member):
    assert member.look().facts["delivery.free"] == "R$ 70,00"
    assert member.look(assurance="anonymous").facts["delivery.free"] == "R$ 150,00"


# ── a pessoa ─────────────────────────────────────────────────────────────────


#: O momento do pedido, com o pagamento dele, e o que a projeção do pedido carrega nele: plantado onde ninguém lê não prova.
MOMENTS = {
    "a caminho": ("dispatched", {}, ("rua", "numero", "complemento", "documento", "presenteado", "recado", "observação", "entregador")),
    "esperando o Pix": ("accepted", {"method": "pix", "status": "pending"}, ("rua", "recado", "pix")),
    "esperando o cartão": ("accepted", {"method": "card", "status": "pending"}, ("rua", "recado", "página")),
}


def _plant(order: Order, moment: str = "a caminho") -> tuple[str, ...]:
    """O dado da pessoa e da equipe em cada campo que a loja tem para ele."""
    status, payment, carried = MOMENTS[moment]
    data = order.data or {}
    Order.objects.filter(pk=order.pk).update(status=status, data={
        **data,
        "customer": {"name": PLANTED["nome"], "phone": PLANTED["telefone"], "email": PLANTED["email"],
                     "tax_id": PLANTED["documento"], "cpf": PLANTED["documento"]},
        "delivery_address": f"{PLANTED['rua']}, {PLANTED['numero']}, {PLANTED['complemento']}",
        "delivery_address_structured": {**ADDRESS, "complement": PLANTED["complemento"]},
        "order_notes": PLANTED["observação"],
        **GIFT, "fiscal": {"tax_id": PLANTED["documento"]},
        "payment": {**data.get("payment", {}), "copy_paste": PLANTED["pix"], "qr_code": PLANTED["pix"],
                    "checkout_url": f"https://{PLANTED['página']}/x", **payment},
        "courier": {"ride_ref": "777", "status": "E", "driver": {"name": f"{PLANTED['entregador']} Souza"},
                    "called_at": timezone.now().isoformat()},
    })
    order.refresh_from_db()
    return carried


@pytest.mark.parametrize("moment", MOMENTS)
def test_nothing_the_shop_keeps_of_a_person_reaches_the_ai(world, settings, moment):
    settings.SHOPMAN_COURIER_ADAPTER = "shopman.shop.adapters.courier_mock"
    order = world.buy()
    carried, page = _plant(order, moment), str(build_tracking(order, is_debug=False))
    assert [name for name in carried if PLANTED[name] not in page] == []
    journey.set_cart_qty(world.client, "PAO", 1)
    cart = Session.objects.get(state="open")
    cart.update_items([{**item, "meta": {**(item.get("meta") or {}), "notes": PLANTED["observação do item"]}} for item in cart.items])
    Session.objects.filter(pk=cart.pk).update(data={
        "fulfillment_type": "delivery", "delivery_address": "Rua Plantada, 987", "delivery_address_structured": ADDRESS,
        "customer": {"name": PLANTED["nome"], "phone": PLANTED["telefone"], "tax_id": PLANTED["documento"]},
        "order_notes": PLANTED["observação"], **GIFT,
    })
    assert PLANTED["observação do item"] in str(build_cart(cart.session_key, "web"))
    Conversation.objects.filter(pk=world.talk.pk).update(session_key=cart.session_key)

    root = world.look()
    views = [root, world.look("order", order=order.ref), world.look("order", "transported", order=order.ref),
             world.look("product", sku="PAO"), world.look("menu", group="tudo", day=_in(0).isoformat()),
             world.look("question", about="delivery")]
    assert "endereço informado" in root.read
    for view in views:
        # O fato preenchido volta à IA na fala do turno seguinte, e por isso o valor dele também é limpo.
        seen = f"{_table(view)}\n{json.dumps(view.facts, ensure_ascii=False)}"
        assert [field for field, value in PLANTED.items() if value in seen] == []


def test_the_customer_reads_the_courier_name_and_the_ai_does_not(world, settings):
    settings.SHOPMAN_COURIER_ADAPTER = "shopman.shop.adapters.courier_mock"
    order = world.buy()
    _plant(order)
    said = world.look("order", order=order.ref).blocks[0]
    assert "Diego está a caminho" in said.text
    assert "O entregador está a caminho" in said.read and "O entregador está a caminho" in world.look().read


def test_only_the_owner_reads_the_order(world):
    order = world.buy()
    assert "order" in {offer.ref for offer in world.look().offers}
    Conversation.objects.filter(pk=world.talk.pk).update(phone="+5543900000000", customer_ref="")
    assert order.ref not in _table(world.look())
    assert "Não encontrei" in world.look("order", order=order.ref).read


def test_who_is_not_identified_sees_the_shop_and_no_past(world):
    order = world.buy()
    root = world.look(assurance="anonymous")
    assert order.ref not in _table(root) and "usual" not in root.facts
    assert "Não encontrei" in world.look("order", assurance="anonymous", order=order.ref).read


def test_the_last_order_comes_as_a_fact_to_ask_about(world):
    journey.seed_past_order(world.customer, ref="WEB-9", items=[
        {"sku": "PAO", "name": "Pão de campanha", "qty": 3, "unit_price_q": 2500}])
    assert world.look().facts["usual"] == "3 Pão de campanha"


def test_who_only_has_the_address_of_the_channel_hears_the_state_and_no_more(world):
    """O site abre o pedido à conta que provou o número. Quem só tem o endereço do canal ouve o estado, sem link."""
    order, guest = world.buy(), journey.seed_past_order(world.customer, ref="WEB-GUEST", items=[
        {"sku": "PAO", "name": "Pão de campanha", "qty": 1, "unit_price_q": 2500}])
    Order.objects.filter(pk=guest.pk).update(data={"customer": {"phone": world.customer.phone}})        # sem dono declarado
    assert guest.ref in _table(world.look()) and "WEB-GUEST" not in _table(world.look(assurance="transported"))
    view = world.look("order", "transported", order=order.ref)
    assert "/pedido/" not in view.blocks[0].text and view.blocks[0].text.startswith("Pedido recebido")
    assert f"order.{order.ref}.total" not in view.facts
    assert "usual" not in world.look(assurance="transported").facts


@pytest.mark.parametrize("assurance", ["anonymous", "transported"])
def test_the_cart_of_a_known_person_does_not_open_to_whoever_took_the_number(world, assurance):
    """A prova do número venceu (12 meses): o canal é o mesmo, a chave da sacola continua, e a pessoa pode ser outra."""
    assert "cart.1" in world.look().facts
    root = world.look(assurance=assurance)
    assert "cart.1" not in root.facts and "Sacola: vazia" in root.read


def test_the_cart_of_who_never_said_a_name_is_of_that_conversation(world):
    Conversation.objects.filter(pk=world.talk.pk).update(customer_ref="", phone="")
    assert "cart.1" in world.look(assurance="anonymous").facts


# ── o calendário ─────────────────────────────────────────────────────────────


def _hours(world, day: date) -> str:
    return world.look("hours", day=day.isoformat()).facts[f"hours.{day}"]


def test_a_day_with_a_break_says_the_two_shifts(world):
    world.shop.opening_hours[DAY_ORDER[_in(2).weekday()]] = {
        "open": "09:00", "close": "18:00", "breaks": [{"start": "12:00", "end": "13:00"}]}
    world.shop.save()
    assert _hours(world, _in(2)) == "das 9h às 12h e 13h às 18h"


def test_the_exceptions_of_the_calendar_reach_the_conversation(world):
    world.shop.defaults = {**(world.shop.defaults or {}), "closed_dates": [
        {"date": _in(1).isoformat(), "label": "Feriado", "closed": True},
        {"from": _in(9).isoformat(), "to": _in(20).isoformat(), "label": "Férias coletivas"},
        {"date": _in(3).isoformat(), "label": "Véspera", "closed": False, "open": "09:00", "close": "13:00"},
    ]}
    world.shop.save()
    assert _hours(world, _in(1)) == world.look().facts[f"hours.{_in(1)}"] == "fechado (Feriado)"
    assert _hours(world, _in(3)) == "das 9h às 13h"
    vacation = world.look("hours", day=_in(12).isoformat()).facts
    assert vacation[f"hours.{_in(12)}"] == "fechado (Férias coletivas)"
    assert vacation[f"hours.{_in(21)}"] == "das 8h às 19h"        # e quando volta
    closed = world.look("menu", group="tudo", day=_in(1).isoformat())
    assert closed.read == "Fechado: Feriado. Escolha outra data." and not [ref for ref in closed.facts if ref.startswith("price")]


def test_a_shop_without_hours_says_it_does_not_know(world):
    world.shop.opening_hours = {}
    world.shop.save()
    assert _hours(world, _in(1)) == "a casa não informou o horário"


@pytest.mark.parametrize("day", ["amanhã", "2026-02-30", "2020-01-01", "2999-01-01"])
def test_the_menu_refuses_the_days_the_site_refuses(world, day):
    assert world.look("menu", group="tudo", day=day).read == chosen_day(day)[1]


def test_a_day_the_site_does_not_take_has_no_menu(world):
    """O dia aceito é o da política do site, também no horário especial que ela hoje recusa."""
    world.shop.defaults = {**(world.shop.defaults or {}), "closed_dates": [
        {"date": _in(3).isoformat(), "label": "Véspera", "closed": False, "open": "09:00", "close": "13:00"}]}
    world.shop.save()
    assert world.look("menu", group="tudo", day=_in(3).isoformat()).read == chosen_day(_in(3).isoformat())[1]


# ── alergia ──────────────────────────────────────────────────────────────────


def test_every_allergen_of_the_house_has_an_answer(world):
    facts = world.look("product", sku="PAO").facts
    assert {ref.removeprefix("has.PAO.") for ref in facts if ref.startswith("has.")} == set(ALERGENOS_CANONICOS)
    assert facts["has.PAO.leite"] == "não sei dizer se leva leite"        # ninguém informou, e o silêncio não libera


def test_the_answers_are_the_ones_of_the_shop_policy(world):
    pytest.importorskip("shopman.shop.policies.dietary", reason="entra com a branch concierge/loja-alergia")
    attributes.set(Product.objects.get(sku="PAO"), "alergenos", ["trigo"], source="manual", reviewed=True)
    facts = world.look("product", sku="PAO").facts
    assert facts["has.PAO.trigo"] == "leva trigo"
    assert facts["has.PAO.leite"] == f"não leva leite na receita. {NOTICE}"


def _options(*groups) -> None:
    """Escolhas no Pão: (grupo, mínimo, {opção: alérgenos do insumo; None: insumo que ninguém conferiu})."""
    declared = []
    for ref, least, options in groups:
        for option, allergens in options.items():
            Material.objects.create(sku=f"I-{ref}-{option}", name=option, unit="g",
                                    metadata={} if allergens is None else {"allergens": allergens})
        declared.append({"ref": ref, "label": ref, "min": least, "max": 1, "options": [
            {"ref": option, "label": option, "price_q": 100 * len(ref), "available": True,
             "consumes": [{"sku": f"I-{ref}-{option}", "qty": "10", "unit": "g"}]} for option in options]})
    bread = Product.objects.get(sku="PAO")
    bread.metadata = {**(bread.metadata or {}), "option_groups": declared}
    bread.save()
    attributes.set(bread, "alergenos", ["trigo"], source="manual", reviewed=True)


def test_the_same_option_in_two_groups_keeps_its_own_price(world):
    _options(("creme", 0, {"leve": []}), ("cobertura", 0, {"leve": []}))
    facts = world.look("product", sku="PAO").facts
    assert (facts["option.PAO.creme.leve"], facts["option.PAO.cobertura.leve"]) == ("R$ 5,00", "R$ 9,00")


@pytest.mark.parametrize(("creams", "milk"), [
    ({"nata": ["leite"], "fruta": []}, "leva leite, conforme a escolha"),
    ({"segredo": None, "fruta": []}, "não sei dizer se leva leite, conforme a escolha"),
    ({"fruta": []}, f"não leva leite na receita. {NOTICE}"),
])
def test_a_mandatory_choice_counts_in_the_answer_of_the_item(world, creams, milk):
    """O cliente come o item montado: o "não leva" vale para ele inteiro, e não só para a receita."""
    pytest.importorskip("shopman.shop.policies.dietary", reason="entra com a branch concierge/loja-alergia")
    _options(("creme", 1, creams), ("extra", 0, {"ovo": ["ovos"]}))
    view = world.look("product", sku="PAO")
    assert view.facts["has.PAO.leite"] == milk and view.facts["has.PAO.trigo"] == "leva trigo"
    assert view.facts["has.PAO.ovos"].startswith("não ")        # o adicional é opcional, e se diz à parte
    assert "A escolha ovo: leva ovos" in view.read


def test_what_comes_in_a_set_counts_in_the_answer_of_the_set(world):
    pytest.importorskip("shopman.shop.policies.dietary", reason="entra com a branch concierge/loja-alergia")
    journey.seed_bundle("COMBO", "Combo", 3000, [(Product.objects.get(sku="PAO"), 1)], collection=Collection.objects.get(ref="paes"))
    attributes.set(Product.objects.get(sku="COMBO"), "alergenos", [], source="manual", reviewed=True)
    attributes.set(Product.objects.get(sku="PAO"), "alergenos", ["leite"], source="manual", reviewed=True)
    assert world.look("product", sku="COMBO").facts["has.COMBO.leite"] == "leva leite"


# ── a página do produto e o adaptador ────────────────────────────────────────


def test_the_product_page_answers_the_same_with_the_cart_of_the_conversation(world):
    from shopman.storefront.presentation.product_detail import build_product_detail

    bare = build_product_detail(sku="PAO", channel_ref="web")
    mine = build_product_detail(sku="PAO", channel_ref="web", session=Session.objects.get(state="open"))
    site = world.api("storefront/products/PAO/")["product"]
    assert (bare.qty_in_cart, mine.qty_in_cart, site["qty_in_cart"]) == (0, 2, 2)
    assert mine.available_qty == site["available_qty"] and mine.quote.final_unit_price_q == site["quote"]["final_unit_price_q"]


def test_a_whole_turn_of_the_kernel_reads_this_shop(world):
    """O núcleo de verdade sobre a loja de verdade; só a IA e a estante são de mentira."""
    asked = [(Call("product", {"sku": "PAO"}), Call("order", {"order": world.buy().ref})),
             Say(("O pão sai por {price.PAO}. {when.PAO}.",))]
    saved = []

    class Script:
        def step(self, table):
            assert not any(value in "\n".join(table.views) for value in PLANTED.values())
            return asked.pop(0)

    class Shelf:
        def load(self, key):
            said = (Inbound("m1", timezone.now(), "text", "quanto é o pão? e cadê meu pedido?"),)
            return Talk(1, "auto", said, "", None, "", (), "verified", ())

        def save(self, rev, consumed, out, record):
            saved.append((out, record))

    turn(str(world.talk.pk), store=ShopReading(), model=Script(), shelf=Shelf(), clock=timezone.now, checks=(), readers=(),
         profile=Profile(max_steps=4, deadline_s=20, settle_s=3, fallback="Tive um tropeço aqui."))
    (out, record), said = saved[0], "\n".join(saved[0][0].parts)
    assert not record.failures and not record.cut
    assert "O pão sai por R$ 25,00. Disponível agora." in said and "Acompanhe por aqui: " in said
    assert "Acompanhe por aqui" not in out.read


def test_the_adapter_reads_no_text_and_stays_small():
    source = Path(reading.__file__).read_text(encoding="utf-8")
    imported = {alias.name for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Import) for alias in node.names}
    assert "re" not in imported and len(source.splitlines()) <= 480
