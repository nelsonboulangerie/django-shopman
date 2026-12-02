# ruff: noqa: F401, F811
"""O que a bateria paga no ar mostrou em 30/11/2026 e o conserto de cada um.

- Um timeout isolado do provedor (8,9 s) derrubou a rodada inteira e pulou os cartões. O leitor ganha
  uma tentativa a mais, e o tempo esgotado conta como queda para a regra local, que é o que acontece no ar.
- "baguete" sozinha é a Tradition (dono, 30/11/2026: "Sim, Tradition"): a marca do catálogo que o
  comando ``concierge_keywords`` grava.
"""

from __future__ import annotations

import pytest
from shopman.offerman.models import Product

from shopman.storefront.concierge import model_reader
from shopman.storefront.management.commands.concierge_eval import Command, is_timeout
from shopman.storefront.tests.test_concierge_engine import _listed, conversation, customer, surface

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize(("erro", "esperado"), [
    ("cont-o-do-trabalho #2: APITimeoutError: Request timed out.", True),
    ("caso #1: ReadTimeout: timed out", True),
    ("caso #1: PermissionDeniedError: Error code: 403", False),
    ("caso #1: RateLimitError: limite", False),
])
def test_only_the_provider_timeout_is_a_fallback(erro, esperado):
    assert is_timeout(erro) is esperado


def test_a_timeout_does_not_void_the_score_but_a_refusal_does():
    base = {"interrompido": "", "chamadas": 1}
    assert Command._problemas({**base, "erros": ["a #1: APITimeoutError: Request timed out."]}) == []
    problems = Command._problemas({**base, "erros": ["a #1: APITimeoutError: x", "b #1: PermissionDeniedError: y"]})
    assert problems == ["a IA recusou 1 falas; a primeira: b #1: PermissionDeniedError: y"]


def test_the_reader_tries_once_more(monkeypatch):
    from shopman.shop import ai

    # O conftest troca ``build_client`` para a leitura nunca abrir rede; aqui o que vale é o
    # ``build_client`` de verdade, e a rede fica fora pelo ``ai.anthropic_client`` falso.
    monkeypatch.undo()
    seen = {}

    def fake(purpose, **kwargs):
        seen.update(kwargs, purpose=purpose)
        return object(), "modelo"

    monkeypatch.setattr(ai, "anthropic_client", fake)
    model_reader.build_client()
    assert seen == {"purpose": "intents", "timeout": model_reader.READ_TIMEOUT_S, "max_retries": 1}


def test_the_keywords_command_writes_the_house_short_name(conversation, tmp_path):
    import json
    from io import StringIO

    from django.core.management import call_command

    _listed("TRADI", "Baguette de Tradition", stock="10")
    proposal = tmp_path / "proposta.json"
    proposal.write_text(json.dumps({"products": {"TRADI": {"default_for": ["baguete"]}}}), encoding="utf-8")
    call_command("concierge_keywords", "--proposal", str(proposal), stdout=StringIO())
    assert "concierge_default_for" not in (Product.objects.get(sku="TRADI").metadata or {})  # sem --write, só mostra
    out = StringIO()
    call_command("concierge_keywords", "--proposal", str(proposal), "--write", stdout=out)
    assert Product.objects.get(sku="TRADI").metadata["concierge_default_for"] == ["baguete"]
    assert "sozinho: baguete" in out.getvalue()
