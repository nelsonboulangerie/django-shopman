"""A sonda que a plataforma olha também barra o banco à frente do código (#4554, #5343).

A readiness do ``web-operator`` na DigitalOcean é o ``/health/database/``, não o ``/health/ready/``. O
rollback pelo botão da plataforma sobe código antigo sem o PRE_DEPLOY; ele só não entra no ar se a sonda
que a plataforma lê reprovar. Ela reprova só por "o código não serve neste banco": migração pendente,
erro de leitura do grafo e o banco que andou depois de o processo ficar pronto (deploy em curso) não
tiram a única instância do ar.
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
    monkeypatch.setattr(health, "_db_ahead_verified", False, raising=False)
    return health


def _apply_unknown_migration() -> None:
    MigrationRecorder(connection).record_applied("shop", "9999_do_futuro")


def _database_probe(client):
    return client.get(reverse("health-database"))


@pytest.mark.django_db
def test_rollback_sobre_banco_a_frente_nao_fica_pronto(client, health, monkeypatch):
    logged: list[str] = []
    monkeypatch.setattr(health.logger, "warning", lambda msg, *args, **kw: logged.append(msg % args))
    _apply_unknown_migration()
    response = _database_probe(client)
    assert response.status_code == 503
    assert response.json()["checks"].get("db_ahead") == "fail"
    assert "9999_do_futuro" not in response.content.decode()  # o motivo fica no log, não no público
    # A recusa no log diz o que aconteceu e o que fazer (O1): a lista, o runbook e a confirmação.
    refusal = " ".join(logged)
    assert "shop.9999_do_futuro" in refusal
    assert "rollback-de-deploy.md" in refusal and ACK_ENV in refusal


@pytest.mark.django_db
def test_confirmacao_cala_a_sonda_da_plataforma(client, health, monkeypatch):
    _apply_unknown_migration()
    monkeypatch.setenv(ACK_ENV, "rollback 2026-01-01T00:00:00Z, conferido no runbook")
    assert _database_probe(client).status_code == 200


@pytest.mark.django_db
def test_deploy_em_curso_nao_derruba_a_instancia_que_ja_estava_pronta(client, health):
    """O release migra antes de a instância nova subir: a antiga, já pronta, segue no ar até a troca."""
    assert _database_probe(client).status_code == 200
    _apply_unknown_migration()
    assert _database_probe(client).status_code == 200


@pytest.mark.django_db
def test_migracao_pendente_nao_tira_do_ar(client, health):
    recorder = MigrationRecorder(connection)
    last = recorder.migration_qs.filter(app="shop").order_by("-id").first()
    recorder.record_unapplied("shop", last.name)
    assert _database_probe(client).status_code == 200


@pytest.mark.django_db
def test_erro_ao_ler_o_grafo_nao_tira_do_ar(client, health, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("grafo ilegível")

    monkeypatch.setattr(health.migration_safety, "collect_ahead", broken)
    response = _database_probe(client)
    assert response.status_code == 200
    assert response.json()["checks"].get("db_ahead") == "skipped"
    assert health._db_ahead_verified is False  # erro não vira "ok" guardado: a próxima sonda mede de novo
