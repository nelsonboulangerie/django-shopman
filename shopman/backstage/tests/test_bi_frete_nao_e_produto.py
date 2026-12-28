"""A taxa de entrega soma no faturamento, mas não disputa lugar com os pães no ranking de produtos."""

from __future__ import annotations

import pytest
from django.utils import timezone
from shopman.orderman.models import Order

from shopman.backstage.projections.bi_explore import build_bi_explore
from shopman.backstage.projections.bi_sales import build_bi_sales
from shopman.backstage.tests.test_porta_cobra_so_o_que_falta import _paga_no_balcao, _vira_entrega
from shopman.shop.services import order_composition
from shopman.shop.tests.test_estorno_na_maquininha import _Balcao
from shopman.shop.tests.test_order_edit import ENDERECO

pytestmark = pytest.mark.django_db

FRETE = "__DELIVERY_FEE__"


def _entrega_vendida() -> Order:
    """A entrega fechada no PDV: o frete é linha do pedido."""
    order = _Balcao().vender(
        client_request_id="bi-frete", payment_method="cash", fulfillment_type="delivery",
        customer_phone="+5543999990001", delivery_address=ENDERECO["formatted_address"],
        delivery_address_structured=ENDERECO, delivery_fee_override_q=800,
        payment_collection="on_delivery",
    )
    assert order.items.filter(sku=FRETE).exists()
    return order


def _retirada_que_virou_entrega() -> Order:
    """A venda do balcão editada para entrega: o frete é linha do ajuste."""
    return _vira_entrega(_paga_no_balcao())


@pytest.mark.parametrize("monta", [_entrega_vendida, _retirada_que_virou_entrega])
def test_o_frete_soma_no_total_e_nao_aparece_como_produto(monta):
    order = monta()
    assert FRETE in {item.sku for item in order_composition.effective_items(order)}
    hoje = timezone.localdate()

    vendas = build_bi_sales(date_from=hoje, date_to=hoje)
    assert vendas.revenue_total_q == 2000
    assert [(row.sku, row.revenue_q) for row in vendas.top_skus] == [("POS-ITEM", 1200)]
    vendidos = build_bi_explore(metric="qty_sold", by="sku", date_from=hoje, date_to=hoje)
    assert [(row.key, row.value) for row in vendidos.rows] == [("POS-ITEM", 1.0)]
