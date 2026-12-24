"""A NCM oficial entra sozinha toda semana, e o que não entrou vira aviso (DEV-2026-1605)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import timedelta

import pytest
from django.core.cache import cache
from django.core.management import call_command
from django.utils import timezone
from shopman.fiscalman import cest_table, table_versions
from shopman.fiscalman.classification import ProductFiscalClassification
from shopman.fiscalman.models import FiscalTableVersion
from shopman.offerman.models import Product
from shopman.watchman.contracts import CheckContext, Status
from shopman.watchman.registry import build_registry

from shopman.shop.services import fiscal_sources

pytestmark = pytest.mark.django_db(transaction=True)
NEW = "18069010"


@pytest.fixture(autouse=True)
def _deploy(settings):
    settings.SHOPMAN_ENVIRONMENT = "staging"

    def forget():
        cache.clear()
        table_versions.forget()
        table_versions._active.clear()
        cest_table._version.cache_clear()

    forget()
    yield
    forget()


@pytest.fixture
def siscomex(monkeypatch):
    """O Siscomex responde a tabela do pacote com as mudanças pedidas, ou o que se mandar."""
    def answer(*, add=(), drop=0, raw=None, down=None):
        rows = [line.split("\t") for line in cest_table.shipped_table("ncm").splitlines()[1:]]
        rows = [*rows[drop:], *add]
        body = raw if raw is not None else json.dumps({"Ato": "Resolução Gecex nº 999/2027", "Nomenclaturas": [
            {"Codigo": code, "Descricao": text, "Data_Inicio": _br(start), "Data_Fim": _br(end) or "31/12/9999"}
            for code, start, end, text in rows]})

        def fetch(url):
            if "siscomex" not in url or down:
                raise fiscal_sources.SourceUnavailable(down or "não aceitou conexão em 15 s")
            return fiscal_sources.Fetched(body.encode(), 1.0)

        monkeypatch.setattr(fiscal_sources, "fetch", fetch)
        cache.delete_many([f"fiscal_sources:ingest:{name}" for name in fiscal_sources.SOURCES])
        call_command("check_fiscal_sources")
        return fiscal_sources.last_check("ncm")
    return answer


def _br(iso):
    return "/".join(reversed(iso.split("-"))) if iso else ""


def _run(check_id):
    check = next((c for c in build_registry().for_profile("alerting") if c.id == check_id), None)
    assert check is not None, f"ninguém percebe: falta a sonda {check_id}"
    return check.run(CheckContext(profile="alerting", deadline=time.monotonic() + 20))


def _where(check_id):
    result = _run(check_id)
    assert result.status is Status.FAIL, result
    return result.evidence["operator_where"]


def test_a_new_code_is_in_use_after_the_weekly_round_without_a_deploy(siscomex):
    assert cest_table.ncm_warnings(NEW)
    last = siscomex(add=[(NEW, "2026-01-01", "", "Chocolate de teste")])
    assert last.get("outcome") == "applied", "a rotina só mede"
    assert last["changes"] == {"added": 1, "gone": 0, "changed": 0}
    assert cest_table.ncm_warnings(NEW) == [] and _run("ncm_ingest").status is Status.PASS


def test_the_same_table_says_same_and_waits_a_week(siscomex, monkeypatch):
    assert siscomex().get("outcome") == "same" and not FiscalTableVersion.objects.exists()
    monkeypatch.setattr(fiscal_sources, "fetch", lambda url: pytest.fail("pediu fora da vez"))
    call_command("check_fiscal_sources")


def test_a_cut_table_is_held_and_the_alert_closes_when_a_person_decides(siscomex):
    from shopman.backstage.models import OperatorAlert

    siscomex(drop=5000)
    assert "retida por mudar demais: " in _where("ncm_ingest")
    call_command("check_watchman_alerts")
    alert = OperatorAlert.objects.filter(message__contains="Tabela oficial da NCM").first()
    assert alert and "Tabelas oficiais" in alert.message and alert.severity != "critical"
    table_versions.reactivate(FiscalTableVersion.objects.get(), by="dono")
    assert _run("ncm_ingest").status is Status.PASS


def test_an_unknown_format_says_so_and_is_tried_again_the_same_day(siscomex):
    assert siscomex(raw="<html><script>x</script></html>").get("outcome") == "unreadable"
    assert "formato que não sei ler" in _where("ncm_ingest")
    assert not FiscalTableVersion.objects.exists() and cest_table.ncm_warnings("18069000") == []


@pytest.mark.parametrize("routine_ran", [True, False])
def test_two_weeks_without_a_good_reading_become_an_alert(siscomex, monkeypatch, routine_ran):
    assert _run("ncm_ingest").status is Status.PASS
    if routine_ran:
        siscomex(down="respondeu HTTP 503")
        assert _run("ncm_ingest").status is Status.PASS, "um dia fora do ar não é aviso"
    old = timezone.localdate() - timedelta(days=16)
    cache.set("fiscal_sources:good:ncm", old.isoformat(), None)
    monkeypatch.setattr(table_versions, "last_read_on", lambda table: old)  # a do pacote também envelheceu
    where = _where("ncm_ingest")
    assert f"{old:%d/%m/%Y}" in where and ("respondeu HTTP 503" if routine_ran else "a rotina não rodou") in where


def test_a_development_machine_never_alerts(settings):
    settings.SHOPMAN_ENVIRONMENT = "development"
    assert _run("ncm_ingest").status is Status.SKIPPED


def test_a_product_the_new_table_left_out_is_listed_and_never_changed(siscomex):
    def product(sku, ncm, **extra):
        return Product.objects.create(sku=sku, name=f"Item {sku}", base_price_q=100, metadata={"fiscal": {"ncm": ncm}}, **extra)

    code = cest_table.shipped_table("ncm").splitlines()[3].split("\t")[0].ljust(8, "0")
    codes = [line.split("\t")[0] for line in cest_table.shipped_table("ncm").splitlines()[1:12]]
    gone = next((c for c in codes if len(c) == 8), code)
    sold = product("ATINGIDO", gone)
    product("CERTO", "18069000")
    product("FORA-DE-LINHA", gone, is_published=False, is_sellable=False)
    assert _run("fiscal_codes").status is Status.PASS
    siscomex(drop=11)
    where = _where("fiscal_codes")
    assert "Item ATINGIDO (ATINGIDO)" in where and "CERTO" not in where and "FORA-DE-LINHA" not in where
    before = sold.metadata
    sold.refresh_from_db()
    assert sold.metadata == before


def test_the_downloader_works_without_django():
    """`scripts/conferir_cest.py` usa o mesmo `fetch` numa máquina sem o projeto configurado."""
    env = {key: value for key, value in os.environ.items() if key != "DJANGO_SETTINGS_MODULE"}
    env["PYTHONPATH"] = os.pathsep.join(filter(None, sys.path))
    done = subprocess.run([sys.executable, "-c", "from shopman.shop.services.fiscal_sources import fetch"],
                          env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr[-300:]


def test_the_annex_citing_a_replaced_ncm_still_covers_the_current_one():
    """#5848: o Anexo cita 8521.90.90, que a nomenclatura trocou por 8521.90.00."""
    assert cest_table.cest_ncm_warnings("85219000", "0106201") == []


def test_a_crooked_cest_does_not_hide_the_ncm_warning():
    """#5848: o formato torto do CEST engolia o aviso de NCM fora da nomenclatura."""
    assert ProductFiscalClassification(ncm="99999999", cest="123").warnings()


def test_a_redirect_that_writes_the_port_still_allows_the_next_hop():
    """#5848: depois de um salto com ``:443`` escrito, o relativo era recusado como se saísse do host."""
    host = "https://portalunico.siscomex.gov.br"
    try:
        hop = fiscal_sources._next_hop(f"{host}:443/a", "/b")
    except fiscal_sources.SourceUnavailable as error:
        hop = str(error)
    assert hop == f"{host}:443/b"
    with pytest.raises(fiscal_sources.SourceUnavailable):
        fiscal_sources._next_hop(f"{host}:443/a", "https://portalunico.siscomex.gov.br:444/b")
