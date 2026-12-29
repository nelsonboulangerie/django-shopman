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
from shopman.orderman.models import Order

from shopman.backstage.bi import daily_series
from shopman.backstage.bi.canonical import iter_days
from shopman.backstage.bi.scenarios import gather_inputs
from shopman.backstage.models import DailySalesFact, HistoricalSale, HistoricalSaleItem
from shopman.backstage.projections.bi_delivery_cost import build_bi_delivery_cost, fees_for
from shopman.backstage.projections.bi_explore import build_bi_explore
from shopman.backstage.projections.bi_profiles import build_bi_consumption_profiles
from shopman.backstage.projections.bi_sales import build_bi_sales
from shopman.backstage.projections.sales_series import daily_sales
from shopman.backstage.tests.support import historical_batch
from shopman.backstage.tests.test_bi_delivery_cost import _ride
from shopman.backstage.tests.test_porta_cobra_so_o_que_falta import _paga_no_balcao, _vira_entrega
from shopman.shop.services import fiscal
from shopman.shop.tests import test_ifood_order_patched_valores as valores
from shopman.shop.tests.test_estorno_na_maquininha import _Balcao
from shopman.shop.tests.test_fiscal_intermediary import ingest_ifood
from shopman.shop.tests.test_order_edit import ENDERECO

pytestmark = pytest.mark.django_db


def _explora(metric: str, by: str, de, ate) -> dict[str, float]:
    return {row.key: row.value for row in build_bi_explore(metric=metric, by=by, date_from=de, date_to=ate).rows}


#: A tabela: cada pedido, quanto entra no faturamento e quanto disso é taxa de entrega nossa.
PEDIDOS = {
    "balcao": (1200, 0),
    "entrega": (5000, 1000),  # R$ 40,00 de cesta e R$ 10,00 de taxa
    "ifood": (5000, 0),  # o cliente pagou R$ 58,99: a entrega e a taxa de serviço são do iFood
    "ifood_entregue_pela_casa": (5800, 800),  # só a taxa de serviço, R$ 0,99, fica de fora
    "encomenda": (2000, 0),  # pedida há dois dias para hoje
    "devolvido": (0, 0),  # voltou inteiro, com a taxa
}
TOTAL, TAXA = (sum(coluna) for coluna in zip(*PEDIDOS.values(), strict=True))
VENDAS = 5
GASTO_MEDIO = (TOTAL - TAXA) // VENDAS


def _muda(order, *, dias_atras: int = 0, status: str = "", **data) -> None:
    campos = {"data": {**order.data, **data}, "created_at": order.created_at - timedelta(days=dias_atras)}
    Order.objects.filter(pk=order.pk).update(**campos, **({"status": status} if status else {}))


@pytest.fixture
def hoje():
    """O dia da tabela, pelos serviços reais. Quem foi entregue pela casa tem corrida."""
    dia = timezone.localdate()
    balcao = _Balcao()
    Product.objects.create(sku="CESTA", name="Cesta", base_price_q=4000, is_published=True, is_sellable=True)
    balcao.vender(client_request_id="balcao")
    entrega, devolvido = (
        balcao.vender(
            client_request_id=nome, fulfillment_type="delivery", customer_phone=telefone,
            items=[{"sku": "CESTA", "name": "Cesta", "qty": 1, "unit_price_q": 4000}],
            delivery_address=ENDERECO["formatted_address"], delivery_address_structured=ENDERECO,
            delivery_fee_override_q=1000,
        ) for nome, telefone in (("entrega", "+5543999990001"), ("devolvido", "+5543999990002"))
    )
    ifood = ingest_ifood(subtotal=5000, delivery_fee=800, additional_fees=99)
    da_casa = ingest_ifood(delivered_by="MERCHANT", subtotal=5000, delivery_fee=800, additional_fees=99)
    encomenda = ingest_ifood(subtotal=2000, delivery_fee=0, additional_fees=0)
    assert (entrega.total_q, ifood.total_q, fiscal.note_base_q(ifood), fiscal.note_base_q(da_casa)) == (5000, 5899, 5000, 5800)
    _muda(entrega, courier=_ride("901", estimate_q=1100))
    _muda(devolvido, courier=_ride("902", estimate_q=1100), status="returned")
    _muda(da_casa, courier=_ride("903", estimate_q=1100))
    _muda(encomenda, delivery_date=dia.isoformat(), dias_atras=2)
    return dia


def test_a_mesma_tabela_da_o_mesmo_total_em_todas_as_telas(hoje):
    antes = hoje - timedelta(days=2)  # a janela inclui o dia em que a encomenda foi pedida
    vendas = build_bi_sales(date_from=antes, date_to=hoje)
    por_dia = {day.date: float(day.revenue_q) for day in vendas.days if day.orders}

    assert (vendas.revenue_total_q, vendas.orders_total, vendas.average_ticket_q) == (TOTAL, VENDAS, GASTO_MEDIO)
    assert vendas.delivery_fee_total_q == TAXA
    assert por_dia == {hoje.isoformat(): float(TOTAL)}
    por_canal = {row.channel_ref: float(row.revenue_q) for row in vendas.by_channel}

    for metric in ("revenue", "payment_received"):
        assert _explora(metric, "time", antes, hoje) == _explora(metric, "time", hoje, hoje) == por_dia, metric
        assert _explora(metric, "channel", antes, hoje) == por_canal, metric
    assert _explora("average_ticket", "time", antes, hoje) == {hoje.isoformat(): float(GASTO_MEDIO)}
    assert list(_explora("qty_sold", "time", antes, hoje)) == [hoje.isoformat()]

    perfis = build_bi_consumption_profiles(date_from=antes, date_to=hoje, weekday=hoje.weekday())
    assert (perfis.revenue_total_q, perfis.days_with_sales) == (TOTAL, 1)
    cenario = gather_inputs("sales", antes, hoje)["totals"]
    assert (cenario["revenue_q"], cenario["average_ticket_q"]) == (TOTAL, GASTO_MEDIO)
    assert build_bi_delivery_cost(date_from=hoje, date_to=hoje).fee_q == TAXA


def test_previsao_e_avisos_deixam_a_serie_da_definicao_antiga(hoje):
    antes = hoje - timedelta(days=2)
    for dia in iter_days(antes, hoje):  # como o worker de antes gravou
        DailySalesFact.objects.create(date=dia, source="shopman", orders=1, revenue_q=5899)

    assert daily_sales(antes, hoje)[hoje].revenue_q == TOTAL
    daily_series.refresh_recent()
    assert daily_series.materialized(antes, hoje)[hoje].revenue_q == TOTAL


def test_o_que_falta_cobrar_na_porta_e_a_cobranca_inteira():
    """R$ 15,00 de produtos e R$ 0,99 do iFood: a casa vende R$ 15,00 e o entregador traz R$ 15,99."""
    valores._world()
    raw = valores._raw(
        valores._ORIGINAL, benefit=None, prepaid=0.0, pending=15.99,
        methods=[{"method": "CASH", "type": "OFFLINE", "prepaid": False, "value": 15.99}],
    )
    raw["delivery"] = {"deliveredBy": "MERCHANT"}
    raw["total"].update(additionalFees=0.99, orderAmount=15.99)
    valores._ingest(raw)
    dia = timezone.localdate()

    assert build_bi_sales(date_from=dia, date_to=dia).revenue_total_q == 1500
    assert _explora("payment_pending", "payment_method", dia, dia) == {"cash": 1599.0}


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
