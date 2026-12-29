"""A sacola reserva o que o pacote consome de verdade, em qualquer nível (#6405, #6422).

O pacote com outro pacote dentro era aberto um nível só: a reserva pedia estoque do pacote de dentro, que
não tem, e a sacola recusava com tudo à venda. A composição em círculo derrubava a página.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.core.cache import cache
from shopman.offerman.models import Listing, ListingItem, Product, ProductComponent
from shopman.orderman.exceptions import ValidationError
from shopman.orderman.models import Order, Session
from shopman.orderman.services.commit import CommitService
from shopman.orderman.tests.commit_support import seal_for
from shopman.stockman import stock
from shopman.stockman.models import Hold, Position

from shopman.backstage.models import OperatorAlert
from shopman.shop.models import Channel, Shop
from shopman.shop.services import stock as order_stock
from shopman.shop.services.public_shelf import bundles_using

pytestmark = pytest.mark.django_db

#: Cada árvore: {pacote: {item: quanto leva}}. O pão se repete em todo nível; a fita não tem estoque contado.
ARVORES = {
    1: {"CESTA": {"PAO": 2, "GELEIA": 1, "FITA": 1}},
    2: {"CESTA": {"PAO": 1, "CAIXA": 2}, "CAIXA": {"PAO": 1, "GELEIA": 1, "FITA": 1}},
    3: {"CESTA": {"PAO": 1, "CAIXA": 1}, "CAIXA": {"PAO": 1, "TRIO": 2}, "TRIO": {"PAO": 1, "GELEIA": 1, "FITA": 1}},
}
#: O que uma cesta leva de cada item contado, somados os ramos.
CONSOME = {1: {"PAO": 2, "GELEIA": 1}, 2: {"PAO": 3, "GELEIA": 2}, 3: {"PAO": 4, "GELEIA": 2}}


@pytest.fixture(autouse=True)
def _limite_de_tentativas_zerado(client):
    client.raise_request_exception = False
    cache.clear()
    yield
    cache.clear()


def _casa(niveis: int, tem: dict[str, int]) -> None:
    Shop.objects.create(name="Loja", brand_name="Loja")
    Channel.objects.create(ref="web", name="web", is_active=True, config={"stock": {"safety_margin": 0}})
    vitrine = Position.objects.create(ref="vitrine", name="Vitrine", is_saleable=True)
    itens = {
        sku: Product.objects.create(sku=sku, name=sku, base_price_q=2000, is_published=True, is_sellable=True)
        for sku in ("PAO", "GELEIA", "FITA", *ARVORES[niveis])
    }
    ListingItem.objects.create(listing=Listing.objects.create(ref="web", name="web", is_active=True), product=itens["CESTA"], price_q=2000)
    for pacote, leva in ARVORES[niveis].items():
        for sku, qty in leva.items():
            ProductComponent.objects.create(parent=itens[pacote], component=itens[sku], qty=qty)
    for sku, qty in tem.items():
        quant = stock.receive(quantity=Decimal(qty or 1), sku=sku, position=vitrine, reason="teste")
        if not qty:
            stock.adjust(quant, Decimal("0"), reason="acabou")


def _poe(client, qty: int):
    return client.put("/api/v1/cart/skus/CESTA/", data={"qty": qty}, content_type="application/json")


def _reservado(**filtro) -> dict[str, int]:
    total: dict[str, int] = {}
    for hold in Hold.objects.filter(status__in=("pending", "confirmed"), **filtro):
        total[hold.sku] = total.get(hold.sku, 0) + int(hold.quantity)
    return total


def _fecha() -> str:
    session = Session.objects.get(state="open")
    session.data = {**session.data, "payment": {"method": "cash"}}
    session.save()
    try:
        CommitService.commit(
            session_key=session.session_key, channel_ref="web", idempotency_key="fecha",
            seal=seal_for(session.session_key, "web"), channel_config={},
        )
    except ValidationError as recusa:
        return recusa.code
    return "fechado"


@pytest.mark.parametrize("niveis", ARVORES)
@pytest.mark.parametrize("cestas", [1, 3], ids=["última unidade", "com folga"])
def test_incluir_mudar_tirar_e_fechar_reservam_o_que_o_pacote_consome(client, niveis, cestas):
    leva = CONSOME[niveis]
    # Um pão a menos do que a próxima cesta pede: só a soma dos ramos percebe.
    _casa(niveis, {"PAO": leva["PAO"] * (cestas + 1) - 1, "GELEIA": leva["GELEIA"] * (cestas + 1)})

    for qty in (1, cestas, 1, 0, cestas):
        assert _poe(client, qty).status_code == 200, qty
        assert _reservado() == ({sku: n * qty for sku, n in leva.items()} if qty else {}), qty

    recusa = _poe(client, cestas + 1)
    assert (recusa.status_code, recusa.json().get("failed_sku"), recusa.json().get("available_qty")) == (409, "PAO", cestas)
    assert _reservado() == {sku: n * cestas for sku, n in leva.items()}

    assert _fecha() == "fechado"
    order = Order.objects.get()
    assert _reservado() == {sku: n * cestas for sku, n in leva.items()}
    assert {entry["sku"] for entry in order.data["hold_ids"]} == {*leva, "FITA"}
    order_stock.fulfill(order)
    sobra = {quant.sku: int(quant.quantity) for quant in Position.objects.get(ref="vitrine").quants.all()}
    assert (_reservado(), sobra) == ({}, {"PAO": leva["PAO"] - 1, "GELEIA": leva["GELEIA"]})


@pytest.mark.parametrize("niveis", ARVORES)
def test_item_zerado_recusa_dizendo_qual_e_nao_deixa_reserva(client, niveis):
    _casa(niveis, {"PAO": 20, "GELEIA": 0})

    recusa = _poe(client, 1)

    assert (recusa.status_code, recusa.json().get("failed_sku"), recusa.json().get("available_qty")) == (409, "GELEIA", 0)
    assert _reservado() == {}
    assert "CESTA" in bundles_using("GELEIA")


@pytest.mark.parametrize("niveis", ARVORES)
@pytest.mark.parametrize("qty", [0, 1, 3])
def test_composicao_que_mudou_depois_da_reserva_devolve_o_que_saiu(client, niveis, qty):
    _casa(niveis, {"PAO": 20, "GELEIA": 20})
    assert _poe(client, 2).status_code == 200
    ProductComponent.objects.filter(component__sku="GELEIA").delete()

    assert (_poe(client, qty).status_code, _reservado()) == (200, {"PAO": CONSOME[niveis]["PAO"] * qty} if qty else {})


@pytest.mark.parametrize("niveis", ARVORES)
def test_circulo_gravado_recusa_avisa_a_equipe_uma_vez_e_deixa_tirar(client, niveis):
    _casa(niveis, {"PAO": 20, "GELEIA": 20})
    assert _poe(client, 1).status_code == 200
    # O cadastro recusa o círculo; o ``bulk_create`` não passa por ele.
    fundo = Product.objects.get(sku=list(ARVORES[niveis])[-1])
    ProductComponent.objects.bulk_create([ProductComponent(parent=fundo, component=Product.objects.get(sku="CESTA"), qty=1)])

    assert _poe(client, 2).status_code == 409
    assert _fecha() == "insufficient_supply"
    assert [client.get("/api/v1/storefront/menu/").status_code for _ in range(2)] == [200, 200]
    avisos = OperatorAlert.objects.filter(type="catalog_bundle_circle")
    assert avisos.count() == 1 and "CESTA" in avisos.get().message
    assert (_poe(client, 0).status_code, _reservado()) == (200, {})


@pytest.mark.parametrize("niveis", [2, 3])
def test_pacote_de_dentro_pausado_depois_da_reserva_nao_fecha(client, niveis):
    _casa(niveis, {"PAO": 20, "GELEIA": 20})
    assert _poe(client, 1).status_code == 200
    Product.objects.filter(sku=list(ARVORES[niveis])[-1]).update(is_sellable=False)

    assert _fecha() == "insufficient_supply"
