"""B.I.: toda forma com lançamento no Payman fica no líquido dele, com ou sem devolução (DEV-2026-1324).

Balcão reduzido com estorno e captura parcial mostravam o valor declarado. A leitura é uma consulta por janela.
"""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from shopman.orderman.models import Order
from shopman.payman.models import PaymentIntent, PaymentTransaction

from shopman.backstage.bi.canonical import read_sales
from shopman.shop.services import payment as payment_service
from shopman.shop.tests.test_estorno_na_maquininha import _Balcao

pytestmark = pytest.mark.django_db
TENDERS = [{"method": "cash", "amount_q": 2000}, {"method": "debit", "amount_q": 10000}]


def _recebido(ref: str) -> dict[str, int]:
    today = timezone.localdate()
    (sale,) = [s for s in read_sales(today, today).sales if s.ref == f"shopman:{ref}"]
    return {p.method: p.amount_q for p in sale.payments}


def _com_captura(ref: str, debit_capturado_q: int) -> None:
    data = {"payment": {"method": "mixed", "tenders": TENDERS}}
    order = Order.objects.create(ref=ref, channel_ref="pdv", status=Order.Status.COMPLETED, total_q=12000, data=data)
    for method, intended_q, captured_q in (("cash", 2000, 2000), ("debit", 10000, debit_capturado_q)):
        intent = PaymentIntent.objects.create(
            ref=f"PI-{ref}-{method}", order_ref=order.ref, method=method, amount_q=intended_q,
            status=PaymentIntent.Status.CAPTURED, captured_at=timezone.now(),
        )
        PaymentTransaction.objects.create(intent=intent, type="capture", amount_q=captured_q)


def test_balcao_reduzido_com_estorno_recebe_o_que_ficou():
    balcao = _Balcao()
    dez = [{"sku": "POS-ITEM", "name": "Croissant", "qty": 10, "unit_price_q": 1200}]
    order = balcao.vender(client_request_id="bi-red-balcao", items=dez, payment_method="cash", tendered_q=12000)
    nove = [{**dez[0], "line_id": order.items.first().line_id, "qty": "9", "line_total_q": 10800}]
    data = {**order.data, "adjustment": {"total_q": 10800, "items": nove}}
    Order.objects.filter(pk=order.pk).update(status=Order.Status.COMPLETED, data=data)
    order.refresh_from_db()
    assert payment_service.refund_cash(order, shift=balcao.shift, actor=balcao.operator) == 1200

    assert _recebido(order.ref) == {"cash": 10800}


def test_captura_parcial_sem_devolucao_recebe_o_capturado():
    _com_captura("CAP-80", 8000)
    assert _recebido("CAP-80") == {"cash": 2000, "debit": 8000}


def test_o_payman_custa_uma_consulta_por_janela_e_nao_uma_por_pedido():
    today = timezone.localdate()
    _com_captura("CUSTO-1", 10000)
    with CaptureQueriesContext(connection) as um:
        read_sales(today, today)
    for n in range(2, 12):
        _com_captura(f"CUSTO-{n}", 10000)
    with CaptureQueriesContext(connection) as onze:
        read_sales(today, today)
    assert len(onze.captured_queries) == len(um.captured_queries)
