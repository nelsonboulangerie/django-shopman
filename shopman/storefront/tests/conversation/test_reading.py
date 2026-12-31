"""A loja que a conversa lê é a do site: o mesmo valor nas duas portas, nenhum dado da pessoa e nenhuma gravação."""

from __future__ import annotations

import ast
import json
import re
from datetime import date, datetime, time, timedelta
from pathlib import Path

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from shopman.buyman.models import Material
from shopman.guestman.models import PriceTier, PriceTierAdvantage
from shopman.offerman.models import Collection, CollectionItem, Product
from shopman.orderman.models import Order, Session
from shopman.utils.formatting import format_clock

from shopman.shop.attribute_defaults import ALERGENOS_CANONICOS
from shopman.shop.conversational.kernel.contracts import Call, Inbound, Party, Profile, Say
from shopman.shop.conversational.kernel.contracts import Conversation as Talk
from shopman.shop.conversational.kernel.turn import turn
from shopman.shop.models import Channel, Conversation, DeliveryDistanceBand, DeliveryZone
from shopman.shop.policies import customer_cancellation
from shopman.shop.policies.preorder_date import chosen_day
from shopman.shop.projections.cart import build_cart
from shopman.shop.projections.order_tracking import build_tracking
from shopman.shop.projections.ready_promise import day_label_for, opening_slot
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
            "delivery_address_structured": ADDRESS, "delivery_date": _in(0).isoformat(),
            "delivery_time_slot": journey.today_pickup_slot(), **changes})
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


def test_the_menu_of_the_root_says_what_there_is_today_as_the_site_does(world):
    """Treino r15, c17 e c28: "Temos três croques, qual deles?", e quem confere não tinha como provar nem negar."""
    Product.objects.filter(sku="BOLO").update(is_sellable=False)
    root, items = world.look().read.splitlines(), {item.name: item for item in reading.build_catalog(channel_ref=world.talk.channel_ref).items}
    bread = items["Pão de campanha"]
    said = {name: next(line for line in root if line.startswith(name)) for name in ("Pão de campanha", "Bolo de fubá")}
    assert said["Pão de campanha"].endswith(f"; {reading._inside(bread.promise.text if bread.promise else bread.availability_label)}"), said
    assert said["Bolo de fubá"] == f"Bolo de fubá: {reading.UNAVAILABLE}" and "R$" not in "".join(said.values()), said
    assert "Cardápio de hoje, sem preço. O preço e os outros dias estão em menu e em product:" in root


@pytest.mark.parametrize("days", [1, 2])
def test_with_a_day_chosen_and_nothing_in_the_cart_the_table_is_of_that_day(world, days):
    """A revisora gastava 2.000 tokens a adivinhar para que dia era a frase. O texto é o do braço DIA, medido em 31/12."""
    journey.set_cart_qty(world.client, "PAO", 0)
    assert "Recebimento da sacola" not in world.look().read and "Cardápio de hoje, sem preço." in world.look().read
    session = Session.objects.get(state="open")
    session.data = {**session.data, "fulfillment_type": "pickup", "delivery_date": _in(days).isoformat(), "payment": {"method": "pix"},
                    "delivery_time_slot": ""}
    session.save(update_fields=["data"])
    lines, day = world.look().read.splitlines(), day_label_for(_in(days), today=_in(0))
    assert lines[lines.index("Sacola: vazia") + 1] == f"Recebimento da sacola: retirada; {_day(days)}; horário a definir; pagamento Pix"
    assert f"Cardápio de {_day(days)}, sem preço. O preço e os outros dias estão em menu e em product:" in lines
    assert f"Pão de campanha: casca grossa e miolo úmido; disponível {day}, a partir das {format_clock(opening_slot(_in(days)))}" in lines, lines
    assert "Torta: não está disponível agora" in lines and not any(line.startswith("Cardápio de hoje") for line in lines)


def test_a_chosen_day_that_passed_is_not_the_day_of_the_table(world):
    journey.set_cart_qty(world.client, "PAO", 0)
    session = Session.objects.get(state="open")
    session.data = {**session.data, "delivery_date": _in(-1).isoformat()}
    session.save(update_fields=["data"])
    read = world.look().read
    assert "Recebimento da sacola" not in read and "Cardápio de hoje, sem preço." in read


def test_the_menu_of_the_root_says_what_may_be_chosen_in_each_item(world):
    """Treino r16, c28: "Não temos croque monsieur com ovo frito.", sem abrir a ficha dele, onde o ovo estava."""
    before = len(world.look().read.splitlines())
    Product.objects.filter(sku="PAO").update(metadata={"option_groups": [{"ref": "adicionais", "label": "Adicionais", "min": 0, "max": 2, "options": [
        {"ref": "ovo-frito", "label": "Ovo frito", "price_q": 400}, {"ref": "salada", "label": "Salada", "price_q": 300, "available": False}]}]})
    root = world.look().read.splitlines()
    assert f"Pão de campanha: casca grossa e miolo úmido; adicionais: ovo frito, salada ({reading.UNAVAILABLE}); disponível agora" in root
    assert len(root) == before        # quem não tem escolha segue igual


def test_the_root_says_how_far_the_shop_delivers(world):
    """Treino r16, c33: pediram entrega em outra cidade, e a mesa não dizia até onde a casa vai."""
    DeliveryZone.objects.all().delete()
    DeliveryDistanceBand.objects.all().delete()
    world.shop.latitude, world.shop.longitude = -23.3348384, -51.1673157
    world.shop.save()
    assert "km da loja" not in world.look().read        # sem faixa, a loja não disse até onde vai
    for far, active in ((3, True), (7.5, True), (20, False)):
        DeliveryDistanceBand.objects.create(shop=world.shop, max_distance_km=far, fee_q=500, is_active=active)
    assert _said(world.look(), "Entrega: ").startswith("até 7,5 km da loja; a área e a taxa dependem do endereço")
    for name, kind, value, mode in (("Outra cidade", "cep_prefix", "862", "exclude"), ("Vila Longe", "neighborhood", "Vila L.", "exclude"),
                                    ("Bairro grátis", "neighborhood", "Perto", "override")):
        DeliveryZone.objects.create(shop=world.shop, name=name, zone_type=kind, match_value=value, mode=mode)
    root = world.look()
    assert _said(root, "Entrega: ").startswith("até 7,5 km da loja; não entrega: Outra cidade, Vila Longe; a área e a taxa dependem")
    assert "862" not in root.read and "Bairro grátis" not in root.read


def _said(view, of: str) -> str:
    """O que a vista diz de uma coisa: o resto das linhas que começam por ela."""
    return "\n".join(line.removeprefix(of).lstrip(",: ") for line in view.read.splitlines() if line.startswith(of))


def _day(days: int) -> str:
    """O dia como a vista o escreve: sempre com a data."""
    names = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")
    return f"{names[_in(days).weekday()]}, {_in(days):%d/%m}" + {0: " (hoje)", 1: " (amanhã)"}.get(days, "")


def _inside(phrase: str) -> str:
    return phrase[:1].lower() + phrase[1:]


def _table(view) -> str:
    """Tudo o que o núcleo entrega à IA: a leitura da vista e dos blocos, e as ofertas."""
    offers = [(offer.ref, offer.what, offer.args, offer.reason) for offer in view.offers]
    return "\n".join([view.read, *(block.read for block in view.blocks), json.dumps(offers, ensure_ascii=False)])


# ── o mesmo valor nas duas portas ────────────────────────────────────────────


@pytest.mark.parametrize("day", [0, 1])
def test_the_menu_is_the_one_of_the_site(world, day):
    query = f"?date={_in(day).isoformat()}" if day else ""
    site = {item["sku"]: item for item in world.api(f"storefront/menu/{query}")["catalog"]["items"]}
    menu = world.look("menu", group="tudo", day=_in(day).isoformat())
    assert set(site) == {"PAO", "BOLO", "FORA"} and len(menu.read.splitlines()) == 3
    for _sku, item in site.items():
        price, when, *most = _said(menu, f"{item['name']}, {_day(day)}").split("; ")        # a linha diz o item e o dia
        assert most == ([f"dá para pedir até {item['available_qty']} unidades"] if item["can_add_to_cart"] else [])        # do mesmo dia
        assert price.split(", ", 1)[0].startswith(_price(item))
        assert (when == (f"não está disponível para {_day(day)}" if day else UNAVAILABLE)) is not item["can_add_to_cart"]
        if item["can_add_to_cart"] and item["promise"]:
            text = _inside(item["promise"]["text"])
            assert when == (f"disponível {text}".strip() if day else text)


def test_an_item_in_two_groups_is_listed_once(world):
    CollectionItem.objects.create(collection=journey.seed_collection("festa", "Festa", 2), product=Product.objects.get(sku="PAO"))
    menu = world.look("menu", group="tudo", day=_in(0).isoformat())
    assert sorted(line.split(", ")[0] for line in menu.read.splitlines()) == ["Bolo de fubá", "Pão de campanha", "Torta"]
    assert "Pão de campanha" in world.look("menu", group="festa", day=_in(0).isoformat()).read
    assert world.look().read.count("Pão de campanha: casca grossa") == 1


def test_the_code_and_the_raw_date_are_only_in_the_offers(world):
    """No treino, "Pain au Chocolat (PCHOC)" e "2027-01-02" saíram para o cliente: o que serve de resposta só tem o nome e o dia."""
    order = world.buy()
    journey.set_cart_qty(world.client, "PAO", 2)
    world.shop.defaults = {**(world.shop.defaults or {}), "closed_dates": [{"date": _in(2).isoformat(), "label": "Feriado"}]}
    world.shop.save()
    looks = [("", {}), *(("menu", {"group": "tudo", "day": _in(days).isoformat()}) for days in (0, 1)), ("order", {"order": order.ref}),
             *(("hours", {"day": _in(days).isoformat()}) for days in (0, 2, 12)),
             *(("product", {"sku": sku}) for sku in ("PAO", "BOLO", "FORA", "SUMIU"))]
    for ref, args in looks:
        view = world.look(ref, **args)
        told = " ".join([view.read, *(block.read + block.text for block in view.blocks)])
        assert not re.search(r"\b(PAO|BOLO|FORA|SUMIU)\b|\d{4}-\d{2}-\d{2}", told), (ref, args, told)
    offers = {offer.ref: offer for offer in world.look().offers}
    assert "PAO é Pão de campanha" in offers["product"].what and f"{_day(4)} é {_in(4)}" in offers["menu"].what


def test_the_view_tells_facts_and_never_asks_for_a_step(world):
    """A mesa se relê a cada passo: a ordem já cumprida continuava lá, e a IA a cumpria de novo até acabarem os passos."""
    order = world.buy()
    asked = [("", {}), ("menu", {"group": "tudo", "day": _in(1).isoformat()}), ("product", {"sku": "PAO"}), ("hours", {"day": "sábado"}),
             ("order", {"order": order.ref}), *(("question", {"about": ref}) for ref in _look_args(world, "question", "about"))]
    for ref, args in asked:
        assert not re.search(r"\b(consulte|peça|pergunte|diga|procure)\b", world.look(ref, **args).read.lower()), (ref, args)


def _look_args(world, ref: str, arg: str) -> list[str]:
    return next(offer for offer in world.look().offers if offer.ref == ref).args[arg]["enum"]


def test_a_promotion_says_the_two_prices(world):
    view = world.look("menu", group="paes", day=_in(1).isoformat())
    assert _said(view, f"Bolo de fubá, {_day(1)}") == "R$ 9,60, em promoção (era R$ 12,00); disponível; dá para pedir até 5 unidades"


def test_the_product_is_the_one_of_the_site(world):
    site, view = world.api("storefront/products/PAO/")["product"], world.look("product", sku="PAO")
    assert _said(view, f"Pão de campanha, {_day(0)}") == (
        f"{_price(site)}; {_inside(site['promise']['text'])}; dá para pedir até {site['available_qty']} unidades")
    assert _inside(site["short_description"]) in view.read and _inside(site["ingredients_text"]) in view.read
    assert [line for line in view.read.splitlines() if not line.startswith(("Pão de campanha", "Alérgenos: "))] == []


def test_the_serving_is_said_by_its_name(world):
    attributes.set(Product.objects.get(sku="PAO"), "porcoes", "2 a 3 pessoas", source="manual", reviewed=True)
    assert "porção: 2 a 3 pessoas" in _said(world.look("product", sku="PAO"), "Pão de campanha")


def test_what_is_not_for_sale_now_says_only_that(world):
    view = world.look("product", sku="FORA")
    assert _said(view, f"Torta, {_day(0)}") == f"R$ 18,00; {UNAVAILABLE}"
    assert not any(word in view.read.lower() for word in ("esgotado", "estoque", "pausa", "acabou"))


def test_the_cart_is_the_one_of_the_site(world):
    site, view = world.api("storefront/cart/")["cart"], world.look()
    line, total = site["items"][0], _money(site["grand_total_display"])
    assert _said(view, "Na sacola, 2 Pão de campanha").startswith(_money(line["line_total_display"]))
    assert _said(view, "Sacola inteira") == f"total {total}"
    assert _said(view, "Entrega da sacola") == (
        f"do endereço, só falta a cidade, o estado e o complemento, se tiver; taxa {_money(site['delivery_fee_display'])}")


def test_a_promotion_is_in_the_line_and_not_again_in_the_summary(world):
    journey.seed_promotion(name="Semana do pão", skus=["PAO"], value=10)
    journey.set_cart_qty(world.client, "PAO", 3)
    site, view = world.api("storefront/cart/")["cart"], world.look()
    assert _said(view, "Na sacola, 3 Pão de campanha").startswith("R$ 67,50")
    assert site["order_discount_lines"] == [] and _said(view, "Sacola inteira") == f"total {_money(site['grand_total_display'])}"


def test_a_coupon_is_named_and_another_reason_is_only_a_discount(world):
    journey.seed_coupon("BEMVINDO", value=10)
    journey.apply_coupon(world.client, "BEMVINDO")
    site = world.api("storefront/cart/")["cart"]
    amount = _money(site["order_discount_lines"][0]["amount_display"])
    assert _said(world.look(), "Sacola inteira") == f"Cupom BEMVINDO {amount}; total {_money(site['grand_total_display'])}"
    cart = Session.objects.get(state="open")
    cart.pricing = {**cart.pricing, "manual_discount": {"total_discount_q": 500, "label": "Atraso com a dona Zuleica"}}
    cart.save(update_fields=["pricing"])
    view = world.look()
    assert "Zuleica" not in _table(view) and "desconto " in _said(view, "Sacola inteira")


def test_without_an_address_the_fee_is_not_said(world):
    Session.objects.update(data={"fulfillment_type": "delivery", "concierge": {"conversation_id": world.talk.pk}})
    view = world.look()
    assert _said(view, "Entrega da sacola") == "" and view.ask.block.read.startswith("Falta o endereço")        # dito uma vez


def test_until_when_an_order_is_cancelled_is_the_rule_of_the_button(world):
    """31/12: "e se eu quiser cancelar depois?" ouviu "não temos essa informação". A linha é a régua do botão, e a dos Termos."""
    assert _said(world.look(), "Cancelamento de um pedido feito") == (
        "a pessoa cancela até o preparo começar, por aqui ou na página do pedido, e o que ela pagou volta inteiro pelo mesmo meio; "
        "depois que o preparo começa, não se cancela, e ela pode falar com o responsável")
    cancels = {status for status in Order.Status.values if customer_cancellation.can_self_cancel(status, payment_status="captured")}
    assert cancels == {"new", "accepted"} and all(map(customer_cancellation.offers_contact_instead, ("preparing", "ready", "dispatched")))
    law = " ".join((Path(__file__).resolve().parents[4] / "surfaces/storefront-nuxt/app/pages/termos.vue").read_text(encoding="utf-8").split())
    for clause in ("<strong>Antes do preparo:</strong> você cancela na hora", "o valor volta inteiro pelo mesmo meio de pagamento",
                   "A partir daí ele não pode mais ser cancelado", "falar com o responsável"):
        assert clause in law, clause


@pytest.mark.parametrize("timing, when", [
    ("at_commit", "; paga-se ao fazer o pedido, não na retirada nem na entrega"),
    ("post_commit", "; paga-se antes da retirada ou da entrega"),
    ("external", ""),
])
def test_when_one_pays_comes_from_the_channel(world, timing, when):
    """31/12: "pago aí na hora, pode?" ouviu "Pode sim". A mesa dizia as formas, e não quando."""
    channel = Channel.objects.get(ref=world.talk.channel_ref)
    channel.config = {**(channel.config or {}), "payment": {"method": ["pix", "card"], "timing": timing}}
    channel.save()
    assert _said(world.look(), "Formas de pagar por aqui") == f"Pix, Cartão{when}"


def test_the_questions_are_the_ones_of_the_site(world):
    site = {item["ref"]: item["answer"] for item in world.api("storefront/home/")["home"]["faq"]}
    assert site.pop("hours") and site.pop("payment")        # estas duas a raiz responde
    assert "Formas de pagar por aqui: Pix" in world.look().read
    offered = next(offer for offer in world.look().offers if offer.ref == "question").args["about"]["enum"]
    assert offered == list(site)
    for ref, answer in site.items():
        view = world.look("question", about=ref)
        assert answer in view.read.splitlines() + [block.text for block in view.blocks]


def test_an_answer_says_what_it_answers_and_that_the_rest_is_unknown(world):
    """"Vocês têm estacionamento?" levou a IA ao endereço, e ela respondeu "temos sim" (treino, 29/12)."""
    world.shop.formatted_address = "Avenida Central, 10, Londrina"
    world.shop.save()
    asked, answer, rest = world.look("question", about="location").read.splitlines()
    assert asked == "Pergunta que a casa responde: Onde vocês ficam?" and "Avenida Central, 10" in answer
    assert rest == reading.NOTHING_ELSE


def test_the_order_is_the_one_of_its_page(world):
    order = world.buy()
    page, view = world.api(f"tracking/{order.ref}/"), world.look("order", order=order.ref, send="link")
    said = view.blocks[0].text
    assert page["promise"]["title"] in said and page["promise"]["message"] in said and f"/pedido/{order.ref}" in said
    assert _inside(page["status_label"]) in view.read and f"total {_money(page['total_display'])}" in view.read
    assert all(line.startswith(f"Pedido {order.ref}") for line in view.read.splitlines())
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
    assert "No lugar de Torta: a casa tem Pão de campanha" in world.look("product", sku="FORA").read
    Session.objects.filter(state="open").update(data={"delivery_date": _in(1).isoformat(), "concierge": {"conversation_id": world.talk.pk}})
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
    for sku in ("PAO", "SECRETO"):
        line = f"{site[sku]['name']}, {_day(0)}"
        assert _said(menu, line).startswith(_price(site[sku]))
        assert _said(member.look("product", sku=sku), line).startswith(_price(site[sku]))
    assert "R$ 22,50, em promoção (era R$ 25,00)" in item.read and "Pão do grupo" in member.look().read


@pytest.mark.parametrize("assurance", ["anonymous", "transported"])
def test_who_did_not_prove_the_identity_gets_the_open_menu(member, assurance):
    menu = member.look("menu", assurance, group="tudo", day=_in(0).isoformat())
    assert _said(menu, f"Pão de campanha, {_day(0)}").startswith("R$ 25,00;") and "Pão do grupo" not in menu.read


def test_the_free_delivery_is_the_one_of_the_group(member):
    assert "grátis a partir de R$ 70,00" in member.look().read
    assert "grátis a partir de R$ 150,00" in member.look(assurance="anonymous").read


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
        "order_notes": PLANTED["observação"], "concierge": {"conversation_id": world.talk.pk}, **GIFT,
    })
    assert PLANTED["observação do item"] in str(build_cart(cart.session_key, "web"))
    Conversation.objects.filter(pk=world.talk.pk).update(session_key=cart.session_key)

    root = world.look()
    views = [root, world.look("order", order=order.ref), world.look("order", order=order.ref, send="link"), world.look("order", "transported", order=order.ref),
             world.look("product", sku="PAO"), world.look("menu", group="tudo", day=_in(0).isoformat()),
             world.look("question", about="delivery")]
    assert "do endereço, só falta" in root.read
    for view in views:
        assert [field for field, value in PLANTED.items() if value in _table(view)] == []


def test_the_customer_reads_the_courier_name_and_the_ai_does_not(world, settings):
    settings.SHOPMAN_COURIER_ADAPTER = "shopman.shop.adapters.courier_mock"
    order = world.buy()
    _plant(order)
    said = world.look("order", order=order.ref, send="link").blocks[0]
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
    assert order.ref not in _table(root) and "último pedido" not in root.read
    assert "Não encontrei" in world.look("order", assurance="anonymous", order=order.ref).read


def test_the_last_order_comes_to_be_asked_about(world):
    journey.seed_past_order(world.customer, ref="WEB-9", items=[
        {"sku": "PAO", "name": "Pão de campanha", "qty": 3, "unit_price_q": 2500}])
    assert "último pedido desta pessoa, para sugerir só como pergunta: 3 Pão de campanha" in world.look().read


def test_who_only_has_the_address_of_the_channel_hears_the_state_and_no_more(world):
    """O site abre o pedido à conta que provou o número. Quem só tem o endereço do canal ouve o estado, sem link."""
    order, guest = world.buy(), journey.seed_past_order(world.customer, ref="WEB-GUEST", items=[
        {"sku": "PAO", "name": "Pão de campanha", "qty": 1, "unit_price_q": 2500}])
    Order.objects.filter(pk=guest.pk).update(data={"customer": {"phone": world.customer.phone}})        # sem dono declarado
    assert guest.ref in _table(world.look()) and "WEB-GUEST" not in _table(world.look(assurance="transported"))
    view = world.look("order", "transported", order=order.ref)
    assert view.blocks == () and view.read.startswith(f"Pedido {order.ref}: Pedido recebido") and "\n" not in view.read
    assert "último pedido" not in world.look(assurance="transported").read
    Order.objects.filter(pk=order.pk).update(status="accepted", data={**order.data, "payment": {"method": "pix", "copy_paste": PLANTED["pix"]}})
    closed = world.look("order", "transported", order=order.ref, send="link")        # sem o código, a casa não promete mandá-lo
    assert closed.blocks == () and "Falta só o pagamento." in closed.read and reading.PIX_NEXT not in closed.read


AGAIN = "a pessoa recebe de novo agora, nesta mesma resposta"


def _pays(order, moment="accepted", **payment) -> None:
    Order.objects.filter(pk=order.pk).update(status=moment, data={
        **order.data, "payment": {"method": "pix", "copy_paste": PLANTED["pix"], **payment}})


def test_the_table_says_the_link_and_the_pix_code_go_again_now(world):
    """Treino, f13 ("cadê o código do pix?"): o código ia na resposta, a mesa não dizia, e a revisão pensou até o teto."""
    order = world.buy()
    looks = {offer.ref: offer for offer in world.look().offers}
    assert "manda de novo o link e o código Pix, se ele ainda vale" in looks["order"].what and "send" in looks["order"].args
    assert f"o link {AGAIN}" in world.look("order", order=order.ref, send="link").read
    _pays(order, expires_at=(timezone.now() + timedelta(minutes=9)).isoformat())
    view = world.look("order", order=order.ref, send="link")
    assert f"o link e o código Pix {AGAIN}" in view.read
    assert PLANTED["pix"] not in view.read and [block.text for block in view.blocks].count(PLANTED["pix"]) == 1


def test_asking_how_the_order_is_sends_nothing_again(world):
    """Treino, f12: a "já paguei", a IA consultou o pedido, e a consulta mandou de novo o link e o código."""
    order = world.buy()
    _pays(order, expires_at=(timezone.now() + timedelta(minutes=9)).isoformat())
    view = world.look("order", order=order.ref, send="")
    assert view.blocks == () and AGAIN not in view.read and reading.PIX_NEXT not in view.read and PLANTED["pix"] not in view.read
    assert "Falta só o pagamento." in view.read and "itens: " in view.read


def test_the_table_never_promises_the_link_to_who_does_not_get_it(world):
    order = world.buy()
    _pays(order)
    assert AGAIN not in world.look("order", "transported", order=order.ref).read
    (offer,) = (offer for offer in world.look(assurance="transported").offers if offer.ref == "order")
    assert "manda de novo" not in offer.what and "send" not in offer.args


@pytest.mark.parametrize("moment", ["pago", "vencido", "cancelado"])
def test_the_table_never_promises_a_code_that_is_worth_nothing(world, moment):
    order = world.buy()
    late = (timezone.now() - timedelta(minutes=9)).isoformat()
    _pays(order, "cancelled" if moment == "cancelado" else "accepted", **({"status": "captured"} if moment == "pago" else {"expires_at": late}))
    view = world.look("order", order=order.ref, send="link")
    assert f"o link {AGAIN}" in view.read and "código Pix" not in view.read
    assert PLANTED["pix"] not in [block.text for block in view.blocks]


@pytest.mark.parametrize("assurance", ["anonymous", "transported"])
def test_the_cart_of_a_known_person_does_not_open_to_whoever_took_the_number(world, assurance):
    """A prova do número venceu (12 meses): o canal é o mesmo, a chave da sacola continua, e a pessoa pode ser outra."""
    assert "Na sacola, 2 Pão" in world.look().read
    root = world.look(assurance=assurance)
    assert "Na sacola" not in root.read and "Sacola: vazia" in root.read


def test_the_cart_of_who_never_said_a_name_is_of_that_conversation(world):
    Conversation.objects.filter(pk=world.talk.pk).update(customer_ref="", phone="")
    cart = Session.objects.get(state="open")
    cart.data = {**cart.data, "customer": {}, "concierge": {"conversation_id": world.talk.pk}}
    cart.save(update_fields=["data"])
    assert "Na sacola, 2 Pão" in world.look(assurance="anonymous").read
    cart.data["concierge"] = {"conversation_id": world.talk.pk + 1}
    cart.save(update_fields=["data"])
    assert "Sacola: vazia" in world.look(assurance="anonymous").read        # nascida em outra conversa, não abre


# ── o calendário ─────────────────────────────────────────────────────────────


def _hours(world, days: int) -> str:
    return _said(world.look("hours", day=_in(days).isoformat()), f"Horário de {_day(days)}")


@pytest.mark.parametrize(("hour", "now"), [
    ((7, 0), "fechada agora; abre hoje às 8h"), ((10, 0), "aberta agora; até as 19h"), ((18, 30), "aberta agora; até as 19h"),
    ((22, 13), "fechada agora; abre amanhã às 8h"),
])
def test_nothing_in_the_view_moves_with_the_clock(world, monkeypatch, hour, now):
    """O núcleo relê a mesa depois da conferência e, se ela mudou, nada sai: a hora que corre calaria toda fala."""
    order = world.buy()
    looks = [("", {}), ("menu", {"group": "tudo", "day": _in(0).isoformat()}), ("menu", {"group": "tudo", "day": _in(1).isoformat()}),
             ("product", {"sku": "PAO"}), ("product", {"sku": "BOLO"}), ("hours", {"day": _in(0).isoformat()}), ("order", {"order": order.ref})]
    read = []
    for minutes in (0, 4):
        moment = timezone.make_aware(datetime.combine(_in(0), time(*hour))) + timedelta(minutes=minutes)
        monkeypatch.setattr("django.utils.timezone.now", lambda moment=moment: moment)
        read.append([_table(world.look(ref, **args)) for ref, args in looks])
    assert read[0] == read[1]
    assert _said(world.look(), world.shop.brand_name or world.shop.name) == now


@pytest.mark.parametrize(("hour", "told"), [
    ((7, 0), "das 8h às 12h e 13h às 19h"), ((12, 30), "das 8h às 12h e 13h às 19h"), ((18, 30), "das 8h às 12h e 13h às 19h"),
    ((19, 0), "o atendimento de hoje já terminou; foi das 8h às 12h e 13h às 19h"),
    ((22, 0), "o atendimento de hoje já terminou; foi das 8h às 12h e 13h às 19h"),
])
def test_after_closing_the_hours_of_today_are_in_the_past(world, monkeypatch, hour, told):
    """No treino, às 22h, "das 9h às 18h" virou "hoje a casa está aberta das 9h às 18h". No intervalo, a casa ainda volta."""
    world.shop.opening_hours = {day: {"open": "08:00", "close": "19:00", "breaks": [{"start": "12:00", "end": "13:00"}]} for day in DAY_ORDER}
    world.shop.save()
    moment = timezone.make_aware(datetime.combine(_in(0), time(*hour)))
    monkeypatch.setattr("django.utils.timezone.now", lambda: moment)
    assert _hours(world, 0) == told and f"Horário de {_day(0)}: {told}" in world.look().read
    assert _hours(world, 1) == "das 8h às 12h e 13h às 19h"


def test_a_day_without_a_break_says_so(world):
    """Treino, t14 e g14: a IA escreveu que não fecha para o almoço, e a revisão cortou: a mesa só dizia "das 9h às 18h"."""
    assert _hours(world, 2) == "das 8h às 19h, sem intervalo" and f"Horário de {_day(2)}: das 8h às 19h, sem intervalo" in world.look().read


def test_a_day_with_a_break_says_the_two_shifts(world):
    world.shop.opening_hours[DAY_ORDER[_in(2).weekday()]] = {
        "open": "09:00", "close": "18:00", "breaks": [{"start": "12:00", "end": "13:00"}]}
    world.shop.save()
    assert _hours(world, 2) == "das 9h às 12h e 13h às 18h"


def test_the_exceptions_of_the_calendar_reach_the_conversation(world):
    world.shop.defaults = {**(world.shop.defaults or {}), "closed_dates": [
        {"date": _in(1).isoformat(), "label": "Feriado", "closed": True},
        {"from": _in(9).isoformat(), "to": _in(20).isoformat(), "label": "Férias coletivas"},
        {"date": _in(3).isoformat(), "label": "Véspera", "closed": False, "open": "09:00", "close": "13:00"},
    ]}
    world.shop.save()
    assert _hours(world, 1) == "fechado (Feriado)" and f"Horário de {_day(1)}: fechado (Feriado)" in world.look().read
    assert _hours(world, 3) == "das 9h às 13h"        # horário especial: do intervalo, ninguém disse nada
    assert world.look("hours", day=_in(12).isoformat()).read.splitlines()[:2] == [
        f"Horário de {_day(12)}: fechado (Férias coletivas)", f"Volta a abrir {_day(21)}: das 8h às 19h, sem intervalo"]
    shut = world.look("menu", group="tudo", day=_in(1).isoformat()).read        # treino r17, c15: a IA pulava o dia fechado, que só ela leu
    assert shut == (f"Estamos fechados nesse dia (Feriado). Escolha outra data. Recebi {_in(1):%d/%m/%Y}, e hoje é {_in(0):%d/%m/%Y}. "
                    "A pessoa não leu isto: se o dia que ela disse é esse mesmo, diga a ela.")


def test_a_shop_without_hours_says_it_does_not_know(world):
    world.shop.opening_hours = {}
    world.shop.save()
    assert _hours(world, 1) == "a casa não informou o horário"


@pytest.mark.parametrize("day", ["amanhã", "2026-02-30", "2020-01-01", "2999-01-01"])
def test_the_menu_refuses_the_days_the_site_refuses(world, day):
    told = world.look("menu", group="tudo", day=day).read
    assert told.startswith(chosen_day(day)[1])
    year = f"Recebi {day[8:]}/01/{day[:4]}, e hoje é {_in(0):%d/%m/%Y}.{reading.UNREAD}"        # o ano errado se vê
    assert told.endswith(year) is ("-01-01" in day) is (reading.UNREAD in told)


def test_the_hours_never_answer_for_a_day_of_the_wrong_year(world):
    gone, far = _in(8) - timedelta(days=365), _in(8)
    told = world.look("hours", day=gone.isoformat()).read
    assert told == f"Esse dia já passou, e o horário dele não vale. Recebi {gone:%d/%m/%Y}, e hoje é {_in(0):%d/%m/%Y}."
    assert _said(world.look("hours", day=far.isoformat()), "Recebi") == f"{far:%d/%m/%Y}, e hoje é {_in(0):%d/%m/%Y}."
    assert "Recebi" not in world.look("hours", day=_in(1).isoformat()).read        # a mesa já mostra estes dias, com o ano


def test_a_day_with_special_hours_has_the_menu_of_the_site(world):
    """A véspera tem horário próprio, e não é dia fechado."""
    world.shop.defaults = {**(world.shop.defaults or {}), "closed_dates": [
        {"date": _in(3).isoformat(), "label": "Véspera", "closed": False, "open": "09:00", "close": "13:00"}]}
    world.shop.save()
    assert chosen_day(_in(3).isoformat())[1] is None
    assert f"Pão de campanha, {_day(3)}" in world.look("menu", group="tudo", day=_in(3).isoformat()).read


# ── alergia ──────────────────────────────────────────────────────────────────


def _answers(view, of: str = "Pão de campanha, alérgenos") -> dict[str, str]:
    """Alérgeno -> a resposta da casa, como a vista a escreve."""
    found = {}
    for part in _said(view, f"{of}:").split("; "):
        for says in ("pode levar", "não sei dizer se leva", "a receita não leva", "leva"):
            if part.startswith(says):
                found |= dict.fromkeys(part.removeprefix(says).strip().split(", "), says)
                break
    return found


def test_every_allergen_of_the_house_has_an_answer(world):
    answers = _answers(world.look("product", sku="PAO"))
    assert set(answers) == set(ALERGENOS_CANONICOS)
    assert answers["leite"] == "não sei dizer se leva"        # ninguém informou, e o silêncio não libera


def test_the_answers_are_the_ones_of_the_shop_policy(world):
    pytest.importorskip("shopman.shop.policies.dietary", reason="entra com a branch concierge/loja-alergia")
    attributes.set(Product.objects.get(sku="PAO"), "alergenos", ["trigo"], source="manual", reviewed=True)
    view = world.look("product", sku="PAO")
    answers = _answers(view)
    assert (answers["trigo"], answers["leite"]) == ("leva", "a receita não leva")
    assert _said(view, "Pão de campanha, alérgenos").endswith(f"; {reading.CONTACT}")        # nunca um "não leva" sem o contato


def test_the_whole_kitchen_notice_goes_only_when_it_is_asked_and_in_the_words_of_the_house(world):
    """O aviso é longo: numa pergunta simples a IA o copiava inteiro. A quem tem alergia, ele sai como a casa o escreveu."""
    item = world.look("product", sku="PAO")
    assert NOTICE not in _table(item) and "o aviso inteiro da cozinha é a resposta de question com allergens" in item.read and "consulte" not in item.read
    view = world.look("question", about="allergens")
    asked, answer, rest = view.read.splitlines()        # a pergunta, a resposta e o fecho, juntos: o bloco vem depois na mesa
    assert asked.startswith("Pergunta que a casa responde: ") and NOTICE in answer and rest == reading.NOTHING_ELSE
    assert NOTICE in view.blocks[0].text and view.blocks[0].read == "[a casa manda esta resposta inteira nesta mensagem]"
    world.shop.food_safety_notice = ""
    world.shop.save()
    assert "question com allergens" not in world.look("product", sku="PAO").read        # sem aviso, a pergunta não existe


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
    view = world.look("product", sku="PAO")
    prices = [_said(view, f"Pão de campanha, {group}, escolher de 0 a 1") for group in ("creme", "cobertura")]
    assert prices == ["leve (mais R$ 5,00)", "leve (mais R$ 9,00)"]


@pytest.mark.parametrize(("creams", "milk"), [
    ({"nata": ["leite"], "fruta": []}, ("leite (conforme a escolha)", "leva")),
    ({"segredo": None, "fruta": []}, ("leite (conforme a escolha)", "não sei dizer se leva")),
    ({"fruta": []}, ("leite", "a receita não leva")),
])
def test_a_mandatory_choice_counts_in_the_answer_of_the_item(world, creams, milk):
    """O cliente come o item montado: o "não leva" vale para ele inteiro, e não só para a receita."""
    pytest.importorskip("shopman.shop.policies.dietary", reason="entra com a branch concierge/loja-alergia")
    _options(("creme", 1, creams), ("extra", 0, {"ovo": ["ovos"]}))
    view = world.look("product", sku="PAO")
    answers = _answers(view)
    assert milk in answers.items() and answers["trigo"] == "leva"
    assert not any(says == "leva" for name, says in answers.items() if "ovos" in name)        # o adicional se diz à parte
    assert _answers(view, "Pão de campanha, alérgenos só da escolha ovo")["ovos"] == "leva"


def test_what_comes_in_a_set_counts_in_the_answer_of_the_set(world):
    pytest.importorskip("shopman.shop.policies.dietary", reason="entra com a branch concierge/loja-alergia")
    journey.seed_bundle("COMBO", "Combo", 3000, [(Product.objects.get(sku="PAO"), 1)], collection=Collection.objects.get(ref="paes"))
    attributes.set(Product.objects.get(sku="COMBO"), "alergenos", [], source="manual", reviewed=True)
    attributes.set(Product.objects.get(sku="PAO"), "alergenos", ["leite"], source="manual", reviewed=True)
    assert _answers(world.look("product", sku="COMBO"), "Combo, alérgenos")["leite"] == "leva"


def test_what_is_sold_by_the_pack_is_counted_in_packs_and_says_how_many_it_brings(world):
    """Treino, k02 e k06: "5 pães para hot dog" virou "5 pacotes?", e "até 18 unidades", num pacote de 2, eram 36 pães."""
    breads, bread = Collection.objects.get(ref="paes"), Product.objects.get(sku="PAO")
    journey.seed_bundle("PAO4", "Pão de campanha (pc. 4un.)", 9000, [(bread, 4)], collection=breads)
    journey.seed_bundle("COMBO", "Combo", 3000, [(bread, 1), (Product.objects.get(sku="BOLO"), 1)], collection=breads)
    site, view = world.api("storefront/products/PAO4/")["product"], world.look("product", sku="PAO4")
    assert f"dá para pedir até {site['available_qty']} pacotes de 4" in view.read and "unidade" not in view.read, view.read
    assert _said(view, "Pão de campanha (pc. 4un.) vem com") == (
        "4x Pão de campanha; 1 pacote são 4, 2 são 8, 3 são 12")
    menu = world.look("menu", group="tudo", day=_in(0).isoformat())
    assert "pacotes de 4" in _said(menu, "Pão de campanha (pc. 4un.)") and "pacote" not in _said(menu, f"Pão de campanha, {_day(0)}")
    assert "pacote" not in world.look("product", sku="COMBO").read        # coisas diferentes juntas não são um pacote
    assert (reading.units(1, 4), reading.units(1, None)) == ("1 pacote de 4", "1 unidade")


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
    asked = [(Call("product", {"sku": "PAO"}), Call("order", {"order": world.buy().ref, "send": "link"})),
             Say(("O pão sai por R$ 25,00 e está disponível agora.",))]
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
    assert "O pão sai por R$ 25,00 e está disponível agora." in said and "Acompanhe por aqui: " in said
    assert "Acompanhe por aqui" not in out.read


def test_the_adapter_reads_no_text_and_stays_small():
    """O teto é o tamanho real, para o crescimento aparecer no diff. Subiu de 1812 para 1830 em 30/12/2026: linhas tinham sido
    espremidas (duas constantes sem relação na mesma, duas contas na mesma) só para caber, e voltaram a ser uma por linha. No
    mesmo dia, 1854: consultar o pedido e mandá-lo de novo passam a ser
    duas coisas, o dia diz quando não tem intervalo, o pacote se conta em pacotes, a sacola diz que
    ainda não é um pedido, e o endereço repetido diz que nada mudou. Em 31/12, 1855: o recibo diz "das 15h às 15h30"; e 1861: a
    raiz diz o que há hoje. No r8, 1864: e o que se escolhe em cada item; 1865: a
    recusa já pergunta; 1867: e até onde a casa entrega; 1871: o item com
    escolhas só entra dizendo-as, e o opcional não se pergunta; 1870: o nome já traz as escolhas; e 1871: a recusa do dia tem um texto só. Ainda
    em 31/12, 1884: a mesa diz quando se paga e o que o horário da casa quer dizer, e a escolha com a sacola vazia pergunta o quê;
    e 1898: até quando se cancela, e o pedido a pagar diz que a loja ainda o aceita; e 1931: o endereço diz se
    a casa entrega ali, e a mesa sem itens é a do dia escolhido;
    e 1941: a hora que não serve não derruba o resto do que se pediu com ela; e 2003: a pessoa diz a hora, e quem acha o
    horário, ou diz por que não serve, é a loja, e não mais a IA; e 2008: a pergunta da sacola vazia sai no fim da vez, uma só; e 2017: os
    dias que se oferecem são os que a loja ainda aceita; e 2026: o link diz que é nele que se paga com Pix, quando o cartão não sai; e 2030: o que falta
    do endereço se pergunta antes do dia; e 2039: "pra já" é o primeiro horário que serve, e quem o acha é a loja; e 2040: com alergia
    avisada, a fala só sai inteira; e 2045: um horário só se convida, e o recibo não o diz duas vezes; e 2071: o único horário
    que serve, a casa põe, e com a hora escolhida o recibo cala a de cada item."""
    sources = [(Path(reading.__file__).parent / name).read_text(encoding="utf-8") for name in ("reading.py", "acting.py", "closing.py", "document.py")]
    imported = {alias.name for source in sources for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Import)
                for alias in node.names}
    assert "re" not in imported and sum(len(source.splitlines()) for source in sources) <= 2071
