"""A tela que a IA lê (DEV-2026-1812): a mesma da Loja, e só com o que é de quem provou o número."""
from datetime import timedelta
from importlib.util import find_spec

import pytest
from django.utils import timezone
from shopman.guestman.models import CustomerAddress
from shopman.offerman.models import Collection, CollectionItem, Listing, ListingItem, Product

from shopman.shop.models import DeliveryZone, Promotion, Shop
from shopman.storefront.concierge import tools
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401
    CHANNEL,
    SKU,
    conversation,
    ctx,
    customer,
    surface,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("service_hours_clock")]


@pytest.fixture
def screen(ctx, surface):  # noqa: F811
    shop = Shop.load()
    shop.opening_hours = {day: {"open": "07:00", "close": "19:00"} for day in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")}
    shop.save(update_fields=["opening_hours"])
    def build():
        assert find_spec("shopman.storefront.concierge.turn_screen"), "a tela do turno ainda não mora no repositório"
        from shopman.storefront.concierge.turn_screen import Screen
        return Screen(ctx, ["oi"])
    return build


@pytest.fixture
def home(customer):  # noqa: F811
    return CustomerAddress.objects.create(customer=customer, label="home", formatted_address="Rua Santos, 350 - Centro", route="Rua Santos", street_number="350",
                                          neighborhood="Centro", city="Londrina", state_code="PR", postal_code="86020-040", complement="apto 1")


def test_a_quantidade_e_a_da_loja_no_dia_e_o_que_ja_esta_na_sacola_continua_contando(screen, ctx):  # noqa: F811
    today = timezone.localdate()
    item = screen().scene().facts[SKU]
    assert (item["name"], item["price"], item[f"quantity@{today}"]) == ("Pão Francês", "R$ 0,90", "10")
    assert tools.execute("set_item", {"sku": SKU, "qty": 4}, ctx)["ok"]
    found = screen().scene()  # os 4 dele voltam para a conta dele
    assert (found.facts[SKU][f"quantity@{today}"], found.facts["cart"]["total"]) == ("10", "R$ 3,60")
    assert "PAO-FRANCES Pão Francês: 4 por R$ 3,60" in found.text


def test_o_texto_fixo_nao_muda_com_a_sacola(screen, ctx):  # noqa: F811
    fixed = (empty := screen()).shelf(), empty.voice()
    assert tools.execute("set_item", {"sku": SKU, "qty": 4}, ctx)["ok"]
    assert ((full := screen()).shelf(), full.voice()) == fixed
    assert "Nelson Boulangerie" in fixed[1] and "PAO-FRANCES | Pão Francês | R$ 0,90" in fixed[0]


def test_a_voz_e_a_da_casa_sem_a_ordem_de_formato_que_nao_e_voz(screen):
    from shopman.shop.services import copy_assist
    house = Shop.load()
    house.brand_voice = 'Tom acolhedor. Dizemos "Seria para entrega ou retirada?". Responda APENAS com o texto pedido, sem comentário. Obrigada, no feminino.'
    house.save(update_fields=["brand_voice"])
    voice = screen().voice()
    assert 'Tom acolhedor. Dizemos "Seria para entrega ou retirada?". Obrigada, no feminino.' in voice and "Responda APENAS" not in voice
    assert "Responda APENAS com o texto pedido" in copy_assist.brand_voice()  # quem pede um texto só continua lendo a ordem


def test_as_opcoes_dizem_entrega_e_retirada(screen):
    modes = screen().scene().choices["modes"]
    assert (modes.title, [option.label for option in modes.options]) == ("Seria para entrega ou retirada?", ["Entrega", "Retirada"])


def test_toda_ref_que_a_tela_oferece_a_loja_aceita(screen, ctx, home, monkeypatch):  # noqa: F811
    monkeypatch.setattr("shopman.shop.services.geocoding.forward_geocode", lambda _: (-23.31, -51.16))
    DeliveryZone.objects.create(shop=Shop.load(), name="Centro", zone_type=DeliveryZone.ZONE_TYPE_CEP_PREFIX, match_value="860", fee_q=500, is_active=True)
    assert tools.execute("set_item", {"sku": SKU, "qty": 1}, ctx)["ok"]
    goes = {"pickup": {"fulfillment_type": "pickup"}, "delivery": {"fulfillment_type": "delivery", "saved_address_pk": home.pk}}
    seen = set()
    for name, offered in screen().scene().choices.items():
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
def test_o_preco_desta_sacola_vale_para_todo_item(screen, ctx, asks):  # noqa: F811
    group = {"ref": "sabor", "label": "Sabor", "min": 1, "max": 1, "options": [{"ref": "mel", "label": "Mel", "price_q": 0}]}
    made = Product.objects.create(sku="BOLO", name="Bolo", base_price_q=1000, is_published=True, is_sellable=True, metadata={"option_groups": [group]} if asks else {})
    CollectionItem.objects.create(collection=Collection.objects.get(ref="paes"), product=made, sort_order=2)
    for listing in Listing.objects.all():
        ListingItem.objects.create(listing=listing, product=made, price_q=1000, is_published=True, is_sellable=True)
    since, until = (timezone.now() + timedelta(days=days) for days in (-1, 9))
    Promotion.objects.create(ref="so-entrega", name="Só entrega", type="percent", value=10, fulfillment_types=["delivery"], valid_from=since, valid_until=until)
    assert tools.execute("set_item", {"sku": SKU, "qty": 1}, ctx)["ok"] and screen().scene().facts["BOLO"]["price"] == "R$ 10,00"
    tools._set_session_data(ctx, tools._open_session(ctx).session_key, {"fulfillment_type": "delivery"})
    found = screen().scene()
    assert found.facts["BOLO"]["price"] == "R$ 9,00" and "preço nesta sacola: R$ 9,00" in next(row for row in found.text.split("\n") if "BOLO |" in row)


def test_as_formas_de_pagamento_sao_as_que_a_loja_oferece_agora(screen, settings):
    from shopman.storefront.presentation.checkout import _payment_methods
    def offered():
        return [(option.ref, option.label) for option in screen().scene().choices["payments"].options]
    assert offered() == [(m.ref, m.label) for m in _payment_methods(CHANNEL) if m.ref != "cash"] == [("pix", "Pix"), ("card", "Cartão")]
    settings.SHOPMAN_PAYMENT_ADAPTERS = {**settings.SHOPMAN_PAYMENT_ADAPTERS, "card": "disabled"}
    assert offered() == [("pix", "Pix")]


def test_numero_nao_provado_nao_ve_nome_endereco_nem_pedido(screen, ctx, home, monkeypatch):  # noqa: F811
    monkeypatch.setattr(tools, "order_status", lambda ctx: {"orders": [{
        "order_ref": "WHA-281226-M50", "title": "Falta só o pagamento", "message": "Pague para confirmar.", "total": "R$ 9,00", "items": ["10 Pão"],
        "when": "amanhã, a partir das 9h", "tracking_url": "/x", "created_at": "28/12 10h", "needs_payment": False, "status": "new", "paid": "aguardando",
        "received": "", "due": "", "deadline_at": None, "delivery": False}]})
    known = screen().scene()
    assert known.facts["customer"] == {"name": "Ana"} and "addresses" in known.choices
    order = known.facts["WHA-281226-M50"]
    assert (order["state"], order["total"], order["when"]) == ("Pedido WHA-281226-M50: Falta só o pagamento. Pague para confirmar.", "R$ 9,00", "amanhã, a partir das 9h")
    assert "Rua Santos" not in known.text  # a IA sabe que há endereço, não qual
    ctx.conversation._cart_authority = ctx.conversation._commercial_authority = False
    stranger = screen().scene()
    assert not {"customer", "WHA-281226-M50"} & set(stranger.facts) and "addresses" not in stranger.choices
    assert "Ana" not in stranger.text and "WHA-281226-M50" not in stranger.text
    assert "ainda não foi confirmado" in stranger.text and stranger.facts["site"]["link"]
    assert SKU in stranger.facts  # o cardápio é público


def test_a_observacao_chega_a_ia_sem_telefone_nem_documento(screen, ctx):  # noqa: F811
    from shopman.shop.services import cart
    personal = ("99912", "3456", "123.456", "302")
    assert tools.execute("set_item", {"sku": SKU, "qty": 4}, ctx)["ok"]
    session = tools._open_session(ctx)
    cart.set_line_notes(session_key=session.session_key, channel_ref=CHANNEL, line_id=tools._line_for_sku(session, SKU)["line_id"],
                        notes="sem fatiar, avisar (43) 99912-3456")
    tools._set_session_data(ctx, session.session_key, {"order_notes": "deixar com a dona Marta do 302. CPF 123.456.789-09"})
    text = (one := screen()).scene().text
    assert "observações: sem fatiar, avisar [número 1] (Pão Francês); deixar com a dona Marta do [número 3]. CPF [número 2]" in text
    assert not [each for each in personal if each in text]
    assert one.as_written("[número 1]") == "(43) 99912-3456"


def test_o_numero_nao_provado_nao_ve_a_sacola_que_ficou_aberta(screen, ctx):  # noqa: F811
    assert tools.execute("set_item", {"sku": SKU, "qty": 4}, ctx)["ok"]
    tools._set_session_data(ctx, tools._open_session(ctx).session_key, {"order_notes": "interfone 302"})
    ctx.conversation._commercial_authority = ctx.conversation._cart_authority = False
    found = (one := screen()).scene()
    assert "cart" not in found.facts and "Sacola: vazia." in found.text and one._bag() == {}
    assert "302" not in found.text and "4 por" not in found.text


def test_com_os_pedidos_desligados_no_gestor_a_ia_sabe_antes_de_montar_a_sacola(screen):
    from shopman.shop.models import Channel
    said = "A loja desligou os pedidos por esta conversa agora"
    assert said not in screen().scene().text
    Channel.objects.filter(ref=CHANNEL).update(is_active=False)
    assert said in screen().scene().text


def test_a_sacola_do_site_so_se_oferece_se_da_para_trazer(screen, monkeypatch, settings):
    monkeypatch.setattr(tools, "site_cart", lambda _: object())
    for enabled in (True, False):
        settings.SHOPMAN_CONCIERGE = {**settings.SHOPMAN_CONCIERGE, "transfer_enabled": enabled}
        assert ("`bring_site_cart`" in screen().scene().text) is enabled
