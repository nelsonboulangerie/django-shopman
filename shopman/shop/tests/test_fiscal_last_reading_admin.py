"""Admin, Fiscal, Tabelas oficiais diz quando cada fonte foi lida, no que deu e quando se lê de novo (DEV-2026-1675).

Leitura que vem igual não cria versão: em 25/12/2026 o CEST foi lido no alpha e só o registro do Cloud Run provou.
"""

from __future__ import annotations

import html
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone
from shopman.fiscalman import table_versions
from shopman.fiscalman.models import FiscalTableVersion

from shopman.shop.models import Shop
from shopman.shop.services import fiscal_sources

pytestmark = pytest.mark.django_db
NOW = datetime(2026, 12, 25, 17, 51, tzinfo=ZoneInfo("America/Sao_Paulo"))
EMPTY = {"added": [], "gone": [], "changed": []}


@pytest.fixture
def clock(monkeypatch, settings, client):
    settings.SHOPMAN_ENVIRONMENT = "staging"
    Shop.objects.create(name="Loja")
    client.force_login(get_user_model().objects.create_superuser("dono", password="x"))
    cache.clear()
    monkeypatch.setattr(table_versions, "last_read_on", lambda table: date(2026, 4, 1))

    def at(moment):
        monkeypatch.setattr(timezone, "now", lambda: moment)

    at(NOW)
    yield at
    cache.clear()
    table_versions.forget()


@pytest.fixture
def read(monkeypatch):
    """Roda a rotina: ``cest`` é o que a leitura do CEST vira; a NCM não responde."""
    def run(cest):
        def fetch():
            if isinstance(cest, BaseException):
                raise cest
            return fiscal_sources.Fetched(b"pagina", 1.3)

        def siscomex(url):
            raise fiscal_sources.SourceUnavailable("não aceitou conexão em 15 s")

        monkeypatch.setattr(fiscal_sources, "fetch_cest", fetch)
        monkeypatch.setattr(fiscal_sources, "fetch", siscomex)
        monkeypatch.setattr(table_versions, "ingest_cest", lambda raw, today: cest)
        call_command("check_fiscal_sources")
    return run


def _row(client, label: str) -> str:
    """A linha da tabela no painel, como texto corrido."""
    page = client.get(reverse("admin:fiscalman_fiscaltableversion_changelist")).content.decode()
    assert "Leitura da fonte oficial" in page, "a tela não diz quando a fonte foi lida"
    panel = page.split("Leitura da fonte oficial", 1)[1]
    row = next(part for part in panel.split("<tr")[1:] if label in part).split("</tr>", 1)[0]
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", row.split(">", 1)[1]))).strip()


def _ingested(outcome, **changes):
    return table_versions.Ingested(outcome, NOW.date(), None, {**EMPTY, **changes})


def test_a_leitura_igual_diz_quando_foi_e_que_a_proxima_e_na_outra_semana(clock, read, client):
    read(_ingested("same"))
    assert _row(client, "CEST") == (
        "CEST (CONFAZ) 25/12/2026 às 17h51 Deu certo: veio igual à tabela em uso. Em uso, a tabela lida em 01/04/2026. "
        "01/01/2027 às 17h51")


def test_a_fonte_que_falhou_diz_o_motivo_a_tabela_que_vale_e_tenta_em_6_horas(clock, read, client):
    read(_ingested("same"))
    row = _row(client, "NCM")
    assert "Falhou: não aceitou conexão em 15 s. Em uso, a tabela lida em 01/04/2026." in row
    assert row.endswith("25/12/2026 às 23h51")


@pytest.mark.parametrize(("outcome", "says"), [
    ("applied", "Deu certo: mudou e entrou em uso (1 novo, 2 com texto ou vigência mudados)."),
    ("suspect", "Mudou demais: não entrou sozinha, e ficou na lista abaixo para alguém conferir (1 novo, 2 com"),
    ("refused", "Mudou, mas alguém já pôs outra versão no lugar desta (1 novo, 2 com"),
    ("older", "Veio mais antiga que a tabela em uso (1 novo, 2 com"),
])
def test_a_leitura_que_mudou_diz_quanto_e_a_tabela_que_vale(clock, read, client, outcome, says):
    read(_ingested(outcome, added=["1"], changed=["2", "3"]))
    row = _row(client, "CEST")
    assert says in row and row.endswith("Em uso, a tabela lida em 01/04/2026. 01/01/2027 às 17h51")


def test_a_pagina_que_nao_se_le_e_falha_com_motivo(clock, monkeypatch, client):
    monkeypatch.setattr(fiscal_sources, "fetch_cest", lambda: fiscal_sources.Fetched(b"<html>lixo</html>", 1.0))
    monkeypatch.setattr(fiscal_sources, "fetch", lambda url: fiscal_sources.Fetched(b"lixo", 1.0))
    call_command("check_fiscal_sources")
    row = _row(client, "CEST")
    assert "Falhou: respondeu num formato que não sei ler (" in row and row.endswith("25/12/2026 às 23h51")


def test_cache_limpo_nunca_parece_em_dia(clock, read, client):
    read(_ingested("same"))
    cache.clear()
    row = _row(client, "CEST")
    assert "Ainda não leu desde a última limpeza" in row and row.endswith("Em poucos minutos")
    assert "Deu certo" not in row and "em dia" not in row


def test_a_leitura_que_o_servidor_matou_no_meio_aparece(clock, read, client):
    read(_ingested("same"))
    clock(NOW + timedelta(days=7, minutes=1))
    cache.delete("fiscal_sources:ingest:cest")  # a semana venceu
    with pytest.raises(KeyboardInterrupt):
        read(KeyboardInterrupt())  # o processo morre entre a reserva da vez e o resultado
    row = _row(client, "CEST")
    assert "A leitura de 01/01/2027 às 17h52 começou e ainda não terminou. Deu certo: veio igual" in row
    assert "CEST (CONFAZ) 25/12/2026 às 17h51" in row and row.endswith("01/01/2027 às 23h52")


def test_fora_do_ar_a_tela_diz_que_nao_le(clock, client, settings):
    settings.SHOPMAN_ENVIRONMENT = "development"
    assert "Só a loja no ar lê a fonte oficial." in _row(client, "CEST")
    assert not FiscalTableVersion.objects.exists()
