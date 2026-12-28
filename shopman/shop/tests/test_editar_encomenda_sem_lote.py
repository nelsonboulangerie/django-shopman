"""Editar a encomenda de uma data ainda sem lote não solta a reserva dela (DEV-2026-1742).

A encomenda para data sem plano vale como demanda, e é dela que a Produção tira o que
planejar. Diminuir a quantidade soltava a demanda inteira e não registrava o que ficou;
aumentar recusava por falta de saldo o que uma encomenda nova aceitaria.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from shopman.offerman.models import Product
from shopman.orderman.models import Order

from shopman.shop.services import order_edit, stock
from shopman.shop.tests.test_order_edit import (  # noqa: F401
    BAGUETE,
    _day,
    _encomenda,
    _holds_by_sku,
    _noop_sku_validator,
    _plan,
    casa,
    vitrine,
)

pytestmark = pytest.mark.django_db


def _editar(order, qty: int):
    result = order_edit.edit(order, lines=[{"line_id": "L1", "sku": BAGUETE, "qty": qty}], actor="pos:marina")
    order.refresh_from_db()
    return result


def _aceita(order, qty: int) -> None:
    try:
        _editar(order, qty)
    except order_edit.EditRefused as exc:
        raise AssertionError(f"a encomenda nova aceitaria {qty}: {exc.message}") from exc


def _demanda(order) -> Decimal:
    return (stock.held_supply_by_sku(order).get(BAGUETE) or {}).get("demand", Decimal("0"))


def test_diminuir_mantem_a_demanda_do_que_ficou(vitrine):  # noqa: F811
    _plan(BAGUETE, 5, 1, vitrine)  # a casa produz a baguete, mas não planejou a data da encomenda
    order = _encomenda("ED-SEM-LOTE", qty=10)
    assert _demanda(order) == 10

    _editar(order, 8)

    assert _holds_by_sku(order) == {BAGUETE: Decimal("8")}, "a Produção deixa de ver a encomenda que continua de pé"
    assert _demanda(order) == 8
    assert not order.data.get("hold_gaps")


def test_aumentar_ate_o_teto_da_data_vale_como_na_encomenda_nova(vitrine, monkeypatch):  # noqa: F811
    monkeypatch.setattr(stock, "over_proposed_ceiling", lambda sku, qty, day: qty > 5)
    _plan(BAGUETE, 5, 1, vitrine)  # a casa produz a baguete, mas não planejou a data da encomenda
    order = _encomenda("ED-CRESCE", qty=10)

    _aceita(order, 12)
    assert _demanda(order) == 12

    with pytest.raises(order_edit.EditRefused) as refused:
        _editar(order, 20)
    assert refused.value.code == "insufficient_supply"
    order.refresh_from_db()
    assert _demanda(order) == 12


def test_a_liberacao_do_gerente_nao_vale_para_o_que_se_acrescenta(vitrine):  # noqa: F811
    _plan(BAGUETE, 3, 2, vitrine)
    order = _encomenda("ED-LIBERADA", qty=4)
    order.snapshot = {**order.snapshot, "data": {"preorder_over_plan": {
        "approved_by": "gerente", "lines": [{"sku": BAGUETE, "date": order.data["delivery_date"]}]}}}
    Order.objects.filter(pk=order.pk).update(snapshot=order.snapshot)
    assert stock.over_plan_approved_skus(order, stock.get_commitment_date(order)) == {BAGUETE}
    assert _demanda(order) == 2

    with pytest.raises(order_edit.EditRefused):
        _editar(order, 6)

    order.refresh_from_db()
    _editar(order, 3)
    assert _holds_by_sku(order) == {BAGUETE: Decimal("3")}
    assert _demanda(order) == 1


def test_o_preparado_na_hora_cresce_sem_lote(vitrine):  # noqa: F811
    Product.objects.filter(sku=BAGUETE).update(availability_policy="demand_ok")
    _plan(BAGUETE, 5, 1, vitrine)  # a casa produz a baguete, mas não planejou a data da encomenda
    order = _encomenda("ED-NA-HORA", qty=2)

    _aceita(order, 3)

    assert _demanda(order) == 3


def test_diminuir_com_o_produto_pausado_nao_perde_a_promessa(vitrine):  # noqa: F811
    _plan(BAGUETE, 5, 1, vitrine)
    order = _encomenda("ED-PAUSADA", qty=10)
    Product.objects.filter(sku=BAGUETE).update(is_sellable=False)

    _editar(order, 8)

    assert _demanda(order) == 8
    assert not order.data.get("hold_gaps")


def test_mudar_a_data_e_a_quantidade_juntas_vale_pela_data_nova(vitrine, monkeypatch):  # noqa: F811
    monkeypatch.setattr(stock, "over_proposed_ceiling", lambda sku, qty, day: False)
    _plan(BAGUETE, 3, 10, vitrine)
    order = _encomenda("ED-OUTRA-DATA", qty=10)

    dia = _day(4)
    try:
        order_edit.edit(
            order, lines=[{"line_id": "L1", "sku": BAGUETE, "qty": 12}],
            schedule={"date": dia.isoformat(), "slot": ""}, actor="pos:marina",
        )
    except order_edit.EditRefused as exc:
        raise AssertionError(f"a data nova aceitaria 12: {exc.message}") from exc

    order.refresh_from_db()
    assert order.data["delivery_date"] == dia.isoformat()
    assert _holds_by_sku(order) == {BAGUETE: Decimal("12")}
