"""A tela que a IA lê (DEV-2026-1812): a mesma da Loja, e só com o que é de quem provou o número."""
from datetime import timedelta
from importlib.util import find_spec

import pytest
from django.utils import timezone
from shopman.guestman.models import CustomerAddress
from shopman.offerman.models import Collection, CollectionItem, Listing, ListingItem, Product

from shopman.shop.models import Channel, DeliveryZone, Promotion, Shop
from shopman.shop.services import cart, copy_assist
from shopman.storefront.concierge import tools
from shopman.storefront.tests import test_concierge_engine as engine

CHANNEL, SKU = engine.CHANNEL, engine.SKU
conversation, ctx, customer, surface = engine.conversation, engine.ctx, engine.customer, engine.surface
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("service_hours_clock")]


@pytest.fixture
def screen(ctx, surface):
    shop = Shop.load()
    shop.opening_hours = {day: {"open": "07:00", "close": "19:00"} for day in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")}
    shop.save(update_fields=["opening_hours"])
    def build():
        assert find_spec("shopman.storefront.concierge.turn_screen"), "a tela do turno ainda não mora no repositório"
        from shopman.storefront.concierge.turn_screen import Screen
        return Screen(ctx, ["oi"])
    return build


@pytest.fixture
def home(customer):
    return CustomerAddress.objects.create(customer=customer, label="home", formatted_address="Rua Santos, 350 - Centro", route="Rua Santos", street_number="350",
                                          neighborhood="Centro", city="Londrina", state_code="PR", postal_code="86020-040", complement="apto 1")


def test_a_quantidade_e_a_da_loja_no_dia_e_o_que_ja_esta_na_sacola_continua_contando(screen, ctx):
    today = timezone.localdate()
    item = screen().scene().facts[SKU]
    assert (item["name"], item["price"], item[f"quantity@{today}"]) == ("Pão Francês", "R$ 0,90", "10")
    assert tools.execute("set_item", {"sku": SKU, "qty": 4}, ctx)["ok"]
    found = screen().scene()  # os 4 dele voltam para a conta dele
    assert (found.facts[SKU][f"quantity@{today}"], found.facts["cart"]["total"]) == ("10", "R$ 3,60")
    assert "PAO-FRANCES Pão Francês: 4 por R$ 3,60" in found.text


def test_o_texto_fixo_nao_muda_com_a_sacola(screen, ctx):
    fixed = (empty := screen()).shelf(), empty.voice()
    assert tools.execute("set_item", {"sku": SKU, "qty": 4}, ctx)["ok"]
    assert ((full := screen()).shelf(), full.voice()) == fixed
    assert "Nelson Boulangerie" in fixed[1] and "PAO-FRANCES | Pão Francês | R$ 0,90" in fixed[0]


def test_a_voz_e_a_da_casa_sem_a_ordem_de_formato_que_nao_e_voz(screen):
    house = Shop.load()
    house.brand_voice = 'Tom acolhedor. Dizemos "Seria para entrega ou retirada?". Responda APENAS com o texto pedido, sem comentário. Obrigada, no feminino.'
    house.save(update_fields=["brand_voice"])
    voice = screen().voice()
    assert 'Tom acolhedor. Dizemos "Seria para entrega ou retirada?". Obrigada, no feminino.' in voice and "Responda APENAS" not in voice
    assert "Responda APENAS com o texto pedido" in copy_assist.brand_voice()  # quem pede um texto só continua lendo a ordem


def test_toda_ref_que_a_tela_oferece_a_loja_aceita(screen, ctx, home, monkeypatch):
    monkeypatch.setattr("shopman.shop.services.geocoding.forward_geocode", lambda _: (-23.31, -51.16))
    DeliveryZone.objects.create(shop=Shop.load(), name="Centro", zone_type=DeliveryZone.ZONE_TYPE_CEP_PREFIX, match_value="860", fee_q=500, is_active=True)
    assert tools.execute("set_item", {"sku": SKU, "qty": 1}, ctx)["ok"]
    goes = {"pickup": {"fulfillment_type": "pickup"}, "delivery": {"fulfillment_type": "delivery", "saved_address_pk": home.pk}}
    seen, choices = set(), screen().scene().choices
    assert (choices["modes"].title, [option.label for option in choices["modes"].options]) == ("Seria para entrega ou retirada?", ["Entrega", "Retirada"])
    for name, offered in choices.items():
        group, day, mode = (name.split(":") + ["", ""])[:3]
        seen |= {(group, mode)}
        for ref in [option.ref for option in offered.options]:
            told = (tools.review_order(ctx, payment_method=ref) if group == "payments" else tools.set_fulfillment(ctx, **(
                goes["pickup"] | {"delivery_date": ref} if group == "days" else goes[ref] if group == "modes"
                else {"fulfillment_type": "delivery", "saved_address_pk": int(ref.removeprefix("address:"))} if group == "addresses"
                else goes[mode or "pickup"] | {"delivery_date": day, "slot_ref": ref})))
            assert told["ok"] and told.get("payment_method", ref) == ref, (name, ref, told)
    assert seen >= {("days", ""), ("modes", ""), ("payments", ""), ("addresses", ""), ("times", "pickup"), ("times", "delivery")}


@pytest.mark.parametrize("asks", [False, True], ids=["sem limite", "com escolha"])
def test_o_preco_desta_sacola_vale_para_todo_item_e_so_para_quem_provou_o_numero(screen, ctx, asks):
    group = {"ref": "sabor", "label": "Sabor", "min": 1, "max": 1, "options": [{"ref": "mel", "label": "Mel", "price_q": 0}]}
    made = Product.objects.create(sku="BOLO", name="Bolo", base_price_q=1000, is_published=True, is_sellable=True, metadata={"option_groups": [group]} if asks else {})
    CollectionItem.objects.create(collection=Collection.objects.get(ref="paes"), product=made, sort_order=2)
    for listing in Listing.objects.all():
        ListingItem.objects.create(listing=listing, product=made, price_q=1000, is_published=True, is_sellable=True)
    Promotion.objects.create(ref="so-entrega", name="Só entrega", type="percent", value=10, fulfillment_types=["delivery"], valid_from=timezone.now() - timedelta(days=1), valid_until=timezone.now() + timedelta(days=9))
    assert tools.execute("set_item", {"sku": SKU, "qty": 1}, ctx)["ok"] and screen().scene().facts["BOLO"]["price"] == "R$ 10,00"
    tools._set_session_data(ctx, tools._open_session(ctx).session_key, {"fulfillment_type": "delivery", "order_notes": "interfone 302"})
    found = screen().scene()
    assert found.facts["BOLO"]["price"] == "R$ 9,00" and "preço nesta sacola: R$ 9,00" in next(row for row in found.text.split("\n") if "BOLO |" in row)
    ctx.conversation._cart_authority = ctx.conversation._commercial_authority = False  # a sacola aberta pode ser de outro: o preço é o do visitante
    bare = (one := screen()).scene()
    assert bare.facts["BOLO"]["price"] == "R$ 10,00" and tools.search_storefront(ctx, "bolo")["items"][0]["price_q"] == 1000
    assert tools._catalog_item(ctx, "BOLO").quote.final_unit_price_q == 1000 and tools.cart_day(ctx) is None and tools.view_cart(ctx)["message"].startswith("Sua sacola está guardada.")  # nunca "vazia" para quem pôs algo
    assert "cart" not in bare.facts and "Sacola: não abre por aqui." in bare.text and one._bag() == {} and "302" not in bare.text


def test_as_formas_de_pagamento_sao_as_que_a_loja_oferece_agora(screen, settings):
    from shopman.storefront.presentation.checkout import _payment_methods
    def offered():
        return [(option.ref, option.label) for option in screen().scene().choices["payments"].options]
    assert offered() == [(m.ref, m.label) for m in _payment_methods(CHANNEL) if m.ref != "cash"] == [("pix", "Pix"), ("card", "Cartão")]
    settings.SHOPMAN_PAYMENT_ADAPTERS = {**settings.SHOPMAN_PAYMENT_ADAPTERS, "card": "disabled"}
    assert offered() == [("pix", "Pix")]


def test_numero_nao_provado_nao_ve_nome_endereco_nem_pedido(screen, ctx, home, monkeypatch):
    monkeypatch.setattr(tools, "order_status", lambda ctx: {"orders": [{
        "order_ref": "WHA-281226-M50", "title": "Falta só o pagamento", "message": "Pague para confirmar.", "total": "R$ 9,00", "items": ["10 Pão"],
        "when": "amanhã, a partir das 9h", "tracking_url": "/x", "created_at": "28/12 10h", "needs_payment": False, "status": "new", "paid": "aguardando",
        "received": "", "due": "", "deadline_at": None, "delivery": False, "actions": []}]})
    from shopman.storefront.tests.test_sacola_aberta_em_outro_canal import _web_cart
    known = screen().scene()
    assert _web_cart(home.customer) and tools.view_cart(ctx)["open_elsewhere"][0]["subtotal"] == "R$ 1,80"
    assert known.facts["customer"] == {"name": "Ana"} and "addresses" in known.choices and "Rua Santos" not in known.text  # a IA sabe que há endereço, não qual
    assert tuple(known.facts["WHA-281226-M50"][key] for key in ("state", "total", "when")) == ("Pedido WHA-281226-M50: Falta só o pagamento. Pague para confirmar.", "R$ 9,00", "amanhã, a partir das 9h")
    ctx.conversation._cart_authority = ctx.conversation._commercial_authority = False
    stranger = screen().scene()
    assert "open_elsewhere" not in tools.view_cart(ctx)  # nem que há sacola no site, nem o valor dela
    assert not {"customer", "WHA-281226-M50"} & set(stranger.facts) and "addresses" not in stranger.choices and "Ana" not in stranger.text and "WHA-281226-M50" not in stranger.text
    assert "ainda não foi confirmado" in stranger.text and stranger.facts["site"]["link"] and SKU in stranger.facts  # o cardápio é público


def test_o_pedido_com_dia_e_sem_horario_diz_o_dia(ctx):
    from shopman.orderman.models import Order
    for ref, more in (("COM-DIA", {"delivery_date": "2026-12-29"}), ("SEM-DIA", {})):
        Order.objects.create(ref=ref, channel_ref=CHANNEL, session_key=ref, data={"customer_ref": ctx.conversation.customer_ref, "fulfillment_type": "delivery", **more})
    assert {o["order_ref"]: o.get("when") for o in tools.order_status(ctx)["orders"]} == {"COM-DIA": "terça-feira, 29/12", "SEM-DIA": ""}


def test_a_observacao_chega_a_ia_sem_telefone_nem_documento(screen, ctx):
    assert tools.execute("set_item", {"sku": SKU, "qty": 4}, ctx)["ok"]
    session = tools._open_session(ctx)
    cart.set_line_notes(session_key=session.session_key, channel_ref=CHANNEL, line_id=tools._line_for_sku(session, SKU)["line_id"],
                        notes="sem fatiar, avisar (43) 99912-3456")
    tools._set_session_data(ctx, session.session_key, {"order_notes": "deixar com a dona Marta do 302. CPF 123.456.789-09"})
    text = screen().scene().text
    assert "observações: sem fatiar, avisar [telefone omitido] (Pão Francês); deixar com a dona Marta do 302. CPF [documento omitido]" in text
    assert not [each for each in ("99912", "3456", "123.456") if each in text]


def test_com_os_pedidos_desligados_a_ia_sabe_e_ele_segue_vendo_a_sacola(screen, ctx, settings):
    said = "A loja desligou os pedidos por esta conversa agora"
    assert said not in screen().scene().text and tools.execute("set_item", {"sku": SKU, "qty": 4}, ctx)["ok"]
    Channel.objects.filter(ref=CHANNEL).update(is_active=False)
    assert said in screen().scene().text
    Channel.objects.filter(ref=CHANNEL).update(is_active=True)
    ctx.conversation._cart_authority = ctx.conversation._commercial_authority = False  # a casa em só leitura: o número segue provado
    settings.SHOPMAN_CONCIERGE = {**settings.SHOPMAN_CONCIERGE, "read_only": True}
    assert said in (found := screen().scene().text) and "4 por R$ 3,60" in found and tools.view_cart(ctx)["count"]


def test_a_sacola_do_site_so_se_oferece_se_da_para_trazer(screen, monkeypatch, settings):
    monkeypatch.setattr(tools, "site_cart", lambda _: object())
    for enabled in (True, False):
        settings.SHOPMAN_CONCIERGE = {**settings.SHOPMAN_CONCIERGE, "transfer_enabled": enabled}
        assert ("`bring_site_cart`" in screen().scene().text) is enabled
