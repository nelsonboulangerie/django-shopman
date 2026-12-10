"""A migração do detalhe técnico não perde o rastro na ida nem no rollback (K2)."""

from __future__ import annotations

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

ANTES = [("backstage", "0104_alter_bialertrule_cooldown_minutes_and_more")]
DEPOIS = [("backstage", "0105_operatoralert_technical_detail")]
RASTRO = "ValueError: rastro que nao pode sumir"


@pytest.fixture(autouse=True)
def _restore_head():
    yield
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


@pytest.mark.django_db(transaction=True)
def test_migracao_move_o_rastro_e_devolve_no_rollback():
    executor = MigrationExecutor(connection)
    executor.migrate(ANTES)
    apps = executor.loader.project_state(ANTES).apps
    alert = apps.get_model("backstage", "OperatorAlert").objects.create(
        type="unhandled_exception",
        severity="error",
        audience="operations",
        message=RASTRO,
    )

    executor = MigrationExecutor(connection)
    executor.migrate(DEPOIS)
    apps = executor.loader.project_state(DEPOIS).apps
    moved = apps.get_model("backstage", "OperatorAlert").objects.get(pk=alert.pk)
    assert moved.technical_detail == RASTRO
    assert moved.message.startswith("Não foi possível concluir uma ação")

    executor = MigrationExecutor(connection)
    executor.migrate(ANTES)
    apps = executor.loader.project_state(ANTES).apps
    rolled_back = apps.get_model("backstage", "OperatorAlert").objects.get(pk=alert.pk)
    assert rolled_back.message == RASTRO
