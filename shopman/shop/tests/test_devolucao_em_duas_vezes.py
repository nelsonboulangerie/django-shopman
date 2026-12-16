"""A devolução que leva o resto do pedido fecha o pedido como devolvido (DEV-2026-1298).

Antes, "devolução total" só valia quando UMA devolução levava todas as linhas com
a quantidade cheia: 10 croissants devolvidos em 3 e depois 7 deixavam o pedido
``completed`` com tudo de volta na loja. A régua passa a ser o que ainda podia
voltar (``returned_by_line``). E a NFC-e de uma venda desfeita em pedaços leva uma
nota de estorno por devolução, nunca a nota inteira por cima das parciais.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from shopman.orderman.models import Order, OrderItem

from shopman.shop.handlers.returns import ReturnHandler, ReturnService
from shopman.shop.models import Channel
from shopman.shop.services import fiscal
from shopman.shop.tests.fiscal_document_support import authorized_note
from shopman.shop.tests.test_nota_de_estorno import ACCESS_KEY, fiscal_backend_configured  # noqa: F401

pytestmark = pytest.mark.django_db


def _ten_croissants(ref: str, data: dict | None = None) -> Order:
    Channel.objects.get_or_create(ref="pdv", defaults={"name": "PDV"})
    order = Order.objects.create(
        ref=ref, channel_ref="pdv", status=Order.Status.COMPLETED, total_q=10000,
        data={"payment": {"method": "pix"}, **(data or {})},
    )
    OrderItem.objects.create(
        order=order, line_id="L1", sku="CROIS", name="Croissant",
        qty=Decimal("10"), unit_price_q=1000, line_total_q=10000,
    )
    return order


def _return(order: Order, qty: str):
    order.refresh_from_db()
    return ReturnService.initiate_return(order, [{"line_id": "L1", "qty": qty}], reason="Cliente devolveu", actor="gestor")


def test_tres_e_depois_sete_croissants_fecham_o_pedido_como_devolvido():
    order = _ten_croissants("DUAS-1")

    first = _return(order, "3")
    order.refresh_from_db()
    assert first.return_type == "partial"
    assert order.status == Order.Status.COMPLETED  # 7 ficaram com o cliente

    rest = _return(order, "7")
    order.refresh_from_db()
    assert rest.return_type == "total"
    assert order.status == Order.Status.RETURNED
    assert [r["type"] for r in order.data["returns"]] == ["partial", "total"]


def test_a_venda_desfeita_em_pedacos_tem_uma_nota_por_devolucao(fiscal_backend_configured):  # noqa: F811
    order = _ten_croissants("DUAS-2", data={"nfce_access_key": ACCESS_KEY})
    authorized_note(order, access_key=ACCESS_KEY, authorized_at=None)

    _return(order, "3")
    order.refresh_from_db()
    ReturnHandler._open_partial_return_note(order, order.data["returns"], 0)
    _return(order, "7")
    order.refresh_from_db()
    fiscal.cancel(order)

    order.refresh_from_db()
    notes = {note["source"]: note["reason"] for note in order.data[fiscal.RETURN_NOTES_KEY]}
    assert notes == {"return:0": "partial_return", "return:1": "partial_return"}
