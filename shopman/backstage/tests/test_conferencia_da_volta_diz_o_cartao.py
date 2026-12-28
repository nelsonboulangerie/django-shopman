"""A conferência de "Entregador voltou" diz o cartão que o toque vai gravar (DEV-2026-1855).

A lista mostrava só "Maquininha Azul", e "Conferido" gravava o valor do cartão como recebido.
"""

from __future__ import annotations

import pytest

from shopman.backstage.tests.test_conclusao_espera_a_volta import (  # noqa: F401
    PAYMENTS,
    TOTAL_Q,
    _board_card,
    _courier_back,
    _on_the_road,
    _run_phases,
    _webhook,
    machine,
    operator,
)
from shopman.shop.services import operator_orders

pytestmark = pytest.mark.django_db

CARD_LINES = {
    "dinheiro": [], "dinheiro com troco": [], "pago, com maquininha": [],
    "débito": ["R$ 29,00 no débito: confira o comprovante"],
    "crédito": ["R$ 29,00 no crédito: confira o comprovante"],
    "misto": ["R$ 19,00 no débito: confira o comprovante"],
}


@pytest.mark.parametrize("payment", PAYMENTS)
def test_a_conferencia_diz_o_cartao_que_o_toque_vai_registrar(client, operator, machine, payment):  # noqa: F811
    """"Conferido" grava o cartão como recebido: a lista diz valor e forma antes, e só o que o toque grava."""
    from shopman.payman import PaymentService

    order = _on_the_road(operator, machine, PAYMENTS[payment])
    _webhook(order)
    _run_phases(order)

    lines = _board_card(client, order.ref)["courier_return_lines"]
    assert [line for line in lines if "comprovante" in line] == CARD_LINES[payment]

    # A maquininha recebida à parte não some com o valor que ainda vai ser registrado.
    if operator_orders.equipment_custody(order).pending:
        operator_orders.mark_equipment_returned(order, actor="gestor:marina")
        card = _board_card(client, order.ref)
        assert (card["courier_return_lines"] if card else []) == [line for line in lines if not line.startswith("Maquininha")]

    if CARD_LINES[payment]:
        _courier_back(client, order.ref)
        word = CARD_LINES[payment][0].split(" no ")[1].split(":")[0]
        registered = [i for i in PaymentService.get_by_order(order.ref) if i.method in {"credit", "debit"}]
        assert [(i.method, i.amount_q) for i in registered] == [
            ({"débito": "debit", "crédito": "credit"}[word], 1900 if payment == "misto" else TOTAL_Q)]
