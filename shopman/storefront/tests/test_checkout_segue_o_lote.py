"""O checkout e o PDV não oferecem horário antes da promessa da ficha (#5417, resto da DEV-2026-1363).

Desde a DEV-2026-1363 a ficha e a sacola dizem "Disponível a partir das 14h30"
às 13h, com o lote do Pain au Chocolat só planejado e o ritmo medido de 90 min.
O checkout (``fulfillment_window.annotate`` → ``ready_times_for``) e o
agendamento do PDV cortavam só pela hora declarada (9h): ofereciam 13h30. O
cliente lia duas horas diferentes para o mesmo item.

A regra do dono: o horário oferecido hoje nunca começa antes da promessa do item
que fica pronto mais tarde, lida da mesma fonte (``ready_promise``). Sem
previsão, só a hora declarada que ainda não chegou segura; vencida, não há trava
extra.
"""

from __future__ import annotations

import json
from datetime import datetime

import pytest

from shopman.storefront.tests.test_promessa_segue_o_lote import (  # noqa: F401 (fixture)
    SKU,
    SP,
    TREZE,
    _frozen,
    _iniciar,
    _planejar,
    _ritmo_medido,
    ficha,
)

pytestmark = pytest.mark.django_db


def _primeiro(slots: list[dict]) -> dict:
    return next(slot for slot in slots if slot["enabled"])


def _promessa_da_ficha(client) -> str:
    """O ``ready_at`` da promessa da ficha: a hora ("HH:MM") do primeiro horário que ela promete."""
    promise = client.get(f"/api/v1/storefront/products/{SKU}/").json()["product"]["promise"]
    assert promise["text"] == "Disponível a partir das 14h30", promise
    return promise["ready_at"]


@pytest.mark.channels("web")
def test_as_13h_o_checkout_nao_oferece_horario_antes_da_promessa_da_ficha(ficha):  # noqa: F811 (fixture)
    """Lote planejado às 13h, ritmo de 90 min: a ficha diz 14h30 e o primeiro horário do checkout também."""
    from django.test import Client

    _ritmo_medido(ficha)
    with _frozen(TREZE):
        _planejar(ficha)
        client = Client()
        resp = client.put(f"/api/v1/cart/skus/{SKU}/", data=json.dumps({"qty": 1}), content_type="application/json")
        assert resp.status_code in (200, 201), resp.content[:400]
        promessa = _promessa_da_ficha(client)
        checkout = client.get("/api/v1/storefront/checkout/").json()["checkout"]

    primeiro = _primeiro(checkout["pickup_slots"])
    assert primeiro["starts_at"] >= promessa, (primeiro, promessa)
    assert checkout["earliest_slot_ref"] == primeiro["ref"]
    antes = [slot for slot in checkout["pickup_slots"] if slot["starts_at"] < promessa]
    assert antes and all(not slot["enabled"] for slot in antes)
    assert antes[-1]["reason"] == "Pain au Chocolat disponível a partir das 14h30."


@pytest.mark.channels("web")
def test_as_13h_o_agendamento_do_pdv_nao_oferece_horario_antes_da_promessa_da_ficha(ficha):  # noqa: F811 (fixture)
    """O PDV monta a janela de hoje pela mesma fonte: o primeiro horário é o da ficha."""
    from django.test import Client

    from shopman.backstage.projections.pos import build_pos_schedule

    _ritmo_medido(ficha)
    with _frozen(TREZE):
        _planejar(ficha)
        promessa = _promessa_da_ficha(Client())
        schedule = build_pos_schedule(skus=[SKU])

    primeiro = _primeiro(schedule["windows"])
    assert primeiro["ref"].split("-")[0] >= promessa, (primeiro, promessa)
    assert schedule["earliest_window_ref"] == primeiro["ref"]
    assert schedule["ready_at"] == "14:30"
    assert schedule["bottleneck_name"] == "Pain au Chocolat"


@pytest.mark.channels("web")
def test_sem_previsao_e_com_a_declarada_vencida_nao_ha_trava_extra(ficha):  # noqa: F811 (fixture)
    """Sem ritmo medido, 13h, declarada 9h vencida: o checkout oferece o horário de sempre."""
    from shopman.storefront.services.pickup_slots import annotate_slots_for_checkout

    with _frozen(TREZE):
        _planejar(ficha)
        com_lote = annotate_slots_for_checkout([SKU], channel_ref="web")
        sacola_vazia = annotate_slots_for_checkout([], channel_ref="web")

    assert sacola_vazia["earliest_slot_ref"]
    assert com_lote["earliest_slot_ref"] == sacola_vazia["earliest_slot_ref"]


@pytest.mark.channels("web")
def test_lote_que_fecha_depois_do_ultimo_horario_nao_oferece_hoje(ficha, django_capture_on_commit_callbacks):  # noqa: F811 (fixture)
    """No forno desde 17h, fecha 18h30 e a casa fecha às 18h: a ficha diz amanhã, e hoje nenhum horário serve."""
    from shopman.storefront.services.pickup_slots import annotate_slots_for_checkout

    _ritmo_medido(ficha)
    with _frozen(datetime(2026, 12, 17, 17, 0, tzinfo=SP)):
        lote = _planejar(ficha)
        with django_capture_on_commit_callbacks(execute=True):
            _iniciar(lote)
        slots = annotate_slots_for_checkout([SKU], channel_ref="web")

    assert slots["pickup_slots"], "há horário hoje para quem não espera o lote"
    assert slots["earliest_slot_ref"] is None
    assert {slot["reason"] for slot in slots["pickup_slots"]} == {
        "Pain au Chocolat disponível amanhã, sexta, a partir das 9h."
    }


def _segundo_item(minutos: int):
    """Um segundo item do lote, com ritmo próprio: ``CROI``, ``ready_from`` 09:00, planejado hoje."""
    from datetime import timedelta
    from decimal import Decimal

    from django.utils import timezone
    from shopman.craftsman.models import Recipe, WorkOrder
    from shopman.craftsman.service import CraftService as craft
    from shopman.offerman.models import Listing, ListingItem, Product

    product = Product.objects.create(
        sku="CROI", name="Croissant", unit="un", base_price_q=800, availability_policy="planned_ok",
        is_published=True, is_sellable=True, metadata={"ready_from": "09:00"},
    )
    ListingItem.objects.create(listing=Listing.objects.get(ref="web"), product=product, price_q=800)
    recipe = Recipe.objects.create(ref="croi", name="Croissant", output_sku="CROI", batch_size=Decimal("36"))
    inicio = TREZE - timedelta(days=1, hours=8)
    WorkOrder.objects.create(
        recipe=recipe, output_sku="CROI", quantity=Decimal("36"), finished=Decimal("36"),
        status=WorkOrder.Status.FINISHED, target_date=inicio.date(),
        started_at=inicio, finished_at=inicio + timedelta(minutes=minutos),
    )
    with _frozen(TREZE):
        craft.plan(recipe, quantity=Decimal("36"), date=timezone.localdate(), position_ref="producao")


@pytest.mark.channels("web")
def test_com_dois_itens_no_lote_vale_o_que_fica_pronto_mais_tarde(ficha):  # noqa: F811 (fixture)
    """Pain au Chocolat às 14h30 e Croissant às 15h30 (ritmo de 150 min): o primeiro horário é o das 15h30."""
    from shopman.storefront.services.pickup_slots import annotate_slots_for_checkout

    _ritmo_medido(ficha)
    _segundo_item(150)
    with _frozen(TREZE):
        _planejar(ficha)
        slots = annotate_slots_for_checkout([SKU, "CROI"], channel_ref="web")

    primeiro = _primeiro(slots["pickup_slots"])
    assert primeiro["starts_at"] == "15:30", primeiro
    antes = [slot for slot in slots["pickup_slots"] if slot["starts_at"] < "15:30"]
    assert antes[-1]["reason"] == "Croissant disponível a partir das 15h30."


@pytest.mark.channels("web")
def test_o_piso_vale_so_hoje_e_so_com_o_canal(ficha):  # noqa: F811 (fixture)
    """Amanhã, a encomenda segue a régua de sempre; sem canal, a janela de hoje não lê o lote."""
    from shopman.storefront.services.pickup_slots import annotate_slots_for_checkout

    _ritmo_medido(ficha)
    with _frozen(TREZE):
        _planejar(ficha)
        amanha_com_canal = annotate_slots_for_checkout([SKU], delivery_date="2026-12-18", channel_ref="web")
        amanha_sem_canal = annotate_slots_for_checkout([SKU], delivery_date="2026-12-18")
        hoje_sem_canal = annotate_slots_for_checkout([SKU])

    assert amanha_com_canal["pickup_slots"] == amanha_sem_canal["pickup_slots"]
    assert amanha_com_canal["earliest_slot_ref"] == amanha_sem_canal["earliest_slot_ref"] is not None
    assert _primeiro(hoje_sem_canal["pickup_slots"])["starts_at"] < "14:30"


@pytest.mark.channels("web")
def test_quando_a_regua_e_mais_tarde_que_o_lote_ela_segue_valendo(ficha):  # noqa: F811 (fixture)
    """Pain au Chocolat do lote às 14h30 e uma baguete declarada para as 16h: vale a baguete, com o nome dela."""
    from shopman.offerman.models import Listing, ListingItem, Product

    from shopman.storefront.services.pickup_slots import annotate_slots_for_checkout

    baguete = Product.objects.create(
        sku="BAG", name="Baguete", unit="un", base_price_q=700, is_published=True, is_sellable=True,
        metadata={"ready_from": "16:00"},
    )
    ListingItem.objects.create(listing=Listing.objects.get(ref="web"), product=baguete, price_q=700)
    _ritmo_medido(ficha)
    with _frozen(TREZE):
        _planejar(ficha)
        slots = annotate_slots_for_checkout([SKU, "BAG"], channel_ref="web")

    primeiro = _primeiro(slots["pickup_slots"])
    assert primeiro["starts_at"] == "16:00", primeiro
    antes = [slot for slot in slots["pickup_slots"] if slot["starts_at"] < "16:00"]
    assert {slot["reason"] for slot in antes if not slot["enabled"]} == {"Baguete disponível a partir das 16h."}
