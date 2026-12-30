"""O lote do dia da sacola já saiu: o que a conversa diz que dá é o que o envio aceita, e uma unidade a mais, nenhum dos dois."""

from __future__ import annotations

from decimal import Decimal

import pytest
from shopman.craftsman import craft
from shopman.craftsman.models import ProductionMode, Recipe
from shopman.offerman.models import Product
from shopman.orderman.models import Order
from shopman.stockman.models import Position

from shopman.backstage.services import production
from shopman.storefront.conversation import reading
from shopman.storefront.services.pickup_slots import get_slots
from shopman.storefront.tests.conversation.test_acting import put, receive
from shopman.storefront.tests.conversation.test_closing import act, answer, look
from shopman.storefront.tests.conversation.test_reading import _day, _in
from shopman.storefront.tests.e2e import _journey as journey

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("service_hours_clock")]


@pytest.fixture
def bakery(monkeypatch, django_capture_on_commit_callbacks):
    """``plan(quantidade, dia)`` e ``finish(lote, quantidade)``, pela tela da Produção: é ela que grava de que dia é o lote."""
    monkeypatch.setattr(production, "check_finish_materials", lambda work_order: [])
    recipe = Recipe.objects.create(ref="ficha-pao", name="Pão", output_sku="PAO", batch_size=Decimal("1"), is_active=True,
                                   production_mode=ProductionMode.BATCH)

    class Bakery:
        def plan(self, qty, day):
            with django_capture_on_commit_callbacks(execute=True):
                return craft.plan(recipe, qty, date=day, position_ref=Position.objects.get(ref=journey.POSITION_REF).ref)

        def finish(self, lot, qty):
            for step, more in ((production.apply_start, {}), (production.apply_finish, {
                    "partition": [{"quantity": str(qty), "quality_grade_ref": "standard"}]})):
                lot.refresh_from_db()
                with django_capture_on_commit_callbacks(execute=True):
                    step(work_order_id=lot.pk, quantity=str(qty), actor="t", expected_rev=lot.rev,
                         idempotency_key=f"{step.__name__}{lot.pk}", **more)

    return Bakery()


@pytest.mark.parametrize("shelf_life", [0, 1])
def test_what_the_conversation_says_is_what_the_order_takes(world, bakery, shelf_life):
    Product.objects.filter(sku="PAO").update(shelf_life_days=shelf_life)
    lot, hour = bakery.plan(8, _in(1)), next(label for label, ref in reading.windows().items() if ref == get_slots()[-1]["ref"])
    told = act(world, put("PAO", 5), receive(mode="pickup", day=_in(1).isoformat(), time=hour, pay="pix"), slot="m0:1")
    assert told.state == "applied", told
    bakery.finish(bakery.plan(20, _in(2)), 20)        # o pão de depois de amanhã também já saiu, e não é o deste pedido
    bakery.finish(lot, 3)

    view = look(world)
    assert (view.ask, view.missing) == (None, f"Para {_day(1)}, consigo até 3 Pão de campanha.")
    act(world, put("PAO", 4), slot="m1:1")
    assert look(world).ask is None, "uma a mais e o resumo não abre"
    assert act(world, put("PAO", 3), slot="m2:1").state == "applied"
    receipt = answer(world, look(world).ask)
    assert receipt.state == "applied", receipt
    assert [int(item.qty) for item in Order.objects.get().items.filter(sku="PAO")] == [3]
