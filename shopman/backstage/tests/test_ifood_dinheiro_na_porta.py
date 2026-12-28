"""iFood com entrega da loja e cobrança na porta: o valor da venda entra no caixa (#6027).

O topo do pagamento dele é ``external``, e a forma da porta mora nas linhas. O Gestor lia
só o topo: o dinheiro entrava na gaveta sem linha no caixa.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from django.urls import reverse
from django.utils import timezone
from shopman.cashman.models import Entry
from shopman.orderman.models import Order, OrderItem
from shopman.payman.models import PaymentIntent

from shopman.backstage.projections import ifood as ifood_projection
from shopman.backstage.services import delivery_devices, financial_reconciliation
from shopman.backstage.services.receipt_escpos import courier_ticket
from shopman.backstage.tests.test_conclusao_espera_a_volta import (  # noqa: F401 (fixtures)
    _board_card,
    _courier_back,
    _run_phases,
    machine,
    operator,
)
from shopman.shop.services import courier, ifood_events, ifood_ingest, operator_orders, payment

pytestmark = pytest.mark.django_db

TOTAL_Q = 2900


def _method(name, value_q, *, prepaid=False, change_for_q=0):
    return {"method": name, "value_q": value_q, "prepaid": prepaid, "change_for_q": change_for_q,
            "type": "ONLINE" if prepaid else "OFFLINE"}


def _row(methods, lines, reason=""):
    """A linha comum: o combinado sai com o entregador, e a casa registra tudo ou nada (com o motivo)."""
    return methods, lines, lines, () if reason else lines, reason


#: Tudo o que a ingestão do iFood aceita na porta, contra as três perguntas:
#: (formas, combinado com o cliente, sai com o entregador, a casa registra, motivo quando não registra)
QUESTIONS = {
    "dinheiro": _row([_method("CASH", TOTAL_Q, change_for_q=5000)], (("cash", TOTAL_Q),)),
    "débito": _row([_method("DEBIT", TOTAL_Q)], (("debit", TOTAL_Q),)),
    "crédito": _row([_method("CREDIT", TOTAL_Q)], (("credit", TOTAL_Q),)),
    "dinheiro e débito": _row([_method("CASH", 1000), _method("DEBIT", 1900)], (("cash", 1000), ("debit", 1900))),
    "parte paga no iFood": _row([_method("CREDIT", 1900, prepaid=True), _method("CASH", 1000)], (("cash", 1000),)),
    "tudo pago no iFood": _row([_method("CREDIT", TOTAL_Q, prepaid=True)], ()),
    "pix": _row([_method("PIX", TOTAL_Q)], (("pix", TOTAL_Q),), "Pix na entrega não entra no caixa"),
    "dinheiro com troco e pix": _row([_method("CASH", 1000, change_for_q=5000), _method("PIX", 1900)],
                                     (("cash", 1000), ("pix", 1900)), "lance em Entrada de caixa"),
    "débito e pix": _row([_method("DEBIT", 1000), _method("PIX", 1900)],
                         (("debit", 1000), ("pix", 1900)), "se confere na maquininha"),
    "a soma não fecha": _row([_method("CASH", 1000, change_for_q=5000), _method("CREDIT", 1900, prepaid=None)],
                             (("cash", 1000),), "somam R$ 10,00, mas falta receber R$ 29,00"),
    "teste com troco": ([_method("CASH", TOTAL_Q, change_for_q=5000)], (("cash", TOTAL_Q),), (), (), ""),
    "teste no débito": ([_method("DEBIT", TOTAL_Q)], (("debit", TOTAL_Q),), (), (), ""),
}


def _ifood_order(methods, *, status="ready", is_test=False, fulfillment="delivery"):
    """O pedido do iFood entregue pela loja, com o pagamento montado pela ingestão."""
    payments = {
        "prepaid_q": sum(m["value_q"] for m in methods if m["prepaid"]),
        "pending_q": sum(m["value_q"] for m in methods if not m["prepaid"]), "methods": methods,
    }
    order = Order.objects.create(
        ref="IFOOD-261227-K76", channel_ref="ifood", external_ref="order-1", status=status, total_q=TOTAL_Q,
        data={"customer": {"name": "Ana"}, "fulfillment_type": fulfillment, "payment": {
            "method": "external", "gateway": "ifood",
            "status": ifood_ingest.payment_status_from_payload(payments, TOTAL_Q),
            **ifood_ingest._collection_on_delivery({"payments": payments}, {"delivered_by": "MERCHANT"}, fulfillment),
        }, "ifood": {"payments": payments, "delivered_by": "MERCHANT", "is_test": is_test}},
    )
    OrderItem.objects.create(order=order, line_id="1", sku="PAO", name="Pão", qty=1, unit_price_q=TOTAL_Q, line_total_q=TOTAL_Q)
    return order


def _delivery(operator, machine, methods):  # noqa: F811
    """O pedido na rua, despachado pelo Gestor com o troco e a maquininha que ele pede."""
    order = _ifood_order(methods)
    with_card = any(m["method"] in {"DEBIT", "CREDIT"} and not m["prepaid"] for m in methods)
    operator_orders.advance_order(
        order, actor="gestor:marina", cash_shift=operator.test_shift,
        change_out_q=operator_orders.change_out_suggested_q(order) or None,
        equipment=[delivery_devices.PREFIX + str(machine.ref)] if with_card else None,
    )
    assert order.status == "dispatched"
    return order


def _divergences():
    day = financial_reconciliation.build_financial_reconciliation(
        reconciliation_date=timezone.localdate(), require_closing=False)
    return [(issue.code, issue.context) for issue in day.divergences]


@pytest.mark.parametrize("scenario", [name for name, row in QUESTIONS.items() if row[3]])
@pytest.mark.parametrize("ifood_concludes_first", [True, False])
def test_o_entregador_voltou_lanca_no_caixa_o_que_a_casa_recebeu(
    client, operator, machine, scenario, ifood_concludes_first,  # noqa: F811
):
    methods, registers = QUESTIONS[scenario][0], QUESTIONS[scenario][3]
    cash_q, house_q = sum(q for method, q in registers if method == "cash"), sum(q for _method, q in registers)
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
    order = _delivery(operator, machine, [_method("CASH", TOTAL_Q)])
    assert _board_card(client, order.ref)["can_settle_delivery_cash"] is True

    assert operator_orders.settle_delivery_cash(order, cash_shift=operator.test_shift, actor="marina") == TOTAL_Q
    with pytest.raises(operator_orders.OperatorRefusal, match="já foi acertado"):
        operator_orders.settle_delivery_cash(order, cash_shift=operator.test_shift, actor="marina")

    assert Entry.objects.get(kind=Entry.Kind.COD_SETTLED, order_ref=order.ref).amount_q == TOTAL_Q


@pytest.mark.parametrize("tender", ["cash", "debit"])
def test_retirada_paga_em_parte_no_ifood_bate_na_conferencia(operator, tender):  # noqa: F811
    order = _ifood_order([_method("CREDIT", 1900, prepaid=True), _method(tender.upper(), 1000)], fulfillment="pickup")

    operator_orders.hand_over_at_counter(
        order, cash_shift=operator.test_shift, actor="marina", tenders=[{"method": tender, "amount_q": 1000}])

    assert _divergences() == []


@pytest.mark.parametrize("scenario", QUESTIONS)
def test_cada_forma_responde_as_tres_perguntas_e_todas_as_saidas_concordam(client, operator, scenario):  # noqa: F811
    assert hasattr(payment, "registers_at_door"), "falta a pergunta única do que a casa registra"
    methods, agreed, leaves, registers, reason = QUESTIONS[scenario]
    order = _ifood_order(methods, status="dispatched", is_test=scenario.startswith("teste"))

    assert payment.due_at_door(order) == agreed
    assert payment.leaves_with_courier(order) == leaves
    register = payment.registers_at_door(order)
    assert register.lines == registers
    assert bool(register.reason) is bool(reason) and reason in register.reason

    asked_q = max([m["change_for_q"] for m in methods], default=0)
    agreed_cash_q, leaves_cash_q = (sum(q for m, q in lines if m == "cash") for lines in (agreed, leaves))
    change_q = asked_q - leaves_cash_q if asked_q and leaves_cash_q else 0
    # O que o cliente combinou: a via e a observação da corrida.
    ticket = courier_ticket(order, shop_name="Loja")
    assert (b"COBRAR NA ENTREGA" in ticket) is bool(agreed)
    assert (b"Troco para" in ticket) is bool(asked_q)
    assert courier.door_charge(order)["cash_q"] == agreed_cash_q
    # O que sai com o entregador: troco, maquininha e o "Levar de troco" da via.
    assert operator_orders.change_out_suggested_q(order) == change_q
    assert (b"Levar de troco" in ticket) is bool(change_q)
    with_card = any(method in {"debit", "credit"} for method, _q in leaves)
    assert delivery_devices.needs_card_machine(order) is with_card
    assert operator_orders.dispatch_custody_question(order) == ("machine" if with_card else "change" if change_q else "")
    # O que a casa registra: o gesto no card, a espera da conclusão e, quando não registra, o motivo no detalhe.
    card = _board_card(client, order.ref)
    assert card["can_settle_delivery_cash"] is bool(registers)
    assert card["change_label"].startswith("Cliente paga com") is bool(asked_q)
    assert operator_orders.must_come_back(order) is bool(registers)
    detail = client.get(reverse("api-backstage-order-detail", args=[order.ref])).json()["order"]
    summary = " ".join(detail["ifood_payment_summary"])
    assert reason in summary and ("não entra no caixa" in summary) is bool(reason)
    if with_card:
        return  # a volta com maquininha é o teste de "Entregador voltou"
    # Sem o gesto que registra, o pedido não fica preso: conclui com o iFood, e nada entra na gaveta.
    assert ifood_events._process_conclusion("con-1", "order-1") == "ingested"
    order.refresh_from_db()
    assert order.status == ("delivered" if registers else "completed")
    assert not Entry.objects.filter(order_ref=order.ref).exists()


#: As três perguntas e os atalhos que respondem por elas.
ASKS = {
    "due_at_door": "combinado", "leaves_with_courier": "sai", "registers_at_door": "registra",
    "cash_due_on_delivery_q": "sai", "card_due_on_delivery_q": "sai", "needs_card_machine": "sai",
    "change_out_suggested_q": "sai", "partner_custody_asks": "sai", "_cod_pending": "registra", "collects_at_handoff": "registra",
}
#: Quem pergunta o quê. Leitor novo reprova o teste até entrar aqui, em UMA das três.
READERS = {
    "combinado": """courier.door_charge order_documents._values_are_hidden order_edit._refuse_stale_ride order_queue._change_asked_q
        order_queue._order_payment_status_label order_queue._payment_tone payment.leaves_with_courier
        receipt_escpos.courier_ticket receipt_escpos.order_ticket""",
    "sai": """courier.custody_to_separate courier.request_auto_dispatch deliveries._stop delivery_devices.allocate
        delivery_devices.guard_dispatch delivery_devices.needs_card_machine house_couriers.send_ride
        operator_orders._clean_equipment operator_orders.advance_block operator_orders.advance_order
        operator_orders.card_due_on_delivery_q operator_orders.cash_due_on_delivery_q
        operator_orders.change_out_suggested_q operator_orders.courier_change operator_orders.dispatch_custody_question
        operator_orders.operational_actions operator_orders.partner_custody_asks operator_orders.record_partner_custody
        order_queue._courier_block order_queue._courier_change_fields order_queue._equipment_fields
        order_queue._ride_candidate orders.courier_group_dispatch payment.registers_at_door
        receipt_escpos._charge_at_the_door_lines""",
    "registra": """financial_reconciliation._door_payment_unregistered operator_orders._cod_pending
        operator_orders.delivered_waits_for_check
        operator_orders.collects_at_handoff operator_orders.counter_hand_over_block operator_orders.courier_return
        operator_orders.courier_returned operator_orders.must_come_back operator_orders.not_received_block
        operator_orders.settle_delivery_cash
        order_queue._can_settle_delivery_cash order_queue._door_not_registered orders.courier_returned""",
}


def _door_readers():
    """``{"módulo.função": {perguntas}}`` por busca no código, fora de testes."""
    found: dict[str, set[str]] = {}
    for path in Path(operator_orders.__file__).resolve().parents[2].rglob("*.py"):
        if "tests" in path.parts or not any(name in (text := path.read_text()) for name in ASKS):
            continue
        # ``receipt_escpos._cod_pending`` é outra conta: lê as linhas do recibo, não a porta.
        own = {"_cod_pending"} if path.stem == "receipt_escpos" else set()
        for node in ast.parse(text).body:
            for call in (sub for sub in ast.walk(node) if isinstance(sub, ast.Call)):
                name = getattr(call.func, "id", getattr(call.func, "attr", ""))
                if name in ASKS and name not in own:
                    found.setdefault(f"{path.stem}.{getattr(node, 'name', '')}", set()).add(ASKS[name])
    return found


def test_cada_leitor_da_cobranca_na_porta_faz_uma_pergunta_so():
    assert hasattr(payment, "registers_at_door"), "falta a pergunta única do que a casa registra"
    assert _door_readers() == {name: {ask} for ask, names in READERS.items() for name in names.split()}
