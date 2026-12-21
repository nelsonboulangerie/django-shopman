"""O ``PoolTimeout`` deixa o estado do pool guardado (#5584).

Em 21/12/2026, 01:24 UTC, um request do Admin no ``web-operator`` esperou 10 s por uma
conexão e caiu com ``PoolTimeout``. O alerta do 500 ficou no banco, mas dizia só o tipo,
o local e o rastro; o log do processo (pedidos da hora, avisos do pool) sumiu com o
deploy seguinte. Sem o estado do pool não dava para separar as causas: pool cheio de
requests em curso, conexão órfã, ou o processo sem conseguir conectar.

Agora o alerta (e o log, que sai antes de o alerta voltar ao banco) carrega o retrato do
pool no momento do erro. Estas provas rodam em qualquer banco; a de ponta a ponta, com
um pool de verdade esgotado, mora em ``test_pool_timeout_alert_postgres.py`` (gate de runtime).
"""

from __future__ import annotations

import logging

import pytest
from django.db import OperationalError
from django.test import Client, override_settings
from django.urls import path
from psycopg_pool import PoolTimeout

from shopman.backstage.models import OperatorAlert
from shopman.shop import pool_liveness
from shopman.shop.services import unhandled_errors


def pool_timeout(request):
    # O que o Django levanta quando o pool não entrega conexão no prazo.
    try:
        raise PoolTimeout("couldn't get a connection after 10.00 sec")
    except PoolTimeout as exc:
        raise OperationalError("couldn't get a connection after 10.00 sec") from exc


def other_error(request):
    raise OperationalError("relation does not exist")


urlpatterns = [
    path("pool-timeout/", pool_timeout),
    path("other-error/", other_error),
]


class _FullPool:
    """O pool do ``web-operator`` cheio: 8 de 8 conexões, nenhuma livre, 3 esperando."""

    def get_stats(self):
        return {
            "pool_min": 1,
            "pool_max": 8,
            "pool_size": 8,
            "pool_available": 0,
            "requests_waiting": 3,
            "connections_num": 20,
            "connections_ms": 900,
            "connections_errors": 2,
            "connections_lost": 1,
        }


@pytest.fixture(autouse=True)
def _reset_gate():
    unhandled_errors.reset_local_gate()
    yield
    unhandled_errors.reset_local_gate()


@pytest.fixture
def quiet_client():
    return Client(raise_request_exception=False)


@pytest.fixture
def pool_log(caplog):
    """As linhas do log do alerta (o logger ``shopman`` não propaga à raiz)."""
    logger = logging.getLogger(unhandled_errors.__name__)
    logger.addHandler(caplog.handler)
    caplog.handler.setLevel(logging.WARNING)
    yield caplog
    logger.removeHandler(caplog.handler)


@pytest.mark.django_db
@override_settings(ROOT_URLCONF=__name__)
def test_o_alerta_do_pool_timeout_guarda_o_estado_do_pool(quiet_client, monkeypatch, pool_log):
    monkeypatch.setattr(pool_liveness, "_process_pool", lambda: _FullPool())

    response = quiet_client.get("/pool-timeout/")

    assert response.status_code == 500
    detail = OperatorAlert.objects.get(type="unhandled_exception").technical_detail
    assert "Pool do processo: 8 de 8 conexões, 0 livres, 3 pedidos esperando." in detail
    # O psycopg_pool conta a tentativa antes de conectar e o tempo só na que deu certo: 900 ms / 18.
    assert (
        "20 tentativas de conectar, 2 falharam, 18 conexões criadas (média de 50 ms para conectar), 1 perdidas."
        in detail
    )
    assert "de thread viva" in detail and "de thread que já terminou" in detail
    assert any("db_pool_timeout" in r.getMessage() and "8 de 8 conexões" in r.getMessage() for r in pool_log.records)


@pytest.mark.django_db
@override_settings(ROOT_URLCONF=__name__)
def test_outro_erro_de_banco_nao_ganha_retrato_do_pool(quiet_client, monkeypatch):
    monkeypatch.setattr(pool_liveness, "_process_pool", lambda: _FullPool())

    quiet_client.get("/other-error/")

    detail = OperatorAlert.objects.get(type="unhandled_exception").technical_detail
    assert "Pool do processo" not in detail


@pytest.mark.django_db
@override_settings(ROOT_URLCONF=__name__)
def test_o_log_guarda_o_estado_mesmo_quando_o_alerta_nao_grava(quiet_client, monkeypatch, pool_log):
    """Pool ainda cheio: a gravação do alerta também cai, e o log é o que sobra."""
    from shopman.shop.adapters import alert as alert_adapter

    monkeypatch.setattr(pool_liveness, "_process_pool", lambda: _FullPool())

    def banco_fora(*args, **kwargs):
        raise OperationalError("couldn't get a connection after 10.00 sec")

    monkeypatch.setattr(alert_adapter, "recent_exists", banco_fora)

    response = quiet_client.get("/pool-timeout/")

    assert response.status_code == 500
    assert not OperatorAlert.objects.filter(type="unhandled_exception").exists()
    assert any("db_pool_timeout" in r.getMessage() and "0 livres" in r.getMessage() for r in pool_log.records)
