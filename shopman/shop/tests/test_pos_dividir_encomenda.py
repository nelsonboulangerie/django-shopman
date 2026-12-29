"""Dividir uma encomenda numa comanda nova: a nova é outra encomenda, com o mesmo combinado.

A comanda nova nascia de balcão, sem cliente nem data, e o porteiro de modo recusava a
divisão inteira: "Mova itens apenas entre atendimentos do mesmo modo."

DEV-2026-1895.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone
from shopman.orderman.models import Session, SessionEvent

from shopman.backstage.models import POSTab
from shopman.backstage.projections.pos import build_open_tab, build_pos_tabs
from shopman.shop.services import pos
from shopman.shop.services.pos_intent import ORDER_NOTES_LIMIT, PosIntentError
from shopman.shop.tests.test_pos_sales_mode import order_payload
from shopman.shop.tests.test_pos_scheduled_order import balcao  # noqa: F401

pytestmark = pytest.mark.django_db

ITEMS = [
    {"line_id": "L1", "sku": "CR", "name": "Croissant", "qty": 2, "unit_price_q": 900},
    {"line_id": "L2", "sku": "BF", "name": "Baguette", "qty": 1, "unit_price_q": 1200},
]
ADDRESS = {"route": "Rua Sergipe", "street_number": "100", "neighborhood": "Centro", "city": "Londrina",
           "state_code": "PR", "formatted_address": "Rua Sergipe, 100 - Centro, Londrina - PR"}
DELIVERY = {"fulfillment_type": "delivery", "delivery_address": ADDRESS["formatted_address"],
            "delivery_address_structured": ADDRESS, "delivery_fee_override_q": 700}


def _order_tab(operator, **extra) -> Session:
    session = pos.open_pos_tab(channel_ref="pdv", tab_ref="55", actor="test", operator_username=operator.username)
    pos.save_pos_tab(channel_ref="pdv", actor="test", operator_username=operator.username, payload={
        **order_payload(items=ITEMS, **extra), "tab_ref": "55", "tab_session_key": session.session_key,
    })
    session.refresh_from_db()
    return session


def _split(operator, source: Session, line_ids: list[str], **extra):
    try:
        return pos.move_pos_tab_lines(
            channel_ref="pdv", from_session_key=source.session_key, to_tab_ref="55-2", line_ids=line_ids,
            actor="test", operator_username=operator.username, **extra,
        )
    except PosIntentError as refusal:
        raise AssertionError(f"a divisão foi recusada: {refusal.message}") from refusal


def _skus(session: Session) -> list[str]:
    return [item["sku"] for item in session.items if item["sku"] != "__DELIVERY_FEE__"]


def test_a_comanda_nova_e_encomenda_do_mesmo_cliente_para_o_mesmo_dia(balcao):  # noqa: F811
    operator, _shift = balcao
    day = (timezone.localdate() + timedelta(days=2)).isoformat()
    source = _order_tab(operator, delivery_date=day, delivery_time_slot="slot-15", order_notes="alergia a castanha")

    moved = _split(operator, source, ["L2"])

    source.refresh_from_db()
    assert (_skus(source), _skus(moved.target)) == (["CR"], ["BF"])
    tab = build_open_tab(moved.target)
    assert (tab["sales_mode"], tab["customer_ref"], tab["fulfillment_type"]) == ("order", "selected", "pickup")
    assert (tab["delivery_date"], tab["delivery_time_slot"]) == (day, "slot-15")
    assert tab["order_notes"] == "alergia a castanha"

    # E segue gravável: o que a tela relê é uma encomenda completa.
    pos.save_pos_tab(channel_ref="pdv", actor="test", operator_username=operator.username, payload={
        **order_payload(delivery_date=day, items=[ITEMS[1]]),
        "tab_ref": tab["tab_ref"], "tab_session_key": moved.target.session_key,
    })


def test_na_entrega_o_endereco_vai_junto_e_a_taxa_combinada_fica(balcao):  # noqa: F811
    operator, _shift = balcao
    source = _order_tab(operator, **DELIVERY)

    moved = _split(operator, source, ["L2"])

    tab = build_open_tab(moved.target)
    assert tab["fulfillment_type"] == "delivery"
    assert tab["delivery_address"] == ADDRESS["formatted_address"]
    assert tab["delivery_address_structured"]["route"] == "Rua Sergipe"
    # A exceção foi combinada para aquele pedido: a nova mostra a taxa da loja.
    assert tab["delivery_fee_override_q"] is None
    assert build_open_tab(Session.objects.get(pk=source.pk))["delivery_fee_override_q"] == 700


def test_levar_tudo_libera_a_encomenda_de_entrega_antiga(balcao):  # noqa: F811
    operator, _shift = balcao
    source = _order_tab(operator, **DELIVERY)

    moved = _split(operator, source, ["L1", "L2"], close_source_when_empty=True)

    assert _skus(moved.target) == ["CR", "BF"]
    assert moved.source_closed is True


def _board() -> dict:
    """O que o quadro mostra e o que ele guarda: comandas, números, sessões e eventos."""
    return {
        "quadro": [(tab.ref, tab.state) for tab in build_pos_tabs()],
        "numeros": list(POSTab.objects.order_by("pk").values_list("ref", "is_active")),
        "sessoes": list(Session.objects.order_by("pk").values_list("pk", "state", "data")),
        "itens": [session.items for session in Session.objects.order_by("pk")],
        "eventos": SessionEvent.objects.count(),
    }


YESTERDAY = (timezone.localdate() - timedelta(days=1)).isoformat()
SPLIT = {"to_tab_ref": "55-2", "line_ids": ["L2"]}
#: Cada motivo de recusa da divisão: o que muda na encomenda, o que se pede e o código.
REFUSALS = {
    "nenhum item escolhido": ({}, {"line_ids": []}, "no_line_ids"),
    "origem que não está aberta": ({}, {"from_session_key": "nao-existe"}, "tab_not_found"),
    "numero fora do formato": ({}, {"to_tab_ref": "55/2"}, "invalid_tab_ref"),
    "numero vazio": ({}, {"to_tab_ref": " "}, "invalid_tab_ref"),
    "numero ja aberto": ({}, {"to_tab_ref": "55"}, "tab_in_use"),
    "mesa ocupada": ({"seating_spot_ref": "M4"}, {"seating_spot_ref": "M4"}, "seating_spot_in_use"),
    "observacao que nao cabe": (
        {"order_notes": "x" * (ORDER_NOTES_LIMIT + 1)}, {"line_ids": ["L1", "L2"], "close_source_when_empty": True},
        "order_notes_too_long",
    ),
    "encomenda com a data no passado": ({"delivery_date": YESTERDAY}, {}, "order_date_required"),
    "encomenda sem cliente": ({"customer": {}, "customer_ref": ""}, {}, "order_customer_required"),
    "cliente desativado": ({"customer": {"ref": "saiu"}, "customer_ref": "saiu"}, {}, "order_customer_invalid"),
    "sem entrega nem retirada": ({"fulfillment_type": "?"}, {}, "order_fulfillment_required"),
    "item que saiu da comanda": ({}, {"line_ids": ["L9"]}, "move_failed"),
}


@pytest.mark.parametrize(("data", "asked", "code"), REFUSALS.values(), ids=REFUSALS)
def test_a_divisao_recusada_deixa_o_quadro_como_estava(balcao, data, asked, code):  # noqa: F811
    operator, _shift = balcao
    source = _order_tab(operator)
    Session.objects.filter(pk=source.pk).update(data={**source.data, **data})
    before = _board()

    with pytest.raises(PosIntentError) as refusal:
        pos.move_pos_tab_lines(**{
            "channel_ref": "pdv", "from_session_key": source.session_key, **SPLIT,
            "actor": "test", "operator_username": operator.username, **asked,
        })

    assert refusal.value.code == code
    assert _board() == before


def test_a_falha_depois_de_mover_tambem_desfaz_tudo(balcao, monkeypatch):  # noqa: F811
    operator, _shift = balcao
    source = _order_tab(operator)
    before = _board()

    def boom(**_kwargs):
        raise RuntimeError("cozinha fora do ar")

    monkeypatch.setattr(pos, "_carry_kitchen_state", boom)
    with pytest.raises(PosIntentError):
        pos.move_pos_tab_lines(channel_ref="pdv", from_session_key=source.session_key, **SPLIT,
                               actor="test", operator_username=operator.username)

    assert _board() == before


def test_dividir_no_balcao_segue_sendo_balcao(balcao):  # noqa: F811
    operator, _shift = balcao
    session = pos.open_pos_tab(channel_ref="pdv", tab_ref="55", actor="test", operator_username=operator.username)
    pos.save_pos_tab(channel_ref="pdv", actor="test", operator_username=operator.username, payload={
        "sales_mode": "counter", "items": ITEMS, "tab_ref": "55", "tab_session_key": session.session_key,
    })

    moved = _split(operator, session, ["L2"])

    tab = build_open_tab(moved.target)
    assert (tab["sales_mode"], tab["customer_ref"], tab["delivery_date"]) == ("counter", "", "")
