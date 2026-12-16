"""Banco à frente do código: o release recusa subir código que não conhece migração já aplicada.

O rollback por cima de migração é o caso: o banco já aplicou ``shop.0156_x`` e o deploy põe no ar o código de
antes, que não a tem. O ``migrate`` não faz nada (não há pendente) e o código antigo roda sobre o schema novo. O
``migration_safety``, que o job ``release`` roda antes do ``migrate``, passa a recusar, salvo confirmação
explícita e recente em ``SHOPMAN_DB_AHEAD_ACK``.

Os testes simulam o banco à frente gravando a linha no ``django_migrations`` do banco de teste (dentro da
transação do teste, que volta no fim).
"""

from __future__ import annotations

import datetime

import pytest
from django.core.management import CommandError, call_command
from django.db import connection
from django.db.migrations.recorder import MigrationRecorder

ACK_ENV = "SHOPMAN_DB_AHEAD_ACK"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in ("SHOPMAN_ADR015_FORCE", "SHOPMAN_GO_LIVE", "SHOPMAN_MIGRATION_BACKUP_REF", ACK_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SHOPMAN_ADR015_FORCE", "0")  # pré-go-live: a trava vale mesmo assim


def _apply(app: str, name: str, applied: datetime.datetime | None = None) -> None:
    recorder = MigrationRecorder(connection)
    recorder.record_applied(app, name)
    if applied is not None:
        recorder.migration_qs.filter(app=app, name=name).update(applied=applied)


_LONG_AGO = datetime.datetime(2000, 1, 1, tzinfo=datetime.UTC)


def _refusal(*args: str) -> str | None:
    """A mensagem da recusa, ou ``None`` quando o comando deixa passar (assim o main falha por assertion)."""
    try:
        call_command("migration_safety", *args)
    except CommandError as exc:
        return str(exc)
    return None


def _instant(hours_ago: float) -> str:
    when = datetime.datetime.now(datetime.UTC) - datetime.timedelta(hours=hours_ago)
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.mark.django_db
def test_banco_a_frente_recusa_o_deploy_e_nomeia_a_migracao(capsys):
    _apply("shop", "9999_do_futuro")
    recusa = _refusal()
    saida = capsys.readouterr().out
    assert recusa is not None
    assert "shop.9999_do_futuro" in saida
    assert ACK_ENV in saida  # diz o que fazer, não só que recusou
    assert "rollback-de-deploy" in recusa


@pytest.mark.django_db
def test_banco_a_frente_com_confirmacao_recente_passa(monkeypatch, capsys):
    _apply("shop", "9999_do_futuro")
    monkeypatch.setenv(ACK_ENV, f"rollback confirmado {_instant(1)}")
    call_command("migration_safety")
    assert "shop.9999_do_futuro" in capsys.readouterr().out


@pytest.mark.django_db
def test_confirmacao_vencida_volta_a_recusar(monkeypatch):
    _apply("shop", "9999_do_futuro")
    monkeypatch.setenv(ACK_ENV, f"rollback confirmado {_instant(30)}")
    assert _refusal() is not None


@pytest.mark.django_db
def test_historia_abaixo_da_ponta_do_codigo_nao_segura(capsys):
    """Linha velha que um squash deixou (como as 39 ``shop.0023..0044`` do alpha) não é banco à frente."""
    _apply("shop", "0030_substituida_por_squash", applied=_LONG_AGO)
    call_command("migration_safety")
    assert "migration-safety: clear" in capsys.readouterr().out


@pytest.mark.django_db
def test_numero_de_buraco_aplicado_depois_da_ponta_recusa(capsys):
    """Migração nova que usou um número vago (``0030`` depois da ``0155``) e já foi aplicada: é banco à frente."""
    _apply("shop", "0030_nova_num_buraco")
    assert _refusal() is not None
    assert "shop.0030_nova_num_buraco" in capsys.readouterr().out


@pytest.mark.django_db
def test_app_que_o_codigo_nao_tem_nao_segura(capsys):
    _apply("app_removido", "0001_initial")
    call_command("migration_safety")
    assert "migration-safety: clear" in capsys.readouterr().out


@pytest.mark.django_db
def test_modo_report_relata_e_nao_recusa(capsys):
    _apply("shop", "9999_do_futuro")
    call_command("migration_safety", "--report")
    saida = capsys.readouterr().out
    assert "migration-safety: blocked" in saida
    assert "shop.9999_do_futuro" in saida
