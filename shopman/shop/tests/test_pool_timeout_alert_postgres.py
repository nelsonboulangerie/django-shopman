"""PoolTimeout de verdade deixa o retrato do pool no alerta (#5584).

Uma thread viva segura a única conexão de um pool de verdade; o request espera, cai com
``PoolTimeout``, e o alerta do 500 diz quem segurava. O pool do psycopg só existe no
PostgreSQL: este arquivo roda no gate de runtime (``scripts/run_runtime_tests.py``). As
provas de unidade moram em ``test_pool_timeout_alert.py``.
"""

from __future__ import annotations

import contextlib
import threading
import time

import pytest
from django.db import connection, connections
from django.http import HttpResponse
from django.test import Client, override_settings
from django.urls import path

from shopman.backstage.models import OperatorAlert
from shopman.shop.services import unhandled_errors

requires_postgres = pytest.mark.skipif(
    "sqlite" in connection.settings_dict.get("ENGINE", ""),
    reason="o pool do psycopg só existe no PostgreSQL",
)


def reads_the_database(request):
    with connections["default"].cursor() as cursor:
        cursor.execute("SELECT 1")
    return HttpResponse("ok")


urlpatterns = [path("db/", reads_the_database)]


@pytest.fixture(autouse=True)
def _reset_gate():
    unhandled_errors.reset_local_gate()
    yield
    unhandled_errors.reset_local_gate()


@contextlib.contextmanager
def _process_pool(*, max_size: int, timeout: float):
    """Liga o pool do processo (como ``config/settings.py`` com CONN_MAX_AGE=0)."""
    settings_dict = connections.settings["default"]
    saved = settings_dict["OPTIONS"], settings_dict["CONN_MAX_AGE"]
    connections["default"].close()
    settings_dict["OPTIONS"] = {**saved[0], "pool": {"min_size": 0, "max_size": max_size, "timeout": timeout}}
    settings_dict["CONN_MAX_AGE"] = 0
    try:
        yield
    finally:
        connections["default"].close()
        connections["default"].close_pool()
        settings_dict["OPTIONS"], settings_dict["CONN_MAX_AGE"] = saved


@requires_postgres
@pytest.mark.django_db(transaction=True)
@override_settings(ROOT_URLCONF=__name__)
def test_pool_esgotado_de_verdade_deixa_o_retrato_no_alerta():
    """Uma thread viva segura a única conexão; o request espera, cai, e o alerta diz quem segurava."""
    holding = threading.Event()

    def holder():
        with connections["default"].cursor() as cursor:
            cursor.execute("SELECT 1")
        holding.set()
        time.sleep(1.5)  # passa do prazo do request (1 s) e devolve antes de o alerta desistir
        connections["default"].close()

    with _process_pool(max_size=1, timeout=1.0):
        t = threading.Thread(target=holder, name="request-que-segura")
        t.start()
        assert holding.wait(timeout=10)
        response = Client(raise_request_exception=False).get("/db/")
        t.join(timeout=10)
        detail = OperatorAlert.objects.get(type="unhandled_exception").technical_detail

    assert response.status_code == 500
    assert "Pool do processo: 1 de 1 conexões, 0 livres" in detail
    assert "Conexões em uso: 1 de thread viva, 0 de thread que já terminou." in detail
