"""#3082 e #3387: o aviso sobre o que o lote FECHADO baixou ou custou fecha por um fato.

No ``main`` de antes, ``production_stock_shortfall`` (o lote baixou menos insumo que a
ficha) e ``production_cost_gap`` (a fornada fechou sem custo) nasciam sem fato que os
fechasse: fechar o lote não os desmente, e o resolvedor por fato não os conhecia. No
alpha eram 36 e 26 avisos abertos, um por fornada, para sempre. Agora:

- a sub-baixa fecha quando o estoque de cada insumo que faltou é acertado depois do
  lote: entrou estoque dele (a compra lançada) ou ele foi contado (ajuste);
- o aviso de insumo sem custo fecha quando cada um deles tem custo no Compras
  (um aviso só, ``production_cost.tell_cost_gaps``; ver ``test_aviso_unico_de_custo.py``).
  O custo congelado da fornada não muda (ADR-023): só a causa do aviso acabou.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.utils import timezone
from shopman.buyman.models import Material, Supplier, SupplierMaterialCost
from shopman.craftsman.models import Recipe, WorkOrder
from shopman.stockman import Move
from shopman.stockman.models import Position
from shopman.stockman.service import Stock as stock

from shopman.backstage.models import OperatorAlert
from shopman.shop.adapters.cost import SNAPSHOT_KEY
from shopman.shop.handlers.alert_resolution import resolve_alerts_ended_by_fact
from shopman.shop.handlers.production_alerts import create_stock_shortfall_alert
from shopman.shop.handlers.production_cost import COST_GAP_ALERT_TYPE, tell_cost_gaps
from shopman.shop.models import Shop

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def shop(db):
    return Shop.objects.create(name="Loja")


@pytest.fixture
def recipe():
    return Recipe.objects.create(ref="brioche", name="Brioche", output_sku="BRIOCHE", batch_size=1)


@pytest.fixture
def position():
    return Position.objects.create(ref="estoque-insumo", name="Estoque de insumo")


def _finished(recipe, *, meta=None):
    """Lote real fechado agora: todo movimento criado antes desta chamada é de antes dele."""
    return WorkOrder.objects.create(
        recipe=recipe, output_sku=recipe.output_sku, quantity=3, status="finished",
        source_ref="production:gerente", finished_at=timezone.now(), meta=meta or {},
    )


def _closed_by(alert):
    alert.refresh_from_db()
    return alert.resolved_by if alert.resolved_at else None


def _shortfall(work_order, *skus):
    create_stock_shortfall_alert(
        work_order_ref=work_order.ref,
        output_sku=work_order.output_sku,
        shortfalls=[{"sku": sku, "needed": Decimal("1"), "issued": Decimal("0.4"), "short": Decimal("0.6")} for sku in skus],
    )
    return OperatorAlert.objects.get(type="production_stock_shortfall", order_ref=work_order.ref)


# ── a sub-baixa de insumo (#3082) ───────────────────────────────────────────


def test_sub_baixa_fecha_quando_o_estoque_de_cada_insumo_e_acertado(recipe, position):
    eggs = stock.receive(quantity=Decimal("2"), sku="OVO", position=position, reason="Saldo de antes")
    lot = _finished(recipe)
    alert = _shortfall(lot, "FARINHA", "OVO")

    stock.receive(quantity=Decimal("5"), sku="FARINHA", position=position, reason="Compra", kind=Move.Kind.BUY)
    resolve_alerts_ended_by_fact()
    assert _closed_by(alert) is None, "o OVO segue sem acerto"

    stock.adjust(eggs, Decimal("1"), "Contagem")  # contou e achou menos: o ajuste também acerta
    resolve_alerts_ended_by_fact()
    assert _closed_by(alert) == "sistema: estoque do insumo acertado depois do lote"


def test_sub_baixa_nao_fecha_com_movimento_de_antes_do_lote_nem_com_consumo(recipe, position):
    flour = stock.receive(quantity=Decimal("5"), sku="FARINHA", position=position, reason="Compra", kind=Move.Kind.BUY)
    lot = _finished(recipe)
    alert = _shortfall(lot, "FARINHA")
    stock.issue(quantity=Decimal("1"), quant=flour, reason="Consumo", kind=Move.Kind.MAKE)

    resolve_alerts_ended_by_fact()

    assert _closed_by(alert) is None, "compra de antes e consumo de depois não acertam o estoque"


@pytest.mark.parametrize("acerto", ["contagem_para_mais", "producao_do_insumo"])
def test_contagem_para_mais_e_producao_do_insumo_tambem_acertam(recipe, position, acerto):
    flour = stock.receive(quantity=Decimal("2"), sku="FARINHA:INT", position=position, reason="Saldo de antes")
    lot = _finished(recipe)
    alert = _shortfall(lot, "FARINHA:INT")
    if acerto == "contagem_para_mais":
        stock.adjust(flour, Decimal("4"), "Contagem")
    else:
        stock.receive(quantity=Decimal("1"), sku="FARINHA:INT", position=position, reason="Fornada", kind=Move.Kind.MAKE)

    resolve_alerts_ended_by_fact()

    assert _closed_by(alert) == "sistema: estoque do insumo acertado depois do lote"


def test_saida_sem_tipo_e_mudanca_de_lugar_nao_acertam(recipe, position):
    """Achado do revisor (rodada 1): ``stock.issue`` sem ``kind`` grava ``adjust`` negativo,
    e a transferência grava uma perna positiva. Nenhuma das duas é entrada nem contagem."""
    other = Position.objects.create(ref="vitrine-insumo", name="Outra prateleira")
    flour = stock.receive(quantity=Decimal("5"), sku="FARINHA", position=position, reason="Saldo de antes")
    lot = _finished(recipe)
    alert = _shortfall(lot, "FARINHA")
    stock.issue(quantity=Decimal("1"), quant=flour, reason="Consumo")
    stock.transfer(quantity=Decimal("1"), sku="FARINHA", from_position=position, to_position=other)

    resolve_alerts_ended_by_fact()

    assert _closed_by(alert) is None


def test_texto_da_sub_baixa_diz_o_que_fazer(recipe):
    alert = _shortfall(_finished(recipe), "FARINHA")
    assert "Conte" in alert.message and "Compras" in alert.message
    assert "fecha sozinho" in alert.message
    assert "—" not in alert.message


# ── a fornada sem custo (#3387) ─────────────────────────────────────────────


def _gap_lot(recipe):
    gap = "MANTEIGA não tem custo preferencial no Compras."
    snapshot = {
        "frozen_at": timezone.now().isoformat(), "total_q": None, "unit_cost_q": None, "output_quantity": "3",
        "lines": [{"sku": "MANTEIGA", "quantity": "1", "unit": "kg", "gap": gap}], "gaps": [gap],
    }
    lot = _finished(recipe, meta={SNAPSHOT_KEY: snapshot})
    tell_cost_gaps(lot)
    return lot, OperatorAlert.objects.get(type=COST_GAP_ALERT_TYPE)


def test_fornada_sem_custo_fecha_quando_o_custo_do_insumo_entra_no_compras(recipe):
    lot, alert = _gap_lot(recipe)
    butter = Material.objects.create(sku="MANTEIGA", name="Manteiga", unit="g")
    tell_cost_gaps()
    assert _closed_by(alert) is None, "cadastro de compra sem custo preferencial não basta"

    supplier = Supplier.objects.create(ref="laticinio", name="Laticínio")
    SupplierMaterialCost.objects.create(supplier=supplier, material=butter, cost_q=6000, is_preferred=True)
    tell_cost_gaps()

    assert _closed_by(alert) == "sistema: não falta mais nada para custear"
    lot.refresh_from_db()
    assert lot.meta[SNAPSHOT_KEY]["total_q"] is None, "o congelado não se reescreve"


def test_texto_da_fornada_sem_custo_diz_o_que_fazer(recipe):
    _lot, alert = _gap_lot(recipe)
    assert "MANTEIGA" in alert.message
    assert "Compras" in alert.message.split("MANTEIGA", 1)[1].split("Dedupe", 1)[0], "diz onde se acerta"
    assert "fecha sozinho" in alert.message
