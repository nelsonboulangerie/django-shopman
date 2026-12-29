"""O item fora de venda sai da conta igual na leitura e na troca de dia da sacola (DEV-2026-1998).

O pacote leva 2 brioches e 1 geleia, e a fornada de quarta tem 10 brioches. Se a casa parou de
vender o pacote ou a geleia dele, a troca para quarta deixa o pacote de fora e sobram os 10.
"""

from __future__ import annotations

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from shopman.storefront.tests.test_leitura_igual_a_sacola import (  # noqa: F401 (_clock é fixture)
    CARTS,
    SATURDAY,
    TUESDAY,
    WEDNESDAY,
    _cart,
    _clock,
    _menu,
    _shop,
    _wrong,
)

pytestmark = pytest.mark.django_db


def _with_jam(channel: str, *, counted: bool = True) -> None:
    """O pacote passa a levar também 1 geleia, à venda na vitrine. ``counted``: com estoque contado, e reserva."""
    from shopman.offerman.models import Listing, ListingItem, Product, ProductComponent
    from shopman.stockman.models import Position, Quant

    _shop(channel, margin=0)
    jam = Product.objects.create(sku="GELEIA", name="GELEIA", base_price_q=900, is_published=True, is_sellable=True)
    ProductComponent.objects.create(parent=Product.objects.get(sku="PACOTE"), component=jam, qty=1)
    ListingItem.objects.create(listing=Listing.objects.get(ref=channel), product=jam, price_q=900)
    if counted:
        Quant.objects.create(sku="GELEIA", position=Position.objects.get(ref="vitrine"), _quantity=5)


def _change(who: str, how: str) -> None:
    from shopman.offerman.models import ListingItem, Product

    product, here = Product.objects.filter(sku=who), ListingItem.objects.filter(product__sku=who)
    {
        "pausado na vitrine": lambda: here.update(is_sellable=False),
        "ausente da vitrine": lambda: here.delete(),
        "pausado no cadastro": lambda: product.update(is_sellable=False),
        "fora do ar no cadastro": lambda: product.update(is_published=False),
    }[how]()


HOWS = ("pausado na vitrine", "ausente da vitrine", "pausado no cadastro", "fora do ar no cadastro")
SWEEP = [(None, True), *(((who, how), True) for who in ("PACOTE", "GELEIA", "BRIOCHE") for how in HOWS)]
SWEEP += [(change, False) for change, _ in SWEEP if change is None or change[0] == "GELEIA"]


def _swap_leaves_out(channel: str, key: str, day) -> set[str]:
    """Quem a troca da sacola inteira para ``day`` nomeia como fora. Desfeito no fim."""
    from django.db import transaction

    from shopman.shop.services import cart

    with transaction.atomic():
        try:
            cart.change_cart_day(session_key=key, channel_ref=channel, chosen=day)
            return set()
        except cart.CartDayChangeRefused as refused:
            return {item["ref"] for item in refused.items}
        finally:
            transaction.set_rollback(True)


@pytest.mark.parametrize(("change", "counted"), SWEEP)
def test_o_que_o_cardapio_oferece_e_o_que_a_troca_de_dia_aceita(change, counted):
    """Para cada sacola: o número de cada item cabe, um a mais não, e a troca recusa quem o cardápio fechou."""
    from django.db import transaction

    _with_jam("web", counted=counted)
    who, how = change or ("", "")
    hidden = {who} if how == "ausente da vitrine" else set()  # sem card, o cardápio não diz número nenhum dele
    # O pacote pausado no cadastro ainda entra numa sacola nova: isso é da #6218, e não desta conta.
    unasked = hidden | ({who} if who == "PACOTE" and "cadastro" in how else set())
    found = []
    for name in ("brioche hoje", "pacote hoje", "pacote quarta", "de tudo quarta", "pacote que não cabe hoje"):
        lines, day = CARTS[name]
        with transaction.atomic():
            key = _cart("web", lines, day)
            if change:
                _change(who, how)
            others = sorted({WEDNESDAY, SATURDAY} - {day})
            found += [(name, *wrong) for wrong in _wrong("web", key, days=others) if wrong[1] not in unasked]
            for other in others:
                closed = {sku for sku, qty in _menu("web", key, other).items() if sku in lines and not qty} - hidden
                left_out = _swap_leaves_out("web", key, other) - hidden
                if closed != left_out:
                    found.append((name, other.isoformat(), "cardápio fecha", closed, "troca recusa", left_out))
            transaction.set_rollback(True)
    assert found == []


@pytest.mark.parametrize("channel", ["web", "whatsapp", "pdv"])
@pytest.mark.parametrize(("change", "counted", "left"), [
    (None, True, 8),
    (("PACOTE", "pausado na vitrine"), True, 10),
    (("GELEIA", "pausado na vitrine"), True, 10),
    (("GELEIA", "ausente da vitrine"), True, 8),
    # O cenário do revisor: sem estoque contado, a geleia não tem reserva para ser lida.
    (("GELEIA", "pausado na vitrine"), False, 10),
])
def test_o_brioche_so_desconta_o_pacote_que_vai_junto(channel, change, counted, left):
    _with_jam(channel, counted=counted)
    key = _cart(channel, {"PACOTE": 1, "BRIOCHE": 1}, TUESDAY)
    if change:
        _change(*change)
    assert _menu(channel, key, WEDNESDAY)["BRIOCHE"] == left


def test_a_pergunta_da_venda_nao_cresce_com_a_sacola():
    """Três linhas a mais na sacola não abrem consulta nova à vitrine."""
    _with_jam("web")

    def reads(lines) -> int:
        key = _cart("web", lines, TUESDAY)
        with CaptureQueriesContext(connection) as seen:
            _menu("web", key, WEDNESDAY)
        return sum("offerman_listingitem" in query["sql"] for query in seen)

    assert reads({"QUEIJO": 1}) == reads({"QUEIJO": 1, "PACOTE": 1, "BRIOCHE": 1, "GELEIA": 1})
