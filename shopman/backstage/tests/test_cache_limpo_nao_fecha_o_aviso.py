"""Com o aviso aberto, limpar o cache não o fecha sem a causa ter saído (#5921, DEV-2026-1837).

``merchant_listings`` e ``search_soft404`` guardavam a memória da falha só no cache. Limpo, a queda virava a nova
referência, ou o primeiro lote limpo aprovava, e o aviso fechava com o defeito no ar. Aqui o ciclo de verdade
(``check_watchman_alerts``) roda contra um Google de mentira, com o aviso no banco.
"""

from __future__ import annotations

from io import StringIO

import pytest
from django.core.cache import cache
from django.core.management import call_command

from shopman.backstage.models import OperatorAlert
from shopman.shop.adapters import catalog_projection_google as google

pytestmark = pytest.mark.django_db
BASE = "https://www.nelsonboulangerie.com.br"
URLS = [f"{BASE}/produto/sku-{n}" for n in range(30)]


class _Resposta:
    status_code, content = 200, b"{}"

    def __init__(self, body: dict | None = None, text: str = ""):
        self.text, self.json = text, lambda: body or {}

    def raise_for_status(self):
        return None


@pytest.fixture
def mundo(monkeypatch, settings):
    import requests

    estado = {"aprovados": 31, "produtos": 31, "soft": {URLS[20]}, "fora": False}

    def _get(url, **kwargs):
        if estado["fora"]:
            raise requests.ConnectionError("fora do ar")
        if url.endswith("/sitemap.xml"):
            return _Resposta(text="".join(f"<url><loc>{u}</loc></url>" for u in URLS))
        linha = lambda ok: {"productStatus": {"destinationStatuses": [  # noqa: E731
            {"reportingContext": "FREE_LISTINGS", "approvedCountries": ["BR"] if ok else []}]}}
        return _Resposta({"products": [linha(n < estado["aprovados"]) for n in range(estado["produtos"])]})

    def _post(url, json=None, **kwargs):
        fetch = "SOFT_404" if json["inspectionUrl"] in estado["soft"] else "SUCCESSFUL"
        return _Resposta({"inspectionResult": {"indexStatusResult": {"pageFetchState": fetch}}})

    settings.SHOPMAN_STOREFRONT_BASE_URL = BASE
    monkeypatch.setattr(google, "_get_config", lambda: {"account_id": "1", "data_source_id": "1"})
    monkeypatch.setattr(google, "_configured", lambda cfg: True)
    monkeypatch.setattr(google, "_service_account", lambda cfg: {"client_email": "sa@example.com"})
    monkeypatch.setattr(google, "_access_token", lambda cfg, scope="": "t")
    monkeypatch.setattr(requests, "get", _get)
    monkeypatch.setattr(requests, "post", _post)

    def so(check_id: str) -> None:
        copy = {**settings.WATCHMAN["ALERTING"][check_id], "every_minutes": 0}  # cada chamada é uma rodada
        settings.WATCHMAN = {**settings.WATCHMAN, "PROFILES": {"alerting": [check_id]}, "ALERTING": {check_id: copy}}

    estado["so"] = so
    cache.clear()
    yield estado
    cache.clear()


def _rodadas(n: int) -> None:
    for _ in range(n):
        call_command("check_watchman_alerts", stdout=StringIO())


def _abertos() -> int:
    return OperatorAlert.objects.filter(type="watchman_check_failed", resolved_at__isnull=True).count()


@pytest.mark.parametrize("comecou_fora_do_ar", [False, True])
def test_a_queda_de_aprovados_nao_vira_referencia_quando_o_cache_se_limpa(mundo, comecou_fora_do_ar, monkeypatch):
    mundo["so"]("merchant_listings")
    _rodadas(1)
    if comecou_fora_do_ar:  # o aviso nasceu de "não deu para conferir" e só depois virou queda
        from shopman.backstage.management.commands import check_watchman_alerts as comando

        monkeypatch.setattr(comando, "unknown_hours", lambda: 0)
        mundo["fora"] = True
        _rodadas(1)
        mundo["fora"] = False
    mundo["aprovados"] = 16
    _rodadas(2)
    assert _abertos() == 1

    cache.clear()
    _rodadas(4)
    assert _abertos() == 1, "o cache se limpou e o aviso fechou com 16 de 31 aprovados"

    mundo["aprovados"] = 31
    _rodadas(3)
    assert _abertos() == 0


def test_o_soft_404_so_fecha_depois_de_reler_o_que_reprovava(mundo):
    mundo["so"]("search_soft404")
    _rodadas(2)  # a página 20 está no segundo lote
    assert _abertos() == 1

    cache.clear()
    _rodadas(1)  # o primeiro lote, limpo, não inspeciona a página 20
    assert _abertos() == 1, "o cache se limpou e o aviso fechou sem reler a página que reprovava"
    _rodadas(3)
    assert _abertos() == 1, "a página segue em soft 404"

    cache.clear()
    mundo["soft"] = set()  # corrigida: fecha quando o sitemap inteiro for relido
    _rodadas(3)
    assert _abertos() == 0


def test_sem_aviso_aberto_o_cache_limpo_nao_segura_a_aprovacao(mundo):
    mundo["so"]("search_soft404")
    mundo["soft"] = set()
    _rodadas(1)
    assert _abertos() == 0
    assert cache.get("watchman_alerts:search_soft404")["passes"] == 1
