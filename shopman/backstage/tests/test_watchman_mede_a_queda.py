"""A sonda do web-operator mede quanto durou a queda antes de chamá-la de queda (DEV-2026-1682).

Em 25/12/2026, às 18h34, uma recusa só, no meio de uma troca de versão, abriu aviso de falha. Ninguém soube quanto durou.
"""

from __future__ import annotations

import copy
import socket
import urllib.error
from io import StringIO
from types import SimpleNamespace

import pytest
from django.conf import settings as django_settings
from django.core.cache import cache
from django.core.management import call_command
from shopman.watchman.contracts import CheckContext, Status

from shopman.backstage.models import OperatorAlert
from shopman.shop import watchman_checks


@pytest.fixture
def outage(settings, monkeypatch):
    """O web-operator recusa a conexão até ``until`` segundos; o relógio só anda quando a sonda espera."""
    settings.SHOPMAN_WEB_OPERATOR_PROBE_ADDRESS = "web-operator:8000"
    clock = SimpleNamespace(now=0.0, until=0.0, asked=0, says=lambda asked: ConnectionRefusedError())

    class _Answer:
        status = 200
        __enter__ = lambda self: self  # noqa: E731
        __exit__ = lambda self, *exc: None  # noqa: E731

    def urlopen(request, timeout):
        clock.asked += 1
        if clock.now < clock.until:
            raise clock.says(clock.asked)
        return _Answer()

    monkeypatch.setattr(watchman_checks.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(watchman_checks, "time", SimpleNamespace(
        monotonic=lambda: clock.now, sleep=lambda seconds: setattr(clock, "now", clock.now + seconds)), raising=False)
    return clock


def _run():
    check = watchman_checks.WebOperatorCheck()
    return check.run(CheckContext(profile="alerting", deadline=float("inf")))


def test_a_recusa_que_passa_vira_atencao_com_os_segundos_medidos(outage):
    outage.until = 7
    result = _run()
    assert result.status is Status.WARN, "uma recusa que durou 7 s saiu como queda"
    assert result.evidence["silent_seconds"] == 9 and result.evidence["error"] == "ConnectionRefusedError"


def test_quem_nao_volta_no_prazo_continua_reprovando_e_cabe_no_prazo_da_sonda(outage):
    outage.until = 10_000
    result = _run()
    assert result.status is Status.FAIL
    assert result.evidence.get("silent_seconds") == 45, "reprovou sem insistir"
    check = watchman_checks.WebOperatorCheck
    assert check.INSIST_SECONDS + check.PAUSE_SECONDS + check.REQUEST_TIMEOUT < check.timeout_seconds


def test_quem_volta_depois_do_prazo_e_queda(outage):
    outage.until = 46
    assert _run().status is Status.FAIL


def _unready():
    return urllib.error.HTTPError("http://web-operator:8000", 503, "unready", {}, None)


def test_o_503_reprova_na_hora_porque_o_servidor_respondeu(outage):
    outage.until, outage.says = 7, lambda asked: _unready()
    result = _run()
    assert (result.status, outage.asked, result.evidence) == (Status.FAIL, 1, {"http_status": 503})


@pytest.mark.parametrize(("then", "evidence"), [
    (_unready, {"http_status": 503}),
    (lambda: urllib.error.URLError(socket.gaierror("name")), {"error": "ConnectionRefusedError"}),
])
def test_a_queda_conta_a_ultima_falha_e_o_dns_nao_a_desmente(outage, then, evidence):
    outage.until, outage.says = 10_000, lambda asked: ConnectionRefusedError() if asked == 1 else then()
    result = _run()
    assert result.status is Status.FAIL and result.evidence == {**evidence, "silent_seconds": 45}


def test_quem_responde_de_primeira_nao_espera(outage):
    result = _run()
    assert (result.status, outage.asked, outage.now) == (Status.PASS, 1, 0.0)


@pytest.mark.django_db
def test_o_aviso_diz_quanto_durou_e_a_queda_de_verdade_sobe_de_grau(outage, settings):
    cache.clear()
    watchman = copy.deepcopy(django_settings.WATCHMAN)
    watchman["PROFILES"]["alerting"] = ["web_operator"]
    settings.WATCHMAN = watchman
    outage.until = 7
    call_command("check_watchman_alerts", stdout=StringIO())
    alert = OperatorAlert.objects.get(type="watchman_check_failed")
    assert alert.severity == "warning", "a piscada saiu com o mesmo grau da queda"
    assert "Ficou pelo menos 9 s sem responder e voltou sozinho." in alert.message
    outage.until = 10_000
    call_command("check_watchman_alerts", stdout=StringIO())
    alert.refresh_from_db()
    assert alert.severity == "error" and "com falha desde" in alert.message
