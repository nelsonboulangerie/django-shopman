"""A recusa de transição chega ao operador em frase, sem o código interno (O1). Alpha, 17/12/2026: o toast
do Gestor mostrou "[invalid_transition] Transição dispatched → preparing não permitida"."""

from unittest.mock import patch

import pytest
from shopman.orderman.exceptions import InvalidTransition

from shopman.backstage.services import orders as gestor
from shopman.backstage.services.exceptions import OrderError

_PARA_TRAS = InvalidTransition(
    code="invalid_transition", message="Transição dispatched → preparing não permitida",
    context={"current_status": "dispatched", "requested_status": "preparing", "allowed_transitions": ["delivered"]},
)


@pytest.mark.parametrize(("gesto", "chamada"), [
    ("advance_order", lambda order: gestor.advance_order(order, actor="operator:balcao")),
    ("confirm_order", lambda order: gestor.confirm_order(order, actor="operator:balcao")),
])
def test_recusa_de_transicao_diz_o_estado_e_o_que_fazer(gesto, chamada):
    order = type("Pedido", (), {"ref": "IFOOD-1", "data": {}})()
    with (
        patch.object(gestor.operator_orders, gesto, side_effect=_PARA_TRAS),
        patch("shopman.backstage.projections.order_queue.batch_wait_refusal", return_value=""),
    ):
        with pytest.raises(OrderError) as caught:
            chamada(order)
    frase = str(caught.value)
    assert "invalid_transition" not in frase and "→" not in frase and "dispatched" not in frase
    assert frase == 'Esta ação não vale mais: o pedido já está "Saiu para entrega". Atualize o pedido e siga pela ação que aparecer.'


@pytest.mark.parametrize(("code", "message", "frase"), [
    ("dispatched_requires_delivery", "Transição para 'dispatched' requer pedido de delivery", "Só pedido de entrega sai para entrega."),
    ("terminal_status", "Order is already terminal", "Esta ação não vale para este pedido agora."),
])
def test_recusa_de_regra_do_core_tambem_vira_frase(code, message, frase):
    order = type("Pedido", (), {"ref": "IFOOD-1", "data": {}})()
    with patch.object(gestor.operator_orders, "confirm_order", side_effect=InvalidTransition(code=code, message=message)):
        with pytest.raises(OrderError) as caught:
            gestor.confirm_order(order, actor="operator:balcao")
    assert str(caught.value) == f"{frase} Atualize o pedido e siga pela ação que aparecer."


def test_recusa_do_orquestrador_segue_com_a_frase_e_a_saida_dela():
    order = type("Pedido", (), {"ref": "IFOOD-1", "data": {}})()
    frase = "Pagamento ainda não confirmado. Aceite o pedido quando o dinheiro entrar."
    with patch.object(gestor.operator_orders, "confirm_order", side_effect=InvalidTransition(code="payment_not_captured", message=frase)):
        with pytest.raises(OrderError) as caught:
            gestor.confirm_order(order, actor="operator:balcao")
    assert str(caught.value) == frase
