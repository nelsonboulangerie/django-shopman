"""Aceite da DEV-2026-301: o resultado da volta do fantasma_alpha vive depois do deploy.

A sonda (DEV-2026-280) só registrava o resultado no log do processo, e o log do container
substituído se perde. Este aceite exige hora, passou ou falhou e cada conferência duráveis
e consultáveis. O contrato mora em `docs/frentes/DEV-2026-301.md`; as bordas ficam no
`test_fantasma_alpha_resultado_bordas.py`.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import socket
from datetime import date, datetime
from io import StringIO
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import pytest
from django.conf import settings as django_settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings

pytestmark = pytest.mark.django_db

SONDA = "shopman.backstage.services.fantasma_alpha"
CONFERENCIAS = ["operador_venda_balcao", "watchman_webhook_calado", "watchman_worker_parado"]
DIA = date(2026, 12, 8)
TZ = ZoneInfo(django_settings.TIME_ZONE)
TERCA_11 = datetime(2026, 12, 8, 11, 0, tzinfo=TZ)
TODO_DIA = {dia: {"open": "07:00", "close": "20:00"} for dia in (
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"
)}


def _sonda():
    assert importlib.util.find_spec(SONDA) is not None, "sonda ausente"
    return importlib.import_module(SONDA)


def _resultado(day=None):
    sonda = _sonda()
    assert hasattr(sonda, "resultado"), "contrato: fantasma_alpha.resultado()"
    return sonda.resultado(day)


def _comando(*args, stdout=None):
    assert importlib.util.find_spec(SONDA) is not None, "sonda ausente"
    try:
        return call_command("fantasma_alpha", *args, stdout=stdout)
    except CommandError as exc:
        raise AssertionError(f"o comando não aceita {args}: {exc}") from exc


def _hosts_permitidos() -> set[str]:
    hosts = {"localhost", "127.0.0.1", "::1"}
    hosts |= {str(db["HOST"]) for db in django_settings.DATABASES.values() if db.get("HOST")}
    redis_url = getattr(django_settings, "REDIS_URL", "") or ""
    if redis_url and urlparse(redis_url).hostname:
        hosts.add(urlparse(redis_url).hostname)
    for host in list(hosts):
        try:
            hosts.add(socket.gethostbyname(host))
        except OSError:
            pass
    return hosts


@pytest.fixture(autouse=True)
def sem_rede(monkeypatch):
    """Nenhum socket sai para fora: a porta que escapar do gravador cai aqui."""
    permitidos = _hosts_permitidos()
    original = socket.socket.connect

    def connect(self, address):
        if isinstance(address, tuple) and str(address[0]) not in permitidos:
            raise ConnectionRefusedError(f"rede recusada no teste: {address!r}")
        return original(self, address)

    monkeypatch.setattr(socket.socket, "connect", connect)


@pytest.fixture(autouse=True)
def alpha(monkeypatch):
    """O alpha mínimo: loja, canal pdv, um pão com preço, gerente com o sino e o batimento."""
    from shopman.offerman.models import Product
    from shopman.orderman import worker_heartbeat

    from shopman.shop.models import Channel, Shop

    monkeypatch.setenv("SHOPMAN_ADR015_FORCE", "0")
    cache.clear()
    Shop.objects.create(name="Nelson", brand_name="Nelson", timezone=django_settings.TIME_ZONE, opening_hours=TODO_DIA)
    Channel.objects.create(
        ref="pdv",
        name="PDV",
        is_active=True,
        config={
            "confirmation": {"mode": "immediate"},
            "payment": {"method": "cash", "timing": "external"},
            "stock": {"check_on_commit": False},
        },
    )
    Product.objects.create(sku="PAO", name="Pão", base_price_q=1200, is_published=True, is_sellable=True)
    gerente = get_user_model().objects.create_user("gina", password="x", is_staff=True, is_active=True)
    gerente.user_permissions.add(Permission.objects.get(content_type__app_label="shop", codename="manage_orders"))
    worker_heartbeat.beat("maintenance_worker")
    with override_settings(SHOPMAN_ENVIRONMENT="staging"):
        yield gerente
    cache.clear()


def test_a_volta_grava_hora_resultado_e_cada_conferencia():
    assert _sonda().run(now=TERCA_11)["ran"] is True

    guardado = _resultado()
    assert guardado is not None, "a volta não deixou resultado durável"
    assert guardado["day"] == "2026-12-08"
    assert guardado["ran_at"].startswith("2026-12-08T11:00:00")
    assert guardado["ok"] is True
    assert [c["name"] for c in guardado["checks"]] == CONFERENCIAS
    assert [c["ok"] for c in guardado["checks"]] == [True, True, True]
    assert guardado["external_calls"] == []


def test_o_resultado_do_dia_fica_consultavel_pelo_dia_e_pelo_ultimo():
    _sonda().run(now=TERCA_11)
    guardado = _resultado()

    assert _resultado(DIA)[-1] == guardado
    assert _resultado(DIA.isoformat())[-1] == guardado
    assert _resultado(date(2026, 12, 9)) is None


def test_a_conferencia_que_falha_fica_no_resultado(monkeypatch):
    from shopman.shop.services import pos

    def quebra(*args, **kwargs):
        raise RuntimeError("caixa emperrado")

    monkeypatch.setattr(pos, "close_sale", quebra)
    _sonda().run(now=TERCA_11)

    guardado = _resultado()
    assert guardado["ok"] is False
    venda = next(c for c in guardado["checks"] if c["name"] == "operador_venda_balcao")
    assert venda["ok"] is False
    assert "caixa emperrado" in str(venda["detail"])
    assert len([c for c in guardado["checks"] if c["ok"]]) == 2


def test_a_volta_que_levanta_tambem_fica_guardada(monkeypatch):
    sonda = _sonda()

    def quebra(*args, **kwargs):
        raise RuntimeError("sem desfazer")

    monkeypatch.setattr(sonda, "_sobras", quebra)
    with pytest.raises(RuntimeError, match="sem desfazer"):
        sonda.run(now=TERCA_11)

    guardado = _resultado()
    assert guardado is not None, "a volta que levantou não deixou resultado"
    assert guardado["ok"] is False
    assert "RuntimeError" in guardado["error"]
    assert "sem desfazer" in guardado["error"]
    assert [c["name"] for c in guardado["checks"]] == CONFERENCIAS


def test_pulo_de_portao_nao_apaga_o_resultado(monkeypatch):
    sonda = _sonda()
    sonda.run(now=TERCA_11)
    antes = _resultado()

    with override_settings(SHOPMAN_ENVIRONMENT="production"):
        assert sonda.run(now=TERCA_11)["skipped"] == "environment"
    monkeypatch.setenv("SHOPMAN_ADR015_FORCE", "1")
    assert sonda.run(now=TERCA_11)["skipped"] == "go_live"
    assert _resultado() == antes


def test_o_comando_consulta_o_ultimo_e_o_dia():
    _sonda().run(now=TERCA_11)

    ultimo, dia = StringIO(), StringIO()
    _comando("--resultado", stdout=ultimo)
    _comando("--resultado", "--dia", "2026-12-08", stdout=dia)
    assert json.loads(ultimo.getvalue())["day"] == "2026-12-08"
    assert json.loads(dia.getvalue()) == [json.loads(ultimo.getvalue())]
    assert [c["name"] for c in json.loads(ultimo.getvalue())["checks"]] == CONFERENCIAS


def test_o_resultado_vive_numa_instancia_nova_do_cache(tmp_path):
    """O fato não mora na memória do processo: outra instância do cache, noutra pasta, o lê."""
    from django.core.cache.backends.filebased import FileBasedCache

    local = str(tmp_path / "cache")
    with override_settings(
        CACHES={"default": {"BACKEND": "django.core.cache.backends.filebased.FileBasedCache", "LOCATION": local}}
    ):
        from shopman.orderman import worker_heartbeat

        worker_heartbeat.beat("maintenance_worker")
        _sonda().run(now=TERCA_11)

    guardado = FileBasedCache(local, {}).get("fantasma-alpha:resultado")
    assert guardado is not None
    assert guardado["day"] == "2026-12-08"
    assert guardado["ok"] is True
