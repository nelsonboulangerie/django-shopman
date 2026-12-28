"""O fechamento acusa a venda que não achou peça, e só ela (DEV-2026-1953).

A conta comparava o vendido com o que SOBROU depois da venda: num dia de boa venda acusava
falta de tudo, e com sobra na vitrine calava a falta de verdade.
"""

from decimal import Decimal as D

import pytest
from django.utils import timezone
from shopman.craftsman.models import ProductionMode, Recipe
from shopman.offerman.models import Product, ProductComponent
from shopman.orderman.models import Order, OrderItem
from shopman.stockman import stock
from shopman.stockman.models import Hold, HoldStatus, Move, Position, PositionKind, Quant

from shopman.backstage.projections.closing import ReconciliationError
from shopman.backstage.services.closing import _reconciliation_errors

pytestmark = pytest.mark.django_db
PAO = "BAGUETE"


@pytest.fixture
def vitrine():
    Product.objects.create(sku=PAO, name="Baguete", unit="un", base_price_q=1100)
    Recipe.objects.create(ref="baguete", name="Baguete", output_sku=PAO, batch_size=D("10"))
    return Position.objects.create(ref="vitrine", name="Vitrine", kind=PositionKind.PHYSICAL, is_saleable=True)


def _entrou(vitrine, qty):
    stock.receive(D(qty), PAO, position=vitrine, reason="fornada", kind=Move.Kind.MAKE)


def _vendeu(ref, sku, qty, *, baixou=None):
    """Pedido de hoje; ``baixou`` é quanto da baguete saiu do estoque por ele."""
    order = Order.objects.create(ref=ref, channel_ref="pdv", status="completed", total_q=0)
    OrderItem.objects.create(order=order, line_id="1", sku=sku, name=sku, qty=D(qty), unit_price_q=0, line_total_q=0)
    if baixou:
        quant = Quant.objects.get(sku=PAO, _quantity__gte=D(baixou))
        stock.issue(D(baixou), quant, reason=f"venda {ref}", kind=Move.Kind.SELL)
        Hold.objects.create(
            sku=PAO, quant=quant, quantity=D(baixou), target_date=timezone.localdate(),
            status=HoldStatus.FULFILLED, metadata={"reference": f"order:{ref}"},
        )
    return order


def _discrepancias():
    sobra = sum((quant.quantity for quant in Quant.objects.filter(sku=PAO)), D("0"))
    return _reconciliation_errors(closing_date=timezone.localdate(), items=[{"sku": PAO, "qty_before": float(sobra)}])


def test_vender_quase_tudo_nao_e_discrepancia(vitrine):
    _entrou(vitrine, 10)
    _vendeu("V-1", PAO, 8, baixou=8)

    assert _discrepancias() == [], "havia 10, saíram 8, sobraram 2: a conta fecha"


def test_venda_sem_baixa_aparece_mesmo_com_sobra_na_vitrine(vitrine):
    _entrou(vitrine, 10)
    _vendeu("V-1", PAO, 5, baixou=5)
    _vendeu("V-2", PAO, 7)

    assert _discrepancias() == [{"sku": PAO, "sold": 12, "available": 10, "deficit": 2}]


def test_o_combo_conta_pelo_pao_que_leva(vitrine):
    combo = Product.objects.create(sku="COMBO", name="Combo", unit="un", base_price_q=3000)
    ProductComponent.objects.create(parent=combo, component=Product.objects.get(sku=PAO), qty=D("2"))
    _entrou(vitrine, 4)
    _vendeu("V-1", "COMBO", 3, baixou=4)

    assert _discrepancias() == [{"sku": PAO, "sold": 6, "available": 4, "deficit": 2}]


def test_o_feito_na_hora_nao_tem_saldo_para_confrontar(vitrine):
    Product.objects.create(sku="CAFE", name="Café", unit="un", base_price_q=800)
    Recipe.objects.create(
        ref="cafe", name="Café", output_sku="CAFE", batch_size=D("1"), production_mode=ProductionMode.MADE_TO_ORDER
    )
    _vendeu("V-1", "CAFE", 40)

    assert _discrepancias() == []


def test_a_fracao_vendida_por_peso_nao_se_perde(vitrine):
    _vendeu("V-1", PAO, "0.4")

    erros = _discrepancias()

    assert erros == [{"sku": PAO, "sold": 0.4, "available": 0, "deficit": 0.4}]
    assert ReconciliationError.from_dict(erros[0]).deficit_qty == 0.4
