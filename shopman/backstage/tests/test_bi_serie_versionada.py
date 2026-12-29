"""A série gravada diz por qual definição de venda foi calculada, e o worker refaz a que ficou velha."""

from __future__ import annotations

import pytest
from django.core.management import call_command
from django.db import connection

from shopman.backstage.bi import daily_series
from shopman.backstage.models import DailySalesFact
from shopman.backstage.projections.sales_series import daily_sales
from shopman.backstage.tests.test_bi_daily_series import _day, history  # noqa: F401

pytestmark = pytest.mark.django_db

DE, ATE = 13, 0


def _worker_antigo_grava(dia, *, revenue_q: int) -> None:
    """O INSERT do worker anterior ao deploy: a coluna da versão não existe para ele."""
    DailySalesFact.objects.filter(date=dia).delete()
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO backstage_dailysalesfact (date, source, revenue_q, orders, cash_orders,"
            " payments_known, historical_dropped, refreshed_at) VALUES (%s, 'shopman', %s, 1, 0, 1, 0, %s)",
            [dia, revenue_q, "2026-12-29 00:00:00+00:00"],
        )


@pytest.fixture
def serie(history, monkeypatch):  # noqa: F811
    """Treze dias gravados pela definição anterior (o dia 5 com valor velho); a atual é a 2."""
    certo = daily_sales(_day(DE), _day(ATE))
    monkeypatch.setattr(daily_series, "DEFINITION", 1, raising=False)
    daily_series.refresh_all()
    _worker_antigo_grava(_day(5), revenue_q=99999)
    monkeypatch.setattr(daily_series, "DEFINITION", 2, raising=False)
    return certo


def test_a_linha_velha_nao_vale_e_o_worker_refaz_o_passado_uma_vez(serie):
    # Antes do primeiro ciclo a leitura já sai certa: cai para o cálculo ao vivo.
    assert daily_sales(_day(DE), _day(ATE)) == serie

    call_command("refresh_bi_daily_series")
    assert daily_series.materialized(_day(DE), _day(ATE)) == serie  # o Yooga sai igual, dia a dia
    assert set(DailySalesFact.objects.values_list("definition", flat=True)) == {2}
    assert daily_series.refresh_recent() == daily_series.DEFAULT_RECENT_DAYS  # dali em diante, só os últimos dias


def test_o_worker_antigo_gravando_durante_o_deploy_e_refeito(serie):
    daily_series.refresh_recent()
    _worker_antigo_grava(_day(1), revenue_q=99999)

    assert daily_sales(_day(DE), _day(ATE)) == serie
    assert DailySalesFact.objects.get(date=_day(1)).definition == 1
    daily_series.refresh_recent()
    assert daily_series.materialized(_day(DE), _day(ATE)) == serie


def test_a_falha_no_meio_nao_mistura_valores_e_o_proximo_ciclo_tenta_de_novo(serie, monkeypatch):
    def quebra(rows, **kwargs):
        type(DailySalesFact.objects).bulk_create(DailySalesFact.objects, rows[:4])
        raise RuntimeError("banco caiu")

    with monkeypatch.context() as queda:
        queda.setattr(DailySalesFact.objects, "bulk_create", quebra)
        with pytest.raises(RuntimeError):
            daily_series.refresh_recent()

    assert daily_sales(_day(DE), _day(ATE)) == serie
    assert set(DailySalesFact.objects.values_list("definition", flat=True)) == {1}
    daily_series.refresh_recent()
    assert daily_series.materialized(_day(DE), _day(ATE)) == serie
