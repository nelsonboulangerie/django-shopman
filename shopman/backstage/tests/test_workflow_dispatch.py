"""O relógio do alpha dispara os workflows agendados do GitHub (#5405, DEV-2026-1367).

O cron do GitHub entrega cerca de 2 rodadas por dia a cada workflow, peça quantas pedir (#5404). O
``maintenance_worker`` passa a chamar o ``workflow_dispatch`` na cadência que cada um promete. Todo
teste fala com um transporte HTTP falso (``httpx.MockTransport``): nada chama o GitHub de verdade.
"""

from __future__ import annotations

import importlib
import json
import time
from datetime import timedelta
from io import StringIO
from pathlib import Path

import httpx
import pytest
import yaml
from django.conf import settings as django_settings
from django.core.cache import cache
from django.core.management import call_command
from django.utils import timezone
from shopman.watchman.contracts import CheckContext, Status
from shopman.watchman.registry import build_registry

from shopman.backstage.models import IncidentReaderCredential, OperatorAlert
from shopman.shop.management.commands.maintenance_worker import MAINTENANCE_COMMANDS

pytestmark = pytest.mark.django_db
WORKFLOWS_DIR = Path(__file__).resolve().parents[3] / ".github" / "workflows"
BRIDGE, NPM = "incident-bridge.yml", "npm-audit-watch.yml"


class GitHub:
    """O GitHub de mentira: guarda cada pedido e responde o status da vez."""

    def __init__(self, status: int = 204):
        self.status, self.requests = status, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if isinstance(self.status, Exception):
            raise self.status
        return httpx.Response(self.status)

    def dispatched(self) -> list[str]:
        return [request.url.path.split("/")[-2] for request in self.requests]


def _service():
    try:
        return importlib.import_module("shopman.backstage.services.workflow_dispatch")
    except ModuleNotFoundError:
        raise AssertionError("sem o disparo, o cron do GitHub segue sendo o único relógio das vigias") from None


def _dispatch_config() -> dict:
    return getattr(django_settings, "GITHUB_ACTIONS_DISPATCH", {})


@pytest.fixture(autouse=True)
def _clean_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def token(settings):
    settings.GITHUB_ACTIONS_DISPATCH = {**_dispatch_config(), "token": "credencial-de-teste"}
    return settings


def _dispatch(github: GitHub) -> dict[str, str]:
    return _service().dispatch_due(transport=httpx.MockTransport(github))


def _check(check_id: str):
    by_id = {check.id: check for check in build_registry().checks}
    assert check_id in by_id, f"a sonda {check_id} não está no registro do Watchman"
    return by_id[check_id]


def _run(check_id: str):
    return _check(check_id).run(CheckContext(profile="alerting", deadline=float("inf")))


@pytest.fixture
def clock(monkeypatch):
    """Anda o relógio do cache: a vez de cada workflow é o prazo do `cache.add`."""
    start = time.time()

    def at(minutes: int) -> None:
        monkeypatch.setattr(time, "time", lambda: start + minutes * 60)

    return at


def test_sem_credencial_nada_e_disparado_e_as_sondas_seguem_como_antes():
    github = GitHub()
    assert _dispatch(github) == {}
    assert github.requests == []
    assert _run("workflow_dispatch").status is Status.SKIPPED
    assert not _service().dispatching(BRIDGE)


def test_dispara_cada_workflow_na_cadencia_que_promete_e_nunca_duas_vezes(token, clock):
    github = GitHub()
    clock(0)
    assert _dispatch(github) == {BRIDGE: "disparado", NPM: "disparado"}
    request = github.requests[0]
    assert request.method == "POST"
    assert request.url == f"https://api.github.com/repos/nelsonboulangerie/django-shopman/actions/workflows/{BRIDGE}/dispatches"
    assert json.loads(request.content) == {"ref": "main"}
    assert request.headers["Authorization"] == "Bearer credencial-de-teste"

    clock(5)  # o ciclo seguinte do worker
    assert _dispatch(github) == {}
    clock(60)
    assert _dispatch(github) == {NPM: "disparado"}
    clock(115)
    assert _dispatch(github) == {}
    clock(120)
    assert _dispatch(github) == {BRIDGE: "disparado", NPM: "disparado"}
    assert github.dispatched() == [BRIDGE, NPM, NPM, BRIDGE, NPM]


@pytest.mark.parametrize("status", [401, 403, 404])
def test_credencial_recusada_vira_aviso_que_diz_o_que_fazer(token, status, settings):
    github = GitHub(status)
    assert _dispatch(github) == {BRIDGE: f"recusado ({status})"}, "a mesma credencial não insiste nos outros"
    result = _run("workflow_dispatch")
    assert result.status is Status.FAIL and result.evidence["status"] == status
    assert "credencial-de-teste" not in json.dumps(cache.get(_service().REFUSED_KEY), default=str)
    assert not _service().dispatching(BRIDGE), "recusado, o disparo não existe e a ponte volta às 30 h"

    settings.WATCHMAN = {**django_settings.WATCHMAN, "PROFILES": {"alerting": ["workflow_dispatch"]}}
    call_command("check_watchman_alerts", stdout=StringIO())
    [aviso] = OperatorAlert.objects.filter(type="watchman_check_failed", resolved_at__isnull=True)
    assert aviso.message.startswith("Disparo das vigias do GitHub pelo alpha: com falha desde ")
    assert "O que fazer: gerar no GitHub uma credencial fine-grained nova" in aviso.message
    assert "GITHUB_ACTIONS_DISPATCH_TOKEN" in aviso.message

    assert _dispatch(github) == {} and len(github.requests) == 1, "a credencial recusada só tenta de novo em 1 h"


def test_credencial_trocada_dispara_no_ciclo_seguinte_e_o_aviso_fecha_so_com_o_disparo_aceito(token, settings):
    _dispatch(GitHub(401))
    assert _run("workflow_dispatch").status is Status.FAIL
    settings.GITHUB_ACTIONS_DISPATCH = {**settings.GITHUB_ACTIONS_DISPATCH, "token": "credencial-nova"}
    assert _run("workflow_dispatch").status is Status.FAIL, "trocar não prova que a nova funciona"
    github = GitHub(502)
    assert set(_dispatch(github)) == {BRIDGE, NPM}, "a credencial trocada tenta já, sem esperar a hora"
    assert _run("workflow_dispatch").status is Status.FAIL, "o GitHub fora do ar não fecha o aviso"
    assert not _service().dispatching(BRIDGE)
    github.status = 204
    assert _dispatch(github) == {BRIDGE: "disparado", NPM: "disparado"}
    assert _run("workflow_dispatch").status is Status.PASS
    assert _service().dispatching(BRIDGE)


@pytest.mark.parametrize("failure", [httpx.ConnectError("sem rede"), 502])
def test_github_fora_do_ar_devolve_a_vez_ao_ciclo_seguinte(token, failure):
    github = GitHub(failure)
    assert set(_dispatch(github)) == {BRIDGE, NPM}
    assert _run("workflow_dispatch").status is Status.SKIPPED, "queda do GitHub não é credencial recusada nem aceita"
    github.status = 204
    assert _dispatch(github) == {BRIDGE: "disparado", NPM: "disparado"}


def _ponte(*, leu_ha: timedelta) -> None:
    credential, _ = IncidentReaderCredential.issue(label="ponte", expires_at=timezone.now() + timedelta(days=60))
    IncidentReaderCredential.objects.filter(pk=credential.pk).update(
        created_at=timezone.now() - timedelta(days=10), last_seen_at=timezone.now() - leu_ha
    )


def test_a_sonda_da_ponte_aperta_so_quando_o_disparo_existe(settings):
    _ponte(leu_ha=timedelta(hours=6))
    result = _run("incident_bridge")
    assert result.status is Status.PASS and result.evidence["limit_hours"] == 30, "sem disparo, o cron do GitHub"

    settings.GITHUB_ACTIONS_DISPATCH = {**_dispatch_config(), "token": "credencial-de-teste"}
    result = _run("incident_bridge")
    assert result.status is Status.FAIL and result.evidence["limit_hours"] == 5, "2 cadências de 2 h e 1 h de folga"
    IncidentReaderCredential.objects.update(last_seen_at=timezone.now() - timedelta(hours=4, minutes=50))
    assert _run("incident_bridge").status is Status.PASS


def test_uma_rodada_perdida_da_ponte_disparada_nao_reprova_e_duas_seguidas_reprovam(settings):
    """#5508, 19/12/2026: a rodada das 17h21 UTC levou 504 ao ler o resumo da loja, a ponte ficou 3,3 h sem ler
    e o prazo fixo de 3 h, menor que duas cadências de 2 h, virou alerta sem a ponte ter parado."""
    settings.GITHUB_ACTIONS_DISPATCH = {**_dispatch_config(), "token": "credencial-de-teste"}
    cadence = timedelta(minutes=_dispatch_config()["workflows"][BRIDGE])
    _ponte(leu_ha=2 * cadence + timedelta(minutes=10))  # a rodada perdida e a seguinte 10 min atrasada
    assert _run("incident_bridge").status is Status.PASS, "uma rodada perdida não é ponte parada"
    IncidentReaderCredential.objects.update(last_seen_at=timezone.now() - 3 * cadence)
    assert _run("incident_bridge").status is Status.FAIL, "duas rodadas perdidas seguidas são"

    settings.GITHUB_ACTIONS_DISPATCH = {**_dispatch_config(), "workflows": {BRIDGE: 60}}
    assert _run("incident_bridge").evidence["limit_hours"] == 3, "o prazo segue a cadência que o disparo promete"


def test_cada_workflow_da_lista_aceita_o_disparo_sem_entrada_obrigatoria():
    workflows = _dispatch_config().get("workflows") or {}
    assert workflows.get(BRIDGE) == 120, "a ponte promete 2 h"
    for name, minutes in workflows.items():
        spec = yaml.safe_load((WORKFLOWS_DIR / name).read_text(encoding="utf-8"))
        triggers = spec.get(True, spec.get("on"))
        assert "workflow_dispatch" in triggers, name
        inputs = (triggers["workflow_dispatch"] or {}).get("inputs") or {}
        assert not [key for key, field in inputs.items() if field.get("required")], name
        assert minutes >= 10, name


def test_o_ciclo_dispara_antes_de_conferir_e_a_sonda_tem_texto():
    names = [entry[0] if isinstance(entry, tuple) else entry for entry in MAINTENANCE_COMMANDS]
    assert "dispatch_github_workflows" in names
    assert names.index("dispatch_github_workflows") < names.index("check_watchman_alerts")
    assert "workflow_dispatch" in django_settings.WATCHMAN["PROFILES"]["alerting"]
    copy_ = django_settings.WATCHMAN["ALERTING"].get("workflow_dispatch", {})
    assert all(copy_.get(key) for key in ("label", "impact", "action"))
