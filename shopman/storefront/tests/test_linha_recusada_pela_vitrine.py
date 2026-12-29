"""O item fora de venda sai da conta igual na leitura e na troca de dia da sacola (DEV-2026-1998).

O pacote leva 2 brioches e 1 geleia, e a fornada de quarta tem 10 brioches. Se a casa parou de
vender o pacote ou a geleia dele, a troca para quarta deixa o pacote de fora e sobram os 10.
"""

from __future__ import annotations

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from shopman.offerman.models import Listing, ListingItem, Product, ProductComponent
from shopman.stockman.models import Position, Quant

from shopman.storefront.tests import test_leitura_igual_a_sacola as igual

CARTS, TUESDAY, WEDNESDAY, SATURDAY = igual.CARTS, igual.TUESDAY, igual.WEDNESDAY, igual.SATURDAY
_cart, _clock, _menu, _shop, _wrong = igual._cart, igual._clock, igual._menu, igual._shop, igual._wrong
pytestmark = pytest.mark.django_db


def _with_jam(channel: str, *, counted: bool = True, inside: tuple[str, ...] = ()) -> None:
    """O pacote leva também 1 geleia, à venda. ``counted``: com estoque contado, e reserva. ``inside``: os subpacotes no caminho."""
    _shop(channel, margin=0)
    jam = Product.objects.create(sku="GELEIA", name="GELEIA", base_price_q=900, is_published=True, is_sellable=True)
    parts = [Product.objects.create(sku=sku, name=sku, is_published=True, is_sellable=True) for sku in inside] + [jam]
    for parent, part in zip([Product.objects.get(sku="PACOTE"), *parts], parts, strict=False):
        ProductComponent.objects.create(parent=parent, component=part, qty=1)
    ListingItem.objects.create(listing=Listing.objects.get(ref=channel), product=jam, price_q=900)
    if counted:
        Quant.objects.create(sku="GELEIA", position=Position.objects.get(ref="vitrine"), _quantity=5)


def _change(who: str, how: str) -> None:
    here = "vitrine" in how
    rows = ListingItem.objects.filter(product__sku=who) if here else Product.objects.filter(sku=who)
    rows.delete() if "ausente" in how else rows.update(**{"is_published" if "fora do ar" in how else "is_sellable": False})


SEVEN = ("N1", "N2", "N3", "N4", "N5", "N6")  # do pacote à geleia são sete níveis: o cadastro aceita criar nessa ordem
HOWS = ("pausado na vitrine", "ausente da vitrine", "pausado no cadastro", "fora do ar no cadastro")
SWEEP = [(None, {}), *(((who, how), {}) for who in ("PACOTE", "GELEIA", "BRIOCHE") for how in HOWS)]
JAM = [change for change, _ in SWEEP if change is None or change[0] == "GELEIA"]
SWEEP += [(change, {"counted": False, "inside": way}) for change in JAM for way in ((), ("CESTA",), SEVEN)]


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


@pytest.mark.parametrize(("change", "jam"), SWEEP)
def test_o_que_o_cardapio_oferece_e_o_que_a_troca_de_dia_aceita(change, jam):
    """Para cada sacola: o número de cada item cabe, um a mais não, e a troca recusa quem o cardápio fechou."""
    from django.db import transaction

    _with_jam("web", **jam)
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
@pytest.mark.parametrize(("inside", "again"), [
    ((), ()), (("CESTA",), ()), (SEVEN, ()), (SEVEN, ("PACOTE", "N4")), (SEVEN, ("N5", "N1")),
], ids=["direto no pacote", "subpacote", "sete níveis", "subpacote repetido", "círculo gravado à força"])
def test_a_geleia_pausada_fecha_o_pacote_e_devolve_o_brioche(channel, inside, again):
    """Os cenários do revisor: sem estoque contado, a geleia não tem reserva para ser lida."""
    _with_jam(channel, counted=False, inside=inside)
    key = _cart(channel, {"PACOTE": 1, "BRIOCHE": 1}, TUESDAY)
    if again:  # ``bulk_create`` não passa pela recusa de círculo do cadastro
        parent, part = (Product.objects.get(sku=sku) for sku in again)
        ProductComponent.objects.bulk_create([ProductComponent(parent=parent, component=part, qty=1)])
    _change("GELEIA", "pausado na vitrine")
    shown = _menu(channel, key, WEDNESDAY)
    assert (shown["PACOTE"], shown["BRIOCHE"]) == (0, 10)
    assert _swap_leaves_out(channel, key, WEDNESDAY) == {"PACOTE"}


def test_a_pergunta_da_venda_nao_cresce_com_a_sacola():
    """Três linhas a mais na sacola não abrem consulta nova à vitrine."""
    _with_jam("web")

    def reads(lines) -> int:
        key = _cart("web", lines, TUESDAY)
        with CaptureQueriesContext(connection) as seen:
            _menu("web", key, WEDNESDAY)
        return sum("offerman_listingitem" in query["sql"] for query in seen)

    assert reads({"QUEIJO": 1}) == reads({"QUEIJO": 1, "PACOTE": 1, "BRIOCHE": 1, "GELEIA": 1})
