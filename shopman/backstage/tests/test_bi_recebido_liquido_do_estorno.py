"""B.I.: o recebido por forma desconta o estorno da devolução parcial, lido do Payman (#5297, DEV-2026-1319)."""

import pytest
from django.utils import timezone
from shopman.orderman.models import Order

from shopman.backstage.bi.canonical import read_sales
from shopman.shop.handlers.returns import ReturnService
from shopman.shop.services import payment as payment_service
from shopman.shop.tests.test_estorno_na_maquininha import _Balcao

pytestmark = pytest.mark.django_db
DEZ = [{"sku": "POS-ITEM", "name": "Croissant", "qty": 10, "unit_price_q": 1200}]


def _concluida(order, **data) -> Order:
    Order.objects.filter(pk=order.pk).update(status=Order.Status.COMPLETED, data={**order.data, **data})
    order.refresh_from_db()
    return order


def _devolve_3(order, capture) -> Order:
    with capture(execute=True):
        itens = [{"line_id": order.items.first().line_id, "qty": 3}]
        result = ReturnService.initiate_return(order, itens, reason="defeito", actor="gestor")
    order.refresh_from_db()
    ReturnService.process_refund(order, result.refund_total_q, "return.process", refund_reference=f"return:{order.ref}:0")
    order.refresh_from_db()
    return order


def _recebido(order) -> tuple[int, dict[str, int]]:
    today = timezone.localdate()
    (sale,) = [s for s in read_sales(today, today).sales if s.ref == f"shopman:{order.ref}"]
    return sale.total_q, {p.method: p.amount_q for p in sale.payments}


def test_estorno_em_dinheiro_e_depois_na_maquininha_sai_de_cada_forma(django_capture_on_commit_callbacks):
    balcao = _Balcao()
    tenders = [{"method": "cash", "amount_q": 2000, "collection": "terminal"},
               {"method": "debit", "amount_q": 10000, "collection": "terminal"}]
    order = balcao.vender(client_request_id="bi-liq", items=DEZ, payment_method="mixed", payment_tenders=tenders)
    order = _devolve_3(_concluida(order), django_capture_on_commit_callbacks)
    assert payment_service.refund_cash(order, shift=balcao.shift, actor=balcao.operator) == 2000
    assert payment_service.record_card_machine_refund(order, actor="marina", amount_q=1600) == 1600

    assert _recebido(order) == (8400, {"cash": 0, "debit": 8400})


def test_encomenda_reduzida_e_depois_devolvida_nao_desconta_duas_vezes(django_capture_on_commit_callbacks):
    balcao = _Balcao()
    order = balcao.vender(client_request_id="bi-red", items=DEZ, payment_method="cash", tendered_q=12000)
    nove = [{**DEZ[0], "line_id": order.items.first().line_id, "qty": "9", "line_total_q": 10800}]
    # Como a encomenda: forma única, sem parcelas; o pedido já conta pelo total ajustado (R$ 108).
    pagamento = {k: v for k, v in order.data["payment"].items() if k != "tenders"}
    order = _concluida(order, adjustment={"total_q": 10800, "items": nove}, payment=pagamento)
    assert payment_service.refund_cash(order, shift=balcao.shift, actor=balcao.operator) == 1200  # a redução
    order = _devolve_3(order, django_capture_on_commit_callbacks)
    assert payment_service.refund_cash(order, shift=balcao.shift, actor=balcao.operator) == 3600

    assert _recebido(order) == (7200, {"cash": 7200})
