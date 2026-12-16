"""Devolução em 3 e depois 7 de 10: nada sai em dobro (pontos DEV-2026-1305; gaveta e maquininha DEV-2026-1300).

A parcial tira os pontos proporcionais ao valor devolvido (para baixo, sem saldo negativo) e a total, só o resto.
"""

from __future__ import annotations

import pytest
from shopman.guestman.contrib.loyalty.service import LoyaltyService
from shopman.guestman.models import Customer
from shopman.orderman.models import Directive, Order
from shopman.payman.models import PaymentTransaction

from shopman.shop.handlers.loyalty import LoyaltyRevokeHandler
from shopman.shop.handlers.returns import ReturnService
from shopman.shop.services import payment as payment_service
from shopman.shop.tests.test_estorno_na_maquininha import _Balcao
from shopman.shop.tests.test_loyalty_revoke_flow import _run_earn

pytestmark = pytest.mark.django_db


@pytest.fixture
def balcao():
    return _Balcao()


def _dez(balcao, ref: str, method: str) -> Order:
    extra = {"tendered_q": 12000} if method == "cash" else {}
    items = [{"sku": "POS-ITEM", "name": "Item de balcão", "qty": 10, "unit_price_q": 1200}]
    order = balcao.vender(client_request_id=ref, payment_method=method, items=items, **extra)
    Order.objects.filter(pk=order.pk).update(status=Order.Status.COMPLETED)
    order.refresh_from_db()
    return order


def _devolver(order, qty: int, index: int, capture) -> Order:
    order.refresh_from_db()
    line_id = order.items.first().line_id
    with capture(execute=True):
        result = ReturnService.initiate_return(order, [{"line_id": line_id, "qty": qty}], reason="defeito", actor="gestor")
    assert result.success, result.error
    order.refresh_from_db()
    ReturnService.process_refund(order, result.refund_total_q, "return.process", refund_reference=f"return:{order.ref}:{index}")
    order.refresh_from_db()
    return order


def _refunded(order) -> int:
    return sum(PaymentTransaction.objects.filter(intent__order_ref=order.ref, type="refund").values_list("amount_q", flat=True))


@pytest.mark.parametrize("devolveu_os_3_antes", [True, False])
def test_gaveta_devolve_o_resto_e_nunca_o_pedido_inteiro_de_novo(balcao, django_capture_on_commit_callbacks, devolveu_os_3_antes):
    order = _devolver(_dez(balcao, "dv2-gaveta", "cash"), 3, 0, django_capture_on_commit_callbacks)
    if devolveu_os_3_antes:
        assert payment_service.refund_cash(order, shift=balcao.shift, actor=balcao.operator) == 3600
    order = _devolver(order, 7, 1, django_capture_on_commit_callbacks)
    assert order.status == Order.Status.RETURNED
    (pendente,) = payment_service.pending_cash_refunds()
    assert (pendente.amount_q, pendente.reason) == (8400 if devolveu_os_3_antes else 12000, "returned")
    payment_service.refund_cash(order, shift=balcao.shift, actor=balcao.operator)
    assert _refunded(order) == 12000
    assert payment_service.pending_cash_refunds() == []
    assert payment_service.gateway_refund_owed_q(order) == 0


def test_maquininha_estorna_o_resto_e_nunca_o_pedido_inteiro_de_novo(balcao, django_capture_on_commit_callbacks):
    order = _devolver(_dez(balcao, "dv2-maquininha", "debit"), 3, 0, django_capture_on_commit_callbacks)
    assert payment_service.record_card_machine_refund(order, actor="marina") == 3600
    order = _devolver(order, 7, 1, django_capture_on_commit_callbacks)
    assert order.status == Order.Status.RETURNED
    (pendente,) = payment_service.pending_card_machine_refunds()
    assert (pendente.amount_q, pendente.reason) == (8400, "returned")
    payment_service.record_card_machine_refund(order, actor="marina")
    assert _refunded(order) == 12000
    assert payment_service.pending_card_machine_refunds() == []


def _cliente_com_pontos(balcao, ref: str) -> Order:
    Customer.objects.create(ref=f"CUST-{ref}", first_name="Ana", phone=f"+554399990{Customer.objects.count():04d}")
    LoyaltyService.enroll(f"CUST-{ref}")
    order = _dez(balcao, ref, "cash")
    order.data["customer_ref"] = f"CUST-{ref}"
    order.save(update_fields=["data"])
    _run_earn(order)
    return order


def _revogar(order) -> None:
    """Roda cada ``loyalty.revoke`` do pedido duas vezes: a repetição não tira de novo."""
    for directive in Directive.objects.filter(topic="loyalty.revoke", payload__order_ref=order.ref).order_by("pk"):
        LoyaltyRevokeHandler().handle(message=directive, ctx={})
        LoyaltyRevokeHandler().handle(message=directive, ctx={})


def test_a_devolucao_parcial_tira_os_pontos_do_que_voltou_e_a_total_so_o_resto(balcao, django_capture_on_commit_callbacks):
    order = _cliente_com_pontos(balcao, "dv2-pontos")
    assert LoyaltyService.get_balance("CUST-dv2-pontos") == 120  # R$ 120, 1 ponto por real
    order = _devolver(order, 3, 0, django_capture_on_commit_callbacks)
    _revogar(order)
    assert LoyaltyService.get_balance("CUST-dv2-pontos") == 84  # saíram os 36 dos R$ 36 devolvidos
    order = _devolver(order, 7, 1, django_capture_on_commit_callbacks)
    _revogar(order)
    assert LoyaltyService.get_balance("CUST-dv2-pontos") == 0  # a total tirou só os 84 que restavam


def test_a_parcial_arredonda_a_favor_do_cliente_e_nao_deixa_saldo_negativo(balcao, django_capture_on_commit_callbacks):
    order = _cliente_com_pontos(balcao, "dv2-saldo")
    LoyaltyService.redeem_points("CUST-dv2-saldo", 100, description="Resgate", reference="outro")
    assert LoyaltyService.get_balance("CUST-dv2-saldo") == 20
    order = _devolver(order, 3, 0, django_capture_on_commit_callbacks)
    _revogar(order)
    assert LoyaltyService.get_balance("CUST-dv2-saldo") == 0  # a parte era 36; o cliente já tinha gasto
    redondo = _cliente_com_pontos(balcao, "dv2-arred")
    Order.objects.filter(pk=redondo.pk).update(total_q=12500)  # 120 pontos sobre R$ 125
    redondo = _devolver(redondo, 1, 0, django_capture_on_commit_callbacks)
    _revogar(redondo)
    assert LoyaltyService.get_balance("CUST-dv2-arred") == 120 - 11  # 120 × 12/125 = 11,52: saem 11
