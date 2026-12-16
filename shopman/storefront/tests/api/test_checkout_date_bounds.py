"""Bordas de data no checkout headless (`/api/v1/checkout/`).

Regressão do QA exploratório (P1): o gate autoritativo checava só ``is_open_on``
e "hoje já fechou" — data no PASSADO era commitada (pedido para ontem, 201) e
não havia teto de janela (encomenda para 2027 passava). A validação correta
morava no caminho HTMX morto, com falsa cobertura.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from django.utils import timezone

from shopman.shop.services.business_calendar import BusinessCalendarState
from shopman.storefront.tests._checkout_auth import authenticate_checkout
from shopman.storefront.tests._checkout_baseline import with_baseline
from shopman.storefront.tests.api.test_storefront_surface import _seed_surface

pytestmark = pytest.mark.django_db


def _add_item(client) -> None:
    resp = client.put(
        "/api/v1/cart/skus/PAO-FRANCES/",
        data={"qty": 2},
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content


def _checkout(client, delivery_date: str):
    return client.post(
        "/api/v1/checkout/",
        data=with_baseline(client, {
            "name": "Ana",
            "payment_method": "cash",
            "phone": "+5543999990001",
            "fulfillment_type": "pickup",
            "delivery_date": delivery_date,
            "delivery_time_slot": "08:00",
        }),
        content_type="application/json",
    )


def test_past_delivery_date_is_rejected(client):
    authenticate_checkout(client)
    _seed_surface()
    _add_item(client)

    yesterday = (timezone.localdate() - timedelta(days=1)).isoformat()
    resp = _checkout(client, yesterday)

    assert resp.status_code == 400, resp.content
    body = resp.json()
    assert body["field"] == "delivery_date"
    assert "passada" in body["detail"]


def test_delivery_date_beyond_preorder_window_is_rejected(client):
    authenticate_checkout(client)
    _seed_surface()
    _add_item(client)

    # Default max_preorder_days == 30; 60 dias à frente estoura a janela.
    far = (timezone.localdate() + timedelta(days=60)).isoformat()
    resp = _checkout(client, far)

    assert resp.status_code == 400, resp.content
    body = resp.json()
    assert body["field"] == "delivery_date"
    assert "máxima" in body["detail"]


def test_today_after_close_is_rejected(client):
    """Dia operante mas já encerrado (eixo de HORA): pedido para HOJE à noite não
    vira pedido impossível. is_open_on é cego à hora — o gate confia no
    ``after_close`` do current_business_state.
    """
    authenticate_checkout(client)
    _seed_surface()
    _add_item(client)

    today = timezone.localdate()
    tz = ZoneInfo("America/Sao_Paulo")
    after_close_state = BusinessCalendarState(
        is_open=False,
        opens_at="07:00",
        closes_at="18:00",
        message="Já encerramos hoje.",
        closure_source="after_close",
        resolved_at=datetime(today.year, today.month, today.day, 22, 0, tzinfo=tz),
    )

    with (
        patch("shopman.shop.services.business_calendar.is_open_on", return_value=True),
        patch(
            "shopman.shop.services.business_calendar.current_business_state",
            return_value=after_close_state,
        ),
    ):
        resp = _checkout(client, today.isoformat())

    assert resp.status_code == 400, resp.content
    body = resp.json()
    assert body["field"] == "delivery_date"
    assert "encerramos" in body["detail"]


def test_window_is_the_configured_one_and_the_refusal_names_it(client):
    """A janela é ``max_preorder_days`` da casa, não um número da copy.

    Regressão do beta (06/11/2026): a home dizia 7 dias e o checkout aceitou 22.
    Com a casa configurada em 7, o último dia da janela passa da guarda de
    teto e o dia seguinte é recusado com o mesmo número que a home promete.
    """
    from shopman.shop.models import Shop

    authenticate_checkout(client)
    _seed_surface()
    shop = Shop.load()
    shop.defaults = {**(shop.defaults or {}), "max_preorder_days": 7}
    shop.save()
    _add_item(client)

    beyond = timezone.localdate() + timedelta(days=8)
    resp = _checkout(client, beyond.isoformat())

    assert resp.status_code == 400, resp.content
    body = resp.json()
    assert body["field"] == "delivery_date"
    assert "até 7 dias de antecedência" in body["detail"]
    assert (timezone.localdate() + timedelta(days=7)).strftime("%d/%m/%Y") in body["detail"]
    assert "—" not in body["detail"]


def test_week_all_closed_refuses_every_date_without_promising_a_reopening(client):
    """Semana toda fechada no Admin (os sete dias ``null``) é loja fechada (DEV-2026-1275).

    Antes o Admin gravava ``{}`` e o calendário lia "sem horário": a data passava e o
    pedido nascia para um dia em que ninguém abre. A recusa diz o que fazer e não
    promete reabertura que o calendário não tem.
    """
    from shopman.shop.models import Shop

    authenticate_checkout(client)
    _seed_surface()
    shop = Shop.load()
    shop.opening_hours = dict.fromkeys(
        ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
    )
    shop.save()
    _add_item(client)

    resp = _checkout(client, (timezone.localdate() + timedelta(days=1)).isoformat())

    assert resp.status_code == 400, resp.content
    body = resp.json()
    assert body["field"] == "delivery_date"
    assert body["detail"] == "Estamos fechados nesse dia. Escolha outra data."
    assert "next_open_at" not in body
    assert "earliest_available_date" not in body
