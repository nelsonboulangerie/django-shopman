"""Nenhuma sonda do Watchman aprova o que ninguém respondeu (DEV-2026-1661).

Medido no alpha em 24/12/2026: o agente do pdv-main rodava o build e45faabc, atrás do esperado, e o aviso 139926
estava aberto. O computador foi desligado às 17h03 e a sonda, sem ninguém falando, disse PASS: às 18h23 o aviso
fechou sozinho com o agente ainda antigo. PASS é prova; silêncio é SKIPPED ou UNKNOWN (não abre nem fecha aviso)
ou FAIL (a fala era devida). ``SILENCIO`` enumera o perfil ``alerting`` inteiro: sonda nova entra aqui ou reprova.
"""

from __future__ import annotations

import time
from datetime import timedelta
from io import StringIO
from types import SimpleNamespace

import pytest
from django.conf import settings as django_settings
from django.core.cache import cache
from django.core.management import call_command
from django.utils import timezone
from shopman.cashman.models import Terminal
from shopman.watchman.contracts import CheckContext, Status
from shopman.watchman.registry import build_registry

from shopman.backstage.models import IncidentReaderCredential, OperatorAlert, PrintAgentCredential
from shopman.backstage.projections.pos_agent import agent_source_build
from shopman.shop.adapters import catalog_projection_google as google

pytestmark = pytest.mark.django_db
BASE = "https://loja.example.com"


@pytest.fixture(autouse=True)
def cache_limpo():
    cache.clear()
    yield
    cache.clear()


def _run(check_id: str):
    check = next(c for c in build_registry().checks if c.id == check_id)
    return check.run(CheckContext(profile="alerting", deadline=time.monotonic() + 60))


def _balcao(*, build: str, visto_ha: timedelta, atras_ha: timedelta | None = None, ref: str = "pdv-main"):
    agora = timezone.now()
    credential, _ = PrintAgentCredential.issue(terminal=Terminal.objects.create(ref=ref, label=ref), label="relay")
    PrintAgentCredential.objects.filter(pk=credential.pk).update(
        rotated_at=agora - timedelta(days=30), last_seen_at=agora - visto_ha, last_build=build,
        update_state={"behind_since": (agora - atras_ha).isoformat() if atras_ha else None, "self_update": False},
    )
    return PrintAgentCredential.objects.filter(pk=credential.pk)


def _resposta(corpo: dict | None = None, texto: str = ""):
    return lambda *a, **k: SimpleNamespace(
        status_code=200, text=texto, content=b"{}", json=lambda: corpo or {}, raise_for_status=lambda: None
    )


def _google(monkeypatch, settings, resposta):
    import requests

    settings.SHOPMAN_STOREFRONT_BASE_URL = BASE
    monkeypatch.setattr(google, "_get_config", lambda: {"account_id": "1", "data_source_id": "1"})
    monkeypatch.setattr(google, "_configured", lambda cfg: True)
    monkeypatch.setattr(google, "_service_account", lambda cfg: {"client_email": "sa@example.com"})
    monkeypatch.setattr(google, "_access_token", lambda cfg, scope="": "t")
    monkeypatch.setattr(requests, "get", resposta)


def _entregas(monkeypatch, settings):
    from shopman.shop.services import delivery_services

    def calado():
        raise TimeoutError

    backend = SimpleNamespace(is_configured=lambda: True, list_webhooks=calado)
    monkeypatch.setattr(delivery_services, "courier_backend", lambda: backend)


def _operador(monkeypatch, settings):
    import urllib.request

    def calado(*args, **kwargs):
        raise TimeoutError

    from shopman.shop.watchman_checks import WebOperatorCheck

    monkeypatch.setattr(WebOperatorCheck, "INSIST_SECONDS", 0, raising=False)
    settings.SHOPMAN_WEB_OPERATOR_PROBE_ADDRESS = "web-operator:8080"
    monkeypatch.setattr(urllib.request, "urlopen", calado)


def _ifood(monkeypatch, settings):
    settings.SHOPMAN_IFOOD = {**settings.SHOPMAN_IFOOD, "client_id": "a", "client_secret": "b"}


def _ponte(monkeypatch, settings):
    credential, _ = IncidentReaderCredential.issue(label="ponte", expires_at=timezone.now() + timedelta(days=60))
    IncidentReaderCredential.objects.filter(pk=credential.pk).update(created_at=timezone.now() - timedelta(days=3))


def _disparo(monkeypatch, settings):
    settings.GITHUB_ACTIONS_DISPATCH = {**settings.GITHUB_ACTIONS_DISPATCH, "token": "credencial-de-teste"}


def _fantasma(monkeypatch, settings):
    monkeypatch.setenv("SHOPMAN_ADR015_FORCE", "0")
    settings.SHOPMAN_ENVIRONMENT = "staging"


def _tabela(monkeypatch, settings):
    depois = timezone.now() + timedelta(days=120)  # ninguém leu a fonte desde a tabela em uso
    settings.SHOPMAN_ENVIRONMENT = "staging"
    monkeypatch.setattr(timezone, "now", lambda: depois)


NAO_JULGA, REPROVA = {Status.SKIPPED, Status.UNKNOWN}, {Status.FAIL}
#: Lê só o banco da casa: não há quem se cale.
SEM_INTERLOCUTOR = None
SILENCIO = {
    # Fechavam por silêncio, a mesma raiz.
    "counter_agent_build": (
        lambda m, s: _balcao(build="antigo", visto_ha=timedelta(hours=1), atras_ha=timedelta(days=2)), NAO_JULGA),
    "print_relay": (lambda m, s: _balcao(build="antigo", visto_ha=timedelta(hours=1)), NAO_JULGA),
    "workflow_dispatch": (_disparo, NAO_JULGA),
    "merchant_listings": (lambda m, s: _google(m, s, _resposta({"products": []})), NAO_JULGA),
    "search_soft404": (lambda m, s: _google(m, s, _resposta(texto="<urlset></urlset>")), NAO_JULGA),
    # Já não fechavam.
    "courier_webhooks": (_entregas, NAO_JULGA),
    "ifood_polling": (_ifood, NAO_JULGA),
    "web_operator": (_operador, REPROVA),
    "incident_bridge": (_ponte, REPROVA),
    "fantasma_alpha": (_fantasma, REPROVA),
    "ncm_ingest": (_tabela, REPROVA),
    "cest_checked": (_tabela, REPROVA),
    "recipe_units": SEM_INTERLOCUTOR,
    "maintenance_worker_restarts": SEM_INTERLOCUTOR,
    "fiscal_codes": SEM_INTERLOCUTOR,
    "login_code_delivery": SEM_INTERLOCUTOR,
}


def test_toda_sonda_que_vira_aviso_diz_o_que_faz_no_silencio():
    assert set(SILENCIO) == set(django_settings.WATCHMAN["PROFILES"]["alerting"])


@pytest.mark.parametrize("check_id", [check_id for check_id, caso in SILENCIO.items() if caso])
def test_silencio_nao_e_aprovacao(check_id, monkeypatch, settings):
    calar, esperado = SILENCIO[check_id]
    calar(monkeypatch, settings)
    resultado = _run(check_id)
    assert resultado.status is not Status.PASS, f"{check_id} aprovou sem ninguém responder: {resultado.summary}"
    assert resultado.status in esperado


def _so(settings, check_id: str) -> None:
    copy = {**settings.WATCHMAN["ALERTING"][check_id], "every_minutes": 0}  # cada chamada é uma rodada
    settings.WATCHMAN = {**settings.WATCHMAN, "PROFILES": {"alerting": [check_id]}, "ALERTING": {check_id: copy}}


def _rodadas(n: int) -> None:
    for _ in range(n):
        call_command("check_watchman_alerts", stdout=StringIO())


def test_agente_desatualizado_que_cala_nao_fecha_o_aviso_e_so_o_build_esperado_fecha(settings):
    _so(settings, "counter_agent_build")
    balcao = _balcao(build="e45faabc", visto_ha=timedelta(0), atras_ha=timedelta(hours=3))
    _rodadas(1)
    aviso = OperatorAlert.objects.get(resolved_at__isnull=True)

    balcao.update(last_seen_at=timezone.now() - timedelta(minutes=80))  # o computador foi desligado
    _rodadas(4)
    aviso.refresh_from_db()
    assert aviso.resolved_at is None, "o aviso fechou com o computador desligado e o agente ainda antigo"

    # Voltou com outro build que também não é o esperado, dentro das 2 h: falou, mas não provou.
    balcao.update(last_seen_at=timezone.now(), last_build="outro", update_state={"behind_since": timezone.now().isoformat()})
    _rodadas(4)
    aviso.refresh_from_db()
    assert aviso.resolved_at is None

    balcao.update(last_build=agent_source_build(), update_state={"behind_since": None})
    _rodadas(3)
    aviso.refresh_from_db()
    assert aviso.resolved_at is not None


def test_a_ultima_palavra_no_build_esperado_vale_com_o_balcao_desligado_mas_nao_pelo_vizinho():
    _balcao(build=agent_source_build(), visto_ha=timedelta(hours=12))
    assert _run("counter_agent_build").status is Status.PASS
    _balcao(build="antigo", visto_ha=timedelta(hours=12), atras_ha=timedelta(days=1), ref="pdv-2")
    resultado = _run("counter_agent_build")
    assert resultado.status is Status.SKIPPED and resultado.evidence["unconfirmed"] == ["pdv-2"]


def test_rodada_sem_nenhuma_inspecao_feita_nao_aprova_o_soft_404(monkeypatch, settings):
    _google(monkeypatch, settings, _resposta(texto=f"<urlset><url><loc>{BASE}/produto/a</loc></url></urlset>"))
    check = next(c for c in build_registry().checks if c.id == "search_soft404")
    resultado = check.run(SimpleNamespace(remaining_seconds=lambda: 0.5))  # o sitemap gastou o prazo da rodada
    assert resultado.status is Status.UNKNOWN, "aprovou as páginas sem inspecionar nenhuma"


def test_conta_vazia_no_google_nao_apaga_a_referencia_da_queda(monkeypatch, settings):
    from shopman.shop.watchman_checks import MerchantListingsCheck

    cache.set(MerchantListingsCheck.REFERENCE_KEY, 31, None)
    _google(monkeypatch, settings, _resposta({"products": []}))
    assert _run("merchant_listings").status is Status.UNKNOWN
    assert cache.get(MerchantListingsCheck.REFERENCE_KEY) == 31
