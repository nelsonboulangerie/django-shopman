"""O que conta como venda nos relatórios (dono, 28/12/2026: "separar, como na prévia").

No iFood conta só a parte da casa, a mesma base da nota. Na nossa entrega a taxa fica no
faturamento, aparece quanto foi e sai do gasto médio por pedido.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from shopman.offerman.models import Product

from shopman.backstage.bi import daily_series
from shopman.backstage.bi.scenarios import gather_inputs
from shopman.backstage.models import HistoricalSale, HistoricalSaleItem
from shopman.backstage.projections.bi_delivery_cost import fees_for
from shopman.backstage.projections.bi_explore import build_bi_explore
from shopman.backstage.projections.bi_profiles import build_bi_consumption_profiles
from shopman.backstage.projections.bi_sales import build_bi_sales
from shopman.backstage.projections.sales_series import daily_sales
from shopman.backstage.tests.support import historical_batch
from shopman.backstage.tests.test_porta_cobra_so_o_que_falta import _paga_no_balcao, _vira_entrega
from shopman.shop.services import fiscal
from shopman.shop.tests.test_estorno_na_maquininha import _Balcao
from shopman.shop.tests.test_fiscal_intermediary import ingest_ifood
from shopman.shop.tests.test_order_edit import ENDERECO

pytestmark = pytest.mark.django_db


def _explora(metric: str, by: str, day) -> dict[str, float]:
    return {row.key: row.value for row in build_bi_explore(metric=metric, by=by, date_from=day, date_to=day).rows}


@pytest.fixture
def dia():
    """Balcão R$ 12,00; iFood de R$ 58,99 (R$ 50,00 da casa); entrega nossa, R$ 40,00 e R$ 10,00 de taxa."""
    balcao = _Balcao()
    Product.objects.create(sku="CESTA", name="Cesta", base_price_q=4000, is_published=True, is_sellable=True)
    balcao.vender(client_request_id="balcao")
    entrega = balcao.vender(
        client_request_id="entrega", fulfillment_type="delivery", customer_phone="+5543999990001",
        items=[{"sku": "CESTA", "name": "Cesta", "qty": 1, "unit_price_q": 4000}],
        delivery_address=ENDERECO["formatted_address"], delivery_address_structured=ENDERECO,
        delivery_fee_override_q=1000,
    )
    ifood = ingest_ifood(subtotal=5000, delivery_fee=800, additional_fees=99)
    assert (entrega.total_q, ifood.total_q) == (5000, 5899)
    return timezone.localdate(), entrega, ifood


def test_o_dia_soma_igual_em_todas_as_telas_que_mostram_venda(dia):
    hoje, entrega, ifood = dia
    vendas = build_bi_sales(date_from=hoje, date_to=hoje)

    assert vendas.revenue_total_q == 11200
    assert {row.channel_ref: row.revenue_q for row in vendas.by_channel} == {"pdv": 6200, "ifood": 5000}
    assert (vendas.delivery_fee_total_q, vendas.average_ticket_q) == (1000, 3400)
    assert (vendas.days[0].revenue_q, vendas.days[0].average_ticket_q) == (11200, 3400)

    for metric in ("revenue", "payment_received"):
        assert _explora(metric, "time", hoje) == {hoje.isoformat(): 11200.0}, metric
        assert _explora(metric, "channel", hoje) == {"pdv": 6200.0, "ifood": 5000.0}, metric
    assert _explora("average_ticket", "channel", hoje) == {"pdv": 2600.0, "ifood": 5000.0}

    assert build_bi_consumption_profiles(date_from=hoje, date_to=hoje).revenue_total_q == 11200
    cenario = gather_inputs("sales", hoje, hoje)["totals"]
    assert (cenario["revenue_q"], cenario["average_ticket_q"]) == (11200, 3400)
    # Previsão e avisos de faturamento leem a série do dia: ao vivo e gravada.
    assert daily_sales(hoje, hoje)[hoje].revenue_q == 11200
    daily_series.refresh(hoje, hoje)
    assert daily_series.materialized(hoje, hoje)[hoje].revenue_q == 11200
    # Entregas: o frete cobrado é o mesmo que Vendas mostra.
    assert fees_for([entrega.ref, ifood.ref]) == {entrega.ref: 1000}


def test_no_ifood_com_entrega_nossa_a_taxa_e_da_casa_e_sai_do_gasto_medio():
    order = ingest_ifood(delivered_by="MERCHANT", subtotal=5000, delivery_fee=800, additional_fees=99)
    hoje = timezone.localdate()
    vendas = build_bi_sales(date_from=hoje, date_to=hoje)

    assert vendas.revenue_total_q == fiscal.note_base_q(order) == 5800
    assert (vendas.delivery_fee_total_q, vendas.average_ticket_q) == (800, 5000)
    assert _explora("payment_received", "time", hoje) == {hoje.isoformat(): 5800.0}
    assert fees_for([order.ref]) == {order.ref: 800}


def test_a_retirada_que_virou_entrega_mostra_a_taxa_combinada_depois():
    order = _vira_entrega(_paga_no_balcao())
    hoje = timezone.localdate()
    vendas = build_bi_sales(date_from=hoje, date_to=hoje)

    assert (vendas.revenue_total_q, vendas.average_ticket_q) == (2000, 1200)
    assert vendas.delivery_fee_total_q == 800
    assert fees_for([order.ref]) == {order.ref: 800}


def test_no_historico_do_yooga_a_taxa_tambem_sai_do_gasto_medio():
    ontem = timezone.now() - timedelta(days=1)
    sale = HistoricalSale.objects.create(
        batch=historical_batch("yooga"), source="yooga", external_id=1, occurred_at=ontem, total_q=5000, is_delivery=True,
    )
    for seq, (sku, value_q) in enumerate((("CT", 4000), ("TX", 1000)), start=1):
        HistoricalSaleItem.objects.create(
            sale=sale, seq=seq, sku=sku, product_name=sku, qty=Decimal(1), unit_price_q=value_q, line_total_q=value_q,
        )
    dia = timezone.localdate(ontem)
    vendas = build_bi_sales(date_from=dia, date_to=dia)

    assert (vendas.revenue_total_q, vendas.average_ticket_q) == (5000, 4000)
    assert vendas.delivery_fee_total_q == 1000
