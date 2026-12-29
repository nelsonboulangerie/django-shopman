"""A conta dividida mora com a comanda: quem já pagou, pagou, ao sair e voltar."""

from __future__ import annotations

import pytest
from django.contrib.auth import get_user_model
from shopman.offerman.models import Product

from shopman.backstage.models import POSTab
from shopman.backstage.projections.pos import build_open_tab
from shopman.shop.models import Channel, Shop
from shopman.shop.services import pos as pos_service
from shopman.shop.services.pos_intent import PosIntentError

pytestmark = pytest.mark.django_db

UNPAID = {"owed_q": 1200, "payments": []}
SPLIT = {
    "total_q": 3600,
    "parts": [
        {"owed_q": 1200, "payments": [{"method": "cash", "amount_q": 1000}, {"method": "pix", "amount_q": 200, "pix_confirmed": True}]},
        UNPAID,
        UNPAID,
    ],
}


@pytest.fixture
def tab() -> dict:
    Shop.objects.create(name="Loja", brand_name="Loja")
    Channel.objects.create(ref="pdv", name="Balcão", is_active=True)
    POSTab.objects.create(ref="00001007", label="1007")
    get_user_model().objects.create_user(username="alice", password="x")
    Product.objects.create(sku="POS-A", name="A", base_price_q=1200, is_published=True, is_sellable=True)
    return _open()


def _open() -> dict:
    return build_open_tab(pos_service.open_pos_tab(channel_ref="pdv", tab_ref="00001007", actor="pos:alice", operator_username="alice"))


def _items(*qtys: int) -> list[dict]:
    return [{"sku": "POS-A", "name": "A", "qty": qty, "unit_price_q": 1200} for qty in qtys]


def _save(tab: dict, *, items=None, **extra) -> None:
    payload = {"items": items or _items(3), "payment_method": "cash", "tab_ref": tab["tab_ref"], "tab_session_key": tab["tab_session_key"], **extra}
    pos_service.save_pos_tab(channel_ref="pdv", payload=payload, actor="pos:alice", operator_username="alice")


def _saves(tab: dict, **extra) -> None:
    """O salvar que tem de passar: recusa aqui é o defeito, dito na falha."""
    try:
        _save(tab, **extra)
    except PosIntentError as exc:
        raise AssertionError(f"o PDV recusou a comanda: {exc.code} {exc.message}") from exc


def test_a_comanda_reaberta_devolve_as_partes_e_o_que_cada_um_pagou(tab):
    _saves(tab, split_bill=SPLIT)
    assert _open()["split_bill"] == SPLIT


def test_nao_dividir_apaga_a_divisao_e_a_tela_antiga_que_nao_fala_dela_nao_apaga(tab):
    _saves(tab, split_bill=SPLIT)
    _saves(tab)
    assert _open()["split_bill"] == SPLIT
    _saves(tab, split_bill={"total_q": 0, "parts": []})
    assert _open()["split_bill"] is None


def test_o_item_que_entra_depois_salva_a_comanda_e_guarda_quem_ja_pagou(tab):
    _saves(tab, split_bill=SPLIT, items=_items(3, 1))
    assert len(_open()["items"]) == 2
    assert _open()["split_bill"] == SPLIT


def test_levar_um_item_para_outra_comanda_nao_apaga_quem_ja_pagou(tab):
    _saves(tab, split_bill=SPLIT, items=_items(1, 2))
    pos_service.move_pos_tab_lines(
        channel_ref="pdv", from_session_key=tab["tab_session_key"], to_tab_ref="1009",
        line_ids=[_open()["items"][0]["line_id"]], actor="pos:alice", operator_username="alice",
    )
    assert _open()["split_bill"] == SPLIT


@pytest.mark.parametrize(
    ("split", "field"),
    [
        ("3", "split_bill"),
        ({"total_q": 1200, "parts": [3]}, "split_bill"),
        ({"total_q": 2400, "parts": SPLIT["parts"]}, "split_bill"),
        ({"total_q": 1200, "parts": [{"owed_q": -1200}, {"owed_q": 2400}]}, "split_bill.parts.0.owed_q"),
        ({"total_q": 1200, "parts": [{"owed_q": 1200, "payments": [{"method": "cash", "amount_q": -5}]}]}, "payment_tenders.0.amount_q"),
    ],
)
def test_partes_que_nao_somam_o_total_ou_negativas_sao_recusadas(tab, split, field):
    _saves(tab, split_bill=SPLIT)
    with pytest.raises(PosIntentError) as refused:
        _save(tab, split_bill=split)
    assert refused.value.field == field
    assert _open()["split_bill"] == SPLIT
