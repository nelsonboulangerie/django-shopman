"""A limpeza da virada com um worker gravando no meio, em duas conexões PostgreSQL.

A gravação de fora espera a limpeza terminar, entra depois dela, e a limpeza grava. Se é a
limpeza que espera por uma linha presa, ela para no prazo, avisa e não grava nada.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import monotonic

import pytest
from django.contrib.auth.models import Group
from django.db import OperationalError, close_old_connections, connection, connections, transaction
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


@requires_postgres
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("step", ["delete", "commit"])
def test_linha_presa_por_outro_processo_para_a_limpeza_sem_gravar(monkeypatch, step):
    Directive.objects.create(topic="rehearsal", payload={})
    Group.objects.create(name="linha presa no commit")
    held = Directive if step == "delete" else Group
    models = synthetic_purge.check_policy()
    before = synthetic_purge._count_all(models, connection)
    holding, release = Event(), Event()

    def hold_the_row() -> None:
        close_old_connections()
        try:
            with transaction.atomic():
                held.objects.select_for_update().get()
                holding.set()
                release.wait(60)
        finally:
            connections.close_all()

    real_commit = connections["default"].commit

    def commit_that_waits_for_the_row() -> None:
        held.objects.select_for_update().get()
        real_commit()

    aborted = None
    with ThreadPoolExecutor(max_workers=1) as pool, monkeypatch.context() as patch:
        holder = pool.submit(hold_the_row)
        try:
            assert holding.wait(10)
            patch.setattr(synthetic_purge, "LOCK_TIMEOUT", "300 ms")
            if step == "commit":
                patch.setattr(connections["default"], "commit", commit_that_waits_for_the_row)
            try:
                synthetic_purge.run(apply=True)
            except (synthetic_purge.PurgeAborted, OperationalError) as exc:
                aborted = exc
        finally:
            release.set()
        holder.result(10)

    assert type(aborted) is synthetic_purge.PurgeAborted
    assert "nada foi gravado" in str(aborted)
    assert "lock timeout" in str(aborted)
    assert synthetic_purge._count_all(models, connection) == before


@requires_postgres
@pytest.mark.django_db(transaction=True)
def test_conexao_que_cai_no_commit_nao_afirma_que_nada_foi_gravado(monkeypatch):
    database = connections["default"]
    real_commit = database.commit

    def commit_and_drop() -> None:
        real_commit()
        database.connection.close()
        raise OperationalError("server closed the connection unexpectedly")

    with monkeypatch.context() as patch:
        patch.setattr(database, "commit", commit_and_drop)
        with pytest.raises(OperationalError, match="server closed"):
            synthetic_purge.run(apply=True)
