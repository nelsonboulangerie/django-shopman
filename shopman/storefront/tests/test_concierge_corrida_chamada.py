"""Na conversa, com o entregador já chamado: a Nice diz isso e chama a equipe (DEV-2026-1785).

Nunca a frase do operador ("Cancelar corrida" é um botão do Gestor), nem a oferta
de um pedido novo para acrescentar um item.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from shopman.storefront.concierge import order_addition, order_amendment
from shopman.storefront.tests.test_concierge_engine import SKU, conversation, ctx, customer, surface  # noqa: F401
from shopman.storefront.tests.test_concierge_order_addition import _order

pytestmark = pytest.mark.django_db

ENDERECO = {
    "formatted_address": "Rua Sergipe, 100 - Centro, Londrina - PR", "route": "Rua Sergipe",
    "street_number": "100", "neighborhood": "Centro", "city": "Londrina", "state_code": "PR",
    "postal_code": "86010-000",
}


def _com_entregador(ref, customer, offset):  # noqa: F811
    return _order(
        ref, customer.ref, offset=offset, fulfillment_type="delivery",
        delivery_address=ENDERECO["formatted_address"], delivery_address_structured=ENDERECO,
        payment={"method": "cash", "collection": "on_delivery"},
        courier={"ride_ref": "R-1", "status": "A", "ride_number": 1},
    )


def test_remarcar_diz_que_o_entregador_foi_chamado_e_chama_a_equipe(ctx, customer):  # noqa: F811
    order = _com_entregador("NB-RIDE-1", customer, 3)

    _, stop = order_amendment.draft(
        SimpleNamespace(pk=1), order, order_amendment.Request(kind=order_amendment.RESCHEDULE))

    assert stop.lead.startswith("O entregador do pedido NB-RIDE-1 já foi chamado.")
    assert stop.team is True


@pytest.mark.parametrize("offset", [0, 3])
def test_acrescentar_item_diz_que_o_entregador_foi_chamado_e_chama_a_equipe(ctx, customer, offset):  # noqa: F811
    order = _com_entregador(f"NB-RIDE-A{offset}", customer, offset)

    out = order_addition.propose(ctx.conversation, order_ref=order.ref, additions=[{"sku": SKU, "qty": 1}])

    assert "O entregador do pedido" in out.text
    assert out.handoff is True and "entregador" in out.handoff_reason
