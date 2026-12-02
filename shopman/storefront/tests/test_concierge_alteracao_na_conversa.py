"""OC-11: a fala que pede alterar o pedido já feito (Etapa III omnicanal, DEV-2026-085).

Depois do corte O7 (D-045) o turno é só o motor, e a alteração do pedido pela conversa
inteira (o ``order_amendment.handle`` lido no turno antigo) saiu com ele. Fica a leitura da
fala (``order_amendment.read``): "troca o horário", "tira um item", "troca o endereço" só
contam como alteração quando pedem uma.
"""

from __future__ import annotations

import pytest

from shopman.storefront.concierge import order_amendment


@pytest.mark.parametrize(
    ("text", "kind", "said"),
    [
        ("troca o horário do meu pedido para as 15h", order_amendment.RESCHEDULE, {"minutes": 900}),
        ("dá pra remarcar meu pedido pra amanhã?", order_amendment.RESCHEDULE, {}),
        ("tira o croissant do meu pedido", order_amendment.REMOVE_ITEM, {"item": "croissant"}),
        ("tira 1 pão francês da encomenda", order_amendment.REMOVE_ITEM, {"item": "pao frances", "qty": 1}),
        ("troca o endereço da entrega para Rua das Flores, 10, Centro", order_amendment.CHANGE_ADDRESS,
         {"address": "Rua das Flores, 10, Centro"}),
        ("quero mudar o endereço", order_amendment.CHANGE_ADDRESS, {"address": ""}),
        ("quero 2 croissant", None, {}),
        ("vou retirar amanhã às 15h", None, {}),
        ("tira o croissant", None, {}),
        ("que horas vocês abrem?", None, {}),
    ],
)
def test_the_speech_is_read_as_an_amendment_only_when_it_asks_for_one(text, kind, said):
    request = order_amendment.read(text)
    if kind is None:
        assert request is None, request
        return
    assert request is not None and request.kind == kind, request
    for key, value in said.items():
        assert getattr(request, key) == value, (key, request)
