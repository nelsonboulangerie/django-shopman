"""Sair da comanda com desconto na venda e voltar não muda o que ela cobra (#6117).

A gravação embute o desconto da venda no preço de cada linha. Reaberta, a comanda
devolvia o preço já descontado: ou o desconto não voltava ao campo, e a gravação
seguinte cobrava cheio, ou voltava e descontava duas vezes. O que a tela relê tem de
bastar para gravar de novo a mesma venda.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone

from shopman.backstage.projections.pos import build_open_tab
from shopman.backstage.tests.test_pos_card_da_comanda_desconto_manual import (  # noqa: F401 (fixture)
    CLOSE_URL,
    OPERADOR,
    SAVE_URL,
    _post,
    balcao,
)
from shopman.shop.models import Coupon, Promotion
from shopman.shop.services import pos as pos_service
from shopman.shop.services.pos_intent import POS_SALE_INTENT_VERSION

pytestmark = pytest.mark.django_db

DEZ_POR_CENTO = {"type": "percent", "value": 10, "reason": "cortesia"}
DOIS_REAIS = {"type": "fixed", "value": 2, "reason": "avaria"}

#: (promoção no ar, desconto do pão, desconto da venda, cupom)
CASOS = {
    "percentual": ("", None, DEZ_POR_CENTO, ""),
    "em reais": ("", None, DOIS_REAIS, ""),
    "com desconto na linha": ("", DEZ_POR_CENTO, DOIS_REAIS, ""),
    "com promoção automática": ("promoção", None, DEZ_POR_CENTO, ""),
    "com linha que a promoção vence": ("promoção", {**DOIS_REAIS, "value": 0.5}, DEZ_POR_CENTO, ""),
    "com cupom": ("cupom", None, DEZ_POR_CENTO, "NELSON5"),
    "só o cupom": ("cupom", None, None, "NELSON5"),
    "sem desconto": ("", None, None, ""),
}


def _promotion(kind: str) -> None:
    if not kind:
        return
    now = timezone.now()
    promotion = Promotion.objects.create(
        ref="quinze", name="Quinze por cento", type=Promotion.PERCENT, value=15, is_active=True,
        valid_from=now - timedelta(days=1), valid_until=now + timedelta(days=1),
    )
    if kind == "cupom":
        Coupon.objects.create(code="NELSON5", promotion=promotion, max_uses=0, is_active=True)


def _body(tab: dict, items: list[dict], *, sale_discount: dict | None, coupon: str) -> dict:
    return {
        "intent_version": POS_SALE_INTENT_VERSION, "tab_ref": "45", "tab_session_key": tab["session_key"],
        "expected_revision": tab["revision"], "items": items, "fulfillment_type": "pickup",
        "payment_method": "cash", "payment_collection": "terminal", "client_request_id": "volta-6117",
        **({"manual_discount": sale_discount} if sale_discount else {}), **({"coupon_code": coupon} if coupon else {}),
    }


def _reopened(session) -> tuple[dict, dict]:
    """A comanda como a tela a relê, e o corpo que ela grava a partir disso."""
    session.refresh_from_db()
    tab = build_open_tab(session)
    items = [
        {"line_id": line["line_id"], "sku": line["sku"], "name": line["name"], "qty": line["qty"],
         "unit_price_q": line["price_q"], **({"discount": line["discount"]} if line["discount"] else {})}
        for line in tab["items"]
    ]
    sale_discount = {"type": tab["discount_type"], "value": tab["discount_value"], "reason": tab["discount_reason"]}
    return tab, _body(tab, items, sale_discount=sale_discount if tab["discount_value"] else None, coupon=tab["coupon_code"])


def _save(client, body: dict) -> int:
    saved = _post(client, f"{SAVE_URL}?review=1", body)
    assert saved.status_code == 200, saved.content
    return saved.json()["review"]["total_q"]


@pytest.mark.parametrize("caso", CASOS)
def test_reabrir_e_gravar_de_novo_cobra_o_mesmo(balcao, caso):  # noqa: F811
    promotion, line_discount, sale_discount, coupon = CASOS[caso]
    _promotion(promotion)
    client = balcao["client"]
    session = pos_service.open_pos_tab(channel_ref="pdv", tab_ref="45", actor="test", operator_username=OPERADOR)
    bread = {"line_id": "L1", "sku": "PAO-3245", "name": "Pão", "qty": 3, "unit_price_q": 1000}
    if line_discount:
        bread["discount"] = line_discount
    coffee = {"line_id": "L2", "sku": "CAFE-3245", "name": "Café", "qty": 1, "unit_price_q": 750}
    total_q = _save(client, _body(build_open_tab(session), [bread, coffee], sale_discount=sale_discount, coupon=coupon))
    assert (total_q < 3750) is (caso != "sem desconto"), "o desconto não entrou: o caso não prova nada"

    for _visit in range(2):
        tab, body = _reopened(session)
        # O preço de cada linha é o de antes do desconto da venda, e as linhas somam o subtotal dele.
        assert (tab["discount_value"] != "") is bool(sale_discount)
        assert sum(line["price_q"] * line["qty"] for line in tab["items"]) >= total_q
        assert _save(client, body) == total_q

    _tab, body = _reopened(session)
    closed = _post(client, CLOSE_URL, {**body, "expected_total_q": total_q, "tendered_q": total_q})
    assert closed.status_code == 200, closed.content


def test_a_linha_volta_com_o_preco_de_antes_do_desconto_da_venda(balcao):  # noqa: F811
    session = pos_service.open_pos_tab(channel_ref="pdv", tab_ref="45", actor="test", operator_username=OPERADOR)
    bread = {"line_id": "L1", "sku": "PAO-3245", "name": "Pão", "qty": 3, "unit_price_q": 1000}
    _save(balcao["client"], _body(build_open_tab(session), [bread], sale_discount=DEZ_POR_CENTO, coupon=""))

    tab, _body_again = _reopened(session)

    (line,) = tab["items"]
    assert (line["price_q"], line["charged_price_q"]) == (1000, 900)
    assert (tab["discount_type"], float(tab["discount_value"]), tab["discount_reason"]) == ("percent", 10.0, "cortesia")
