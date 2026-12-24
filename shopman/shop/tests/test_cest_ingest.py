"""O CEST entra sozinho, pelo mesmo caminho da NCM: lido do branch de dado, com aviso quando para (DEV-2026-1621)."""

from __future__ import annotations

import hashlib
import json
import time
from datetime import timedelta

import pytest
from django.core.cache import cache
from django.core.management import call_command
from django.utils import timezone
from shopman.fiscalman import cest_table, table_versions
from shopman.fiscalman.models import FiscalTableVersion
from shopman.fiscalman.official_sources import CEST_URL
from shopman.watchman.contracts import CheckContext, Status
from shopman.watchman.registry import build_registry

from shopman.shop.services import fiscal_sources

pytestmark = pytest.mark.django_db(transaction=True)
SOURCE = "https://raw.githubusercontent.com/nelsonboulangerie/django-shopman/refs/heads/dados/cest/cest.json"


@pytest.fixture(autouse=True)
def _deploy(settings):
    settings.SHOPMAN_ENVIRONMENT = "staging"

    def forget():
        cache.clear()
        getattr(table_versions, "_active", {}).clear()
        table_versions.forget()

    forget()
    yield
    forget()
    if hasattr(cest_table, "_version"):
        cest_table._version.cache_clear()


@pytest.fixture
def github(monkeypatch):
    """O branch de dado responde a tabela do pacote com as mudanças pedidas, ou não responde."""
    def answer(*, change=0, drop=0, days_ago=0, down=None):
        header, *lines = cest_table.shipped_table("cest").splitlines()
        table = [header, *(f"{line} (nova)" if n < change else line for n, line in enumerate(lines[drop:]))]
        day = timezone.localdate() - timedelta(days=days_ago)
        body = json.dumps({"url": CEST_URL, "act": "Convênio ICMS 1/27", "checked_on": day.isoformat(), "rows": len(table) - 1,
                           "sha256": hashlib.sha256(("\n".join(table) + "\n").encode()).hexdigest(), "table": table})

        def fetch(url):
            if url != SOURCE or down:
                raise fiscal_sources.SourceUnavailable(down or "não aceitou conexão em 15 s")
            return fiscal_sources.Fetched(body.encode(), 0.4)

        monkeypatch.setattr(fiscal_sources, "fetch", fetch)
        cache.delete_many([f"fiscal_sources:ingest:{name}" for name in fiscal_sources.SOURCES])
        call_command("check_fiscal_sources")
        return fiscal_sources.last_check("cest")
    return answer


def _run():
    check = next(c for c in build_registry().for_profile("alerting") if c.id == "cest_checked")
    return check.run(CheckContext(profile="alerting", deadline=time.monotonic() + 20))


def _package_is(days_old, monkeypatch):
    day = (timezone.localdate() - timedelta(days=days_old)).isoformat()
    sources = cest_table.table_sources()
    monkeypatch.setattr(cest_table, "table_sources", lambda: {**sources, "cest": {**sources["cest"], "read_on": day}})


def test_a_change_of_confaz_is_in_use_after_the_weekly_round_without_a_deploy(github):
    last = github(change=1)
    assert last.get("outcome") == "applied", "o CEST só chega por deploy"
    code = cest_table.shipped_table("cest").splitlines()[1].split("\t")[0]
    assert cest_table._cest_table()[code][-1].description.endswith("(nova)") and _run().status is Status.PASS


def test_a_code_that_vanished_waits_for_a_person_and_the_alert_says_so(github):
    assert github(drop=1).get("outcome") == "suspect", "o CEST só chega por deploy"
    assert "1 códigos retirados" in _run().evidence["operator_where"]
    table_versions.reactivate(FiscalTableVersion.objects.get(), by="dono")
    assert _run().status is Status.PASS


def test_the_day_that_counts_is_when_confaz_was_read_and_not_when_the_file_was(github, monkeypatch):
    """A máquina no Brasil parou: o arquivo continua lá e responde todo dia, com a data velha."""
    _package_is(90, monkeypatch)
    github(days_ago=45)
    assert _run().status is Status.PASS, "a data da conferência não chega sem deploy"
    github(days_ago=46)
    assert _run().status is Status.PASS, "arquivo mais velho não faz a data andar para trás"
    cache.delete("fiscal_sources:good:cest")
    github(days_ago=46)
    where = _run().evidence["operator_where"]
    day = timezone.localdate() - timedelta(days=46)
    assert f"{day:%d/%m/%Y}" in where and "parou de publicar" in where


@pytest.mark.parametrize("routine_ran", [True, False])
def test_the_branch_gone_or_the_routine_stopped_becomes_an_alert_too(github, monkeypatch, routine_ran):
    _package_is(46, monkeypatch)
    if routine_ran:
        github(down="respondeu HTTP 404")
    where = _run().evidence["operator_where"]
    assert ("respondeu HTTP 404" if routine_ran else "a rotina não rodou") in where
