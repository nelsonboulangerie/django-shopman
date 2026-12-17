"""``search_soft404`` (#5302): soft 404 do Search Console vira aviso; a API real nunca é chamada aqui."""

from __future__ import annotations

import time

import pytest
from django.conf import settings as django_settings
from django.core.cache import cache
from shopman.watchman.contracts import CheckContext, Status
from shopman.watchman.registry import build_registry

from shopman.shop.adapters import catalog_projection_google as google

pytestmark = pytest.mark.django_db
BASE = "https://www.nelsonboulangerie.com.br"
URLS = [f"{BASE}/produto/sku-{n}" for n in range(30)]


class _Resp:
    def __init__(self, status: int = 200, body: dict | None = None, text: str = ""):
        self.status_code, self.text, self.content = status, text, b"{}"
        self.json = lambda: body or {}

    def raise_for_status(self):
        assert self.status_code < 400


@pytest.fixture
def sc(monkeypatch, settings):
    import requests

    settings.SHOPMAN_STOREFRONT_BASE_URL = BASE
    estado = {"urls": list(URLS), "soft": {URLS[3]}, "inspecoes": [], "escopos": [], "status": 200}
    estado.update(vazio=set(), lento=set(), resta=60.0, custo=0.0)

    def _post(url, json=None, headers=None, timeout=None):
        estado["inspecoes"].append(json)
        estado["resta"] -= estado["custo"]  # cada inspeção gasta o prazo do Watchman
        if json["inspectionUrl"] in estado["lento"]:
            raise requests.Timeout("lento")
        if json["inspectionUrl"] in estado["vazio"]:  # 200 sem leitura
            return _Resp(body={"inspectionResult": {}})
        if estado["status"] >= 400:
            return _Resp(estado["status"], {"error": {"message": "sem acesso"}})
        fetch = "SOFT_404" if json["inspectionUrl"] in estado["soft"] else "SUCCESSFUL"
        return _Resp(body={"inspectionResult": {"indexStatusResult": {"pageFetchState": fetch}}})

    sitemap = lambda url, timeout=None: _Resp(text="".join(f"<url><loc>{u}</loc></url>" for u in estado["urls"]))  # noqa: E731
    monkeypatch.setattr(google, "_get_config", lambda: {})
    monkeypatch.setattr(google, "_service_account", lambda cfg: {"client_email": "sa@example.com"})
    monkeypatch.setattr(google, "_access_token", lambda cfg, scope="": estado["escopos"].append(scope) or "t")
    monkeypatch.setattr(requests, "get", sitemap)
    monkeypatch.setattr(requests, "post", _post)
    cache.clear()
    yield estado
    cache.clear()


def _run():
    check = next((c for c in build_registry().for_profile("alerting") if c.id == "search_soft404"), None)
    assert check is not None, "o perfil alerting não tem o check search_soft404"
    return check.run(CheckContext(profile="alerting", deadline=time.monotonic() + 60))


class _Prazo:  # relógio do teste: o prazo que o Watchman ainda dá ao check
    def __init__(self, sc):
        self.remaining_seconds = lambda: sc["resta"]


def test_lote_para_antes_de_estourar_o_prazo_do_watchman_e_a_proxima_rodada_segue_dali(sc):
    sc["soft"], sc["custo"] = set(), 6.0  # no vivo, cada inspeção levou uns 6 s: 13 dariam 78 s
    check = next(c for c in build_registry().for_profile("alerting") if c.id == "search_soft404")
    result = check.run(_Prazo(sc))
    feitas = _inspecionadas(sc, 0)
    assert sc["resta"] >= 0, "o check estourou o prazo de 60 s e o Watchman o leria como unknown"
    assert result.status is Status.PASS and result.evidence["inspected"] == len(feitas) < 13
    sc["resta"] = 60.0
    check.run(_Prazo(sc))
    assert _inspecionadas(sc, len(feitas))[0] == URLS[len(feitas)]


def _inspecionadas(sc, desde: int) -> list[str]:
    return [i["inspectionUrl"] for i in sc["inspecoes"][desde:]]


def test_rodizio_acha_o_soft_404_e_so_fecha_quando_a_ultima_inspecao_da_url_sai_limpa(sc):
    primeira = _run()
    assert primeira.status is Status.FAIL and primeira.evidence["soft404"] == [URLS[3]]
    assert _inspecionadas(sc, 0) == URLS[:13]
    assert {i["siteUrl"] for i in sc["inspecoes"]} == {"sc-domain:nelsonboulangerie.com.br"}
    assert set(sc["escopos"]) == {"https://www.googleapis.com/auth/webmasters.readonly"}

    sc["soft"] = set()  # a página foi corrigida, mas a próxima rodada inspeciona outras
    assert _run().status is Status.FAIL and _inspecionadas(sc, 13) == URLS[13:26]
    terceira = _run()
    assert _inspecionadas(sc, 26) == URLS[26:] + URLS[:9]
    assert terceira.status is Status.PASS and terceira.evidence["count"] == 0


def test_url_fora_do_sitemap_nao_conta_sem_acesso_nao_conclui_e_sem_chave_pula(sc, monkeypatch):
    assert _run().status is Status.FAIL
    sc["urls"].remove(URLS[3])
    assert _run().status is Status.PASS

    sc["status"] = 403
    sem_acesso = _run()
    assert sem_acesso.status is Status.UNKNOWN and "sem acesso" in sem_acesso.evidence["error"]

    monkeypatch.setattr(google, "_service_account", lambda cfg: None)
    assert _run().status is Status.SKIPPED


def test_regua_no_perfil_alerting_cabe_na_cota_e_fecha_no_primeiro_pass():
    from shopman.shop import watchman_checks

    check = getattr(watchman_checks, "SearchSoft404Check", None)
    assert check is not None, "o check search_soft404 não existe"
    regua = django_settings.WATCHMAN["ALERTING"].get("search_soft404") or {}
    assert "search_soft404" in django_settings.WATCHMAN["PROFILES"]["alerting"]
    assert regua.get("passes_to_close") == 1 and regua.get("every_minutes")
    assert check.BATCH * 60 / regua["every_minutes"] <= 80, "o rodízio passa de 80 inspeções por hora"


def test_resposta_sem_leitura_nao_limpa_o_lote_parcial_fica_e_a_lista_vai_inteira(sc):
    sc["soft"] = set(URLS[:25])
    _run()
    cheia = _run()
    assert cheia.status is Status.FAIL
    assert cheia.evidence["soft404"] == sorted(URLS[:25]), "a lista do aviso foi cortada"

    sc["soft"], sc["vazio"] = set(), set(URLS)
    assert _run().status is Status.FAIL, "resposta sem leitura não é inspeção limpa"
    cache.clear()
    assert _run().status is Status.UNKNOWN, "lote sem nenhuma leitura não é PASS"

    cache.clear()
    sc.update(vazio=set(), soft={URLS[0]}, lento={URLS[1]})
    parcial = _run()
    assert parcial.status is Status.FAIL and parcial.evidence["soft404"] == [URLS[0]], "o lote parcial se perdeu"
    sc["lento"], antes = set(), len(sc["inspecoes"])
    _run()
    assert sc["inspecoes"][antes]["inspectionUrl"] == URLS[1], "a rodada seguinte não recomeça de onde parou"
