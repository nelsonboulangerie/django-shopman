"""Pedido já pago no balcão que vira entrega: na porta se cobra só o que falta.

A venda de R$ 12,00 paga no balcão ganha frete de R$ 8,00 a receber na entrega. A
observação da corrida mandava o entregador cobrar R$ 20,00 (o que já estava pago
outra vez), pedia maquininha sem cartão a passar, o card do Gestor dizia "Pago" e a
via do entregador, "Não cobre nada na entrega". Agora todos leem ``payment.due_at_door``.
"""

from __future__ import annotations

import pytest
from shopman.orderman.models import Order

from shopman.backstage.projections import order_queue
from shopman.backstage.services.payments import iter_order_payments
from shopman.backstage.services.receipt_escpos import courier_ticket
from shopman.shop.adapters.delivery_devices import needs_card_machine
from shopman.shop.services import courier, operator_orders, order_composition, order_edit, payment
from shopman.shop.tests.test_estorno_na_maquininha import _Balcao
from shopman.shop.tests.test_order_edit import ENDERECO, MANAGER

pytestmark = pytest.mark.django_db


def _paga_no_balcao(pago: str = "cash", *, qty: int = 1, **extra) -> Order:
    total = 1200 * qty - int(extra.pop("desconto_q", 0))
    order = _Balcao().vender(
        client_request_id="porta", payment_method=pago, tendered_q=total if pago == "cash" else None,
        items=[{"sku": "POS-ITEM", "name": "Item de balcão", "qty": qty, "unit_price_q": 1200}], **extra,
    )
    _status(order, Order.Status.ACCEPTED)
    assert payment.balance_due_q(order) == 0
    return order


def _status(order, status) -> None:
    Order.objects.filter(pk=order.pk).update(status=status)
    order.refresh_from_db()


def _vira_entrega(order, *, frete_q: int = 800, na_porta: str = "cash") -> Order:
    order_edit.edit(
        order, actor="pos:marina",
        fulfillment={
            "type": "delivery", "delivery_address_structured": ENDERECO,
            "delivery_fee_override_q": frete_q, "delivery_payment_method": na_porta,
        },
    )
    order.refresh_from_db()
    return order


def _quantidade(order, qty: int) -> None:
    (line,) = [i for i in order_composition.effective_items(order) if i.sku == "POS-ITEM"]
    order_edit.edit(
        order, actor="pos:marina", approved_by=MANAGER,
        lines=[{"line_id": line.line_id, "sku": "POS-ITEM", "qty": qty}],
    )
    order.refresh_from_db()


def _na_porta(order) -> dict:
    """O valor da porta em cada saída que o diz: têm de concordar todas."""
    papel = courier_ticket(order).decode("cp850", "ignore")
    card = order_queue.build_order_card(order)
    charge = courier.door_charge(order)
    return {
        "taon": courier.door_charge_note(order).partition(" · ")[2],
        "gestor": card.payment_status_label,
        "papel": "COBRAR NA ENTREGA" in papel,
        "papel_valor": next((v for v in ("8,00", "20,00", "12,00", "4,00") if f"R$ {v}" in papel.partition("COBRAR NA ENTREGA")[2]), ""),
        "maquininha": needs_card_machine(order),
        "total_q": charge["cash_q"] + charge["card_q"],
        "fechamento_q": sum(p.amount_q for p in iter_order_payments(order.data, order.total_q) if p.pending),
    }


@pytest.mark.parametrize("pago", ["cash", "debit"])
@pytest.mark.parametrize(("na_porta", "cobranca"), [("cash", "em dinheiro · sem troco"), ("debit", "no cartão (maquininha)")])
def test_o_entregador_cobra_so_o_frete_que_falta(pago, na_porta, cobranca):
    order = _vira_entrega(_paga_no_balcao(pago), na_porta=na_porta)

    _pedido, _, combinado = courier.door_charge_note(order).partition(" · ")
    assert combinado == f"Cobrar R$ 8,00 {cobranca}"
    assert needs_card_machine(order) is (na_porta == "debit")


@pytest.mark.parametrize("pago", ["cash", "debit"])
def test_o_card_do_gestor_diz_quanto_falta_em_vez_de_pago(pago):
    card = order_queue.build_order_card(_vira_entrega(_paga_no_balcao(pago)))

    assert card.payment_status_label == "A receber R$ 8,00"
    assert card.payment_tone == "neutral"


def test_pago_em_duas_formas_no_balcao_o_card_tambem_diz_o_que_falta():
    formas = [
        {"method": "cash", "amount_q": 700, "collection": "terminal"},
        {"method": "debit", "amount_q": 500, "collection": "terminal"},
    ]
    order = _vira_entrega(_paga_no_balcao("mixed", payment_tenders=formas))

    assert _na_porta(order) == OITO


def test_o_troco_a_levar_conta_so_a_parte_da_porta():
    order = _vira_entrega(_paga_no_balcao())
    order.data["payment"]["change_for_q"] = 2000

    assert operator_orders.change_out_suggested_q(order) == 1200


NADA = {"taon": "Pago, não cobrar", "gestor": "Pago", "papel": False, "papel_valor": "", "maquininha": False, "total_q": 0,
        "fechamento_q": 0}
OITO = {
    "taon": "Cobrar R$ 8,00 em dinheiro · sem troco", "gestor": "A receber R$ 8,00",
    "papel": True, "papel_valor": "8,00", "maquininha": False, "total_q": 800, "fechamento_q": 800,
}


def test_frete_acrescentado_depois_de_pago_todas_as_saidas_dizem_o_mesmo():
    assert _na_porta(_vira_entrega(_paga_no_balcao("debit"))) == OITO


def test_item_retirado_depois_cobre_o_frete_e_ninguem_cobra_nada():
    order = _vira_entrega(_paga_no_balcao(qty=2))

    _quantidade(order, 1)

    # R$ 24,00 pagos, total novo de R$ 20,00: a casa devolve, e na porta nada se cobra.
    assert _na_porta(order) == NADA
    # Sem cobrança que não existe, a entrega fecha: nada fica à espera de acerto.
    assert not operator_orders.must_come_back(order)


def test_item_acrescentado_depois_soma_ao_que_falta():
    order = _vira_entrega(_paga_no_balcao(), frete_q=400)
    _quantidade(order, 2)

    assert _na_porta(order)["total_q"] == payment.balance_due_q(order) == 1600


def test_venda_com_desconto_paga_no_balcao_cobra_so_o_frete():
    order = _paga_no_balcao(
        "debit", desconto_q=200, manual_discount={"type": "fixed", "value": "2.00", "reason": "cortesia"},
    )

    assert _na_porta(_vira_entrega(order)) == OITO


def _entrega_acertada(order) -> Order:
    from shopman.cashman import services as cash
    from shopman.cashman.models import Shift

    shift = Shift.objects.get()
    antes = cash.balance(shift)
    _status(order, Order.Status.DISPATCHED)
    assert _na_porta(order) == OITO

    operator_orders.settle_delivery_cash(order, cash_shift=shift, actor="pos:marina")

    order.refresh_from_db()
    assert cash.balance(shift) - antes == 800
    return order


def test_acertar_entrega_recebe_o_que_a_porta_cobrou_e_a_gaveta_soma_so_ele():
    order = _entrega_acertada(_vira_entrega(_paga_no_balcao()))

    assert courier.door_charge_note(order).endswith("Pago, não cobrar")
    assert payment.balance_due_q(order) == 0


def test_devolucao_parcial_nao_reabre_cobranca_na_porta():
    from shopman.shop.handlers.returns import ReturnService

    order = _entrega_acertada(_vira_entrega(_paga_no_balcao(qty=2)))
    _status(order, Order.Status.COMPLETED)
    line = order.items.get(sku="POS-ITEM")
    assert ReturnService.initiate_return(order, [{"line_id": line.line_id, "qty": 1}], "defeito", "gestor").error is None

    order.refresh_from_db()
    assert courier.door_charge_note(order).endswith("Pago, não cobrar")
