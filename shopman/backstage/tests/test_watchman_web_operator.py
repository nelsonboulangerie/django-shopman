"""Sonda interna do web-operator (#4554): a queda que não sobe o ``restart_count`` vira aviso (ponte do #5315)."""

from __future__ import annotations

import copy
import threading
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO

import pytest
from django.conf import settings as django_settings
from django.core.cache import cache
from django.core.management import call_command
from django.utils import timezone
from shopman.watchman.contracts import CheckContext, Status
from shopman.watchman.registry import build_registry

from shopman.backstage.models import OperatorAlert
from shopman.shop.middleware import _canonical_allowed_host
from shopman.shop.watchman_checks import WebOperatorCheck

CHECK_ID = "web_operator"


class _WebOperator(BaseHTTPRequestHandler):
    status, hosts = 200, []

    def do_GET(self):  # noqa: N802
        type(self).hosts.append(self.headers.get("Host"))
        self.send_response(type(self).status)
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture
def web_operator(settings, monkeypatch):
    monkeypatch.setattr(WebOperatorCheck, "INSIST_SECONDS", 0, raising=False)  # quanto insiste: test_watchman_mede_a_queda
    _WebOperator.status, _WebOperator.hosts = 200, []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _WebOperator)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    settings.SHOPMAN_WEB_OPERATOR_PROBE_ADDRESS = f"127.0.0.1:{server.server_port}"
    yield _WebOperator
    server.shutdown()
    server.server_close()


def _check():
    by_id = {check.id: check for check in build_registry().checks}
    assert CHECK_ID in by_id, "sem a sonda interna, a queda do web-operator passa calada"
    return by_id[CHECK_ID]


def _run():
    return _check().run(CheckContext(profile="alerting", deadline=float("inf")))


def test_a_sonda_esta_no_perfil_que_vira_aviso_com_texto():
    alerting = django_settings.WATCHMAN["PROFILES"]["alerting"]
    assert CHECK_ID in alerting
    copy_ = django_settings.WATCHMAN["ALERTING"][CHECK_ID]
    assert all(copy_.get(key) for key in ("label", "impact", "action"))


def test_responde_passa_e_manda_o_host_que_o_django_aceita(web_operator):
    assert _run().status is Status.PASS
    assert web_operator.hosts == [_canonical_allowed_host()]  # "web-operator:8000" o Django recusaria


def test_readiness_fora_do_ar_ou_ninguem_atende_reprova(web_operator, settings):
    web_operator.status = 503
    assert _run().status is Status.FAIL
    settings.SHOPMAN_WEB_OPERATOR_PROBE_ADDRESS = "127.0.0.1:9"
    assert _run().status is Status.FAIL


def test_sonda_mal_configurada_nao_reprova_e_sem_url_nao_sonda(web_operator, settings):
    web_operator.status = 400
    assert _run().status is Status.UNKNOWN
    settings.SHOPMAN_WEB_OPERATOR_PROBE_ADDRESS = "web-operator.invalid:8000"
    assert _run().status is Status.UNKNOWN
    settings.SHOPMAN_WEB_OPERATOR_PROBE_ADDRESS = ""
    assert _run().status is Status.SKIPPED


@pytest.mark.django_db
def test_segunda_queda_seguida_e_critica_e_tres_respostas_fecham(web_operator, settings, monkeypatch):
    _check()
    cache.clear()
    settings.SHOPMAN_ALERT_EMAIL = "ti@example.com"
    watchman = copy.deepcopy(django_settings.WATCHMAN)
    watchman["PROFILES"]["alerting"] = [CHECK_ID]
    settings.WATCHMAN = watchman
    now = [timezone.now()]
    monkeypatch.setattr(timezone, "now", lambda: now[0])

    def cycle(status):
        web_operator.status = status
        call_command("check_watchman_alerts", stdout=StringIO())
        now[0] += timedelta(minutes=5)

    def open_alerts():
        return list(OperatorAlert.objects.filter(type="watchman_check_failed", resolved_at__isnull=True))

    cycle(503)
    assert [a.severity for a in open_alerts()] == ["error"]
    assert "web-operator" in open_alerts()[0].message
    cycle(503)
    assert [a.severity for a in open_alerts()] == ["critical"]
    for _ in range(3):
        cycle(200)
    assert open_alerts() == []
