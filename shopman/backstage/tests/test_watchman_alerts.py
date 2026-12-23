"""Check do Watchman que reprova vira aviso (DEV-2026-1290, #3960): antes, só o CLI sabia."""

from __future__ import annotations

from datetime import timedelta
from io import StringIO

import pytest
from django.core.cache import cache
from django.core.management import call_command, get_commands
from django.utils import timezone
from shopman.orderman.models import Directive
from shopman.watchman.contracts import CheckResult, Scope, Status

from shopman.backstage.models import OperatorAlert

pytestmark = pytest.mark.django_db
TIPO = "watchman_check_failed"


class _Falso:
    id, description, timeout_seconds = "falso_alerting", "check falso", 5.0
    scopes = frozenset({Scope.DIAGNOSTIC})
    status, voltas = Status.FAIL, 0

    def run(self, context):
        type(self).voltas += 1
        return CheckResult(id=self.id, status=type(self).status, summary="falso is down")


@pytest.fixture
def relogio(monkeypatch, settings):
    _Falso.status, _Falso.voltas = Status.FAIL, 0
    cache.clear()
    settings.SHOPMAN_ALERT_EMAIL = "ti@example.com"
    texto = {"label": "Cadastro de teste", "impact": "Sem ele, nada chega.", "action": "cadastrar de novo."}
    settings.WATCHMAN = {"CHECKS": [_Falso], "PROFILES": {"alerting": [_Falso.id]}, "ALERTING": {_Falso.id: texto}}
    agora = [timezone.now()]
    monkeypatch.setattr(timezone, "now", lambda: agora[0])
    return agora


def _rodar(agora, status=None, *, minutos=5):
    assert "check_watchman_alerts" in get_commands(), "a ponte check para aviso não existe: o check reprova calado"
    _Falso.status = status or _Falso.status
    call_command("check_watchman_alerts", stdout=StringIO())
    agora[0] += timedelta(minutes=minutos)


def _abertos():
    return list(OperatorAlert.objects.filter(type=TIPO, resolved_at__isnull=True))


def _emails():  # o e-mail crítico é uma Directive (``critical_alerts.enqueue``)
    return Directive.objects.filter(payload__event="operator_critical").count()


def test_fail_abre_com_o_que_parou_e_o_segundo_seguido_vira_critico_com_um_email(relogio):
    _rodar(relogio)
    [aviso] = _abertos()
    assert aviso.severity == "error" and aviso.get_type_display() != TIPO
    assert "Cadastro de teste: com falha desde " in aviso.message
    assert "Sem ele, nada chega. O que fazer: cadastrar de novo." in aviso.message
    assert "falso is down" in aviso.technical_detail and "falso is down" not in aviso.message
    assert _emails() == 0, "o FAIL solto (ex.: depois de um deploy) não acorda ninguém"

    for _ in range(3):
        _rodar(relogio)
    [aviso] = _abertos()
    assert aviso.severity == "critical" and _emails() == 1


def test_tres_pass_seguidos_fecham_e_visto_ou_skipped_nao_fecham(relogio):
    _rodar(relogio)
    OperatorAlert.objects.filter(type=TIPO).update(acknowledged=True, acknowledged_at=timezone.now())
    for status in (Status.PASS, Status.PASS, Status.SKIPPED, Status.FAIL, Status.PASS, Status.PASS):
        _rodar(relogio, status)
    assert len(_abertos()) == 1, "FAIL no meio recomeça a conta; Visto e SKIPPED seguram o aviso"
    _rodar(relogio, Status.PASS)
    assert _abertos() == []
    assert OperatorAlert.objects.get(type=TIPO).resolved_by.startswith("sistema:")


def test_unknown_nao_avisa_e_depois_de_6_horas_vira_aviso_sem_email(relogio):
    _rodar(relogio, Status.UNKNOWN, minutos=60 * 6)
    assert _abertos() == []
    _rodar(relogio)
    [aviso] = _abertos()
    assert aviso.severity == "warning" and _emails() == 0
    assert "Cadastro de teste: não deu para conferir desde " in aviso.message


def test_cadencia_por_check_segura_o_check_caro(relogio, settings):
    settings.WATCHMAN["ALERTING"][_Falso.id]["every_minutes"] = 60
    _rodar(relogio, minutos=10)
    _rodar(relogio, minutos=50)
    assert _Falso.voltas == 1
    _rodar(relogio)
    assert _Falso.voltas == 2


def test_o_perfil_alerting_de_verdade_tem_o_courier_com_texto_e_prazo_no_worker():
    from django.conf import settings
    from shopman.watchman.registry import build_registry

    from shopman.shop.management.commands.maintenance_worker import COMMAND_TIMEOUTS as PRAZOS
    from shopman.shop.management.commands.maintenance_worker import MAINTENANCE_COMMANDS as CICLO

    perfil = settings.WATCHMAN["PROFILES"].get("alerting") or ()
    assert "courier_webhooks" in perfil and len(build_registry().for_profile("alerting")) == len(perfil)
    for check_id in perfil:
        assert all(settings.WATCHMAN["ALERTING"][check_id].get(k) for k in ("label", "impact", "action")), check_id
    assert ("check_watchman_alerts", {"group": "network"}) in CICLO and "check_watchman_alerts" in PRAZOS
