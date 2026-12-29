"""O cardápio de qualquer canal, para a sacola dele e para um dia, sem request do site (DEV-2026-1808).

``build_catalog(channel_ref=..., session=..., target_date=...)`` é a porta: o que ela diz é o
que aquela sacola aceita. Cenário e relógio de ``test_leitura_igual_a_sacola``: terça, 17/11/2026.
"""

from __future__ import annotations

import inspect
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from shopman.storefront.tests.test_leitura_igual_a_sacola import (  # noqa: F401 (a fixture do relógio)
    CARTS,
    SATURDAY,
    TUESDAY,
    WEDNESDAY,
    _accepts,
    _cart,
    _clock,
    _shop,
)

pytestmark = pytest.mark.django_db


def _open(channel: str, key: str):
    from shopman.shop.services import cart

    return cart.get_open_session(session_key=key, channel_ref=channel)


def _door(channel: str, key: str, day):
    """O cardápio pela porta pública; ``None`` é o cardápio de hoje."""
    from shopman.storefront.presentation.catalog import build_catalog

    assert "session" in inspect.signature(build_catalog).parameters, "o cardápio só conhece a sacola do site"
    return build_catalog(channel_ref=channel, session=_open(channel, key), target_date=day)


@pytest.mark.parametrize("cart_name", ["vazia", "queijo quarta", "pacote quarta", "de tudo quarta", "pacote hoje"])
@pytest.mark.parametrize("channel", ["web", "whatsapp"])
def test_a_porta_diz_o_que_a_sacola_do_canal_aceita(channel, cart_name):
    _shop(channel, margin=0)
    lines, day = CARTS[cart_name]
    key = _cart(channel, lines, day)
    for asked in (None, WEDNESDAY, SATURDAY):
        items = _door(channel, key, asked).items
        assert {item.sku: item.qty_in_cart for item in items} == {
            sku: lines.get(sku, 0) for sku in ("BRIOCHE", "PACOTE", "QUEIJO")
        }
        for item in items:
            says = item.available_qty if item.can_add_to_cart else 0
            told = (channel, asked, item.sku, says)
            assert not says or _accepts(channel, key, item.sku, says, asked or TUESDAY), told
            assert not _accepts(channel, key, item.sku, says + 1, asked or TUESDAY), told


@pytest.mark.parametrize("day", [None, WEDNESDAY, SATURDAY])
def test_a_porta_e_o_site_dizem_o_mesmo_da_mesma_sacola(day):
    from django.contrib.auth.models import AnonymousUser

    from shopman.storefront.presentation.catalog import build_catalog

    _shop("web", margin=2)
    key = _cart("web", {"QUEIJO": 5, "PACOTE": 1}, WEDNESDAY)
    door = _door("web", key, day)
    request = SimpleNamespace(
        session={"cart_session_key": key}, customer=None, user=AnonymousUser(), GET={}, COOKIES={}, META={},
    )
    assert door.items == build_catalog(channel_ref="web", request=request, target_date=day).items


def test_a_linha_corrompida_na_sacola_nao_derruba_o_cardapio():
    from shopman.shop.projections import storefront_context
    from shopman.storefront.presentation.catalog import build_catalog

    assert "session" in inspect.signature(build_catalog).parameters, "o cardápio só conhece a sacola do site"
    _shop("web", margin=0)
    broken = SimpleNamespace(session_key="", items=[{"sku": "QUEIJO", "qty": 1, "line_total_q": "nao-numero"}], data={})
    with patch.object(storefront_context.logger, "warning") as said:
        items = build_catalog(channel_ref="web", session=broken).items
        assert storefront_context.session_pricing_hints(None, broken) == ("", 0)
    assert {item.sku for item in items} == {"BRIOCHE", "PACOTE", "QUEIJO"}
    assert "session_pricing_hints_failed" in said.call_args.args[0]


def _talk(lines: dict[str, int]):
    """A conversa com esta sacola de hoje. Os gestos rodam sem a guarda de autoridade, que tem testes próprios."""
    from shopman.shop.models import Conversation
    from shopman.storefront.concierge import tools

    _shop("whatsapp", margin=0)
    key = _cart("whatsapp", lines, TUESDAY)
    conversation = Conversation.objects.create(phone="+5543999990000", channel_ref="whatsapp", session_key=key)
    conversation._cart_authority = True  # o número provado: sem ele a leitura não conta com a sacola
    return tools, key, tools.ToolContext(conversation=conversation, channel_ref="whatsapp")


def test_a_busca_da_conversa_le_a_sacola_dela():
    """Com os 9 queijos de hoje na sacola, perguntar "queijo" respondia que não dá para pedir."""
    tools, _key, ctx = _talk({"QUEIJO": 9})
    [cheese] = [item for item in tools.search_storefront.__wrapped__(ctx, "queijo")["items"] if item["sku"] == "QUEIJO"]
    assert (cheese["can_order"], cheese["available_qty"]) == (True, 9)


def test_na_conversa_da_para_diminuir_o_que_a_propria_sacola_esgotou():
    """Com os 9 queijos de hoje na sacola, o cartão lia zero e a conversa recusava baixar para 5."""
    tools, key, ctx = _talk({"QUEIJO": 9})
    got = [bool(tools.set_item.__wrapped__(ctx, "QUEIJO", qty).get("ok")) for qty in (5, 9, 10)]
    assert got == [True, True, False]
    [line] = _open("whatsapp", key).items
    assert line["qty"] == 9
