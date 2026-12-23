"""Sinal de vida do polling do iFood (DEV-2026-017, issue #2325).

Sem webhook, o iFood entra só pelo ``ifood_poll --watch``. O que este arquivo
prende: toda resposta do iFood (200 com lista, 204) grava a hora do poll; falta
de resposta não grava; passados 2 minutos a sonda ``ifood_polling`` reprova e a ponte
``check_watchman_alerts`` abre no mesmo ciclo o aviso crítico do Gestor, que fecha quando o polling volta (#5301).
"""

from __future__ import annotations

from datetime import timedelta
from io import StringIO
from unittest import mock

import pytest
from django.core.cache import cache
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone
from shopman.orderman import worker_heartbeat
from shopman.watchman.contracts import Status
from shopman.watchman.registry import build_registry
from shopman.watchman.runner import run_profile

from shopman.backstage.models import OperatorAlert
from shopman.shop.services import ifood_events, ifood_poll_health

pytestmark = pytest.mark.django_db

IFOOD = {"client_id": "cid", "client_secret": "secret", "merchant_id": "m-1"}


@pytest.fixture(autouse=True)
def _clean_cache():
    cache.clear()
    yield
    cache.clear()


class _Resp:
    def __init__(self, status_code, payload=None):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


def _beat_ago(seconds: int) -> None:
    with mock.patch("django.utils.timezone.now", return_value=timezone.now() - timedelta(seconds=seconds)):
        worker_heartbeat.beat(ifood_poll_health.POLL_HEARTBEAT)


def _shared():
    return mock.patch.object(ifood_poll_health, "_shared_cache", return_value=True)


# ── gravação ─────────────────────────────────────────────────────────


@override_settings(SHOPMAN_IFOOD=IFOOD)
@pytest.mark.parametrize("resp", [_Resp(204), _Resp(200, [])])
def test_resposta_do_ifood_grava_a_hora_do_poll(resp):
    with mock.patch.object(ifood_events.ifood_http, "request", return_value=resp):
        ifood_events.poll()

    assert ifood_poll_health.last_success() is not None


@override_settings(SHOPMAN_IFOOD=IFOOD)
@pytest.mark.parametrize("resp", [None, _Resp(500), _Resp(400), _Resp(200)])
def test_sem_resposta_valida_nao_grava(resp):
    with mock.patch.object(ifood_events.ifood_http, "request", return_value=resp):
        assert ifood_events.poll() == []

    assert ifood_poll_health.last_success() is None


@override_settings(SHOPMAN_IFOOD=IFOOD)
def test_cache_fora_nao_derruba_o_poll():
    with mock.patch.object(ifood_events.ifood_http, "request", return_value=_Resp(200, [])), \
         mock.patch.object(ifood_poll_health, "record_success", side_effect=RuntimeError("redis")):
        assert ifood_events.poll() == []


# ── estado ───────────────────────────────────────────────────────────


@override_settings(SHOPMAN_IFOOD={})
def test_sem_credencial_o_polling_esta_desligado():
    assert ifood_poll_health.current().state == ifood_poll_health.DISABLED


@override_settings(SHOPMAN_IFOOD=IFOOD)
def test_limiar_de_dois_minutos():
    _beat_ago(90)
    assert ifood_poll_health.current().state == ifood_poll_health.FRESH
    _beat_ago(150)
    health = ifood_poll_health.current()
    assert health.state == ifood_poll_health.STALE
    assert health.age_seconds >= 150


@override_settings(SHOPMAN_IFOOD=IFOOD)
def test_sem_registro_e_desconhecido_no_cache_por_processo():
    assert ifood_poll_health.current().state == ifood_poll_health.UNKNOWN


@override_settings(SHOPMAN_IFOOD=IFOOD)
def test_sem_registro_com_cache_compartilhado_reprova():
    with _shared():
        assert ifood_poll_health.current().state == ifood_poll_health.MISSING


# ── sonda ────────────────────────────────────────────────────────────


def test_a_sonda_esta_registrada_fora_da_prontidao():
    registry = build_registry()

    assert "ifood_polling" in [c.id for c in registry.for_profile("diagnostic")]
    assert [c.id for c in registry.for_profile("ifood")] == ["ifood_polling"]
    assert "ifood_polling" not in [c.id for c in registry.for_profile("readiness")]
    assert "ifood_polling" not in [c.id for c in registry.for_profile("liveness")]


def _probe():
    return next(r for r in run_profile("ifood").results if r.id == "ifood_polling")


@override_settings(SHOPMAN_IFOOD=IFOOD)
def test_sonda_passa_com_poll_recente_e_reprova_depois_de_dois_minutos():
    _beat_ago(10)
    assert _probe().status is Status.PASS

    _beat_ago(180)
    result = _probe()
    assert result.status is Status.FAIL
    assert result.evidence["limit_seconds"] == 120
    assert result.evidence["age_seconds"] >= 180


@override_settings(SHOPMAN_IFOOD={})
def test_sonda_pula_sem_integracao():
    assert _probe().status is Status.SKIPPED


@override_settings(SHOPMAN_IFOOD=IFOOD)
def test_sonda_reprova_sem_registro_com_cache_compartilhado():
    with _shared():
        assert _probe().status is Status.FAIL


# ── aviso (pela ponte check para aviso, #5301) ──────────────────────


@pytest.fixture(autouse=True)
def _so_o_ifood_no_perfil(settings):
    """A régua e o texto são os de produção; o perfil roda só o iFood (os outros checks perguntam à rede)."""
    profiles = {**settings.WATCHMAN["PROFILES"], "alerting": ["ifood_polling"]}
    settings.WATCHMAN = {**settings.WATCHMAN, "PROFILES": profiles}
    settings.SHOPMAN_ALERT_EMAIL = "ti@example.com"


def _check():
    with mock.patch("shopman.backstage.management.commands.check_watchman_alerts.deliver_now", create=True) as page:
        call_command("check_watchman_alerts", stdout=StringIO())
    return page


def _open_alerts():
    return OperatorAlert.objects.filter(type="ifood_poll_stale", resolved_at__isnull=True)


def test_o_ciclo_avisa_pela_ponte():
    from django.conf import settings

    from shopman.shop.management.commands.maintenance_worker import FAST_COMMANDS, MAINTENANCE_COMMANDS

    assert "check_ifood_polling" not in MAINTENANCE_COMMANDS
    assert ("check_watchman_alerts", {"group": "fast"}) in FAST_COMMANDS  # a cada 30 s, sem esperar o ciclo
    assert "ifood_polling" in settings.WATCHMAN["PROFILES"]["alerting"]
    assert settings.WATCHMAN["ALERTING"]["ifood_polling"].get("fast")


@override_settings(SHOPMAN_IFOOD=IFOOD)
def test_ate_dois_minutos_nao_avisa_e_passou_disso_o_gestor_ve_critico_com_email_no_mesmo_ciclo():
    from shopman.backstage.projections.alerts import alert_home
    from shopman.backstage.services.alerts import SYSTEM_TYPES

    _beat_ago(110)
    page = _check()
    assert not _open_alerts().exists()
    page.assert_not_called()

    _beat_ago(130)
    page = _check()

    assert _open_alerts().count() == 1, "o polling parado não virou o aviso do Gestor no 1º ciclo"
    alert = _open_alerts().get()
    assert alert.severity == "critical" and alert.audience == "orders" and alert.type not in SYSTEM_TYPES
    assert alert.message.startswith("Entrada dos pedidos do iFood: com falha desde ")
    assert "Portal do Parceiro do iFood" in alert.message and "\u2014" not in alert.message
    assert alert_home("ifood_poll_stale") == ("external", "https://portal.ifood.com.br/", "Abrir o Portal")
    page.assert_called_once()


@override_settings(SHOPMAN_IFOOD=IFOOD)
def test_check_lento_na_ponte_nao_segura_o_aviso_do_ifood(settings):
    from shopman.watchman.contracts import CheckResult, Status

    from shopman.shop import watchman_checks

    profiles = {**settings.WATCHMAN["PROFILES"], "alerting": ["search_soft404", "ifood_polling"]}
    settings.WATCHMAN = {**settings.WATCHMAN, "PROFILES": profiles}  # o lento vem antes no perfil: o pior caso
    visto = []

    def _lento(self, context):  # no vivo, o soft 404 leva até 60 s
        visto.append(_open_alerts().exists())
        return CheckResult(id="search_soft404", status=Status.PASS, summary="ok")

    _beat_ago(300)
    with mock.patch.object(watchman_checks.SearchSoft404Check, "run", _lento):
        _check()
    assert visto == [True], "o aviso do iFood esperou o check lento terminar"


@override_settings(SHOPMAN_IFOOD=IFOOD)
def test_aviso_nao_repete_nem_o_email_e_fecha_sozinho_no_primeiro_ciclo_de_volta():
    _beat_ago(300)
    pages = _check().call_count + _check().call_count
    assert _open_alerts().count() == 1 and pages == 1

    _beat_ago(5)
    _check()

    assert not _open_alerts().exists()
    fechado = OperatorAlert.objects.get(type="ifood_poll_stale")
    assert fechado.resolved_by.startswith("sistema: conferência ifood_polling")


@override_settings(SHOPMAN_IFOOD=IFOOD)
def test_sem_registro_com_cache_compartilhado_avisa():
    with _shared():
        _check()
    assert _open_alerts().count() == 1


@override_settings(SHOPMAN_IFOOD={})
def test_sem_integracao_nao_avisa():
    _beat_ago(3600)
    _check()
    assert not OperatorAlert.objects.filter(type="ifood_poll_stale").exists()
