"""Pedido grande não promete hora: "Sem horário marcado" (dono, 29/12/2026, DEV-2026-2042).

"geralmente falamos "sem horario", ou seja, avisamos assim que ficar pronto (dentro do
expediente, claro)". Grande é o que passa da sugestão do dia num dia ainda sem plano, dentro
do limite aprovado do item. Aqui: Croissant com sugestão de 40 e limite de 85.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.core.cache import cache
from django.test import Client
from django.utils import timezone
from shopman.craftsman.models import ProductionMode, Recipe
from shopman.offerman.models import Listing, ListingItem, Product
from shopman.orderman.models import Order
from shopman.stockman import stock
from shopman.stockman.models import Position, PositionKind

from shopman.backstage.projections.pos import build_pos_schedule
from shopman.shop.models import Channel, Shop
from shopman.shop.tests.test_teto_proposto_dia_sem_plano import _prometer, _sugestao
from shopman.storefront.tests._checkout_baseline import with_baseline
from shopman.storefront.tests._pickup_slots import PICKUP_SLOTS
from shopman.storefront.tests._pickup_today import EVERY_DAY

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("service_hours_clock")]

PHONE = "+5543999990003"
ABERTA = "no-set-time"
TURNOS = ["slot-09", "slot-12", "slot-15"]


def _dia() -> date:
    return timezone.localdate() + timedelta(days=3)


@pytest.fixture
def cliente(monkeypatch):
    from shopman.guestman.models import Customer

    from shopman.storefront.tests.security.conftest import login_as_customer

    cache.clear()
    Shop.objects.create(
        name="Casa", brand_name="Casa", short_name="Casa", phone="554333231997",
        opening_hours={day: {"open": "07:00", "close": "17:00"} for day in EVERY_DAY},
        defaults={"pickup_slots": PICKUP_SLOTS},
    )
    for ref in ("web", "pdv"):
        Channel.objects.create(ref=ref, name=ref, is_active=True, config={})
    product = Product.objects.create(
        sku="CR", name="Croissant", base_price_q=900, is_published=True, is_sellable=True, shelf_life_days=0,
    )
    ListingItem.objects.create(
        listing=Listing.objects.create(ref="web", name="Web", is_active=True), product=product, price_q=900,
    )
    Recipe.objects.create(
        ref="ficha-cr", name="CR", output_sku="CR", batch_size=Decimal("1"), is_active=True,
        production_mode=ProductionMode.BATCH, meta={"capacity_per_day": 85, "daily_limit": {"limit": 85}},
    )
    position = Position.objects.create(ref="loja", name="Loja", kind=PositionKind.PHYSICAL, is_saleable=True)
    stock.receive(quantity=Decimal("5"), sku="CR", position=position, reason="vitrine de hoje")
    _sugestao(monkeypatch, {"CR": 40})
    client = Client()
    login_as_customer(client, Customer.objects.create(ref="CUST-ANA", first_name="Ana", phone=PHONE))
    yield client
    cache.clear()


def _na_sacola(client, qty: int) -> dict:
    """A sacola com ``qty`` para o dia, e o checkout que a cliente lê."""
    resp = client.put(
        "/api/v1/cart/skus/CR/", data=json.dumps({"qty": qty, "date": _dia().isoformat()}),
        content_type="application/json",
    )
    assert resp.status_code in (200, 201), resp.content[:400]
    return client.get(f"/api/v1/storefront/checkout/?delivery_date={_dia().isoformat()}").json()["checkout"]


def _enviar(client, slot: str):
    payload = with_baseline(client, {
        "name": "Ana", "phone": PHONE, "fulfillment_type": "pickup", "payment_method": "cash",
        "delivery_date": _dia().isoformat(), "delivery_time_slot": slot,
    })
    return client.post("/api/v1/checkout/", data=payload, content_type="application/json")


def test_pedido_grande_ve_so_a_linha_sem_horario_ja_escolhida(cliente):
    checkout = _na_sacola(cliente, 60)

    assert [slot["ref"] for slot in checkout["pickup_slots"]] == [ABERTA]
    assert [slot["ref"] for slot in checkout["delivery_windows"]] == [ABERTA]
    [retirada], [entrega] = checkout["pickup_slots"], checkout["delivery_windows"]
    assert (retirada["label"], retirada["enabled"], retirada["starts_at"]) == ("Sem horário marcado", True, "")
    assert not retirada["is_earliest"], "não é o mais cedo: é sem hora"
    assert "avisamos assim que estiver disponível para retirada, até as 17h" in retirada["reason"]
    assert "avisamos assim que sair para entrega, até as 17h" in entrega["reason"]
    assert checkout["earliest_slot_ref"] == checkout["earliest_delivery_window_ref"] == ABERTA


def test_pedido_grande_vai_sem_horario_e_a_aba_antiga_e_recusada(cliente):
    _na_sacola(cliente, 60)

    com_hora = _enviar(cliente, "slot-12")
    sem_hora = _enviar(cliente, ABERTA)

    assert com_hora.status_code == 400
    assert com_hora.json()["field"] == "delivery_time_slot"
    assert sem_hora.status_code == 201, sem_hora.content[:600]
    order = Order.objects.get()
    assert order.data["delivery_time_slot"] == ABERTA
    pedido = cliente.get(f"/api/v1/tracking/{order.ref}/")
    assert "Sem horário marcado" in pedido.content.decode()


def test_o_que_cabe_na_sugestao_segue_com_os_horarios_e_nao_ve_a_linha(cliente):
    checkout = _na_sacola(cliente, 40)

    assert [slot["ref"] for slot in checkout["pickup_slots"]] == TURNOS
    assert _enviar(cliente, ABERTA).status_code == 400
    assert _enviar(cliente, "slot-12").status_code == 201


def test_o_ja_prometido_conta_na_sugestao(cliente):
    _prometer("CR", 25, _dia())

    assert [slot["ref"] for slot in _na_sacola(cliente, 15)["pickup_slots"]] == TURNOS
    assert [slot["ref"] for slot in _na_sacola(cliente, 16)["pickup_slots"]] == [ABERTA]


def test_dia_planejado_e_item_sem_amostra_seguem_com_os_horarios(cliente, monkeypatch):
    _sugestao(monkeypatch, {"CR": 40}, sample_size=0)
    assert [slot["ref"] for slot in _na_sacola(cliente, 60)["pickup_slots"]] == TURNOS

    cache.clear()
    _sugestao(monkeypatch, {"CR": 40})
    stock.plan(
        quantity=Decimal("80"), product=Product.objects.get(sku="CR"), target_date=_dia(),
        position=Position.objects.get(ref="loja"), reason="lote planejado",
    )
    assert [slot["ref"] for slot in _na_sacola(cliente, 60)["pickup_slots"]] == TURNOS


def test_o_pdv_tem_a_linha_em_outro_dia_e_nao_hoje(cliente):
    outro_dia = build_pos_schedule(delivery_date=_dia().isoformat(), skus=["CR"])
    hoje = build_pos_schedule(skus=["CR"])

    assert [w["ref"] for w in outro_dia["windows"]] == [*TURNOS, ABERTA]
    assert outro_dia["earliest_window_ref"] == "slot-09"
    assert ABERTA not in [w["ref"] for w in hoje["windows"]]
