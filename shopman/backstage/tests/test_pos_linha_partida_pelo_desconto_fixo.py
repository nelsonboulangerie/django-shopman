"""PDV: o desconto fixo parte a linha e a comanda fecha exato (#3327).

A loja já parte a linha quando o rateio do desconto de valor fixo deixa centavo
que nenhuma unidade comporta (#3240). No PDV a linha não partia, e o desconto de
R$ 5,00 sobre 3 Croissants de R$ 10,00 fechava com R$ 5,01. Agora a comanda
parte a linha como a loja, e a revisão, o save e o disparo da cozinha tratam a
origem e a parte como uma linha só.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone
from shopman.orderman.models import Order, Session

from shopman.backstage.models import KDSInstance, KDSTicket
from shopman.backstage.projections.pos import build_open_tab
from shopman.backstage.tests.test_pos_pagamento_uma_ida import balcao  # noqa: F401
from shopman.shop.models import Promotion
from shopman.shop.services import pos as pos_service
from shopman.shop.services.pos_intent import POS_SALE_INTENT_VERSION

pytestmark = pytest.mark.django_db

FIXO_Q = 500


@pytest.fixture
def linha_de_1300(balcao):  # noqa: F811
    """O P00 do balcão a R$ 13,00: 3 unidades dão R$ 39,00 e o cupom de R$ 5,00
    não cabe por unidade (R$ 1,666...), que é a cena da issue."""
    from shopman.offerman.models import ListingItem, Product

    Product.objects.filter(sku="P00").update(base_price_q=1300)
    ListingItem.objects.filter(product__sku="P00").update(price_q=1300)
    return balcao


def _promo_fixa() -> None:
    now = timezone.now()
    Promotion.objects.create(
        ref="cinco-reais",
        name="Cinco reais",
        type=Promotion.FIXED,
        value=FIXO_Q,
        is_active=True,
        valid_from=now - timedelta(days=1),
        valid_until=now + timedelta(days=1),
    )


def _body(session, *, qty: int = 3, request_id: str = "salvar", shift=None, expected_total_q: int | None = None) -> dict:
    body = {
        "intent_version": POS_SALE_INTENT_VERSION,
        "tab_ref": "77",
        "tab_session_key": session.session_key,
        "expected_revision": build_open_tab(session)["revision"],
        "items": [{"line_id": "L00", "sku": "P00", "name": "Croissant", "qty": qty}],
        "fulfillment_type": "pickup",
        "payment_method": "cash",
        "payment_collection": "terminal",
        "client_request_id": request_id,
    }
    if shift is not None:
        body["cash_shift_id"] = shift.pk
    if expected_total_q is not None:
        body["expected_total_q"] = expected_total_q
        body["tendered_q"] = expected_total_q
    return body


def _save(balcao, *, qty: int = 3, request_id: str = "salvar"):  # noqa: F811
    session = Session.objects.get(pk=balcao["session"].pk)
    pos_service.save_pos_tab(
        channel_ref="pdv",
        payload=_body(session, qty=qty, request_id=request_id),
        actor="test",
        operator_username="marina",
    )
    return Session.objects.get(pk=session.pk)


def _linhas(session) -> list[tuple]:
    return [(int(i["qty"]), int(i["unit_price_q"]), int(i["line_total_q"])) for i in session.items]


def _fired_qty(session_key: str) -> int:
    return sum(
        item["qty"]
        for ticket in KDSTicket.objects.filter(session_key=session_key)
        for item in ticket.items
    )


def test_a_comanda_do_pdv_parte_a_linha_e_fecha_em_34_reais(linha_de_1300):  # noqa: F811
    _promo_fixa()
    session = _save(linha_de_1300)

    assert _linhas(session) == [(2, 1133, 2266), (1, 1134, 1134)]
    assert session.pricing["total_q"] == 3400
    assert session.pricing["discount"]["total_discount_q"] == 500

    comanda = build_open_tab(session)
    assert [(item["qty"], item["line_total_q"], item["priced_qty"]) for item in comanda["items"]] == [
        (3, 3400, 3)
    ]

    review = pos_service.review_sale(
        channel_ref="pdv",
        payload=_body(session, request_id="revisar"),
        operator_username="marina",
    )
    assert review.total_q == 3400

    result = pos_service.close_sale(
        channel_ref="pdv",
        payload=_body(
            session,
            request_id="fechar",
            shift=linha_de_1300["shift"],
            expected_total_q=review.total_q,
        ),
        actor="test",
        operator_username="marina",
    )

    assert Order.objects.get(ref=result.order_ref).total_q == 3400


def test_o_disparo_da_cozinha_nao_repete_a_unidade_da_parte(linha_de_1300):  # noqa: F811
    KDSInstance.objects.create(ref="cozinha", name="Cozinha", type="picking")
    _promo_fixa()
    session = _save(linha_de_1300)
    assert len(session.items) == 2  # a linha partiu: 2 + 1

    pos_service.fire_pos_tab(
        channel_ref="pdv",
        session_key=session.session_key,
        actor="test",
        operator_username="marina",
    )
    assert _fired_qty(session.session_key) == 3

    # O operador salva de novo: a parte nasce de novo, e o disparo não manda mais um.
    session = _save(linha_de_1300, request_id="salvar-2")
    pos_service.fire_pos_tab(
        channel_ref="pdv",
        session_key=session.session_key,
        actor="test",
        operator_username="marina",
    )

    # Consulta nova depois do segundo disparo: um QuerySet já avaliado devolveria
    # o cache da primeira soma e esconderia o ticket extra.
    assert _fired_qty(session.session_key) == 3


def test_a_venda_sem_comanda_tambem_revisa_o_desconto_exato(linha_de_1300):  # noqa: F811
    _promo_fixa()

    review = pos_service.review_sale(
        channel_ref="pdv",
        payload={
            "intent_version": POS_SALE_INTENT_VERSION,
            "items": [{"line_id": "L00", "sku": "P00", "name": "Croissant", "qty": 3}],
            "fulfillment_type": "pickup",
            "payment_method": "cash",
            "payment_collection": "terminal",
            "client_request_id": "revisar-sem-comanda",
        },
        operator_username="marina",
    )

    assert review.total_q == 3400
