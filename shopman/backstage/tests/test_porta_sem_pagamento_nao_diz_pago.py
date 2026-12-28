"""Falta pagar, e quem entrega não recebe na mão: nenhuma frase para ele diz "Pago" (#6116).

"Nada a cobrar em dinheiro nem na maquininha" virava "Pago, não cobrar" na corrida da
TaOn e "Já pago. Só entregar." na página do entregador da casa. O Pix na entrega do iFood
caía aí, e a sacola saía sem ninguém receber.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from shopman.orderman.models import Order, OrderItem

from shopman.shop.services import courier, ifood_ingest, own_fleet

pytestmark = pytest.mark.django_db

TOTAL_Q = 2900
PAID = "Pago, não cobrar"
ASK = "confirme com a loja antes de entregar"


def _method(name, value_q, *, prepaid=False, change_for_q=0):
    return {"method": name, "value_q": value_q, "prepaid": prepaid, "change_for_q": change_for_q,
            "type": {True: "ONLINE", False: "OFFLINE", None: ""}[prepaid]}


#: O que a ingestão do iFood aceita com entrega da loja: (formas, a cobrança que o entregador lê)
IFOOD = {
    "só pix": ([_method("PIX", TOTAL_Q)], f"R$ 29,00 em Pix ainda não pago: {ASK}"),
    "dinheiro e pix": (
        [_method("CASH", 1000, change_for_q=5000), _method("PIX", 1900)],
        f"Cobrar R$ 10,00 em dinheiro · troco para R$ 50,00 · R$ 19,00 em Pix ainda não pago: {ASK}",
    ),
    "débito e pix": (
        [_method("DEBIT", 1000), _method("PIX", 1900)],
        f"Cobrar R$ 10,00 no cartão (maquininha) · R$ 19,00 em Pix ainda não pago: {ASK}",
    ),
    "parte paga no iFood e pix": (
        [_method("CREDIT", 1900, prepaid=True), _method("PIX", 1000)], f"R$ 10,00 em Pix ainda não pago: {ASK}",
    ),
    "forma que a casa não nomeia": ([_method("MEAL_VOUCHER", TOTAL_Q)], f"R$ 29,00 ainda não pago: {ASK}"),
    "pix e vale-refeição": (
        [_method("PIX", 1000), _method("MEAL_VOUCHER", 1900)], f"R$ 29,00 ainda não pago: {ASK}",
    ),
    "parte paga no iFood e vale-refeição": (
        [_method("CREDIT", 1900, prepaid=True), _method("MEAL_VOUCHER", 1000)], f"R$ 10,00 ainda não pago: {ASK}",
    ),
    "o iFood não disse se foi pago": ([_method("CREDIT", TOTAL_Q, prepaid=None)], f"Pagamento pendente: {ASK}"),
    "as formas somam menos que o pedido": (
        [_method("CASH", 1000), _method("CREDIT", 1900, prepaid=None)],
        f"Cobrar R$ 10,00 em dinheiro · sem troco · R$ 19,00 ainda não pago, sem forma informada: {ASK}",
    ),
    "tudo pago no iFood": ([_method("CREDIT", TOTAL_Q, prepaid=True)], PAID),
    "dinheiro": ([_method("CASH", TOTAL_Q)], "Cobrar R$ 29,00 em dinheiro · sem troco"),
    "débito": ([_method("DEBIT", TOTAL_Q)], "Cobrar R$ 29,00 no cartão (maquininha)"),
}


def _order(channel_ref, payment, **data):
    order = Order.objects.create(
        ref="IFOOD-261228-K76", channel_ref=channel_ref, status="ready", total_q=TOTAL_Q,
        data={"customer": {"name": "Ana", "phone": "5543999990000"}, "fulfillment_type": "delivery",
              "delivery_address_structured": {"route": "Rua A", "street_number": "1", "city": "Londrina", "state_code": "PR",
                                              "formatted_address": "Rua A, 1", "latitude": -23.31, "longitude": -51.16},
              "payment": payment, "courier": {"ride_ref": "casa-1", "status": "A"}, **data},
    )
    OrderItem.objects.create(order=order, line_id="1", sku="PAO", name="Pão", qty=1, unit_price_q=TOTAL_Q, line_total_q=TOTAL_Q)
    return order


def _ifood_order(methods):
    offline = any(m["type"] == "OFFLINE" for m in methods)
    payments = {"prepaid_q": sum(m["value_q"] for m in methods if m["prepaid"]),
                "pending_q": sum(m["value_q"] for m in methods if not m["prepaid"]) if offline else 0, "methods": methods}
    status = ifood_ingest.payment_status_from_payload(payments, TOTAL_Q)
    return _order(
        "ifood",
        {"method": "external", "gateway": "ifood", "status": status,
         **ifood_ingest._collection_on_delivery({"payments": payments}, {"delivered_by": "MERCHANT"}, "delivery")},
        ifood={"payments": payments, "delivered_by": "MERCHANT"},
    )


def _what_the_courier_reads(order):
    """(a cobrança na corrida da TaOn, a parada na página do entregador da casa)."""
    note = courier.door_charge_note(order)
    receive = own_fleet._stop_view(order, SimpleNamespace(ride_ref="casa-1"), on_route=True)["receive"]
    return note.partition(" · ")[2], receive


@pytest.mark.parametrize("scenario", IFOOD)
def test_o_entregador_so_le_pago_quando_nao_falta_pagar(scenario):
    methods, expected = IFOOD[scenario]
    charge, receive = _what_the_courier_reads(_ifood_order(methods))

    assert charge == expected
    # A página da casa diz "Já pago" quando não há valor nem ``unpaid``: a mesma resposta da corrida.
    says_paid = not (receive["cash_q"] or receive["card_q"] or receive.get("unpaid"))
    assert says_paid is (expected == PAID)
    assert (ASK in charge) is bool(receive.get("unpaid"))


@pytest.mark.parametrize(("payment", "expected"), [
    ({"method": "pix", "status": "pending"}, f"R$ 29,00 ainda não pago: {ASK}"),
    ({"method": "card", "status": "authorized"}, f"R$ 29,00 ainda não pago: {ASK}"),
    ({"method": "pix", "status": "captured"}, PAID),
    ({"method": "account"}, PAID),
    ({"method": "cash", "collection": "on_delivery", "cod_settled_at": "2026-12-28T12:00:00+00:00"}, PAID),
])
def test_o_pedido_da_loja_segue_a_mesma_regua(payment, expected):
    charge, receive = _what_the_courier_reads(_order("web", payment))

    assert charge == expected
    assert bool(receive.get("unpaid")) is (expected != PAID)
