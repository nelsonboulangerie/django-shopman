"""#3547: o aviso de insumo que faltou na venda diz por que faltou e fecha pelo fato.

No ``main`` de antes o aviso (um por insumo) não tinha fato que o fechasse: depois do
primeiro, toda falta seguinte daquele insumo ficava muda, mesmo com o estoque acertado
no meio. E com saldo só em lote vencido, que a venda não tira, o aviso dizia "faltou,
conte", e a contagem não muda nada.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from shopman.craftsman.models import ProductionMode, Recipe, RecipeItem
from shopman.offerman.models import Product
from shopman.orderman.models import Order, OrderItem
from shopman.stockman import Move, stock
from shopman.stockman.models import Batch, Position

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


def test_aviso_de_antes_sem_o_fim_da_chave_tambem_fecha(deposito):
    alert = OperatorAlert.objects.create(
        type=TYPE, severity="warning", message=f"Faltou LEITE no estoque.\n\nDedupe: {TYPE}:LEITE",
    )
    stock.receive(quantity=Decimal("10"), sku="LEITE", position=deposito, reason="Compra", kind=Move.Kind.BUY)

    resolve_alerts_ended_by_fact()

    alert.refresh_from_db()
    assert alert.resolved_at is not None


def test_consumo_e_estoque_de_outro_insumo_nao_fecham(deposito):
    _ficha("SALADA", "TOMATE")
    _vende("INS-4", "SALADA")
    stock.receive(quantity=Decimal("10"), sku="TOMATE-CEREJA", position=deposito, reason="Compra", kind=Move.Kind.BUY)

    resolve_alerts_ended_by_fact()

    assert _abertos().count() == 1


def test_insumo_com_o_nome_contido_em_outro_tem_aviso_proprio():
    _ficha("SALADA", "TOMATE-CEREJA")
    _ficha("SANDUICHE", "TOMATE")
    _vende("INS-5", "SALADA")
    _vende("INS-6", "SANDUICHE")

    assert _abertos().count() == 2


def test_saldo_so_em_lote_vencido_diz_o_vencimento_e_o_que_fazer(deposito):
    expired = timezone.localdate() - timedelta(days=3)
    Batch.objects.create(ref="LEITE-VELHO", sku="LEITE", expiry_date=expired)
    stock.receive(quantity=Decimal("900"), sku="LEITE", position=deposito, reason="Compra", batch="LEITE-VELHO")
    _ficha("CAP", "LEITE")

    _vende("INS-7", "CAP")

    message = _abertos().get().message
    assert f"900 g em lote vencido em {expired:%d/%m}" in message
    assert "Lance no Compras a compra" in message
    assert "—" not in message


def test_sem_lote_vencido_o_aviso_pede_a_contagem():
    _ficha("CAP", "LEITE")
    _vende("INS-8", "CAP")

    message = _abertos().get().message
    assert "Conte o LEITE" in message
    assert "vencido" not in message
