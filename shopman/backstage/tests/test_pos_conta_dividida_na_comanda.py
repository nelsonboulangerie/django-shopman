"""A conta dividida mora com a comanda: quem já pagou, pagou, ao sair e voltar."""

from __future__ import annotations

import json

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


def _open(ref: str = "00001007") -> dict:
    return build_open_tab(pos_service.open_pos_tab(channel_ref="pdv", tab_ref=ref, actor="pos:alice", operator_username="alice"))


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


@pytest.mark.parametrize("split", [SPLIT, {"total_q": 1200, "parts": [UNPAID, {"owed_q": 0, "payments": []}]}])
def test_a_comanda_reaberta_devolve_as_partes_e_o_que_cada_um_pagou(tab, split):
    _saves(tab, split_bill=split)
    assert _open()["split_bill"] == split


def test_nao_dividir_apaga_a_divisao_e_a_tela_antiga_que_nao_fala_dela_nao_apaga(tab):
    _saves(tab, split_bill=SPLIT)
    _saves(tab)
    assert _open()["split_bill"] == SPLIT
    _saves(tab, split_bill={})
    assert _open()["split_bill"] is None


def test_o_item_que_entra_depois_salva_a_comanda_e_guarda_quem_ja_pagou(tab):
    _saves(tab, split_bill=SPLIT, items=_items(3, 1))
    assert len(_open()["items"]) == 2
    assert _open()["split_bill"] == SPLIT


def _points(node, path=()):
    """Todo ponto do corpo, do corpo inteiro a cada valor."""
    yield path
    for key, child in node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ():
        yield from _points(child, (*path, key))


@pytest.mark.parametrize("junk", [None, "", "1200", 12.5, 1200.0, -0.5, -1, 0, True, False, [], [3], {}, {"x": 1}, "sumiu"], ids=repr)
def test_um_ponto_trocado_por_lixo_e_recusado_com_o_caminho_e_a_gravada_fica(tab, junk):
    _saves(tab, split_bill=SPLIT)
    wrong = []
    for path in _points(SPLIT):
        body = {"split_bill": json.loads(json.dumps(SPLIT))}
        *above, last = ("split_bill", *path)
        node = body
        for key in above:
            node = node[key]
        node[last] = junk
        if junk == "sumiu" and path and isinstance(last, str):
            del node[last]
        # O que continua sendo uma divisão bem formada, e por isso se salva.
        valid = (repr(junk), last) in {("{}", "split_bill"), ("[]", "payments"), ("'sumiu'", "payments"), ("True", "pix_confirmed"), ("'sumiu'", "pix_confirmed")}
        expected = "split_bill.total_q" if (repr(junk), last) == ("0", "owed_q") else ".".join(map(str, ("split_bill", *path)))
        said = ""
        try:
            _save(tab, **body)
            _save(tab, split_bill=SPLIT)
        except PosIntentError as refused:
            said = refused.field if refused.recovery else "sem saída"
        if (said != "") if valid else not f"{said}.".startswith(f"{expected}."):
            wrong.append((expected, said))
    assert wrong == []
    assert _open()["split_bill"] == SPLIT


def _move(source: dict, to: str, count: int) -> str:
    there = {"to_session_key": _open(to)["tab_session_key"]} if to.startswith("0") else {"to_tab_ref": to}
    try:
        pos_service.move_pos_tab_lines(
            channel_ref="pdv", from_session_key=source["tab_session_key"], close_source_when_empty=True, **there,
            line_ids=[line["line_id"] for line in source["items"][:count]], actor="pos:alice", operator_username="alice",
        )
    except PosIntentError as refused:
        return refused.code if refused.recovery else "sem saída"
    return ""


def test_a_comanda_inteira_leva_a_divisao_e_os_pagamentos_e_volta_com_eles(tab):
    tenders = [line for part in SPLIT["parts"] for line in part["payments"]]
    _saves(tab, split_bill=SPLIT, items=_items(1, 2), payment_method="mixed", payment_tenders=tenders)
    paid = _open()["payment_tenders"]
    assert _move(_open(), "1009", 2) == ""
    assert (_open("00001009")["split_bill"], _open("00001009")["payment_tenders"]) == (SPLIT, paid)
    assert (_open()["split_bill"], _open()["items"]) == (None, [])
    assert _move(_open("00001009"), "00001007", 2) == ""
    assert (_open()["split_bill"], _open()["payment_tenders"]) == (SPLIT, paid)


@pytest.mark.parametrize(("count", "there", "split", "said"), [
    (1, {}, SPLIT, "split_already_paid"),
    (1, {}, {"total_q": 3600, "parts": [UNPAID] * 3}, ""),
    (2, {"items": _items(1)}, SPLIT, "split_target_in_use"),
    (2, {"items": _items(1), "split_bill": SPLIT}, SPLIT, "split_target_in_use"),
])
def test_so_parte_com_alguem_pago_ou_destino_em_uso_e_recusado_e_nada_muda(tab, count, there, split, said):
    _saves(tab, split_bill=split, items=_items(1, 2))
    POSTab.objects.create(ref="00001009", label="1009")
    if there:
        _saves(_open("00001009"), **there)
    before = [(it["items"], it["split_bill"]) for it in (_open(), _open("00001009"))]
    assert _move(_open(), "00001009", count) == said
    assert _open()["split_bill"] == split
    if said:
        assert [(it["items"], it["split_bill"]) for it in (_open(), _open("00001009"))] == before
