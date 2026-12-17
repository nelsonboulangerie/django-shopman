"""A recusa de transição do Core chega ao operador em frase, sem o código interno (O1).

Alpha, 17/12/2026 (IFOOD-261205-2013): o toast do Gestor mostrou "[invalid_transition]
Transição dispatched → preparing não permitida". A fachada do backstage passava o
``str`` da exceção do Core adiante.
"""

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


def test_recusa_de_regra_do_core_tambem_vira_frase():
    order = type("Pedido", (), {"ref": "IFOOD-1", "data": {}})()
    regra = InvalidTransition(code="dispatched_requires_delivery", message="Transição para 'dispatched' requer pedido de delivery")
    with patch.object(gestor.operator_orders, "confirm_order", side_effect=regra):
        with pytest.raises(OrderError) as caught:
            gestor.confirm_order(order, actor="operator:balcao")
    assert str(caught.value) == "Só pedido de entrega sai para entrega. Atualize o pedido e siga pela ação que aparecer."
