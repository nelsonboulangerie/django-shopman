"""Menuboard — a arte da casa vem da config do canal, não do código (DEV-2026-249)."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from django.test import Client
from shopman.offerman.models import Collection, CollectionItem, Product

from shopman.shop.config import ChannelConfig
from shopman.shop.projections.menuboard import build_menuboard
from shopman.shop.tests._display import display_channel

TZ = ZoneInfo("America/Sao_Paulo")

BOARD = {
    "title": "Menu Café",
    "lead": ["Peça aqui no balcão", "Servimos na mesa"],
    "seal": "Preparamos na hora",
    "seal_icon": "clock",
    "footer": "Produção artesanal sujeita à disponibilidade de ingredientes.",
    "texture": "paint",
    "sections": [{"ref": "quentes", "subtitle": ["Chaud", "Hot", "ホット"], "icon": "hot"}],
    "photos": ["CAP"],
}


@pytest.fixture
def cafe(db):
    channel = display_channel("tv-cafe", "TV do Café", collections=["quentes"], prices_from="pdv")
    channel.config["display"]["board"] = dict(BOARD)
    channel.save(update_fields=["config"])
    quentes = Collection.objects.create(ref="quentes", name="Bebidas quentes", is_active=True)
    for sku, name, url in (
        ("CAP", "Cappuccino", "https://img.example/cap.webp"),
        ("SP", "Espresso", "https://img.example/sp.webp"),
    ):
        product = Product.objects.create(
            sku=sku, name=name, unit="un", base_price_q=1200,
            is_published=True, is_sellable=True, image_url=url,
        )
        CollectionItem.objects.create(collection=quentes, product=product)
    return channel


def test_board_config_is_a_declared_display_key():
    config = ChannelConfig.from_dict({"display": {"board": dict(BOARD)}})
    assert config.display.board["title"] == "Menu Café"


def test_title_and_art_come_from_the_channel_config(cafe):
    board = build_menuboard("tv-cafe")
    assert board.title == "Menu Café"  # não o nome interno "TV do Café"
    assert board.art.lead == ("Peça aqui no balcão", "Servimos na mesa")
    assert board.art.seal == "Preparamos na hora"
    assert board.art.seal_icon == "clock"
    assert board.art.texture == "paint"
    group = board.groups[0]
    assert group.ref == "quentes"
    assert group.subtitle == ("Chaud", "Hot", "ホット")
    assert group.icon == "hot"


def test_only_the_chosen_skus_carry_a_photo(cafe):
    items = {it.sku: it for it in build_menuboard("tv-cafe").groups[0].items}
    assert items["CAP"].image_url == "https://img.example/cap.webp"
    assert items["SP"].image_url == ""


def test_twisted_art_config_falls_back_without_breaking_the_tv(cafe):
    cafe.config["display"]["board"] = {
        "title": 42, "lead": "Peça aqui", "seal_icon": "rocket", "texture": "neon",
        "sections": {"quentes": {"icon": "hot"}}, "photos": "CAP",
    }
    cafe.save(update_fields=["config"])
    board = build_menuboard("tv-cafe")
    assert board.title == "TV do Café"
    assert board.art.lead == ("Peça aqui",)
    assert board.art.seal_icon == "" and board.art.texture == ""
    assert board.groups[0].subtitle == () and board.groups[0].icon == ""
    assert {it.sku for it in board.groups[0].items if it.image_url} == {"CAP"}


def test_continued_section_keeps_its_subtitle_and_icon(cafe):
    cafe.config["display"].update({"rotate_seconds": 20, "items_per_page": 1})
    cafe.save(update_fields=["config"])
    pages = build_menuboard("tv-cafe").pages
    assert len(pages) == 2
    second = pages[1].groups[0]
    assert second.title == "Bebidas quentes (cont.)"
    assert second.subtitle == ("Chaud", "Hot", "ホット") and second.icon == "hot"


def test_unavailable_item_is_left_out_of_the_server_paint(cafe, settings):
    settings.SHOPMAN_MENUBOARD_PUBLIC = True
    Product.objects.filter(sku="SP").update(is_sellable=False)
    html = Client().get("/menuboard/tv-cafe/").content.decode()
    server_block = html.split('id="menuboard-server"')[1].split('id="menuboard-root"')[0]
    assert "Cappuccino" in server_block
    assert "Espresso" not in server_block
    assert "Chaud ◆ Hot ◆ ホット" in server_block


def test_sleep_screen_says_when_the_shop_opens(db, settings):
    from shopman.shop.models import Shop

    shop = Shop.objects.create(
        name="Nelson Boulangerie",
        timezone="America/Sao_Paulo",
        opening_hours={"monday": {"open": "07:00", "close": "18:00"}, "tuesday": {"open": "07:00", "close": "18:00"}},
    )
    channel = display_channel("tv", "TV do Café", collections=[], prices_from="pdv")
    channel.shop = shop
    channel.config["display"]["automatic"] = {"enabled": True, "idle_messages": ["Atendimento encerrado."]}
    channel.config["display"]["board"] = {"title": "Menu Café"}
    channel.save(update_fields=["shop", "config"])

    board = build_menuboard("tv", now=datetime(2026, 9, 28, 20, 0, tzinfo=TZ))  # segunda, 20h

    assert board.is_sleeping is True
    assert board.title == "Menu Café"
    assert board.sleep_opens == "amanhã às 7h"


def test_closed_vocabulary_as_list_or_object_is_discarded(cafe):
    """Ícone ou textura vindos como lista/objeto (o descritor só valida as chaves) não derrubam a TV."""
    cafe.config["display"]["board"] = {
        "seal_icon": ["clock"], "texture": {"paint": True},
        "sections": [{"ref": "quentes", "icon": ["hot"]}],
    }
    cafe.save(update_fields=["config"])
    board = build_menuboard("tv-cafe")
    assert board.art.seal_icon == "" and board.art.texture == ""
    assert board.groups[0].icon == ""


def test_house_text_cannot_close_the_initial_script(cafe, settings):
    settings.SHOPMAN_MENUBOARD_PUBLIC = True
    cafe.config["display"]["board"]["title"] = "</script><script>window.x=1</script>"
    cafe.save(update_fields=["config"])
    html = Client().get("/menuboard/tv-cafe/").content.decode()
    initial = html.split('id="menuboard-initial" type="application/json">')[1].split("</script>")[0]
    assert "<" not in initial and "\\u003C/script\\u003E" in initial


def test_board_without_available_items_says_so(cafe, settings):
    settings.SHOPMAN_MENUBOARD_PUBLIC = True
    Product.objects.update(is_sellable=False)
    html = Client().get("/menuboard/tv-cafe/").content.decode()
    server_block = html.split('id="menuboard-server"')[1].split('id="menuboard-root"')[0]
    assert "Sem itens no momento." in server_block
    assert "Bebidas quentes" not in server_block
