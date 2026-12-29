"""O que se devolve parte do que a venda cobrou pela linha, até o último centavo.

A venda arredonda (0,345 kg a R$ 89,90 = R$ 31,02) e a devolução cortava os centavos
(R$ 31,01). No Pix pelo QR sobrava 1 centavo capturado num pedido devolvido, e a
conciliação do dia abria um aviso crítico.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from shopman.orderman.models import Order, OrderItem

from shopman.backstage.projections.order_return import build_order_return
from shopman.shop.handlers.returns import ReturnService

pytestmark = pytest.mark.django_db


def _order(qty: str, line_q: int, *, returns=()) -> Order:
    order = Order.objects.create(
        ref="PESO-1", channel_ref="pdv", status="completed", total_q=line_q, data={"returns": list(returns)},
    )
    OrderItem.objects.create(
        order=order, line_id="L1", sku="QUEIJO", name="Queijo", qty=Decimal(qty),
        unit_price_q=int(line_q / Decimal(qty)), line_total_q=line_q,
    )
    return order


def _check(line_q: int, pieces: list[str]) -> None:
    """A soma das partes é o que a venda cobrou, e nenhum passo devolve mais que o resto."""
    order = _order(str(sum(map(Decimal, pieces))), line_q)
    left_q = line_q
    for qty in pieces:
        (line,) = build_order_return(order)["lines"]
        assert line.get("returnable_q") == left_q, "a prévia não diz o que o servidor devolve"
        result = ReturnService.initiate_return(order, [{"line_id": "L1", "qty": qty}], reason="defeito", actor="gestor")
        assert result.success, result.error
        assert 0 <= result.refund_total_q <= left_q, f"{qty} de {pieces} devolveu mais que o resto"
        left_q -= result.refund_total_q
        order.refresh_from_db()
    assert left_q == 0, f"as partes {pieces} deixaram {left_q} centavos de {line_q}"
    (line,) = build_order_return(order)["lines"]
    assert (line["returnable_qty"], line["returnable_q"]) == ("0", 0)


PIECES = [
    ["0.345"], ["0.115"] * 3, ["0.001", "0.344"], ["0.172", "0.173"], ["0.001"] * 9, ["1.250", "0.005", "0.745"],
    ["1", "1", "1"], ["2", "5"], ["1"] * 7, ["12"],
]


@pytest.mark.parametrize("line_q", [0, 1, 5, 687, 3101, 3102, 3400, 99999])
@pytest.mark.parametrize("pieces", PIECES, ids="+".join)
def test_a_soma_das_partes_e_o_que_a_venda_cobrou(line_q, pieces):
    _check(line_q, pieces)


def test_linha_que_cobrou_mais_que_quantidade_vezes_preco():
    _check(3400, ["3"])  # 3 croissants a R$ 11,33, cobrados R$ 34,00


def test_pedacos_que_arredondam_para_cima_nao_passam_do_cobrado():
    _check(687, ["0.05"] * 6 + ["0.044", "0.001"])


def test_registro_antigo_que_truncou_nao_oferece_o_centavo():
    """Devolvido inteiro por R$ 31,01 quando ainda se cortava: não resta quantidade, não resta valor."""
    item = {"line_id": "L1", "sku": "QUEIJO", "qty": "0.345", "refund_q": 3101}
    order = _order("0.345", 3102, returns=[{"type": "total", "refund_total_q": 3101, "items": [item]}])
    (line,) = build_order_return(order)["lines"]
    assert (line["returnable_qty"], line.get("returnable_q")) == ("0", 0)
