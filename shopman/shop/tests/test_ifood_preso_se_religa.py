"""O ``ifood_poll`` preso se encerra para a plataforma subir outro; iFood lento ou fora do ar não o encerra.

Os outros dois trabalhadores já tinham cão de guarda. Este não: preso, ficava parado até alguém o reiniciar, e o
iFood cancela em 8 min o pedido que ninguém aceita.
"""

from __future__ import annotations

import functools
import os
import signal
import threading
import time

import pytest
import requests
from django.core.cache import cache
from shopman.orderman.management.commands.process_directives import WATCHDOG_EXIT_CODE, Watchdog

from shopman.backstage.models import OperatorAlert
from shopman.shop.management.commands import ifood_poll
from shopman.shop.services import ifood_auth
from shopman.shop.tests.test_ifood_poll_health import (  # noqa: F401
    _beat_ago,
    _check,
    _open_alerts,
    _so_o_ifood_no_perfil,
)

pytestmark = pytest.mark.django_db
LIMIT = 1.5


@pytest.fixture
def worker(monkeypatch, settings):
    """O laço de verdade, com o prazo de 5 min encurtado para 1,5 s. ``exits`` guarda (código, onde estava)."""
    settings.SHOPMAN_IFOOD = {"client_id": "c", "client_secret": "s", "retry_backoff": 0.01, "token_retry_backoff": 0.01}
    command, exits, causes, freed = ifood_poll.Command(), [], [], threading.Event()
    assert getattr(ifood_poll, "STUCK_SECONDS", 300) == 300
    monkeypatch.setattr(ifood_poll, "STUCK_SECONDS", LIMIT, raising=False)
    monkeypatch.setattr(ifood_poll, "Watchdog", functools.partial(Watchdog, poll_seconds=0.02), raising=False)
    monkeypatch.setattr(ifood_poll, "record_stuck", causes.append, raising=False)
    monkeypatch.setattr(ifood_poll, "close_old_connections", lambda: None)
    monkeypatch.setattr(signal, "signal", lambda *a: None)
    monkeypatch.setattr(os, "_exit", lambda code: (exits.append(code), freed.set()))
    ifood_auth._cache.update(token=None, expires_at=0.0)
    cache.clear()
    yield command, exits, causes, freed
    ifood_auth._cache.update(token=None, expires_at=0.0)


def test_laco_preso_encerra_o_processo_no_prazo_e_diz_onde_estava(worker, monkeypatch):
    command, exits, causes, freed = worker

    def preso_no_evento():
        freed.wait(LIMIT * 4)
        command._stop = True

    monkeypatch.setattr(command, "_tick", preso_no_evento)
    started = time.monotonic()
    command.handle(watch=True, interval=1)

    assert exits == [WATCHDOG_EXIT_CODE], "o laço preso não encerrou o processo"
    assert LIMIT <= time.monotonic() - started < LIMIT * 3
    assert "preso_no_evento" in causes[0]


def _lento(url, **kwargs):
    time.sleep(LIMIT * 0.4)
    response = requests.Response()
    response.status_code = 503
    return response


def _fora(url, **kwargs):
    time.sleep(LIMIT * 0.4)
    raise requests.ConnectTimeout("iFood fora do ar")


@pytest.mark.parametrize(("onde", "ifood"), [("get", _lento), ("post", _fora)])  # a consulta e a credencial
def test_ifood_lento_ou_fora_do_ar_nao_encerra(worker, monkeypatch, onde, ifood):
    command, exits, _causes, _freed = worker
    if onde == "get":
        monkeypatch.setattr(ifood_auth, "headers_with_reason", lambda extra=None: ({"Authorization": "x"}, ""))
    monkeypatch.setattr(requests, onde, ifood)
    tick, durations = command._tick, []

    def medido():
        started = time.monotonic()
        tick()
        durations.append(time.monotonic() - started)
        command._stop = True

    monkeypatch.setattr(command, "_tick", medido)
    command.handle(watch=True, interval=1)

    assert durations[0] > LIMIT, "a volta tem de passar do prazo, senão o teste não prova nada"
    assert exits == []


def _record(where: str) -> None:
    getattr(ifood_poll, "record_stuck", lambda where: None)(where)


@pytest.mark.usefixtures("_so_o_ifood_no_perfil")
@pytest.mark.parametrize("ja_avisado", [True, False])
def test_a_causa_entra_num_aviso_so_que_fecha_quando_o_ifood_responde(settings, ja_avisado):
    settings.SHOPMAN_IFOOD = {"client_id": "c", "client_secret": "s"}
    if ja_avisado:
        _beat_ago(300)
        _check()

    _record("ifood_events.py, linha 10, em poll")

    assert _open_alerts().count() == 1
    alert = _open_alerts().get()
    assert "a reiniciou sozinho" in alert.message and "Portal do Parceiro" in alert.message
    assert "ifood_events.py, linha 10" in alert.technical_detail and alert.severity == "critical"

    _beat_ago(5)
    _check()
    assert not _open_alerts().exists() and OperatorAlert.objects.filter(type="ifood_poll_stale").count() == 1
