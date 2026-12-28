"""O que o cardápio diz que dá para pedir é o que a sacola aceita (DEV-2026-1806).

A tela lê; a sacola decide. Aqui cada leitura é conferida com a sacola de verdade: a
quantidade dita tem de entrar e uma a mais tem de ser recusada, tudo desfeito em seguida.
Para outro dia, a sacola faz o que o "Trocar" faz: muda inteira (``cart.change_cart_day``),
e o item que não cabe lá fica de fora.

Relógio fixo: terça, 17/11/2026, 10h em São Paulo.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from django.core.cache import cache
from django.db import transaction

from shopman.storefront.tests._pickup_slots import PICKUP_SLOTS

pytestmark = pytest.mark.django_db

TUESDAY, WEDNESDAY, SATURDAY = date(2026, 11, 17), date(2026, 11, 18), date(2026, 11, 21)
NOW = datetime(2026, 11, 17, 10, 0, tzinfo=ZoneInfo("America/Sao_Paulo")).astimezone(ZoneInfo("UTC"))
SKUS = ("QUEIJO", "BRIOCHE", "PACOTE")

#: O que já está na sacola, e para que dia.
CARTS = {
    "vazia": ({}, TUESDAY),
    "queijo hoje": ({"QUEIJO": 5}, TUESDAY),
    "queijo quarta": ({"QUEIJO": 5}, WEDNESDAY),
    "queijo no limite": ({"QUEIJO": 7}, WEDNESDAY),
    "brioche hoje": ({"BRIOCHE": 4}, TUESDAY),
    "brioche quarta": ({"BRIOCHE": 3}, WEDNESDAY),
    "pacote hoje": ({"PACOTE": 2}, TUESDAY),
    "pacote quarta": ({"PACOTE": 2}, WEDNESDAY),
    "pacote no limite": ({"PACOTE": 4}, WEDNESDAY),
    "de tudo quarta": ({"BRIOCHE": 3, "PACOTE": 2, "QUEIJO": 2}, WEDNESDAY),
    "pacote que não cabe hoje": ({"PACOTE": 4, "BRIOCHE": 1}, WEDNESDAY),
}


@pytest.fixture(autouse=True)
def _clock():
    with patch("django.utils.timezone.now", return_value=NOW):
        cache.clear()
        yield
    cache.clear()


def _shop(channel: str, *, margin: int) -> None:
    """Queijo que dura semanas (9), brioche de um dia (hoje 7, quarta 10, sábado 11) e o pacote de 2 brioches."""
    from shopman.offerman.models import Listing, ListingItem, Product, ProductComponent
    from shopman.stockman.models import Batch, Position, Quant

    from shopman.shop.models import Channel, Shop

    shop = Shop.load() or Shop.objects.create(name="Casa", defaults={"pickup_slots": PICKUP_SLOTS})
    days = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday")
    shop.opening_hours = {day: {"open": "07:00", "close": "18:00"} for day in days}
    shop.save(update_fields=["opening_hours"])
    Channel.objects.update_or_create(
        ref=channel, defaults={"name": channel, "is_active": True, "config": {"stock": {"safety_margin": margin}}},
    )
    shelf, _ = Position.objects.get_or_create(ref="vitrine", defaults={"name": "Vitrine", "is_saleable": True})
    listing, _ = Listing.objects.get_or_create(ref=channel, defaults={"name": channel, "is_active": True})
    made = {}
    for sku, life in (("QUEIJO", None), ("BRIOCHE", 1), ("PACOTE", 1)):
        made[sku] = Product.objects.create(
            sku=sku, name=sku, base_price_q=900, is_published=True, is_sellable=True, shelf_life_days=life,
        )
        ListingItem.objects.create(listing=listing, product=made[sku], price_q=900)
    ProductComponent.objects.create(parent=made["PACOTE"], component=made["BRIOCHE"], qty=2)
    Batch.objects.create(ref="HOJE", sku="BRIOCHE", production_date=TUESDAY, quality_grade_ref="standard")
    Quant.objects.create(sku="QUEIJO", position=shelf, _quantity=Decimal(9))
    Quant.objects.create(sku="BRIOCHE", position=shelf, batch="HOJE", _quantity=Decimal(7))
    Quant.objects.create(sku="BRIOCHE", position=None, target_date=WEDNESDAY, _quantity=Decimal(10))
    Quant.objects.create(sku="BRIOCHE", position=None, target_date=SATURDAY, _quantity=Decimal(11))


def _cart(channel: str, lines: dict[str, int], day: date) -> str:
    from shopman.shop.services import cart

    key = None
    for sku, qty in lines.items():
        _, key = cart.add_item(
            session_key=key, channel_ref=channel, origin_channel=channel, sku=sku, qty=qty,
            unit_price_q=900, chosen_date=day,
        )
    return key or cart.get_or_create_session(session_key=None, channel_ref=channel, origin_channel=channel)[1]


def _menu(channel: str, key: str, day: date) -> dict[str, int]:
    """O teto que o cardápio mostra a esta sacola no dia (hoje é o cardápio sem data)."""
    from shopman.offerman.models import Product

    from shopman.storefront.presentation import catalog

    states = catalog._build_items(
        list(Product.objects.filter(sku__in=SKUS)), channel_ref=channel, popular=set(), session_total_q=0,
        fulfillment_type="", session_key=key, target_date=None if day == TUESDAY else day,
    )
    return {item.sku: item.available_qty if item.can_add_to_cart else 0 for item in states}


def _accepts(channel: str, key: str, sku: str, qty: int, day: date) -> bool:
    """A sacola aceita ``qty`` deste item no dia? Pelos gestos da loja, e desfeito no fim."""
    from shopman.shop.services import cart

    def line():
        session = cart.get_open_session(session_key=key, channel_ref=channel)
        return next((item for item in session.items if item["sku"] == sku), None)

    if day == TUESDAY and line() and qty <= line()["qty"]:
        return True  # o cardápio sem dia não tira da sacola o que ela já tem para o dia dela
    with transaction.atomic():
        try:
            session = cart.get_open_session(session_key=key, channel_ref=channel)
            if (cart._cart_date(session) or TUESDAY) != day:
                if line():
                    cart.remove_item(session_key=key, channel_ref=channel, line_id=line()["line_id"], sku=sku)
                try:
                    cart.change_cart_day(session_key=key, channel_ref=channel, chosen=day)
                except cart.CartDayChangeRefused as refused:
                    cart.change_cart_day(
                        session_key=key, channel_ref=channel, chosen=day,
                        without_skus=[item["ref"] for item in refused.items],
                    )
            if line():
                cart.update_qty(session_key=key, channel_ref=channel, line_id=line()["line_id"], sku=sku, qty=qty)
            else:
                cart.add_item(
                    session_key=key, channel_ref=channel, origin_channel=channel, sku=sku, qty=qty,
                    unit_price_q=900, chosen_date=day,
                )
            return True
        except cart.CartUnavailableError:
            return False
        finally:
            transaction.set_rollback(True)


def _wrong(channel: str, key: str) -> list[tuple]:
    """Cada leitura que a sacola desmente: ``(dia, item, o que o cardápio disse)``."""
    out = []
    for day in (TUESDAY, WEDNESDAY, SATURDAY):
        for sku, says in _menu(channel, key, day).items():
            fits = says == 0 or _accepts(channel, key, sku, says, day)
            if not fits or _accepts(channel, key, sku, says + 1, day):
                out.append((day.isoformat(), sku, says))
    return out


@pytest.mark.parametrize("cart_name", CARTS)
@pytest.mark.parametrize(("channel", "margin"), [("web", 0), ("web", 2), ("whatsapp", 0), ("whatsapp", 2), ("pdv", 0)])
def test_o_cardapio_diz_o_que_a_sacola_aceita(channel, margin, cart_name):
    _shop(channel, margin=margin)
    lines, day = CARTS[cart_name]
    if margin and cart_name == "pacote hoje":
        lines = {"PACOTE": 1}
    key = _cart(channel, lines, day)
    assert _wrong(channel, key) == []


@pytest.mark.parametrize("day", [TUESDAY, WEDNESDAY])
@pytest.mark.parametrize("channel", ["web", "whatsapp"])
def test_a_margem_desconta_uma_vez_quando_a_vitrine_baixa_depois_da_reserva(channel, day):
    """Reservou 5 de 9; a vitrine caiu para 6 com margem 2. No dia dela guarda as 5; em outro dia refaz, e cabem 4."""
    from shopman.stockman import stock
    from shopman.stockman.models import Quant

    _shop(channel, margin=2)
    key = _cart(channel, {"QUEIJO": 5}, day)
    stock.adjust(Quant.objects.get(sku="QUEIJO"), Decimal(6), reason="vendeu no balcão")
    assert _wrong(channel, key) == []
    assert (_menu(channel, key, day)["QUEIJO"], _menu(channel, key, SATURDAY)["QUEIJO"]) == (5, 4)


@pytest.mark.parametrize("cart_name", CARTS)
def test_a_pagina_do_produto_diz_o_mesmo_que_o_cardapio(cart_name):
    from types import SimpleNamespace

    from shopman.storefront.presentation.product_detail import build_product_detail

    _shop("web", margin=0)
    lines, day = CARTS[cart_name]
    key = _cart("web", lines, day)
    today = _menu("web", key, TUESDAY)
    request = SimpleNamespace(session={"cart_session_key": key}, customer=None, user=None, GET={}, COOKIES={}, META={})
    for sku in SKUS:
        page = build_product_detail(sku=sku, channel_ref="web", request=request)
        assert (page.available_qty if page.can_add_to_cart else 0) == today[sku], sku


def test_o_cardapio_nao_consulta_o_banco_por_item_reservado(django_assert_max_num_queries):
    """Outro dia é o caminho mais longo da conta: três linhas reservadas custam o mesmo que uma."""
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    _shop("web", margin=0)
    one, three = (_cart("web", lines, WEDNESDAY) for lines in ({"QUEIJO": 1}, {"QUEIJO": 1, "BRIOCHE": 1, "PACOTE": 1}))
    _menu("web", one, SATURDAY)  # aquece os caches do processo
    with CaptureQueriesContext(connection) as queries:
        _menu("web", one, SATURDAY)
    with django_assert_max_num_queries(len(queries)):
        _menu("web", three, SATURDAY)
