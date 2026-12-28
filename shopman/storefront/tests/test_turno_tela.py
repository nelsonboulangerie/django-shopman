"""A tela que a IA lê (DEV-2026-1812): a mesma da Loja, e só com o que é de quem provou o número."""
from importlib.util import find_spec

import pytest
from django.utils import timezone
from shopman.guestman.models import CustomerAddress

from shopman.shop.models import Shop
from shopman.storefront.concierge import tools
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 - fixtures
    CHANNEL,
    SKU,
    conversation,
    ctx,
    customer,
    surface,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("service_hours_clock")]


DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


@pytest.fixture
def screen(ctx, surface):  # noqa: F811
    shop = Shop.load()
    shop.opening_hours = {day: {"open": "07:00", "close": "19:00"} for day in DAYS}
    shop.save(update_fields=["opening_hours"])

    def build():
        assert find_spec("shopman.storefront.concierge.turn_screen"), "a tela do turno ainda não mora no repositório"
        from shopman.storefront.concierge.turn_screen import Screen

        return Screen(ctx, ["oi"])

    return build


def test_a_quantidade_e_a_da_loja_no_dia_e_o_que_ja_esta_na_sacola_continua_contando(screen, ctx):  # noqa: F811
    today = timezone.localdate()
    item = screen().scene().facts[SKU]
    assert (item["name"], item["price"], item[f"quantity@{today}"]) == ("Pão Francês", "R$ 0,90", "10")
    assert tools.execute("set_item", {"sku": SKU, "qty": 4}, ctx)["ok"]
    found = screen().scene()
    assert found.facts[SKU][f"quantity@{today}"] == "10"  # os 4 dele voltam para a conta dele
    assert found.facts["cart"]["total"] == "R$ 3,60"
    assert "PAO-FRANCES Pão Francês: 4 por R$ 3,60" in found.text


def test_o_texto_fixo_nao_muda_com_a_sacola(screen, ctx):  # noqa: F811
    empty = screen()
    fixed = empty.shelf(), empty.voice()
    assert tools.execute("set_item", {"sku": SKU, "qty": 4}, ctx)["ok"]
    full = screen()
    assert (full.shelf(), full.voice()) == fixed
    assert "Nelson Boulangerie" in fixed[1] and "PAO-FRANCES | Pão Francês | R$ 0,90" in fixed[0]


def test_a_voz_e_a_da_casa_sem_a_ordem_de_formato_que_nao_e_voz(screen):
    from shopman.shop.services import copy_assist

    house = Shop.load()
    house.brand_voice = ('Tom acolhedor. Dizemos "Seria para entrega ou retirada?". Responda APENAS com o texto pedido, sem aspas, sem rótulo '
                         "e sem comentário. Obrigada, no feminino.")
    house.save(update_fields=["brand_voice"])
    voice = screen().voice()
    assert 'Tom acolhedor. Dizemos "Seria para entrega ou retirada?". Obrigada, no feminino.' in voice and "Responda APENAS" not in voice
    assert "Responda APENAS com o texto pedido" in copy_assist.brand_voice()  # quem pede um texto só continua lendo a ordem


def test_as_opcoes_dizem_entrega_e_retirada(screen):
    modes = screen().scene().choices["modes"]
    assert {option.label for option in modes.options} <= {"Entrega", "Retirada"}
    assert modes.title.startswith("Seria para ") and "receber" not in modes.title


def test_as_formas_de_pagamento_sao_as_que_a_loja_oferece_agora(screen, settings):
    from shopman.storefront.presentation.checkout import _payment_methods

    def offered():
        return [option.ref for option in screen().scene().choices["payments"].options]

    assert offered() == [m.ref for m in _payment_methods(CHANNEL) if m.ref != "cash"] == ["pix", "card"]
    settings.SHOPMAN_PAYMENT_ADAPTERS = {**settings.SHOPMAN_PAYMENT_ADAPTERS, "card": "disabled"}
    assert offered() == [m.ref for m in _payment_methods(CHANNEL) if m.ref != "cash"] == ["pix"]


def test_numero_nao_provado_nao_ve_nome_endereco_nem_pedido(screen, ctx, customer, monkeypatch):  # noqa: F811
    CustomerAddress.objects.create(customer=customer, label="home", formatted_address="Rua Santos, 350 - Centro", route="Rua Santos",
                                   street_number="350", neighborhood="Centro", city="Londrina", state_code="PR", postal_code="86020-040")
    monkeypatch.setattr(tools, "order_status", lambda ctx: {"orders": [{
        "order_ref": "WHA-281226-M50", "title": "Pronto", "message": "", "total": "R$ 9,00", "items": ["10 Pão"], "tracking_url": "/x",
        "created_at": "28/12 10h", "needs_payment": False}]})
    known = screen().scene()
    assert known.facts["customer"] == {"name": "Ana"} and "addresses" in known.choices and "WHA-281226-M50" in known.facts
    assert "Rua Santos" not in known.text  # a IA sabe que há endereço, não qual

    ctx.conversation._cart_authority = ctx.conversation._commercial_authority = False
    stranger = screen().scene()
    assert not {"customer", "WHA-281226-M50"} & set(stranger.facts) and "addresses" not in stranger.choices
    assert "Ana" not in stranger.text and "WHA-281226-M50" not in stranger.text
    assert "ainda não foi confirmado" in stranger.text and stranger.facts["site"]["link"]
    assert SKU in stranger.facts  # o cardápio é público
