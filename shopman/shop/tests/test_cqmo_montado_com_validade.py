"""O Croque Monsieur é montado antes e gratinado na hora (dono, 17/12/2026).

"não se compra, mas se prepara. Ou seja, usa insumos comprados, mas montamos
eles com antecedência, ou seja, eles devem ter estoque com validade, sim."

Depois do seed: a Cozinha tem o "Croque Monsieur montado" em lote, com
validade; a venda do CQMO (ficha "Na hora", que vai à Lanches) tira um montado
do estoque. Sem montado, a venda segue e o aviso diz o gesto que existe: o lote
se registra na Produção, porque o montado não se conta no Estoque.

⚠️ Roda o seed inteiro de propósito: ler a tabela do seed provaria que a tabela
concorda consigo mesma.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.management import call_command
from shopman.craftsman.models import ProductionMode, Recipe
from shopman.offerman.models import Product
from shopman.orderman.models import Order, OrderItem
from shopman.stockman import stock
from shopman.stockman.models import Batch, Quant
from shopman.stockman.services.movements import StockMovements

from shopman.backstage.models import OperatorAlert
from shopman.shop.services import made_to_order

pytestmark = pytest.mark.django_db


def _saldo(sku: str) -> Decimal:
    return sum((q.quantity for q in Quant.objects.filter(sku=sku)), Decimal("0"))


def _venda_de_cqmo(ref: str) -> Order:
    order = Order.objects.create(
        ref=ref, channel_ref="pdv", session_key=f"SESS-{ref}", status=Order.Status.ACCEPTED,
        total_q=2400, data={}, snapshot={"items": [{"line_id": "1", "sku": "CQMO", "qty": 1}]},
    )
    OrderItem.objects.create(
        order=order, line_id="1", sku="CQMO", name="Croque Monsieur", qty=1, unit_price_q=2400, line_total_q=2400,
    )
    return order


def test_cqmo_e_gratinado_na_hora_a_partir_do_montado_com_validade(monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "Seed-Cqmo-Montado-2026!")
    call_command("seed", verbosity=0)

    # 1. O montado é fornada (em lote), rende peça e tem validade: a do CQMO.
    montado = Recipe.objects.filter(output_sku__icontains="MONTADO", name__icontains="Croque Monsieur").first()
    assert montado is not None, "o seed não declara o Croque Monsieur montado"
    assert montado.production_mode == ProductionMode.BATCH
    meta = montado.meta or {}
    assert meta.get("output_unit") == "un"
    assert meta.get("shelf_life_days") == Product.objects.get(sku="CQMO").shelf_life_days
    assert meta.get("requires_batch_tracking") is True

    # 2. O CQMO continua "Na hora" (Lanches gratina) e gasta UM montado.
    cqmo = Recipe.objects.get(output_sku="CQMO", is_active=True)
    assert cqmo.production_mode == ProductionMode.MADE_TO_ORDER
    linha = cqmo.items.filter(input_sku=montado.output_sku).first()
    assert linha is not None and linha.quantity == Decimal("1") and linha.unit == "un"

    # 3. O seed abre o dia com montado em lote, e o lote vence pela ficha.
    lote = Batch.objects.filter(sku=montado.output_sku).first()
    assert lote is not None and lote.expiry_date == lote.production_date + timedelta(days=meta["shelf_life_days"])
    antes = _saldo(montado.output_sku)
    assert antes > 0

    # 4. Vender um CQMO com o montado em estoque baixa um montado.
    made_to_order.consume(_venda_de_cqmo("CQMO-L64-1"))
    assert _saldo(montado.output_sku) == antes - 1
    assert not OperatorAlert.objects.filter(type="stock_sale_ingredient_short", message__contains=montado.output_sku).exists()

    # 5. Sem montado, a venda segue e o aviso diz o que fazer (O1): registrar o
    #    lote na Produção, nunca contar no Estoque o que não tem contagem.
    for quant in Quant.objects.filter(sku=montado.output_sku):
        StockMovements.adjust(quant, Decimal("0"), reason="Os montados do dia acabaram")
    made_to_order.consume(_venda_de_cqmo("CQMO-L64-2"))
    aviso = OperatorAlert.objects.get(type="stock_sale_ingredient_short", message__contains=montado.output_sku)
    assert "Registre na Produção o lote de Croque Monsieur montado." in aviso.message
    assert "Conte o" not in aviso.message
    assert "—" not in aviso.message

    # 6. O montado vencido não sai na venda: a validade vale na baixa.
    ontem = lote.production_date - timedelta(days=1)
    vencido = Batch.objects.create(
        ref="MONTADO-L64-VENCIDO", sku=montado.output_sku, production_date=ontem, expiry_date=ontem,
    )
    stock.receive(
        quantity=Decimal("3"), sku=montado.output_sku, position=Quant.objects.filter(sku=montado.output_sku).first().position,
        batch=vencido.ref, reason="Montado de ontem", kind="make",
    )
    record = made_to_order.consume(_venda_de_cqmo("CQMO-L64-3"))
    assert _saldo(montado.output_sku) == Decimal("3")
    assert montado.output_sku in {falta["sku"] for falta in record.get("shortfalls", [])}
