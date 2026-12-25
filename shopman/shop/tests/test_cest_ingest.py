"""O CEST entra sozinho, lido no CONFAZ por um leitor nosso em São Paulo (DEV-2026-1621).

A rede é de mentira: a porta do Google, que recusa quem chega sem credencial, e a página do CONFAZ, com a marcação dela.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import re
import time
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests
import urllib3
from django.core.cache import cache
from django.core.management import call_command
from django.utils import timezone
from shopman.fiscalman import cest_table, official_sources, table_versions
from shopman.fiscalman.models import FiscalTableVersion
from shopman.watchman.contracts import CheckContext, Status
from shopman.watchman.registry import build_registry

from shopman.shop.models import Shop
from shopman.shop.services import fiscal_sources

pytestmark = pytest.mark.django_db(transaction=True)
MAIN = Path(__file__).parents[3] / "tools/cest-reader/main.py"
URL = "https://cest-reader-123.southamerica-east1.run.app"
KEY = {"client_email": "loja@projeto.iam.gserviceaccount.com", "private_key": "chave-secreta", "token_uri": "https://oauth2.test/token"}


def page(*, change=0, drop=0) -> bytes:
    """Os 25 anexos, com um código em cada um e mais um no último, que é o que some."""
    def row(*cells):
        return "<tr>" + "".join(f'<td><p class="A7-2Tabelajustificado">{cell}</p></td>' for cell in cells) + "</tr>"

    parts = []
    for n, annex in enumerate(official_sources.ANNEXES, start=1):
        rows = [row("1.0", f"{n:02d}.001.00", "2202.10.00", f"Item {annex}{' (novo)' if n <= change else ''}")]
        rows += [row("2.0", f"{n:02d}.002.00", "2203", "Outro")] if n == 25 and not drop else []
        parts.append(f"<p>ANEXO {annex}</p><p>T</p><table>{row('ITEM', 'CEST', 'NCM/SH', 'DESCRIÇÃO')}{''.join(rows)}</table>")
    return f"<html>{''.join(parts)}</body></html>\n".encode()


@pytest.fixture(autouse=True)
def _deploy(settings, monkeypatch):
    settings.SHOPMAN_ENVIRONMENT = "staging"
    settings.SHOPMAN_GOOGLE_MERCHANT = {"service_account_b64": base64.b64encode(json.dumps(KEY).encode()).decode()}
    Shop.objects.all().delete()
    Shop.objects.create(name="Casa", defaults={"fiscal_sources": {"cest_reader_url": URL}})

    def forget():
        cache.clear()
        table_versions.forget()
        for each in (getattr(table_versions, "_active", None), getattr(cest_table, "_version", None)):
            getattr(each, "clear", getattr(each, "cache_clear", int))()

    forget()
    shipped = cest_table.shipped_table
    ours = official_sources.to_tsv(official_sources.read_cest(page().decode(), timezone.localdate().isoformat())[0])
    monkeypatch.setattr(cest_table, "shipped_table", lambda name: ours if name == "cest" else shipped(name))
    yield
    forget()


@pytest.fixture
def reader(monkeypatch):
    """Roda a semana; ``door`` é o que chega do leitor no lugar da página: ``(corpo, status, Confaz-Error)``."""
    def week(*, door=None, **changes):
        week.claims, week.sent = {}, []

        def send(self, request, **kwargs):
            week.sent.append(request)
            body, status, error = b"", 503, ""
            if request.url.rstrip("/") == URL:
                allowed = request.headers.get("Authorization") == "Bearer cracha"
                body, status, error = door or ((page(**changes), 200, "") if allowed else (b"", 403, ""))
            headers = {"Confaz-Error": error} if error else {}
            response = requests.Response()
            response.status_code, response.url, response.request = status, request.url, request
            response.headers.update(headers)
            response.raw = urllib3.HTTPResponse(io.BytesIO(body), headers=headers, preload_content=False)
            return response

        token = SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"id_token": "cracha"})
        monkeypatch.setattr("jwt.encode", lambda claims, *a, **k: week.claims.update(claims) or "assinado")
        monkeypatch.setattr(requests, "post", lambda *a, **k: token)
        monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)
        cache.delete_many([f"fiscal_sources:ingest:{name}" for name in fiscal_sources.SOURCES])
        call_command("check_fiscal_sources")
        return fiscal_sources.last_check("cest")
    return week


def _run():
    check = next(c for c in build_registry().for_profile("alerting") if c.id == "cest_checked")
    return check.run(CheckContext(profile="alerting", deadline=time.monotonic() + 20))


def test_a_change_of_confaz_is_in_use_after_the_weekly_round_without_a_deploy(reader):
    last = reader(change=1)
    assert last.get("outcome") == "applied", last
    assert last["changes"] == {"added": 0, "gone": 0, "changed": 1} and _run().status is Status.PASS
    assert cest_table._cest_table()["0100100"][-1].description == "Item II (novo)"


def test_the_pass_only_opens_the_reader_and_never_reaches_the_log(reader, caplog, monkeypatch):
    for name in ("shopman", "shopman.operational"):  # não propagam: sem isto o caplog fica vazio
        monkeypatch.setattr(logging.getLogger(name), "propagate", True)
    with caplog.at_level(logging.DEBUG):
        assert reader().get("outcome") == "same"
    logged = str([vars(record) for record in caplog.records])
    assert "fiscal_sources.checked" in logged, "o log não foi capturado, e a conferência abaixo não provaria nada"
    assert reader.claims["target_audience"] == URL and "scope" not in reader.claims
    others = [r for r in reader.sent if r.url.rstrip("/") != URL]
    assert others and not any("Authorization" in r.headers for r in others), "a credencial foi para outro endereço"
    assert "cracha" not in logged and KEY["private_key"] not in logged


def test_a_code_that_vanished_waits_for_a_person_even_if_the_next_reading_fails(reader):
    assert reader(drop=1).get("outcome") == "suspect"
    assert "1 códigos retirados" in _run().evidence["operator_where"]
    for door in ((b"", 404, ""), (b"<html>lixo</html>", 200, "")):
        reader(door=door)
        assert "1 códigos retirados" in _run().evidence["operator_where"], "a falha da semana seguinte escondeu a retida"
    cache.clear()
    assert "1 códigos retirados" in _run().evidence["operator_where"], "cache limpo escondeu a retida"
    table_versions.reactivate(FiscalTableVersion.objects.get(), by="dono")
    assert _run().status is Status.PASS


@pytest.mark.parametrize(("door", "says"), [
    ((b"", 404, ""), "o leitor em São Paulo falhou: respondeu HTTP 404"),
    ((b"", 403, ""), f"o Google recusou a conta {KEY['client_email']}"),
    ((b"", 502, "http-503"), "o CONFAZ respondeu HTTP 503"),
    ((b"", 502, "cut"), "o CONFAZ mandou a página cortada"),
    ((b"", 502, "<script>"), "o CONFAZ falhou por motivo que não conheço"),
    ((page().replace(b"<p>ANEXO XX</p>", b""), 200, ""), "anexo faltando na página do CONFAZ: XX"),
])
def test_each_failure_says_whose_it_is_and_keeps_the_table(reader, door, says):
    assert says in reader(door=door).get("reason", "") and not FiscalTableVersion.objects.exists()


def test_a_key_google_refuses_says_so_and_the_other_table_still_comes(reader, settings):
    settings.SHOPMAN_GOOGLE_MERCHANT = {}
    assert "o Google não deu a credencial" in reader()["reason"]
    assert fiscal_sources.last_check("ncm"), "a falha de uma fonte calou a outra"


def test_the_shop_knows_every_reason_the_reader_gives():
    given = set(re.findall(r'_failed\("([^"]+)"\)', MAIN.read_text(encoding="utf-8")))
    assert given and given == set(getattr(fiscal_sources, "CONFAZ_ERRORS", ()))


@pytest.mark.parametrize(("address", "says"), [("", "ainda não foi configurado"), ("https://exemplo.com", "não é o endereço")])
def test_without_a_reader_the_package_is_in_use_and_only_the_age_alerts(reader, monkeypatch, address, says):
    Shop.objects.update(defaults={"fiscal_sources": {"cest_reader_url": address}})
    assert says in reader()["reason"] and not any("run.app" in r.url for r in reader.sent)
    assert _run().status is Status.PASS
    old = timezone.localdate() - timedelta(days=46)
    monkeypatch.setattr(table_versions, "last_read_on", lambda table: old)
    where = _run().evidence["operator_where"]
    assert f"{old:%d/%m/%Y}" in where and says in where


@pytest.mark.parametrize(("typed", "stored"), [(f" {URL}/ ", {"cest_reader_url": URL}), ("", None), ("http://x.run.app", "erro"),
                                               ("https://x.run.app.exemplo.com", "erro"), ("https://a@x.run.app", "erro")])
def test_the_address_is_typed_in_integrations_and_only_cloud_run_is_accepted(typed, stored):
    from shopman.shop.admin.shop import _INTEGRATIONS_FIELDSETS, _section_form

    data = {"defaults_cest_reader_url": typed, "history_change_reason": "leitor"}
    form = _section_form(_INTEGRATIONS_FIELDSETS)(data=data, instance=Shop.objects.get())
    if stored == "erro":
        assert "defaults_cest_reader_url" in form.errors
    else:
        assert form.is_valid(), form.errors
        assert form.save().defaults.get("fiscal_sources") == stored
