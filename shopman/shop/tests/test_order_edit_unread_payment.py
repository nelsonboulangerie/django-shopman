"""Pagamento que não pôde ser lido é "não sei": a edição não apaga nem troca o que está gravado (#6427).

Tabela gerada: pagamento gravado × o que se edita × as três portas (balcão e Gestor, acréscimo e
alteração pela Concierge). Se a edição mexe em pagamento, recusa e nada muda; se não mexe, ela vale
e ``Order.data["payment"]`` fica igual, por conteúdo.
"""

from __future__ import annotations

from itertools import product
from unittest.mock import patch

import pytest
from django.db import transaction
from shopman.orderman.models import Order
from shopman.payman import PaymentService

from shopman.shop.services import order_composition, order_edit, payment
from shopman.shop.services.order_edit import EditRefused
from shopman.shop.tests.test_order_edit import (  # noqa: F401
    BAGUETE,
    CROISSANT,
    ENDERECO,
    _day,
    _encomenda,
    _noop_sku_validator,
    _plan,
    casa,
    vitrine,
)

pytestmark = pytest.mark.django_db

PAID = {"method": "cash", "amount_q": 1200, "collection": "terminal", "status": "received"}
DOOR = {"amount_q": 2400, "collection": "on_delivery", "status": "pending"}
ON_DOOR = {"amount_q": 3600, "collection": "on_delivery"}
#: O recebimento de hoje, a forma combinada para a porta e o pagamento gravado.
STORED = {
    "falta dinheiro na porta": ("delivery", "cash", ON_DOOR | {"method": "cash", "tenders": [PAID, DOOR | {"method": "cash"}]}),
    "falta débito na porta": ("delivery", "debit", ON_DOOR | {"method": "mixed", "tenders": [PAID, DOOR | {"method": "debit"}]}),
    "porta sem linhas": ("delivery", "debit", ON_DOOR | {"method": "debit"}),
    "parte na conta": ("delivery", "cash", ON_DOOR | {"method": "mixed", "tenders": [
        PAID, PAID | {"method": "account"}, DOOR | {"method": "cash", "amount_q": 1200}]}),
    "tudo pago": ("delivery", "", {"method": "cash", "amount_q": 3600, "tenders": [PAID | {"amount_q": 3600}]}),
    "falta na retirada": ("pickup", "", {"method": "cash", "amount_q": 3600, "tenders": [PAID, DOOR | {"method": "cash"}]}),
    "falta o Pix por gerar": ("pickup", "", {"method": "pix", "amount_q": 3600}),
    "Pix aberto": ("pickup", "", {"method": "pix", "amount_q": 3600, "copy_paste": "000201"}),
}
ASKS = ["", "keep_payment_method", "reissue_open_pix"]
OTHER_ADDRESS = ENDERECO | {"route": "Rua Outra", "street_number": "99", "formatted_address": "Rua Outra, 99"}


def _edits(receiving: str, agreed: str) -> dict:
    """``{edição: (argumentos, mexe em pagamento?)}``"""
    def items(sku, qty):
        return {"lines": [{"sku": sku, "qty": qty} | ({"line_id": "L1"} if sku == BAGUETE else {})]}

    def delivery(address=ENDERECO, **extra):
        return {"fulfillment": {"type": "delivery", "delivery_address_structured": address, "delivery_fee_override_q": 0} | extra}

    note = {"notes": "Sem gergelim"}
    edits = {
        "observação": (note, False),
        "data": ({"schedule": {"date": _day(4).isoformat()}}, False),
        "troca de mesmo valor": (items(CROISSANT, 4), False),
        "valor sobe": (items(BAGUETE, 4), True),
        "valor desce": (items(BAGUETE, 2), True),
        "nada": ({}, False),
    }
    if receiving == "pickup":
        return edits | {"vira entrega": (delivery(), True), "vira entrega em dinheiro": (delivery(delivery_payment_method="cash"), True)}
    return edits | {
        "vira retirada": ({"fulfillment": {"type": "pickup"}}, True),
        "endereço": (delivery(OTHER_ADDRESS), False),
        **{f"observação e {said} na porta": (note | delivery(delivery_payment_method=said), said != agreed) for said in ("cash", "debit", "credit")},
    }


@pytest.mark.parametrize("stored", STORED)
def test_sem_leitura_do_pagamento_a_edicao_nao_o_toca(vitrine, stored):  # noqa: F811
    for sku, offset in product((BAGUETE, CROISSANT), (3, 4)):
        _plan(sku, offset, 10, vitrine)
    receiving, agreed, block = STORED[stored]
    where = {"delivery_address": "Rua A, 1", "delivery_address_structured": ENDERECO} if receiving == "delivery" else {}
    order = _encomenda("ED-NAO-SEI", qty=3, status=Order.Status.NEW, payment_data=block, fulfillment_type=receiving, **where)
    if stored == "Pix aberto":
        intent = PaymentService.create_intent(order.ref, 3600, "pix", gateway="mock", gateway_id="gw")
    else:
        intent = PaymentService.settle(order.ref, 1200, "cash", idempotency_key="nao-sei")
    order.data["payment"] = block = block | {"intent_ref": intent.ref}
    order.save(update_fields=["data"])
    before = order.data

    wrong = []
    for (edit, (changes, touches)), asks in product(_edits(receiving, agreed).items(), ASKS):
        with transaction.atomic():
            order.refresh_from_db()
            plan, refused = None, ""
            with patch.object(PaymentService, "captured_total", side_effect=RuntimeError("Payman mudo")):
                try:
                    plan = order_edit.edit(order, actor="x", **changes, **({asks: True} if asks else {})).plan
                except EditRefused as refusal:
                    refused = refusal.message
            order.refresh_from_db()
            if touches:
                ok = refused.endswith("Tente de novo em instantes.") and order.data == before
                ok &= order_composition.effective_total_q(order) == 3600 and not order.events.filter(type="order_edited").exists()
            else:
                ok = not refused and order.data["payment"] == block and plan.changed == bool(changes)
                ok &= order.data.get("order_notes") == changes.get("notes")
                ok = ok and order_edit.money_for_customer(plan) == ("O total continua R$ 36,00." if "lines" in changes else "")
                ok = ok and (plan.balance_before_q, plan.balance_after_q) == (None, None)
            if not ok:
                wrong.append((edit, asks, refused, order.data["payment"], plan and plan.customer_note))
            transaction.set_rollback(True)
    assert wrong == []


def test_o_pix_aberto_nao_e_trocado_quando_a_segunda_leitura_falha(vitrine):  # noqa: F811
    """A Concierge troca o Pix aberto lendo duas vezes: a segunda muda de "nada pago" para "não sei" e recusa."""
    _plan(BAGUETE, 3, 10, vitrine)
    order = _encomenda("ED-SEGUNDA", status=Order.Status.NEW, payment_data={"method": "pix", "amount_q": 2400})
    intent = PaymentService.create_intent(order.ref, 2400, "pix", gateway="mock", gateway_id="gw")
    before, reads = order.data, iter([0])
    refused = ""
    with patch.object(payment, "captured_balance_q", side_effect=lambda *_a, **_k: next(reads, None)):
        try:
            order_edit.edit(order, lines=[{"line_id": "L1", "sku": BAGUETE, "qty": 3}], actor="x", reissue_open_pix=True)
        except EditRefused as refusal:
            refused = refusal.code
    order.refresh_from_db()
    intent.refresh_from_db()
    assert (refused, intent.status, order.data) == ("payment_unreadable", "pending", before)
