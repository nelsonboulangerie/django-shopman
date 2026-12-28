"""iFood com entrega da loja e cobrança na porta: o valor da venda entra no caixa (#6027).

O pedido do iFood guarda o topo do pagamento como ``external`` e a forma da porta
nas linhas. O Gestor lia só o topo: não oferecia "Entregador voltou" nem "Acertar
entrega", e o dinheiro entrava na gaveta sem linha no caixa.
"""

from __future__ import annotations

import pytest
from django.utils import timezone
from shopman.cashman.models import Entry
from shopman.orderman.models import Order, OrderItem
from shopman.payman.models import PaymentIntent

from shopman.backstage.projections import ifood as ifood_projection
from shopman.backstage.services import financial_reconciliation
from shopman.backstage.services.receipt_escpos import courier_ticket
from shopman.backstage.tests.test_conclusao_espera_a_volta import (  # noqa: F401 (fixtures)
    _board_card,
    _courier_back,
    _run_phases,
    machine,
    operator,
)
from shopman.shop.services import ifood_events, ifood_ingest, operator_orders

pytestmark = pytest.mark.django_db

TOTAL_Q = 2900


def _method(name, value_q, *, prepaid=False, change_for_q=0):
    return {"method": name, "value_q": value_q, "prepaid": prepaid, "change_for_q": change_for_q,
            "type": "ONLINE" if prepaid else "OFFLINE"}


#: cenário → (formas do iFood, dinheiro que entra na gaveta, valor que a casa recebe)
DOOR = {
    "dinheiro sem troco": ([_method("CASH", TOTAL_Q)], TOTAL_Q, TOTAL_Q),
    "dinheiro com troco": ([_method("CASH", TOTAL_Q, change_for_q=5000)], TOTAL_Q, TOTAL_Q),
    "débito": ([_method("DEBIT", TOTAL_Q)], 0, TOTAL_Q),
    "crédito": ([_method("CREDIT", TOTAL_Q)], 0, TOTAL_Q),
    "dinheiro e débito": ([_method("CASH", 1000), _method("DEBIT", 1900)], 1000, TOTAL_Q),
    "parte paga no iFood": ([_method("CREDIT", 1900, prepaid=True), _method("CASH", 1000)], 1000, 1000),
}


def _delivery(operator, machine, methods, *, is_test=False):  # noqa: F811
    """O pedido do iFood com entrega da loja, na rua, com o pagamento montado pela ingestão."""
    from shopman.backstage.services.delivery_devices import PREFIX

    payments = {
        "prepaid_q": sum(m["value_q"] for m in methods if m["prepaid"]),
        "pending_q": sum(m["value_q"] for m in methods if not m["prepaid"]),
        "methods": methods,
    }
    delivery = {"delivered_by": "MERCHANT"}
    order = Order.objects.create(
        ref="IFOOD-261227-K76", channel_ref="ifood", external_ref="order-1", status="ready", total_q=TOTAL_Q,
        data={
            "customer": {"name": "Ana"}, "fulfillment_type": "delivery",
            "payment": {
                "method": "external", "gateway": "ifood",
                "status": ifood_ingest.payment_status_from_payload(payments, TOTAL_Q),
                **ifood_ingest._collection_on_delivery({"payments": payments}, delivery, "delivery"),
            },
            "ifood": {"payments": payments, "delivered_by": "MERCHANT", "is_test": is_test},
        },
    )
    OrderItem.objects.create(order=order, line_id="1", sku="PAO", name="Pão", qty=1, unit_price_q=TOTAL_Q, line_total_q=TOTAL_Q)
    with_card = any(m["method"] in {"DEBIT", "CREDIT"} and not m["prepaid"] for m in methods) and not is_test
    if is_test:
        assert operator_orders.dispatch_custody_question(order) == ""  # nem troco da gaveta, nem maquininha
        ticket = courier_ticket(order, shop_name="Loja")
        assert b"Levar de troco" not in ticket
        assert (b"Troco para" in ticket) is any(m["change_for_q"] for m in methods)
    operator_orders.advance_order(
        order, actor="gestor:marina", cash_shift=operator.test_shift,
        change_out_q=operator_orders.change_out_suggested_q(order) or None,
        equipment=[PREFIX + str(machine.ref)] if with_card else None,
    )
    assert order.status == "dispatched"
    return order


def _divergences():
    return [
        (issue.code, issue.context)
        for issue in financial_reconciliation.build_financial_reconciliation(
            reconciliation_date=timezone.localdate(), require_closing=False).divergences
    ]


@pytest.mark.parametrize("scenario", DOOR)
@pytest.mark.parametrize("ifood_concludes_first", [True, False])
def test_o_entregador_voltou_lanca_no_caixa_o_que_a_casa_recebeu(
    client, operator, machine, scenario, ifood_concludes_first,  # noqa: F811
):
    methods, cash_q, house_q = DOOR[scenario]
    order = _delivery(operator, machine, methods)
    if ifood_concludes_first:
        assert ifood_events._process_conclusion("con-1", "order-1") == "ingested"
        order.refresh_from_db()
        _run_phases(order)
        assert order.status == "delivered"

    assert operator_orders.courier_return(order).cash_parts == (((order.ref, cash_q),) if cash_q else ())
    assert _board_card(client, order.ref)["can_settle_delivery_cash"] is True

    assert _courier_back(client, order.ref) == [order.ref]

    order.refresh_from_db()
    _run_phases(order)
    assert order.status == "completed"
    settled = Entry.objects.filter(kind=Entry.Kind.COD_SETTLED, order_ref=order.ref)
    assert [entry.amount_q for entry in settled] == ([cash_q] if cash_q else [])
    assert all(entry.shift_id == operator.test_shift.pk for entry in settled)
    assert sum(PaymentIntent.objects.filter(order_ref=order.ref, status="captured").values_list("amount_q", flat=True)) == house_q
    assert ifood_projection.payment_headline(order).startswith("Recebido na entrega: R$ ")
    assert _divergences() == []


def test_acertar_entrega_avulso_tambem_vale_para_o_ifood(client, operator, machine):  # noqa: F811
    order = _delivery(operator, machine, DOOR["dinheiro sem troco"][0])
    assert _board_card(client, order.ref)["can_settle_delivery_cash"] is True

    assert operator_orders.settle_delivery_cash(order, cash_shift=operator.test_shift, actor="marina") == TOTAL_Q
    with pytest.raises(operator_orders.OperatorRefusal, match="já foi acertado"):
        operator_orders.settle_delivery_cash(order, cash_shift=operator.test_shift, actor="marina")

    assert Entry.objects.get(kind=Entry.Kind.COD_SETTLED, order_ref=order.ref).amount_q == TOTAL_Q


@pytest.mark.parametrize("methods, is_test", [
    ([_method("PIX", TOTAL_Q)], False),
    ([_method("CREDIT", TOTAL_Q, prepaid=True)], False),
    ([_method("CASH", TOTAL_Q)], True),
    ([_method("CASH", TOTAL_Q, change_for_q=5000)], True),
    ([_method("DEBIT", TOTAL_Q)], True),
], ids=["pix do portal", "pago no iFood", "teste em dinheiro", "teste com troco", "teste no débito"])
def test_sem_valor_que_a_casa_registre_o_gesto_nao_aparece_e_o_pedido_conclui(client, operator, machine, methods, is_test):  # noqa: F811
    order = _delivery(operator, machine, methods, is_test=is_test)
    assert _board_card(client, order.ref)["can_settle_delivery_cash"] is False

    assert ifood_events._process_conclusion("con-1", "order-1") == "ingested"

    order.refresh_from_db()
    assert order.status == "completed"
    assert not Entry.objects.filter(order_ref=order.ref).exists()


@pytest.mark.parametrize("tender", ["cash", "debit"])
def test_retirada_paga_em_parte_no_ifood_bate_na_conferencia(operator, tender):  # noqa: F811
    payments = {"prepaid_q": 1900, "pending_q": 1000,
                "methods": [_method("CREDIT", 1900, prepaid=True), _method(tender.upper(), 1000)]}
    order = Order.objects.create(
        ref="IFOOD-261227-R01", channel_ref="ifood", external_ref="order-2", status="ready", total_q=TOTAL_Q,
        data={"customer": {"name": "Ana"}, "fulfillment_type": "pickup",
              "payment": {"method": "external", "gateway": "ifood",
                          "status": ifood_ingest.payment_status_from_payload(payments, TOTAL_Q)},
              "ifood": {"payments": payments, "delivered_by": "MERCHANT", "is_test": False}},
    )
    OrderItem.objects.create(order=order, line_id="1", sku="PAO", name="Pão", qty=1, unit_price_q=TOTAL_Q, line_total_q=TOTAL_Q)

    operator_orders.hand_over_at_counter(
        order, cash_shift=operator.test_shift, actor="marina", tenders=[{"method": tender, "amount_q": 1000}])

    assert _divergences() == []
