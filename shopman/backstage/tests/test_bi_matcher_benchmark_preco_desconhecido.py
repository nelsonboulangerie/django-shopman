"""Custo desconhecido não é zero no placar de de-para (#2633).

O comando manual `benchmark_alias_matchers` mostrava `0.0000` na coluna US$ para
modelo fora da tabela de preços. O aceite falha no main de antes por assertion:
`prices_for` devolvia `Price(0, 0)` e o relatório não dizia "custo desconhecido".
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from django.core.management import call_command
from shopman.offerman.models import Product

from shopman.backstage.bi import matcher_benchmark
from shopman.backstage.bi.matcher_benchmark import (
    BenchmarkResult,
    LLMMatcher,
    Scoreboard,
    prices_for,
    render_report,
)
from shopman.backstage.models import AliasStatus, ProductAlias


class _FakeClient:
    def __init__(self, text, usage=(300, 20)):
        message = SimpleNamespace(
            content=[SimpleNamespace(type="text", text=text)],
            usage=SimpleNamespace(input_tokens=usage[0], output_tokens=usage[1]),
            stop_reason="end_turn",
        )
        self.calls = []

        def create(**kwargs):
            self.calls.append(kwargs)
            return message

        self.messages = SimpleNamespace(create=create)


def test_unpriced_model_is_unknown_cost_and_vetoes_comparison():
    matcher = LLMMatcher(model="modelo-sem-preco", client=object())

    prices, unpriced = prices_for([matcher])

    assert prices[matcher.name] is None
    assert unpriced == ["modelo-sem-preco"]

    board = Scoreboard(matcher=matcher.name, price=None, accept_at=0.9)
    board.total = 1
    board.correct = 1
    board.input_tokens = 1_000_000
    assert board.cost_usd is None

    result = BenchmarkResult(
        cases=1,
        shortlist_size=3,
        shortlist_hits=1,
        cases_with_product=1,
        boards=[board],
    )
    text = render_report(result, source="yooga", accept_at=0.9)

    assert "custo desconhecido" in text
    assert "Sem preço cadastrado, custo desconhecido: llm:modelo-sem-preco." in text
    assert "Comparação de custo vetada" in text
    assert "Gasto estimado desta medição: desconhecido" in text
    assert "0.0000" not in text


@pytest.mark.django_db
def test_command_says_sem_preco_for_model_outside_the_table(monkeypatch, capsys):
    class OfflineLLM(LLMMatcher):
        def __init__(self, *, model=None):
            super().__init__(
                model=model,
                client=_FakeClient('{"choice": "p1", "confidence": 0.95}', usage=(300, 20)),
            )

    monkeypatch.setattr(matcher_benchmark, "LLMMatcher", OfflineLLM)
    product = Product.objects.create(sku="CT", name="Croissant Tradicional")
    ProductAlias.objects.create(
        source="yooga",
        external_name="CROISSANT TRADICIONAL",
        product=product,
        status=AliasStatus.CONFIRMED,
    )

    call_command(
        "benchmark_alias_matchers",
        matcher=["llm"],
        llm_model=["claude-haiku-4-5", "modelo-sem-preco"],
    )

    out = capsys.readouterr().out
    unknown_line = next(line for line in out.splitlines() if "llm:modelo-sem-preco" in line)
    assert "sem preço" in unknown_line
    assert "0.0000" not in unknown_line
    assert "Custo de llm:modelo-sem-preco desconhecido" in out
    assert "Comparação de custo vetada enquanto houver concorrente sem preço." in out
