"""Saldo menor que 1 do que se vende por unidade é esgotado; por peso, é saldo (#5857).

O croque tira 0,2 do pão: com 0,8 na vitrine, o PDV e a loja mostravam o pão como
disponível, e a venda de 1 era recusada.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.utils import timezone
from shopman.offerman.models import Listing, ListingItem, Product, ProductComponent
from shopman.stockman import stock
from shopman.stockman.models import Hold, Position

from shopman.shop.models import Channel, Shop

pytestmark = pytest.mark.django_db

PAO = "PAO"


@pytest.fixture(autouse=True)
def casa(db):
    Shop.objects.create(name="Loja", brand_name="Loja")
    for ref in ("pdv", "web"):
        Channel.objects.update_or_create(
            ref=ref, defaults={"name": ref, "is_active": True, "config": {"stock": {"safety_margin": 0}}},
        )
        Listing.objects.create(ref=ref, name=ref, is_active=True)
    Position.objects.create(ref="vitrine", name="Vitrine", is_saleable=True)


def _produto(unit: str, *, sku: str = PAO, policy: str = "planned_ok") -> Product:
    product = Product.objects.create(
        sku=sku, name=sku, unit=unit, base_price_q=2000, availability_policy=policy, is_published=True, is_sellable=True,
    )
    for listing in Listing.objects.all():
        ListingItem.objects.create(listing=listing, product=product, price_q=2000)
    return product


def _entra(qty: str, *, day=None) -> None:
    stock.receive(
        quantity=Decimal(qty), sku=PAO, position=Position.objects.get(ref="vitrine"), target_date=day, reason="teste",
    )


def _pdv(sku: str = PAO) -> tuple[bool, int | None]:
    """``(esgotado, restam)``, o que a grade do PDV mostra."""
    from shopman.backstage.projections.pos import _grid_stock

    sold_out, left, _batches = _grid_stock([sku])
    return sku in sold_out, left.get(sku)


def _loja(sku: str = PAO):
    """O cartão do cardápio."""
    from shopman.storefront.presentation.catalog import build_catalog_items_for_skus

    [item] = build_catalog_items_for_skus([sku], channel_ref="web")
    return item


@pytest.mark.parametrize(("unit", "policy", "tem", "pdv", "na_loja"), [
    ("un", "planned_ok", "0.8", (True, None), False),
    ("un", "planned_ok", "1.8", (False, 1), True),
    ("un", "demand_ok", "0.8", (False, None), True),
    ("kg", "planned_ok", "0.5", (False, 0), True),
])
def test_as_duas_telas(unit, policy, tem, pdv, na_loja):
    _produto(unit, policy=policy)
    _entra(tem)
    item = _loja()
    assert (_pdv(), item.can_add_to_cart) == (pdv, na_loja)
    assert (item.availability.value == "unavailable") is not na_loja


def test_com_fornada_de_hoje_o_pao_volta_a_venda():
    _produto("un")
    _entra("0.8")
    _entra("10", day=timezone.localdate())
    assert _pdv() == (False, 10)


def test_kit_que_leva_meia_peca_ainda_se_monta():
    pao = _produto("un")
    kit = _produto("un", sku="KIT")
    ProductComponent.objects.create(parent=kit, component=pao, qty=Decimal("0.5"))
    _entra("0.8")
    assert _loja("KIT").can_add_to_cart is True
    assert _pdv("KIT")[0] is False
    from shopman.shop.services import availability

    assert availability.reserve("KIT", Decimal("1"), session_key="s", channel_ref="web")["ok"] is True
    assert Hold.objects.get().quantity == Decimal("0.5")


def test_o_zero_e_a_dezena_do_kit_saem_legiveis():
    """A conta do kit divide o saldo: 0 / 2.000 e 100 / 2.000 sairiam "0E+3" e "5E+1" na leitura pública."""
    from shopman.shop.services.weighed_sale import sellable_qty

    assert [str(sellable_qty("KIT", Decimal(saldo) / Decimal("2.000"))) for saldo in ("0", "100")] == ["0", "50"]


def test_o_reservado_da_propria_sacola_conta():
    """Quem pôs o último pão na sacola não vê o cartão virar esgotado."""
    from shopman.shop.projections import catalog_context
    from shopman.shop.services import availability

    _produto("un")
    _entra("1.8")
    assert availability.reserve(PAO, Decimal("1"), session_key="s", channel_ref="web")["ok"] is True
    raw = catalog_context.orderable_for_skus([PAO], channel_ref="web")[PAO]
    own = catalog_context.orderable_for_skus([PAO], channel_ref="web", session_key="s")[PAO]
    assert catalog_context.basic_availability(own, is_sellable=True, low_stock_threshold=0).can_add_to_cart is True
    assert catalog_context.basic_availability(raw, is_sellable=True, low_stock_threshold=0).can_add_to_cart is False


def test_a_loja_oferece_a_fornada_de_amanha_e_nao_o_pao_comecado():
    from shopman.shop.projections import catalog_context

    _produto("un")
    raw = {"sku": PAO, "is_tracked": True, "is_planned": True, "availability_policy": "planned_ok",
           "available": Decimal("0.8"), "ready_physical": Decimal("0.8"), "total_promisable": Decimal("10")}
    got = catalog_context.basic_availability(raw, is_sellable=True, low_stock_threshold=0)
    assert (got.status, got.available_qty) == ("planned_ok", 10)


@pytest.mark.parametrize(("tem", "diz", "oferece"), [
    ("0.8", "Não está disponível agora.", False), ("1.8", "Estoque disponível agora: 1 unidade disponível.", True),
])
def test_a_recusa_da_sacola_fala_em_peca_inteira(client, tem, diz, oferece):
    _produto("un")
    _entra(tem)
    body = client.put(f"/api/v1/cart/skus/{PAO}/", data={"qty": 3}, content_type="application/json").json()
    assert body["detail"] == diz
    assert ("set_available_qty" in [action["ref"] for action in body["actions"]]) is oferece


@pytest.mark.parametrize(("unit", "oferece"), [("un", "1"), ("kg", "1.8")])
def test_o_estoque_repartido_que_acaba_no_meio_oferece_peca_inteira(monkeypatch, unit, oferece):
    """Dois lotes somam 3 e outra compra leva um pedaço entre a conferência e a reserva: coube 1,8."""
    from shopman.shop.services import availability

    _produto(unit)
    _entra("1.5")
    balcao = Position.objects.create(ref="balcao", name="Balcão", is_saleable=True)
    stock.receive(quantity=Decimal("1.5"), sku=PAO, position=balcao, reason="teste")
    coube = {"ok": False, "hold_ids": [], "available_qty": Decimal("1.8")}
    monkeypatch.setattr(availability, "_reserve_across_quants", lambda **_: coube)
    for pede in (availability.reserve, availability.reconcile):
        assert pede(PAO, Decimal("2"), session_key="s", channel_ref="web")["available_qty"] == Decimal(oferece)


@pytest.mark.parametrize("tem", ["0.8", "1", "1.8", "3", None])
@pytest.mark.parametrize("unit", ["un", "kg"])
def test_cada_saldo_responde_a_cada_pedido_inteiro(unit, tem):
    """Aprova o que cabe, e o teto dito é o que dá para vender (``None`` é sem teto)."""
    from shopman.shop.projections import catalog_context
    from shopman.shop.services import availability

    _produto(unit, policy="planned_ok" if tem else "demand_ok")
    _entra(tem or "0.8")
    raw = catalog_context.availability_for_skus([PAO], channel_ref="web")[PAO]
    teto = tem and (Decimal(tem) // 1 if unit == "un" else Decimal(tem))
    for pede in map(Decimal, range(1, 5)):
        cabe = tem is None or pede <= Decimal(tem)
        caso = (unit, tem, pede)
        one, many = availability.decide(PAO, pede, channel_ref="web"), availability.decide_many([(PAO, pede)], channel_ref="web")
        for got in (one, *many):
            assert (got["approved"], got["orderable_ceiling"]) == (cabe, teto), caso
        assert catalog_context.session_line_promise(PAO, pede, raw) == (cabe, teto), caso
        for porta in (availability.reserve, availability.reconcile):
            got = porta(PAO, pede, session_key=f"s{pede}", channel_ref="web")
            assert (got["ok"], Hold.objects.exists()) == (cabe, cabe), (porta.__name__, caso, got)
            assert cabe or got["available_qty"] == teto, (porta.__name__, caso, got)
            Hold.objects.all().delete()
