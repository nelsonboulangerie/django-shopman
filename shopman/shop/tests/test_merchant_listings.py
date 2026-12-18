"""``merchant_listings``: o e-mail do Google de 10/12 (Free listings BR, 31 para 21) vira check (DEV-2026-990).

A conta é contra o último total APROVADO lido; a Merchant API real nunca é chamada aqui.
"""

from __future__ import annotations

import time
from unittest.mock import patch

import pytest
from django.core.cache import cache
from shopman.watchman.contracts import CheckContext, Status
from shopman.watchman.registry import build_registry

from shopman.shop.adapters import catalog_projection_google as google

pytestmark = pytest.mark.django_db

MOTIVOS = ["Imagem pequena", "Preço divergente", "Imagem pequena", "Sem GTIN", "Política", "Imagem pequena"]


def _produto(aprovado: bool, motivo: str = "") -> dict:
    ok = {"reportingContext": "FREE_LISTINGS", "approvedCountries": ["BR"]}
    no = {"reportingContext": "FREE_LISTINGS", "disapprovedCountries": ["BR"]}
    # O aviso só dos EUA (e o que não afeta) nunca vira motivo a corrigir no Brasil.
    eua = {"reportingContext": "FREE_LISTINGS", "description": "Aviso só dos EUA", "applicableCountries": ["US"]}
    issues = [{"reportingContext": "FREE_LISTINGS", "description": motivo}, eua] if motivo else []
    return {"productStatus": {"destinationStatuses": [ok if aprovado else no], "itemLevelIssues": issues}}


class _Resposta:
    status_code, content = 200, b"{}"

    def __init__(self, body: dict):
        self.json = lambda: body


@pytest.fixture
def merchant(monkeypatch):
    import requests

    estado = {"produtos": [], "paginas": []}

    def _get(url, params=None, headers=None, timeout=None):
        estado["paginas"].append((url, dict(params or {})))
        produtos, token = estado["produtos"], (params or {}).get("pageToken")
        # Duas páginas: a leitura segue o nextPageToken até o fim.
        return _Resposta({"products": produtos[15:]} if token else {"products": produtos[:15], "nextPageToken": "p2"})

    monkeypatch.setattr(google, "_get_config", lambda: {"account_id": "5881119366", "data_source_id": "1"})
    monkeypatch.setattr(google, "_configured", lambda cfg: True)
    monkeypatch.setattr(google, "_access_token", lambda cfg: "t")
    monkeypatch.setattr(requests, "get", _get)
    cache.clear()
    yield estado
    cache.clear()


def _run():
    check = next((c for c in build_registry().for_profile("alerting") if c.id == "merchant_listings"), None)
    assert check is not None, "o perfil alerting não tem o check merchant_listings"
    return check.run(CheckContext(profile="alerting", deadline=time.monotonic() + 60))


def test_queda_de_aprovados_reprova_com_contagens_e_motivos_e_31_de_31_passa(merchant):
    merchant["produtos"] = [_produto(True) for _ in range(31)]
    primeira = _run()
    assert primeira.status is Status.PASS
    assert merchant["paginas"][0][0].endswith("/products/v1/accounts/5881119366/products")
    assert len(merchant["paginas"]) == 2

    merchant["produtos"] = [_produto(True) for _ in range(21)] + [_produto(False, m) for m in MOTIVOS] + [
        _produto(False, "Preço divergente") for _ in range(4)
    ]
    queda = _run()
    assert queda.status is Status.FAIL
    assert (queda.evidence["approved"], queda.evidence["products"], queda.evidence["reference"]) == (21, 31, 31)
    assert queda.evidence["top_reasons"] == ["Preço divergente (5)", "Imagem pequena (3)", "Sem GTIN (1)"]
    assert _run().status is Status.FAIL  # a referência não anda enquanto a queda dura

    merchant["produtos"] = [_produto(True) for _ in range(31)]
    assert _run().status is Status.PASS


def test_item_novo_em_revisao_e_item_retirado_nao_sao_queda(merchant):
    merchant["produtos"] = [_produto(True) for _ in range(31)]
    with patch.object(cache, "set", wraps=cache.set) as guarda:
        assert _run().status is Status.PASS
    assert guarda.call_args.args[2] is None  # sem prazo: a queda que dura nunca vira referência sozinha
    # Dez itens novos ainda em revisão: o total publicado sobe, os aprovados ficam em 31.
    merchant["produtos"] += [_produto(False, "Em revisão") for _ in range(10)]
    assert _run().status is Status.PASS
    # Dez itens retirados do canal: a conta encolhe junto, não é recusa do Google.
    merchant["produtos"] = [_produto(True) for _ in range(21)]
    assert _run().status is Status.PASS


def test_sem_conta_configurada_nao_chama_o_google(merchant, monkeypatch):
    monkeypatch.setattr(google, "_configured", lambda cfg: False)
    assert _run().status is Status.SKIPPED
    assert merchant["paginas"] == []


def _oculto(aprovado: bool) -> dict:
    """Item que a loja ocultou do Google (``display.hidden_skus``): fora de todos os destinos."""
    produto = _produto(aprovado)
    produto["productAttributes"] = {"excludedDestinations": list(google.display_catalog.GOOGLE_DESTINATIONS)}
    return produto


def test_item_que_a_loja_ocultou_nao_conta_e_o_vaivem_dele_no_google_nao_reprova(merchant):
    """#5508: 61 SKUs ocultos desde 29/10 (loja online fechada) e o aviso de 18/12 veio sem motivo nenhum."""
    merchant["produtos"] = [_produto(True) for _ in range(15)] + [_oculto(True) for _ in range(13)]
    primeira = _run()
    assert primeira.status is Status.PASS
    assert (primeira.evidence["approved"], primeira.evidence["products"]) == (15, 15)
    assert primeira.evidence["excluded"] == 13
    # O Google tira a aprovação dos ocultos: a loja pediu para não mostrá-los, nada foi reprovado.
    merchant["produtos"] = [_produto(True) for _ in range(15)] + [_oculto(False) for _ in range(13)]
    assert _run().status is Status.PASS
    # A queda entre os que a loja mostra segue reprovando.
    merchant["produtos"] = [_produto(True) for _ in range(10)] + [_produto(False, "Preço divergente") for _ in range(5)]
    queda = _run()
    assert queda.status is Status.FAIL
    assert (queda.evidence["approved"], queda.evidence["reference"]) == (10, 15)
