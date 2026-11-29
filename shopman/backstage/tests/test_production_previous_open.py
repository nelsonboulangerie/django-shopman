"""A virada do dia (WP-F19, P1-09): o lote de ontem ainda em produção aparece hoje.

À meia-noite o quadro, a Preparação e a Finalização passam a ler o dia novo, e o
lote confirmado ontem e não finalizado sai de todas elas. As três telas recebem o
mesmo par (``previous_open_count``, ``previous_open_date``), da mesma regra
(``_previous_open``): só lote em produção, do dia anterior mais recente, nunca em
data futura.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone
from shopman.craftsman import craft
from shopman.craftsman.models import Recipe
from shopman.stockman import Position

from shopman.backstage.projections.production import (
    build_production_board,
    build_production_mise_en_place,
    build_qc_kiosk,
)


@pytest.fixture
def recipe(db):
    from shopman.shop.models import Shop

    Shop.objects.get_or_create(name="Loja da virada")
    Position.objects.create(ref="forno", name="Forno", is_default=True)
    return Recipe.objects.create(ref="virada-baguete", name="Baguete", output_sku="BAG-VIR", batch_size=40)


def _started(recipe, day, qty=10):
    wo = craft.plan(recipe, qty, date=day, position_ref="forno")
    craft.start(wo, quantity=qty, position_ref="forno", expected_rev=0)
    return wo


@pytest.mark.django_db
def test_as_tres_telas_de_hoje_contam_os_lotes_de_ontem_em_producao(recipe):
    today = timezone.localdate()
    yesterday = today - timedelta(days=1)
    _started(recipe, yesterday)
    _started(recipe, yesterday, qty=12)

    for projection in (
        build_production_board(selected_date=today),
        build_production_mise_en_place(selected_date=today),
        build_qc_kiosk(selected_date=today),
    ):
        assert (projection.previous_open_count, projection.previous_open_date) == (2, yesterday.isoformat())


@pytest.mark.django_db
def test_so_o_lote_em_producao_conta_e_o_planejado_fica_com_o_alerta_dele(recipe):
    today = timezone.localdate()
    craft.plan(recipe, 10, date=today - timedelta(days=1), position_ref="forno")

    board = build_production_board(selected_date=today)

    assert (board.previous_open_count, board.previous_open_date) == (0, "")


@pytest.mark.django_db
def test_o_numero_e_o_do_dia_mais_recente_o_que_o_ver_mostra(recipe):
    today = timezone.localdate()
    _started(recipe, today - timedelta(days=3))
    yesterday = today - timedelta(days=1)
    _started(recipe, yesterday)

    board = build_production_board(selected_date=today)

    assert (board.previous_open_count, board.previous_open_date) == (1, yesterday.isoformat())


@pytest.mark.django_db
def test_o_planejamento_de_amanha_nao_chama_o_lote_de_hoje_de_anterior(recipe):
    today = timezone.localdate()
    _started(recipe, today)

    board = build_production_board(selected_date=today + timedelta(days=1))

    assert (board.previous_open_count, board.previous_open_date) == (0, "")
