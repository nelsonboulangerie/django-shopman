"""Mise en place — craft.needs() com projection e superfície (WP-PE3).

A lista de pesagem/separação do dia: insumos agregados das WOs abertas
(planned+started) da data, escalados pelo coeficiente, com quebra por receita
e saldo de estoque quando o ledger de insumos tem leitura (degrade gracioso).
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from rest_framework.test import APIClient
from shopman.craftsman import craft
from shopman.craftsman.models import Recipe, RecipeItem

from shopman.backstage.models import DayClosing
from shopman.backstage.projections.production import build_production_mise_en_place

pytestmark = pytest.mark.django_db


@pytest.fixture
def pao(db):
    recipe = Recipe.objects.create(
        ref="pao-frances", name="Pão Francês", output_sku="PAO-FRANCES", batch_size=10
    )
    RecipeItem.objects.create(recipe=recipe, input_sku="FARINHA", quantity="5", unit="kg")
    RecipeItem.objects.create(recipe=recipe, input_sku="SAL-REFINADO", quantity="0.1", unit="kg")
    return recipe


@pytest.fixture
def brioche(db):
    recipe = Recipe.objects.create(
        ref="brioche", name="Brioche", output_sku="BRIOCHE", batch_size=10
    )
    RecipeItem.objects.create(recipe=recipe, input_sku="FARINHA", quantity="4", unit="kg")
    RecipeItem.objects.create(recipe=recipe, input_sku="OVOS", quantity="20", unit="un")
    return recipe


class TestMiseEnPlaceAggregation:
    def test_aggregates_across_recipes(self, pao, brioche):
        craft.plan(pao, 20, date=date.today())  # coef 2 → 10kg farinha, 0.2kg sal
        craft.plan(brioche, 10, date=date.today())  # coef 1 → 4kg farinha, 20 ovos

        projection = build_production_mise_en_place(selected_date=date.today())
        by_sku = {line.sku: line for line in projection.lines}

        assert projection.has_lines
        assert projection.work_order_count == 2
        assert by_sku["FARINHA"].quantity_display == "14000\u00a0g"
        assert by_sku["SAL-REFINADO"].quantity_display == "200\u00a0g"
        assert by_sku["OVOS"].quantity_display == "20\u00a0un"

    def test_breakdown_per_recipe(self, pao, brioche):
        craft.plan(pao, 20, date=date.today())
        craft.plan(brioche, 10, date=date.today())

        projection = build_production_mise_en_place(selected_date=date.today())
        farinha = next(line for line in projection.lines if line.sku == "FARINHA")
        breakdown = {row.recipe_name: row.quantity_display for row in farinha.breakdown}
        assert breakdown == {"Pão Francês": "10000\u00a0g", "Brioche": "4000\u00a0g"}

    def test_started_wos_count_and_other_dates_do_not(self, pao):
        started = craft.plan(pao, 10, date=date.today())
        craft.start(started, quantity=10)
        craft.plan(pao, 30, date=date.today() + timedelta(days=1))  # amanhã, fora

        projection = build_production_mise_en_place(selected_date=date.today())
        farinha = next(line for line in projection.lines if line.sku == "FARINHA")
        assert farinha.quantity_display == "5000\u00a0g"

    def test_finished_and_voided_excluded(self, pao):
        done = craft.plan(pao, 10, date=date.today())
        craft.finish(order=done, finished=10)
        voided = craft.plan(pao, 10, date=date.today())
        craft.void(order=voided, reason="teste")

        projection = build_production_mise_en_place(selected_date=date.today())
        assert not projection.has_lines
        assert projection.lines == ()

    def test_empty_day(self):
        projection = build_production_mise_en_place(selected_date=date.today())
        assert not projection.has_lines
        assert projection.work_order_count == 0

    def test_started_quantity_and_frozen_recipe_drive_existing_work_order(self, pao):
        """A WO existente não muda quando quantidade/ficha vivas mudam depois do start."""
        work_order = craft.plan(pao, 10, date=date.today())
        craft.start(work_order, quantity=5, expected_rev=0)

        pao.batch_size = Decimal("20")
        pao.save(update_fields=["batch_size"])
        pao.items.filter(input_sku="FARINHA").update(quantity=Decimal("100"))

        projection = build_production_mise_en_place(selected_date=date.today())
        by_sku = {line.sku: line for line in projection.lines}

        assert by_sku["FARINHA"].quantity_display == "2500\u00a0g"
        assert by_sku["SAL-REFINADO"].quantity_display == "50\u00a0g"

    def test_yield_margin_uses_started_quantity_over_the_frozen_bom(self):
        """A margem da massa preserva a verdade do start e da ficha congelada."""
        from shopman.craftsman.services.yield_margin import (
            compute_yield_margin,
            mixer_loss_g_for,
        )

        from shopman.backstage.projections.production import _preparation_measure, _scale_rounded

        massa = Recipe.objects.create(
            ref="massa",
            name="Massa",
            output_sku="MASSA",
            batch_size=1,
            meta={"output_unit": "kg", "mixer_loss_g": "0"},
        )
        RecipeItem.objects.create(
            recipe=massa,
            input_sku="FARINHA",
            quantity="0.5",
            unit="kg",
        )
        pao = Recipe.objects.create(
            ref="pao-com-massa",
            name="Pão com massa",
            output_sku="PAO-MASSA",
            batch_size=10,
            meta={"output_unit": "un"},
        )
        RecipeItem.objects.create(
            recipe=pao,
            input_sku="MASSA",
            quantity="2",
            unit="kg",
        )
        work_order = craft.plan(pao, 10, date=date.today())
        craft.start(work_order, quantity=5, expected_rev=0)

        pao.batch_size = Decimal("20")
        pao.save(update_fields=["batch_size"])
        pao.items.filter(input_sku="MASSA").update(quantity=Decimal("100"))

        projection = build_production_mise_en_place(selected_date=date.today())
        line = next(item for item in projection.lines if item.sku == "MASSA")
        margin = compute_yield_margin(
            pieces=Decimal("5"),
            unit="kg",
            mixer_loss_g=mixer_loss_g_for(massa),
        )

        assert margin is not None
        assert projection.yield_margin_applied
        # O alvo sobe à divisão da balança, como no ticket "Por preparo".
        target = _scale_rounded(Decimal("1") + margin.total, "kg")
        assert line.quantity_display == _preparation_measure(target, "kg")
        assert line.margin_display == f"+ {_preparation_measure(target - Decimal('1'), 'kg')} de margem"
        assert "5 peças" in line.margin_reason


class TestMiseEnPlaceExpand:
    def test_expand_explodes_subrecipe_into_raw_materials(self, pao):
        # MASSA-BASE é sub-receita: insumo do croissant e output da recipe massa.
        massa = Recipe.objects.create(
            ref="massa-base", name="Massa Base", output_sku="MASSA-BASE", batch_size=1
        )
        RecipeItem.objects.create(recipe=massa, input_sku="FARINHA", quantity="0.5", unit="kg")
        croissant = Recipe.objects.create(
            ref="croissant", name="Croissant", output_sku="CROISSANT", batch_size=10
        )
        RecipeItem.objects.create(
            recipe=croissant, input_sku="MASSA-BASE", quantity="2", unit="kg"
        )
        craft.plan(croissant, 10, date=date.today())

        immediate = build_production_mise_en_place(selected_date=date.today())
        assert [line.sku for line in immediate.lines] == ["MASSA-BASE"]
        assert immediate.lines[0].is_subrecipe

        expanded = build_production_mise_en_place(selected_date=date.today(), expand=True)
        assert [line.sku for line in expanded.lines] == ["FARINHA"]
        assert expanded.lines[0].quantity_display == "1000\u00a0g"  # 2kg massa × 0.5kg/1kg
        assert expanded.expanded


class TestMiseEnPlaceAvailability:
    def test_without_stock_readings_column_hides(self, pao):
        craft.plan(pao, 10, date=date.today())
        projection = build_production_mise_en_place(selected_date=date.today())
        assert not projection.has_stock_readings

    def test_subrecipes_never_flag_shortage(self, pao):
        """Pré-preparo é produzido na hora — saldo/falta é só para matéria-prima."""
        from shopman.stockman import Position
        from shopman.stockman.services.movements import StockMovements

        massa = Recipe.objects.create(
            ref="massa-base", name="Massa Base", output_sku="MASSA-BASE", batch_size=1
        )
        RecipeItem.objects.create(recipe=massa, input_sku="FARINHA", quantity="0.5", unit="kg")
        croissant = Recipe.objects.create(
            ref="croissant", name="Croissant", output_sku="CROISSANT", batch_size=10
        )
        RecipeItem.objects.create(recipe=croissant, input_sku="MASSA-BASE", quantity="2", unit="kg")
        despensa = Position.objects.create(ref="despensa", name="Despensa", is_saleable=True)
        StockMovements.receive(quantity=Decimal("1"), sku="FARINHA", position=despensa, reason="seed")

        craft.plan(croissant, 10, date=date.today())
        projection = build_production_mise_en_place(selected_date=date.today())

        massa_line = next(line for line in projection.lines if line.sku == "MASSA-BASE")
        assert massa_line.is_subrecipe
        assert massa_line.available_display == ""
        assert not massa_line.is_short
        assert massa_line.missing_display == ""

    def test_with_stock_reading_annotates_and_flags_shortage(self, pao):
        from shopman.stockman import Position
        from shopman.stockman.services.movements import StockMovements

        despensa = Position.objects.create(ref="despensa", name="Despensa", is_saleable=True)
        StockMovements.receive(quantity=Decimal("3"), sku="FARINHA", position=despensa, reason="seed")

        craft.plan(pao, 20, date=date.today())  # precisa 10kg, tem 3kg
        projection = build_production_mise_en_place(selected_date=date.today())

        assert projection.has_stock_readings
        farinha = next(line for line in projection.lines if line.sku == "FARINHA")
        assert farinha.available_display == "3000\u00a0g"
        assert farinha.is_short
        # A falta diz quanto (WP-F09b): precisa 10 kg, tem 3 kg.
        assert farinha.missing_display == "7000\u00a0g"
        sal = next(line for line in projection.lines if line.sku == "SAL-REFINADO")
        assert not sal.available_display or sal.available_display == "0\u00a0g"

    def test_known_zero_is_a_reading_and_remains_visible(self, pao):
        from shopman.stockman.models import Quant

        Quant.objects.create(sku="FARINHA")
        craft.plan(pao, 10, date=date.today())

        projection = build_production_mise_en_place(selected_date=date.today())
        farinha = next(line for line in projection.lines if line.sku == "FARINHA")

        assert projection.has_stock_readings
        assert farinha.available_display == "0\u00a0g"
        assert farinha.is_short


class TestMiseEnPlaceAnnotation:
    """A anotação de preparo — ``300 g`` com ajuda ``(≈ 6 un.)``.

    Derivada na hora do fator declarado no insumo, nunca gravada: corrigir o
    fator atualiza toda lista de separação sozinho.
    """

    @pytest.fixture
    def ovos(self, db):
        from shopman.buyman.models import Material

        return Material.objects.create(sku="OVOS", name="Ovos", unit="kg")

    @pytest.fixture
    def madeleine(self, db):
        recipe = Recipe.objects.create(
            ref="madeleine", name="Madeleine", output_sku="MD", batch_size=24
        )
        RecipeItem.objects.create(
            recipe=recipe, input_sku="OVOS", quantity="0.300", unit="kg"
        )
        return recipe

    def _line(self, sku="OVOS"):
        projection = build_production_mise_en_place(selected_date=date.today())
        return next(line for line in projection.lines if line.sku == sku)

    def test_without_a_declared_conversion_there_is_no_annotation(self, ovos, madeleine):
        craft.plan(madeleine, 24, date=date.today())
        line = self._line()
        assert line.quantity_display == "300\u00a0g"
        assert line.annotation == ""

    def test_approximate_factor_annotates_with_the_tilde(self, ovos, madeleine):
        from shopman.buyman.models import MaterialConversion

        MaterialConversion.objects.create(
            material=ovos, label="ovos", to_base_factor=Decimal("0.05"),
            kind=MaterialConversion.Kind.APPROXIMATE,
        )
        craft.plan(madeleine, 24, date=date.today())

        line = self._line()
        assert line.quantity_display == "300\u00a0g"
        assert line.annotation == "(≈ 6\u00a0un.)"

    def test_fractional_physical_count_rounds_up_to_a_whole_unit(self, ovos, madeleine):
        from shopman.buyman.models import MaterialConversion

        RecipeItem.objects.filter(recipe=madeleine, input_sku=ovos.sku).update(
            quantity=Decimal("0.168")
        )
        MaterialConversion.objects.create(
            material=ovos,
            label="ovos",
            to_base_factor=Decimal("0.05"),
            kind=MaterialConversion.Kind.APPROXIMATE,
        )
        craft.plan(madeleine, 24, date=date.today())

        line = self._line()
        assert line.quantity_display == "168\u00a0g"
        assert line.annotation == "(≈ 4\u00a0un.)"

    def test_conventional_factor_does_not_get_the_tilde(self, ovos, madeleine):
        from shopman.buyman.models import MaterialConversion

        MaterialConversion.objects.create(
            material=ovos, label="potes de 100 g", to_base_factor=Decimal("0.1"),
        )
        craft.plan(madeleine, 24, date=date.today())
        assert self._line().annotation == "(3\u00a0potes de 100\u00a0g)"

    def test_continuous_approximation_keeps_its_physical_unit(self, db):
        """Litro pode ser fracionado; não é arredondado como ovo ou limão."""
        from shopman.buyman.models import Material, MaterialConversion

        leite = Material.objects.create(sku="LEITE-TESTE", name="Leite", unit="kg")
        receita = Recipe.objects.create(
            ref="creme-teste", name="Creme", output_sku="CREME-TESTE", batch_size=1
        )
        RecipeItem.objects.create(
            recipe=receita, input_sku=leite.sku, quantity="0.300", unit="kg"
        )
        MaterialConversion.objects.create(
            material=leite,
            label="litros",
            to_base_factor=Decimal("1.03"),
            kind=MaterialConversion.Kind.APPROXIMATE,
        )
        craft.plan(receita, 1, date=date.today())

        assert self._line(leite.sku).annotation == "(≈ 0,291\u00a0litros)"

    def test_fixing_the_factor_updates_the_list_without_touching_the_sheet(
        self, ovos, madeleine
    ):
        from shopman.buyman.models import MaterialConversion

        conversion = MaterialConversion.objects.create(
            material=ovos, label="ovos", to_base_factor=Decimal("0.05"),
            kind=MaterialConversion.Kind.APPROXIMATE,
        )
        craft.plan(madeleine, 24, date=date.today())
        assert self._line().annotation == "(≈ 6\u00a0un.)"

        # O fornecedor novo manda ovo jumbo: 60 g cada.
        conversion.to_base_factor = Decimal("0.06")
        conversion.save()

        item = RecipeItem.objects.get(recipe=madeleine, input_sku="OVOS")
        assert item.quantity == Decimal("0.300")  # a ficha não foi tocada
        assert self._line().annotation == "(≈ 5\u00a0un.)"

    def test_the_finest_conversion_wins(self, ovos, madeleine):
        from shopman.buyman.models import MaterialConversion

        MaterialConversion.objects.create(
            material=ovos, label="cartelas", to_base_factor=Decimal("1.5"),
            kind=MaterialConversion.Kind.APPROXIMATE,
        )
        MaterialConversion.objects.create(
            material=ovos, label="ovos", to_base_factor=Decimal("0.05"),
            kind=MaterialConversion.Kind.APPROXIMATE,
        )
        craft.plan(madeleine, 24, date=date.today())
        # Quem separa conta ovo na mão, não 0,2 cartela.
        assert self._line().annotation == "(≈ 6\u00a0un.)"

    def test_supplier_scoped_conversion_is_not_read_on_the_bench(self, ovos, madeleine):
        from shopman.buyman.models import MaterialConversion, Supplier

        granja = Supplier.objects.create(ref="granja", name="Granja")
        MaterialConversion.objects.create(
            material=ovos, supplier=granja, label="ovos", to_base_factor=Decimal("0.05"),
            kind=MaterialConversion.Kind.APPROXIMATE,
        )
        craft.plan(madeleine, 24, date=date.today())
        # Na bancada não há fornecedor em contexto — a linha dele não vale aqui.
        assert self._line().annotation == ""

    def test_inactive_conversion_is_ignored(self, ovos, madeleine):
        from shopman.buyman.models import MaterialConversion

        MaterialConversion.objects.create(
            material=ovos, label="ovos", to_base_factor=Decimal("0.05"),
            kind=MaterialConversion.Kind.APPROXIMATE, is_active=False,
        )
        craft.plan(madeleine, 24, date=date.today())
        assert self._line().annotation == ""

    def test_subrecipe_has_no_annotation(self, pao):
        massa = Recipe.objects.create(
            ref="massa-base", name="Massa Base", output_sku="MASSA-BASE", batch_size=1
        )
        RecipeItem.objects.create(recipe=massa, input_sku="FARINHA", quantity="0.5", unit="kg")
        croissant = Recipe.objects.create(
            ref="croissant", name="Croissant", output_sku="CROISSANT", batch_size=10
        )
        RecipeItem.objects.create(
            recipe=croissant, input_sku="MASSA-BASE", quantity="2", unit="kg"
        )
        craft.plan(croissant, 10, date=date.today())
        assert self._line("MASSA-BASE").annotation == ""


class TestMiseEnPlaceAPI:
    def test_endpoint_returns_projection(self, pao):
        craft.plan(pao, 10, date=date.today())

        user = get_user_model().objects.create_user(username="floor", password="x", is_staff=True)
        ct = ContentType.objects.get_for_model(DayClosing)
        user.user_permissions.add(
            Permission.objects.get(content_type=ct, codename="operate_production")
        )
        client = APIClient()
        client.force_authenticate(user)

        resp = client.get("/api/v1/backstage/production/mise-en-place/")
        assert resp.status_code == 200
        payload = resp.json()["mise_en_place"]
        assert payload["has_lines"]
        assert payload["lines"][0]["sku"] == "FARINHA"
        # Quem não opera o Compras não recebe o atalho "Pedir no Compras".
        assert payload["purchase_url"] == ""

    def test_endpoint_requires_permission(self):
        user = get_user_model().objects.create_user(username="nobody", password="x")
        client = APIClient()
        client.force_authenticate(user)
        resp = client.get("/api/v1/backstage/production/mise-en-place/")
        assert resp.status_code == 403
