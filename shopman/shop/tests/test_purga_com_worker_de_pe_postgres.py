"""A limpeza da virada com um worker gravando no meio, em duas conexões PostgreSQL.

A gravação de fora espera a limpeza terminar, entra depois dela, e a limpeza grava.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import monotonic

import pytest
from django.db import close_old_connections, connection, connections
from shopman.orderman.models import Directive

from config import synthetic_purge

requires_postgres = pytest.mark.skipif(
    connection.vendor != "postgresql", reason="Requires independent PostgreSQL connections and table locks"
)


class _Writer:
    """O worker: grava uma linha pela própria conexão, sem saber da limpeza."""

    def __init__(self):
        self.started = Event()
        self.done = Event()
        self.pid = None

    def __call__(self) -> None:
        close_old_connections()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                self.pid = cursor.fetchone()[0]
                cursor.execute("SET lock_timeout = '30s'")
            self.started.set()
            Directive.objects.create(topic="worker.cycle", payload={})
        finally:
            self.done.set()
            connections.close_all()

    def finished_or_waiting(self) -> str:
        assert self.started.wait(10)
        deadline = monotonic() + 10
        while monotonic() < deadline:
            if self.done.is_set():
                return "gravou"
            with connection.cursor() as cursor:
                cursor.execute("SELECT cardinality(pg_blocking_pids(%s))", [self.pid])
                if cursor.fetchone()[0]:
                    return "esperando"
            Event().wait(0.01)
        return "parado"


@requires_postgres
@pytest.mark.django_db(transaction=True)
def test_worker_que_grava_no_meio_espera_e_a_limpeza_vale(monkeypatch):
    Directive.objects.create(topic="rehearsal", payload={})
    writer = _Writer()
    seen: list[str] = []
    retrack = synthetic_purge._retrack

    with ThreadPoolExecutor(max_workers=1) as pool:

        def worker_writes_now(models, coordinates):
            retrack(models, coordinates)
            pool.submit(writer)
            seen.append(writer.finished_or_waiting())

        monkeypatch.setattr(synthetic_purge, "_retrack", worker_writes_now)
        aborted = ""
        try:
            synthetic_purge.run(apply=True)
        except synthetic_purge.PurgeAborted as exc:
            aborted = str(exc)

    assert aborted == ""
    assert seen == ["esperando"]
    assert list(Directive.objects.values_list("topic", flat=True)) == ["worker.cycle"]
