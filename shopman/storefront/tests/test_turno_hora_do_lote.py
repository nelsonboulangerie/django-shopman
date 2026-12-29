"""A hora que a tela da Concierge mostra é a primeira que a revisão aceita, com a vitrine cheia, com o lote no forno e sem lote (DEV-2026-2040)."""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.cache import cache
from django.utils import timezone
from shopman.craftsman.models import Recipe, WorkOrder
from shopman.craftsman.service import CraftService
from shopman.offerman.models import Product
from shopman.stockman.models import Position, PositionKind, Quant

from shopman.storefront.concierge import tools
from shopman.storefront.concierge.turn_cart import minutes
from shopman.storefront.presentation.catalog import build_catalog
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 - fixtures
    CHANNEL,
    SKU,
    conversation,
    ctx,
    customer,
    surface,
)
from shopman.storefront.tests.test_promessa_segue_o_lote import TREZE, _frozen
from shopman.storefront.tests.test_turno_loja import shop  # noqa: F401

pytestmark = pytest.mark.django_db
PACE = 90
#: O que há hoje às 13h, e a hora que a tela diz: a do lote, nenhuma (é agora, ou a loja não sabe quando fecha), ou "0" (não há).
TODAY = {"vitrine": ("10", None), "lote planejado": ("36", "14h30"), "lote no forno": ("36", "14h"), "lote vencido": ("36", None), "sem lote": ("0", None)}


def _world(state):
    """Vitrine com 10, ou vazia e com o lote de hoje no estado pedido; amanhã há sempre um lote. A hora do cadastro (9h) já passou."""
    today, tomorrow = timezone.localdate(), timezone.localdate() + timedelta(days=1)
    Product.objects.filter(sku=SKU).update(availability_policy="planned_ok", metadata={"ready_from": "09:00"})
    recipe = Recipe.objects.create(ref="frances", name="Pão Francês", output_sku=SKU, batch_size=Decimal("36"))
    Position.objects.get_or_create(ref="producao", defaults={"name": "Produção", "kind": PositionKind.PHYSICAL, "is_saleable": False, "is_default": True})
    started = TREZE - timedelta(days=1, hours=5)
    WorkOrder.objects.create(recipe=recipe, output_sku=SKU, quantity=36, finished=36, status=WorkOrder.Status.FINISHED, target_date=started.date(), started_at=started, finished_at=started + timedelta(minutes=PACE))
    if state == "vitrine":
        Quant.objects.filter(sku=SKU).update(target_date=None)
    else:
        Quant.objects.filter(sku=SKU).update(_quantity=0, _allow_quantity_update=True)
    for day in (today, tomorrow)[state in ("vitrine", "sem lote"):]:
        CraftService.plan(recipe, quantity=Decimal("36"), date=day, position_ref="producao")
    minutes_ago = {"lote no forno": 30, "lote vencido": 300}.get(state)
    if minutes_ago:
        WorkOrder.objects.filter(target_date=today, status=WorkOrder.Status.PLANNED).update(status=WorkOrder.Status.STARTED, started_at=TREZE - timedelta(minutes=minutes_ago))
    cache.clear()


@pytest.mark.parametrize("ahead", [0, 1], ids=["hoje", "amanhã"])
@pytest.mark.parametrize("state", TODAY)
def test_a_hora_da_tela_e_a_primeira_que_a_revisao_aceita(shop, state, ahead):  # noqa: F811
    with _frozen(TREZE):
        _world(state)
        house, day = shop("oi"), timezone.localdate() + timedelta(days=ahead)
        shown = house.scene().facts[SKU]
        there, hour = shown[f"quantity@{day}"], shown.get(f"hour@{day}")
        assert (there, hour) == TODAY[state] if not ahead else (there != "0" and hour == "12h"), shown  # amanhã, a primeira janela depois da hora do cadastro
        asked = house.run("set_item", {"item": SKU, "quantity": 1, "day": day.isoformat()})
        if there == "0":
            assert not asked.ok or not house._slots(day, "pickup"), asked
            return
        assert asked.ok and house.run("receive", {"mode": "pickup", "day": day.isoformat()}).ok and house.run("pay", {"method": "pix"}).ok, asked
        first = house._slots(day, "pickup")[0]
        assert hour is None or minutes(first["label"]) == minutes(hour), (hour, first)
        assert house.run("receive", {"time": hour or str(first["label"])}).ok
        assert tools._open_session(house.ctx).data["delivery_time_slot"] == first["ref"]
        seen = house.run("review", {})
        assert seen.ok and seen.offer, seen
        early = house.run("receive", {"time": "9h" if ahead else "13h30"}) if hour else None
        assert early is None or not early.ok, early


@pytest.mark.parametrize("state", TODAY)
def test_pedir_hoje_diz_o_mesmo_que_o_cardapio_sem_data(surface, state):  # noqa: F811
    """Quem passa o dia de hoje recebe a promessa de quem não passa dia nenhum."""
    with _frozen(TREZE):
        _world(state)
        read = [{item.sku: item for item in build_catalog(channel_ref=CHANNEL, target_date=day).items}[SKU] for day in (None, timezone.localdate())]
    plain, today = read
    same = plain.can_add_to_cart and (plain.promise is None or plain.promise.date == TREZE.date().isoformat())
    assert today.can_add_to_cart is same and today.promise == (plain.promise if same else None), read
