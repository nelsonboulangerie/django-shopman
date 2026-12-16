"""Prontidão com o banco à frente do código: o rollback que pula o ``release`` não fica pronto.

O botão de rollback da plataforma duplica um deployment antigo; se ele não roda o PRE_DEPLOY, o
``migration_safety`` não decide nada e o código antigo subiria sobre o schema novo. A prontidão usa a
mesma régua (``collect_ahead``) e reprova, então a plataforma não põe a instância no ar. Só se cala com
a confirmação ``SHOPMAN_DB_AHEAD_ACK``; aqui sem prazo, para o processo que subiu confirmado não cair
num restart.
"""

from __future__ import annotations

import pytest
from django.db import connection
from django.db.migrations.recorder import MigrationRecorder
from django.urls import reverse

ACK_ENV = "SHOPMAN_DB_AHEAD_ACK"


@pytest.fixture
def health(monkeypatch):
    from shopman.shop.views import health

    monkeypatch.delenv(ACK_ENV, raising=False)
    monkeypatch.setattr(health, "_migrations_verified", False)
    return health


def _apply_unknown_migration() -> None:
    MigrationRecorder(connection).record_applied("shop", "9999_do_futuro")


@pytest.mark.django_db
def test_banco_a_frente_reprova_a_prontidao(client, health):
    _apply_unknown_migration()
    response = client.get(reverse("health-ready"))
    assert response.status_code == 503
    assert response.json()["checks"]["migrations"] == "fail"
    assert "9999_do_futuro" not in response.content.decode()  # o motivo fica no log, não no público


@pytest.mark.django_db
def test_motivo_do_diagnostico_e_o_banco_a_frente(health):
    _apply_unknown_migration()
    assert health._check_migrations() == ("fail", "db_ahead_of_code")
    assert health._migrations_verified is False


@pytest.mark.django_db
def test_reprova_nao_fica_guardada(health):
    _apply_unknown_migration()
    assert health._check_migrations() == ("fail", "db_ahead_of_code")
    MigrationRecorder(connection).record_unapplied("shop", "9999_do_futuro")
    assert health._check_migrations() == ("ok", None)


@pytest.mark.django_db
def test_confirmacao_cala_a_prontidao_mesmo_antiga(client, health, monkeypatch):
    """A confirmação vale sem prazo aqui: um restart dias depois do rollback confirmado não derruba a loja."""
    _apply_unknown_migration()
    monkeypatch.setenv(ACK_ENV, "rollback 2026-01-01T00:00:00Z, conferido no runbook")
    response = client.get(reverse("health-ready"))
    assert response.status_code == 200
    assert response.json()["checks"]["migrations"] == "ok"
