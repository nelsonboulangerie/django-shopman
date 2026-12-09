"""Production dashboard, KDS and alert surface tests."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.contrib.auth.models import User
from django.utils import timezone
from shopman.craftsman import craft
from shopman.craftsman.models import Recipe, WorkOrder
from shopman.craftsman.services import recipe_book
from shopman.stockman.models import Batch
from shopman.stockman.services.movements import StockMovements

from shopman.backstage.models import OperatorAlert
from shopman.backstage.projections.production import (
    build_production_board,
    build_production_dashboard,
    build_production_kds,
    build_production_reports,
    resolve_production_access,
)
from shopman.shop.handlers.production_alerts import (
    check_late_started_orders,
    create_stock_short_alert,
    maybe_create_low_yield_alert,
)


@pytest.fixture
def superuser(db):
    return User.objects.create_superuser("admin", "admin@test.com", "pass")


@pytest.fixture
def recipe(db):
    return Recipe.objects.create(
        ref="prod-op-v1",
        name="Produto Operacional",
        output_sku="PROD-OP",
        batch_size=Decimal("10"),
        steps=["Mistura", "Forno"],
        meta={"max_started_minutes": 30, "capacity_per_day": 100},
    )


@pytest.mark.django_db
def test_production_dashboard_projection_summarizes_day_and_late_orders(recipe):
    craft.plan(recipe, 20, date=date.today(), position_ref="forno")
    started = craft.plan(recipe, 30, date=date.today(), position_ref="forno")
    craft.start(started, quantity=30, position_ref="forno", expected_rev=0)
    WorkOrder.objects.filter(pk=started.pk).update(started_at=timezone.now() - timedelta(minutes=45))
    finished = craft.plan(recipe, 40, date=date.today(), position_ref="forno")
    craft.finish(finished, finished=36, actor="test")

    dashboard = build_production_dashboard(selected_date=date.today(), position_ref="forno")

    assert dashboard.planned_orders == 1
    assert dashboard.started_orders == 1
    assert dashboard.finished_orders == 1
    assert dashboard.planned_qty == "90"
    assert dashboard.started_qty == "70"
    assert dashboard.finished_qty == "36"
    assert dashboard.average_yield_rate == "90%"
    assert dashboard.capacity_percent == 90
    assert dashboard.late_orders[0].ref == started.ref
    assert dashboard.late_orders[0].recipe_name == "Produto Operacional"


@pytest.mark.django_db
def test_dashboard_never_sums_pieces_with_grams_and_loss_hint_speaks_of_closed_lots(recipe):
    """Beta 05/11: "Planejado 159966.487" somava gramas de massa com peças, e a
    frase sob a Perda usava o previsto dos lotes ainda abertos."""
    dough = Recipe.objects.create(
        ref="massa-op-v1",
        name="Massa Operacional",
        output_sku="MASSA-OP",
        batch_size=Decimal("1000"),
        steps=["Mistura"],
        meta={"output_unit": "g", "capacity_per_day": 20000},
    )
    craft.plan(dough, 18720, date=date.today(), position_ref="forno")
    open_lot = craft.plan(recipe, 30, date=date.today(), position_ref="forno")
    craft.start(open_lot, quantity=30, position_ref="forno", expected_rev=0)
    closed = craft.plan(recipe, 40, date=date.today(), position_ref="forno")
    craft.finish(closed, finished=36, actor="test")

    dashboard = build_production_dashboard(selected_date=date.today(), position_ref="forno")

    assert dashboard.planned_display == "70\u00a0un. · 18,72\u00a0kg"
    assert dashboard.loss_display == "4\u00a0un."
    # A frase não junta grandezas (WP-F18, P2-05): cada uma tem a sua coluna na tabela.
    assert dashboard.loss_hint == "O lote finalizado teve perda"
    # O número do Planejado soma os três lotes vivos; a frase conta os mesmos três.
    assert dashboard.planned_hint == "3 lotes no plano do dia"
    # Carga média das fichas (70/100 e 18720/20000), nunca a soma das grandezas.
    assert dashboard.capacity_percent == 81


@pytest.mark.django_db
def test_kds_card_exposes_linked_order_refs(recipe, superuser):
    """WP-PE5: o chão mostra quantos pedidos aguardam o lote (aviso no estorno)."""
    wo = craft.plan(recipe, 10, date=date.today())
    craft.start(wo, quantity=10)
    wo.refresh_from_db()
    wo.meta = {**(wo.meta or {}), "committed_order_refs": ["ORD-1", "ORD-2"]}
    wo.save(update_fields=["meta"])

    kds = build_production_kds(selected_date=date.today())
    card = next(c for c in kds.cards if c.ref == wo.ref)
    assert card.order_refs == ("ORD-1", "ORD-2")


@pytest.mark.django_db
def test_production_kds_projection_returns_started_cards_only(recipe, superuser):
    planned = craft.plan(recipe, 10, date=date.today(), position_ref="forno")
    started = craft.plan(recipe, 12, date=date.today(), position_ref="forno", operator_ref="user:ana")
    craft.start(started, quantity=11, position_ref="forno", expected_rev=0)
    craft.finish(craft.plan(recipe, 8, date=date.today(), position_ref="forno"), finished=7, actor="test")

    access = resolve_production_access(superuser)
    kds = build_production_kds(selected_date=date.today(), position_ref="forno", access=access)

    assert kds.total_count == 1
    assert kds.cards[0].ref == started.ref
    assert kds.cards[0].started_qty == "11"
    assert kds.cards[0].can_finish is True
    assert planned.ref not in [card.ref for card in kds.cards]


@pytest.mark.django_db
def test_kds_card_exposes_frozen_formula_limits_and_current_actual(superuser):
    entry = recipe_book.create_entry(
        ref="massa-com-limites",
        name="Massa com limites",
        kind="bread",
        output_sku="MASSA-LIMITES",
    )
    version = recipe_book.create_version(
        entry,
        formula={
            "anchor": {"kind": "flour"},
            "ingredients": [
                {
                    "ref": "ingredient-flour",
                    "sku": "FARINHA-T55",
                    "name": "Farinha T55",
                    "role": "flour",
                    "composition": "additional",
                    "quantity": {
                        "kind": "fixed",
                        "minimum": 900,
                        "target": 1000,
                        "maximum": 1100,
                        "unit": "g",
                    },
                },
                {
                    "ref": "ingredient-levain",
                    "sku": "LEVAIN",
                    "name": "Levain",
                    "role": "other",
                    "composition": "additional",
                    "quantity": {
                        "kind": "ratio",
                        "minimum": 10,
                        "target": 15,
                        "maximum": 20,
                        "basis": {"kind": "total"},
                    },
                },
                {
                    "ref": "ingredient-old-dough",
                    "sku": "MASSA-VELHA-PAO-FRANCES",
                    "name": "Massa velha de Pão Francês",
                    "role": "other",
                    "composition": "additional",
                    "quantity": {
                        "kind": "ratio",
                        "minimum": None,
                        "target": 15,
                        "maximum": 20,
                        "basis": {"kind": "total"},
                    },
                },
            ],
        },
        yield_quantity=1000,
        yield_unit="g",
    )
    recipe = recipe_book.publish_version(version)
    wo = craft.plan(recipe, 1000, date=date.today())
    craft.start(wo, quantity=1000)
    wo.refresh_from_db()
    wo.meta = {**wo.meta, "_ingredient_actuals": {"ingredient-levain": "18"}}
    wo.save(update_fields=["meta"])
    available = Batch.objects.create(
        ref="MV-AVAILABLE",
        sku="MASSA-VELHA-PAO-FRANCES",
        production_date=date.today(),
        expiry_date=date.today() + timedelta(days=2),
        metadata={"resource_kind": "old_dough"},
    )
    expired = Batch.objects.create(
        ref="MV-EXPIRED",
        sku="MASSA-VELHA-PAO-FRANCES",
        production_date=date.today() - timedelta(days=3),
        expiry_date=date.today() - timedelta(days=1),
        metadata={"resource_kind": "old_dough"},
    )
    Batch.objects.create(
        ref="MV-ZERO",
        sku="MASSA-VELHA-PAO-FRANCES",
        production_date=date.today(),
        expiry_date=date.today() + timedelta(days=3),
        metadata={"resource_kind": "old_dough"},
    )
    StockMovements.receive(Decimal("750"), available.sku, batch=available.ref, reason="Massa velha disponível")
    StockMovements.receive(Decimal("500"), expired.sku, batch=expired.ref, reason="Massa velha vencida")

    card = build_production_kds(selected_date=date.today()).cards[0]

    assert [(row.ingredient_ref, row.unit, row.basis_label) for row in card.formula_limits] == [
        ("ingredient-flour", "g", ""),
        ("ingredient-levain", "%", "Fórmula"),
        ("ingredient-old-dough", "%", "Fórmula"),
    ]
    levain = card.formula_limits[1]
    assert (levain.minimum, levain.target, levain.maximum, levain.actual) == ("10", "15", "20", "18")
    old_dough = card.formula_limits[2]
    assert [(batch.ref, batch.quantity, batch.unit, batch.expiry_date) for batch in old_dough.available_batches] == [
        ("MV-AVAILABLE", "750", "g", (date.today() + timedelta(days=2)).isoformat()),
    ]


@pytest.mark.django_db
def test_work_order_card_preserves_decimal_quantities(recipe):
    work_order = craft.plan(recipe, Decimal("1.5"), date=date.today(), position_ref="forno")
    craft.start(work_order, quantity=Decimal("1.25"), position_ref="forno", expected_rev=0)
    craft.finish(work_order, finished=Decimal("1.125"), actor="test")

    board = build_production_board(selected_date=work_order.target_date)
    card = next(card for card in board.work_orders if card.ref == work_order.ref)

    assert card.planned_qty == "1.5"
    assert card.started_qty == "1.25"
    assert card.finished_qty == "1.125"
    assert card.loss == "0.125"


@pytest.mark.django_db
def test_low_yield_alert_created_once(recipe):
    work_order = craft.plan(recipe, 10, date=date.today(), position_ref="forno")
    craft.start(work_order, quantity=10, position_ref="forno", expected_rev=0)
    craft.finish(work_order, finished=7, actor="test")

    OperatorAlert.objects.all().delete()
    assert maybe_create_low_yield_alert(work_order) is True
    assert maybe_create_low_yield_alert(work_order) is False
    alert = OperatorAlert.objects.get(type="production_low_yield")
    assert alert.order_ref == work_order.ref
    assert "aproveitamento de 70%" in alert.message
    assert alert.resolved_at is not None


@pytest.mark.django_db
def test_late_started_alert_created_once(recipe):
    work_order = craft.plan(recipe, 10, date=date.today(), position_ref="forno")
    craft.start(work_order, quantity=10, position_ref="forno", expected_rev=0)
    WorkOrder.objects.filter(pk=work_order.pk).update(started_at=timezone.now() - timedelta(minutes=45))

    assert check_late_started_orders(selected_date=date.today()) == 1
    assert check_late_started_orders(selected_date=date.today()) == 0
    alert = OperatorAlert.objects.get(type="production_late")
    assert alert.order_ref == work_order.ref


@pytest.mark.django_db
def test_stock_short_alert_created_once(recipe):
    work_order = craft.plan(recipe, 10, date=date.today(), position_ref="forno")

    create_stock_short_alert(
        work_order_ref=work_order.ref,
        output_sku=work_order.output_sku,
        error="estoque insuficiente",
    )
    create_stock_short_alert(
        work_order_ref=work_order.ref,
        output_sku=work_order.output_sku,
        error="estoque insuficiente",
    )

    assert OperatorAlert.objects.filter(type="production_stock_short").count() == 1


# ── Nome do produto nas listas da Produção ─────────────────────────────────
# A bancada lê NOME; o SKU é o código que confirma qual é. As listas traziam o
# `output_sku` nas duas linhas porque `recipe_name` era preenchido com o SKU —
# "SKU / SKU". O nome vem da FICHA (`Recipe.name`), não do catálogo: a maior
# parte do quadro são massas e pré-preparos, que não têm produto vendável.


@pytest.mark.django_db
def test_linhas_da_producao_trazem_o_nome_da_ficha_e_o_sku(recipe):
    craft.plan(recipe, 10, date=date.today(), position_ref="forno")

    board = build_production_board(selected_date=date.today())
    row = next(r for r in board.matrix_rows if r.output_sku == "PROD-OP")

    assert row.recipe_name == "Produto Operacional"
    assert row.output_sku == "PROD-OP"
    assert row.planned_orders[0].recipe_name == "Produto Operacional"
    assert row.planned_orders[0].output_sku == "PROD-OP"
    assert "Produto Operacional" in {option.name for option in board.recipes}
    reports = build_production_reports()
    assert "Produto Operacional" in {option.name for option in reports.available_recipes}


@pytest.mark.django_db
def test_ficha_sem_nome_cai_no_sku_e_a_linha_continua_na_tela(db):
    """Fallback honesto: sem nome, o SKU é a resposta — a linha nunca some.

    ``Recipe.save`` valida e recusa nome vazio, então a ficha anônima só existe
    por escrita que pula a validação (import, migração, fixture). O ``update``
    abaixo é justamente isso: o guardrail é para o dado que chega torto, não
    para o caminho feliz.
    """
    sem_nome = Recipe.objects.create(
        ref="sem-nome-v1",
        name="Provisório",
        output_sku="SEM-NOME",
        batch_size=Decimal("1"),
    )
    Recipe.objects.filter(pk=sem_nome.pk).update(name="")
    sem_nome.refresh_from_db()
    craft.plan(sem_nome, 5, date=date.today())

    board = build_production_board(selected_date=date.today())
    row = next(r for r in board.matrix_rows if r.output_sku == "SEM-NOME")

    assert row.recipe_name == "SEM-NOME"
    assert row.planned_orders[0].recipe_name == "SEM-NOME"
    assert "SEM-NOME" in {option.name for option in board.recipes}
