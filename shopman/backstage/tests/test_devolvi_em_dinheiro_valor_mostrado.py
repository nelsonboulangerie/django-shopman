"""O "Devolvi em dinheiro" e o "Estornei na maquininha" gravam o valor que a tela mostrou, ou nada.

A recusa diz os fatos do livro e nunca deduz quem fez. A corrida mora em ``test_devolvi_em_dinheiro_concorrente.py``.
"""

from __future__ import annotations

import re
from uuid import uuid4

import pytest
from django.urls import reverse
from shopman.cashman import services as cash
from shopman.cashman.models import Entry, Terminal
from shopman.payman.models import PaymentTransaction

from shopman.backstage.tests.pos_test_runtime import bind_station
from shopman.backstage.tests.test_api_order_edit import MANAGER_PIN, _order, manager, operator, shop  # noqa: F401
from shopman.backstage.tests.test_estorno_na_maquininha_valor_mostrado import _editar

pytestmark = pytest.mark.django_db

GESTOS = {
    "cash": ("cash_refund", "devolver", "Última devolução registrada", "entregou o dinheiro"),
    "credit": ("card_machine_refund", "estornar na maquininha", "Último estorno registrado", "fez o estorno na maquininha"),
}
# Entre a tela (R$ 15 a devolver) e o toque: a quantidade nova da encomenda, ou outra devolução; e o devido de agora.
MUDANCAS = {
    "devolvido por outro dispositivo": (["devolve"], 0),
    "total baixou": ([1], 3000),
    "total voltou": ([3], 0),
    "devolvido antes, e o total voltou": (["devolve", 1, 2], 0),
}


def _no_livro(order) -> tuple[int, int]:
    payman = PaymentTransaction.objects.filter(intent__order_ref=order.ref, type="refund")
    gaveta = Entry.objects.filter(kind=Entry.Kind.REFUND, order_ref=order.ref)
    return sum(payman.values_list("amount_q", flat=True)), -sum(gaveta.values_list("amount_q", flat=True))


def _recusa(client, operator, manager, meio, mudanca, pedidos=1):  # noqa: F811
    gesto, verbo, ultima, ja_fez = GESTOS[meio]
    passos, devido_q = MUDANCAS[mudanca]
    cash.open_shift(operator=operator, float_q=20000)
    client.force_login(operator)
    bind_station(client, Terminal.default().ref)

    def toca(order, **valor):
        rota = reverse(f"api-backstage-pos-{gesto.replace('_', '-')}", args=[order.ref])
        corpo = {"client_request_id": str(uuid4()), "manager_approval": {"username": manager.username, "pin": MANAGER_PIN}}
        return client.post(rota, data=corpo | valor, content_type="application/json")

    for order in [_order(f"VM-{n}", qty=3, method=meio, paid=True) for n in range(pedidos)]:  # R$ 45
        for passo in [2, *passos]:
            if passo == "devolve":
                assert toca(order, amount_q=1500).status_code == 200
            else:
                _editar(client, operator, manager, order, qty=passo)
        antes, sem_valor, response = _no_livro(order), toca(order), toca(order, amount_q=1500)
        assert _no_livro(order) == antes, "o sistema gravou um valor diferente do que a tela mostrou"
        assert (sem_valor.status_code, response.status_code) == (422, 409), response.json()
        erros = [sem_valor.json().get("error", {}), response.json().get("error", {})]
        assert [erro.get("code") for erro in erros] == [f"{gesto}_amount_required", f"{gesto}_changed"]
        assert meio != "cash" or erros[1].get("context") == {"due_q": devido_q}
        registrada = rf" {ultima}: R\$ 15,00, \d\d/\d\d às \d+h(\d\d)?\." if antes[0] else ""
        frase = (
            rf"Nada foi registrado agora\. O valor a {verbo} deste pedido mudou: era R\$ 15,00, agora é "
            rf"R\$ {devido_q // 100},00\.{registrada} Se você já {ja_fez}, pare e chame o gerente\."
        )
        assert re.fullmatch(frase, response.json()["detail"]), response.json()["detail"]
        if devido_q:
            assert toca(order, amount_q=devido_q).status_code == 200 and _no_livro(order)[0] == devido_q


@pytest.mark.parametrize("pedidos", [1, 2])
@pytest.mark.parametrize("mudanca", list(MUDANCAS)[:3])
@pytest.mark.parametrize("meio", list(GESTOS))
def test_o_valor_mudou_depois_da_tela_recusa_com_os_fatos_do_livro(client, operator, manager, meio, mudanca, pedidos):  # noqa: F811
    _recusa(client, operator, manager, meio, mudanca, pedidos)


@pytest.mark.parametrize("meio", list(GESTOS))
def test_uma_devolucao_antiga_nao_prova_que_a_nova_foi_paga(client, operator, manager, meio):  # noqa: F811
    _recusa(client, operator, manager, meio, "devolvido antes, e o total voltou")
