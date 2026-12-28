"""Entregador já chamado: mudar o destino, a hora ou a cobrança na porta recusa e diz o que fazer.

A corrida leva o endereço, a hora e o valor a cobrar de quando foi chamada, e nada
do que muda depois chega ao entregador. Antes, a mudança era aceita calada: ele ia
ao endereço antigo ou cobrava o valor antigo (DEV-2026-1785).
"""

from __future__ import annotations

import pytest

from shopman.shop.services import order_composition, order_edit, reschedule
from shopman.shop.tests.test_order_edit import (  # noqa: F401  (fixtures da edição)
    BAGUETE,
    CROISSANT,
    ENDERECO,
    MANAGER,
    _captured,
    _day,
    _encomenda,
    _noop_sku_validator,
    _plan,
    casa,
    vitrine,
)

pytestmark = pytest.mark.django_db

OUTRO = {**ENDERECO, "street_number": "900", "formatted_address": "Rua Sergipe, 900 - Centro, Londrina - PR"}
CHAMADA = {"ride_ref": "R-1", "status": "A", "ride_number": 1}
CANCELADA = {"ride_ref": "R-1", "status": "C", "ride_number": 1}


def _entrega(ref, vitrine, *, corrida=None, **extra):  # noqa: F811
    _plan(BAGUETE, 3, 20, vitrine)
    _plan(CROISSANT, 3, 20, vitrine)
    order = _encomenda(
        ref, fulfillment_type="delivery", delivery_address=ENDERECO["formatted_address"],
        delivery_address_structured=ENDERECO,
        payment_data={"method": "cash", "collection": "on_delivery"}, **extra,
    )
    if corrida:
        order.data["courier"] = dict(corrida)
        order.save(update_fields=["data", "updated_at"])
    return order


def _recusa(gesto) -> str:
    try:
        gesto()
    except (order_edit.EditRefused, reschedule.RescheduleRefused) as exc:
        return exc.code
    return ""


def _outro_endereco(order):
    return order_edit.edit(
        order, actor="pos:marina",
        fulfillment={"type": "delivery", "delivery_address_structured": OUTRO, "delivery_fee_override_q": 0},
    )


def test_trocar_o_endereco_com_o_entregador_chamado_recusa_e_nada_muda(vitrine):  # noqa: F811
    order = _entrega("CR-1", vitrine, corrida=CHAMADA)

    assert _recusa(lambda: _outro_endereco(order)) == "ride_called"

    order.refresh_from_db()
    assert order.data["delivery_address_structured"] == ENDERECO


def test_chamada_ainda_na_fila_da_taon_tambem_conta(vitrine):  # noqa: F811
    from shopman.orderman.models import Directive

    from shopman.shop.directives import COURIER_DISPATCH

    order = _entrega("CR-7", vitrine, corrida={"ride_number": 1})
    Directive.objects.create(topic=COURIER_DISPATCH, payload={"order_ref": order.ref})

    assert _recusa(lambda: _outro_endereco(order)) == "ride_called"


def test_virar_retirada_com_o_entregador_chamado_recusa(vitrine):  # noqa: F811
    order = _entrega("CR-2", vitrine, corrida=CHAMADA)

    assert _recusa(lambda: order_edit.edit(order, fulfillment={"type": "pickup"}, actor="x")) == "ride_called"


def test_mudar_o_que_se_cobra_na_porta_recusa(vitrine):  # noqa: F811
    order = _entrega("CR-3", vitrine, corrida=CHAMADA)

    mais = [{"line_id": "L1", "sku": BAGUETE, "qty": 3}]
    assert _recusa(lambda: order_edit.edit(order, lines=mais, actor="x")) == "ride_called"


def test_mudar_a_forma_combinada_na_porta_recusa(vitrine):  # noqa: F811
    order = _entrega("CR-8", vitrine, corrida=CHAMADA)

    no_cartao = {"type": "delivery", "delivery_payment_method": "debit"}
    assert _recusa(lambda: order_edit.edit(order, fulfillment=no_cartao, notes="Troco não", actor="x")) == "ride_called"


def test_mudar_a_forma_de_venda_do_pdv_com_a_linha_pendente_recusa(vitrine):  # noqa: F811
    order = _entrega("CR-9", vitrine, corrida=CHAMADA)
    order.data["payment"].update(
        amount_q=2400, tenders=[{"method": "cash", "amount_q": 2400, "collection": "on_delivery", "status": "pending"}],
    )
    order.save(update_fields=["data", "updated_at"])

    no_cartao = {"type": "delivery", "delivery_payment_method": "debit"}
    assert _recusa(lambda: order_edit.edit(order, fulfillment=no_cartao, actor="x")) == "ride_called"


def test_mudar_a_forma_que_falta_com_outra_parte_ja_paga_recusa(vitrine):  # noqa: F811
    order = _entrega("CR-10", vitrine, corrida=CHAMADA)
    order.data["payment"] = {
        "method": "mixed", "collection": "on_delivery", "amount_q": 2400,
        "tenders": [
            {"method": "credit", "amount_q": 1000, "collection": "terminal", "status": "received"},
            {"method": "cash", "amount_q": 1400, "collection": "on_delivery", "status": "pending"},
        ],
    }
    order.save(update_fields=["data", "updated_at"])

    no_cartao = {"type": "delivery", "delivery_payment_method": "debit"}
    assert _recusa(lambda: order_edit.edit(order, fulfillment=no_cartao, actor="x")) == "ride_called"


def test_mudar_o_dia_com_o_entregador_chamado_recusa_e_ensina_a_saida(vitrine):  # noqa: F811
    order = _entrega("CR-4", vitrine, corrida=CHAMADA)
    _plan(BAGUETE, 4, 10, vitrine)

    assert _recusa(
        lambda: reschedule.reschedule(order, date=_day(4), slot="slot-09", actor="x")
    ) == "ride_called"
    assert "Cancelar corrida" in reschedule.state_refusal(order)
    # A corrida pode ter custo: quem cancela é a pessoa, nunca a mudança.
    order.refresh_from_db()
    assert order.data["courier"] == CHAMADA


def test_corrida_cancelada_volta_a_deixar_mudar(vitrine):  # noqa: F811
    order = _entrega("CR-5", vitrine, corrida=CANCELADA)

    assert _recusa(lambda: _outro_endereco(order)) == ""

    order.refresh_from_db()
    assert order.data["delivery_address_structured"] == OUTRO


def test_o_que_nao_chega_ao_entregador_continua_mudando(vitrine):  # noqa: F811
    order = _entrega("CR-6", vitrine, corrida=CHAMADA)
    _captured(order, 2400, "cash")

    assert _recusa(lambda: order_edit.edit(order, notes="Sem sacola", actor="x")) == ""
    # Já pago, com um pão a menos: a devolução é no balcão, e na porta segue sem cobrança.
    menos = [{"line_id": "L1", "sku": BAGUETE, "qty": 1}]
    assert _recusa(lambda: order_edit.edit(order, lines=menos, actor="x", approved_by=MANAGER)) == ""

    order.refresh_from_db()
    assert order.data["order_notes"] == "Sem sacola"
    assert order_composition.effective_total_q(order) == 1200
