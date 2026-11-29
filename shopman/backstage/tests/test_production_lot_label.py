"""A etiqueta é do lote (WP-F21, P1-28).

A etiqueta de preparo segue uma por receita (a pesagem junta os lotes do mesmo
preparo), e o QR passa a levar os lotes DELA: a Finalização abre o primeiro ainda
em produção e nunca um lote de outra etiqueta. A massa-base que alimenta outros
produtos não leva os lotes deles (cada produto tem a própria etiqueta).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from shopman.craftsman import craft
from shopman.craftsman.models import Recipe, RecipeItem

from shopman.backstage.projections.production import build_production_weighing
from shopman.backstage.services.receipt_escpos import lot_label_payload, production_label_run

pytestmark = pytest.mark.django_db


def _madeleine():
    recipe = Recipe.objects.create(ref="madeleine-f21", name="Madeleine", output_sku="MAD-F21", batch_size=Decimal("30"))
    RecipeItem.objects.create(recipe=recipe, input_sku="FARINHA", quantity="0.625", unit="kg")
    return recipe


def test_dois_lotes_do_mesmo_produto_uma_etiqueta_com_os_dois_lotes():
    recipe = _madeleine()
    first = craft.plan(recipe, Decimal("30"), date=date.today())
    second = craft.plan(recipe, Decimal("30"), date=date.today())

    tickets = [t for t in build_production_weighing(selected_date=date.today()).tickets if t.recipe_ref == recipe.ref]

    assert len(tickets) == 1
    assert tickets[0].lot_refs == tuple(sorted((first.ref, second.ref)))


def test_a_massa_base_nao_leva_os_lotes_dos_produtos_que_alimenta():
    massa = Recipe.objects.create(ref="massa-f21", name="Massa F21", output_sku="MASSA-F21", batch_size=Decimal("1000"))
    RecipeItem.objects.create(recipe=massa, input_sku="FARINHA", quantity="600", unit="g")
    croissant = Recipe.objects.create(ref="croissant-f21", name="Croissant F21", output_sku="CRO-F21", batch_size=Decimal("10"))
    RecipeItem.objects.create(recipe=croissant, input_sku="MASSA-F21", quantity="700", unit="g")
    lot = craft.plan(croissant, Decimal("10"), date=date.today())

    tickets = {t.recipe_ref: t for t in build_production_weighing(selected_date=date.today()).tickets}

    assert lot.ref not in tickets["massa-f21"].lot_refs


def test_o_qr_impresso_leva_os_lotes_da_etiqueta():
    ticket = {
        "name": "Croissant",
        "output_sku": "CRO",
        "lot_refs": ["WO-2026-00030", "WO-2026-00031"],
        "made_display": "04/10",
        "expiry_display": "06/10",
        "ingredients": [],
    }

    explicit = production_label_run({"mode": "explicit", "tickets": [ticket]})

    assert lot_label_payload("CRO", ticket["lot_refs"]) == "shopman-lote:CRO:WO-2026-00030,WO-2026-00031"
    assert b"shopman-lote:CRO:WO-2026-00030,WO-2026-00031" in explicit
