"""B.I.: a devolução parcial sai do faturamento, do ticket e do ranking (DEV-2026-1286).

O fato é o registro que o gesto do Gestor grava (``ReturnService.initiate_return``,
``Order.data["returns"]``): o pedido segue ``completed``, porque parte da venda
ficou, e só a devolução TOTAL vira ``returned``. Antes, o B.I. lia o pedido
completed como venda inteira: R$ 100 vendidos com R$ 30 devolvidos apareciam
como R$ 100 de faturamento, enquanto a conciliação já descontava o estorno.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from shopman.orderman.models import Order, OrderItem

from shopman.backstage.projections.bi_sales import build_bi_sales
from shopman.shop.handlers.returns import ReturnService


def _sale_of_100(ref: str) -> Order:
    """Venda de balcão de R$ 100: 10 croissants de R$ 10."""
    order = Order.objects.create(
        ref=ref, channel_ref="pdv", status=Order.Status.COMPLETED, total_q=10000,
        data={"payment": {"method": "pix"}},
    )
    yesterday = timezone.localtime(timezone.now()).replace(hour=10, minute=0, second=0, microsecond=0) - timedelta(days=1)
    Order.objects.filter(pk=order.pk).update(created_at=yesterday)
    OrderItem.objects.create(
        order=order, line_id="L1", sku="CROIS", name="Croissant",
        qty=Decimal("10"), unit_price_q=1000, line_total_q=10000,
    )
    return order


def _report():
    today = timezone.localdate()
    return build_bi_sales(date_from=today - timedelta(days=2), date_to=today)


@pytest.mark.django_db
def test_venda_de_100_com_estorno_parcial_de_30_fatura_70():
    order = _sale_of_100("DEVPARC-1")
    result = ReturnService.initiate_return(
        order, [{"line_id": "L1", "qty": "3"}], reason="Cliente devolveu", actor="gestor", approved_by="gerente",
    )
    assert result.success and result.return_type == "partial" and result.refund_total_q == 3000
    order.refresh_from_db()
    assert order.status == Order.Status.COMPLETED  # parte da venda ficou

    report = _report()

    assert report.orders_total == 1
    assert report.revenue_total_q == 7000
    assert report.average_ticket_q == 7000
    assert [(row.sku, row.qty, row.revenue_q) for row in report.top_skus] == [("CROIS", "7", 7000)]
    assert report.cancelled_total == 0


@pytest.mark.django_db
def test_duas_devolucoes_parciais_somam_e_a_venda_sem_devolucao_fica_inteira():
    order = _sale_of_100("DEVPARC-2")
    _sale_of_100("DEVPARC-3")
    for qty in ("3", "2"):
        order.refresh_from_db()
        assert ReturnService.initiate_return(
            order, [{"line_id": "L1", "qty": qty}], reason="Cliente devolveu", actor="gestor",
        ).success

    report = _report()

    assert report.orders_total == 2
    assert report.revenue_total_q == 5000 + 10000
    assert [(row.sku, row.qty, row.revenue_q) for row in report.top_skus] == [("CROIS", "15", 15000)]


@pytest.mark.django_db
def test_o_resto_devolvido_depois_tira_o_pedido_do_ticket():
    """3 e depois 7 de 10 croissants: o pedido virou devolvido e não pesa no ticket (DEV-2026-1298)."""
    order = _sale_of_100("DEVPARC-4")
    _sale_of_100("DEVPARC-5")
    for qty in ("3", "7"):
        order.refresh_from_db()
        assert ReturnService.initiate_return(
            order, [{"line_id": "L1", "qty": qty}], reason="Cliente devolveu", actor="gestor",
        ).success

    report = _report()

    assert report.orders_total == 1
    assert report.revenue_total_q == 10000
    assert report.average_ticket_q == 10000
    assert report.cancelled_total == 1
