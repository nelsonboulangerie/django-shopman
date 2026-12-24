"""#3547: o aviso de insumo que faltou na venda fecha pelo fato, e a falta seguinte avisa.

No ``main`` de antes o aviso (um por insumo) não tinha fato que o fechasse: depois do
primeiro, toda falta seguinte daquele insumo ficava muda, mesmo com o estoque acertado
no meio.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from shopman.craftsman.models import ProductionMode, Recipe, RecipeItem
from shopman.offerman.models import Product
from shopman.orderman.models import Order, OrderItem
from shopman.stockman import Move, stock
from shopman.stockman.models import Position

from shopman.backstage.models import OperatorAlert
from shopman.shop.handlers.alert_resolution import resolve_alerts_ended_by_fact
from shopman.shop.models import Channel, Shop
from shopman.shop.services import made_to_order

pytestmark = pytest.mark.django_db

TYPE = "stock_sale_ingredient_short"


@pytest.fixture(autouse=True)
def casa(db):
    Shop.objects.create(name="Loja")
    Channel.objects.create(ref="pdv", name="PDV", is_active=True)


@pytest.fixture
def deposito():
    return Position.objects.create(ref="deposito-insumo", name="Depósito", is_saleable=False)


def _ficha(output_sku: str, input_sku: str) -> None:
    Product.objects.create(sku=output_sku, name=output_sku, base_price_q=500, is_published=True, is_sellable=True)
    recipe = Recipe.objects.create(
        ref=f"ficha-{output_sku.lower()}", name=output_sku, output_sku=output_sku, batch_size=Decimal("1"),
        is_active=True, production_mode=ProductionMode.MADE_TO_ORDER,
    )
    RecipeItem.objects.create(recipe=recipe, input_sku=input_sku, quantity=Decimal("155"), unit="g")


def _vende(ref: str, sku: str) -> None:
    order = Order.objects.create(
        ref=ref, channel_ref="pdv", session_key=f"SESS-{ref}", status=Order.Status.ACCEPTED, total_q=500, data={},
        snapshot={"items": [{"line_id": "1", "sku": sku, "qty": 1}]},
    )
    OrderItem.objects.create(order=order, line_id="1", sku=sku, name=sku, qty=1, unit_price_q=500, line_total_q=500)
    made_to_order.consume(order)


def _abertos():
    return OperatorAlert.objects.filter(type=TYPE, resolved_at__isnull=True)


def test_estoque_acertado_fecha_o_aviso_e_a_falta_seguinte_avisa_de_novo(deposito):
    _ficha("CAP", "LEITE")
    _vende("INS-1", "CAP")
    first = _abertos().get()

    resolve_alerts_ended_by_fact()
    assert _abertos().filter(pk=first.pk).exists(), "ninguém acertou o estoque ainda"

    milk = stock.receive(
        quantity=Decimal("155"), sku="LEITE", position=deposito, reason="Compra", kind=Move.Kind.BUY
    )
    resolve_alerts_ended_by_fact()
    first.refresh_from_db()
    assert first.resolved_by == "sistema: estoque do insumo acertado depois do aviso"

    _vende("INS-2", "CAP")
    milk.refresh_from_db()
    assert milk.quantity == 0
    _vende("INS-3", "CAP")
    assert "INS-3" in _abertos().get().message


def test_aviso_de_antes_sem_o_fim_da_chave_nao_duplica_e_fecha(deposito):
    old = OperatorAlert.objects.create(
        type=TYPE, severity="warning", message=f"Faltou LEITE no estoque.\n\nDedupe: {TYPE}:LEITE",
    )
    _ficha("CAP", "LEITE")
    _vende("INS-9", "CAP")
    assert _abertos().get() == old

    stock.receive(quantity=Decimal("10"), sku="LEITE", position=deposito, reason="Compra", kind=Move.Kind.BUY)
    resolve_alerts_ended_by_fact()
    assert not _abertos().exists()


@pytest.mark.parametrize(
    ("gesto", "fecha"),
    [("entrada", True), ("contagem_a_mais", True), ("contagem_a_menos", True),
     ("saida", False), ("transferencia", False), ("outro_insumo", False)],
)
def test_so_o_estoque_acertado_do_insumo_fecha(deposito, gesto, fecha):
    sku = "QUEIJO, MEIA-CURA"  # SKU com espaço e vírgula existe no cadastro
    vitrine = Position.objects.create(ref="vitrine-insumo", name="Vitrine", is_saleable=True)
    held = stock.receive(quantity=Decimal("100"), sku=sku, position=vitrine, reason="Compra", kind=Move.Kind.BUY)
    _ficha("SANDUICHE", sku)
    _vende("INS-4", "SANDUICHE")
    assert _abertos().count() == 1

    if gesto == "entrada":
        stock.receive(quantity=Decimal("5"), sku=sku, position=deposito, reason="Compra", kind=Move.Kind.BUY)
    elif gesto == "outro_insumo":
        stock.receive(quantity=Decimal("5"), sku="QUEIJO", position=deposito, reason="Compra", kind=Move.Kind.BUY)
    elif gesto == "saida":
        stock.issue(quantity=Decimal("5"), quant=held, reason="Consumo")
    elif gesto == "transferencia":
        stock.transfer(quantity=Decimal("5"), sku=sku, from_position=vitrine, to_position=deposito)
    else:
        stock.adjust(held, Decimal("120" if gesto == "contagem_a_mais" else "80"), "Contagem")
    resolve_alerts_ended_by_fact()

    assert _abertos().exists() is not fecha


def test_insumo_com_o_nome_contido_em_outro_tem_aviso_proprio():
    _ficha("SALADA", "TOMATE-CEREJA")
    _ficha("SANDUICHE", "TOMATE")
    _vende("INS-5", "SALADA")
    _vende("INS-6", "SANDUICHE")

    assert _abertos().count() == 2


@pytest.mark.parametrize("fim", ["", ":fim"], ids=["chave_antiga", "chave_nova"])
@pytest.mark.parametrize("estado", ["nenhum", "aberto_e_valido", "aberto_e_ja_acertado", "fechado_agora"])
def test_a_falta_nova_deixa_um_aviso_aberto_e_da_falta_vigente(deposito, estado, fim):
    """Todo estado do aviso anterior, com a chave de antes e a de agora, e a varredura só depois da venda."""
    _ficha("CAP", "LEITE")
    old = None
    if estado != "nenhum":
        old = OperatorAlert.objects.create(
            type=TYPE, severity="warning", message=f"Faltou LEITE no pedido INS-1.\n\nDedupe: {TYPE}:LEITE{fim}",
        )
    if estado in ("aberto_e_ja_acertado", "fechado_agora"):
        stock.receive(quantity=Decimal("10"), sku="LEITE", position=deposito, reason="Compra", kind=Move.Kind.BUY)
    if estado == "fechado_agora":
        assert resolve_alerts_ended_by_fact() == 1

    _vende("INS-2", "CAP")

    vigente = "INS-1" if estado == "aberto_e_valido" else "INS-2"
    assert vigente in _abertos().get().message
    resolve_alerts_ended_by_fact()
    assert vigente in _abertos().get().message, "a varredura não pode levar a falta vigente"
    if old and vigente == "INS-2":
        old.refresh_from_db()
        assert old.resolved_by == "sistema: estoque do insumo acertado depois do aviso"


def test_sem_gravar_o_aviso_novo_o_antigo_segue_aberto(deposito, monkeypatch):
    _ficha("CAP", "LEITE")
    _vende("INS-1", "CAP")
    first = _abertos().get()
    stock.receive(quantity=Decimal("10"), sku="LEITE", position=deposito, reason="Compra", kind=Move.Kind.BUY)

    def broken(*args, **kwargs):
        raise RuntimeError("banco fora")

    monkeypatch.setattr("shopman.shop.adapters.alert.create", broken)
    _vende("INS-2", "CAP")

    assert _abertos().get() == first
