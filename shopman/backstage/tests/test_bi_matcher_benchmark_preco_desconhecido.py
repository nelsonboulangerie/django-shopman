"""Custo desconhecido não é zero no placar de de-para (#2633).

O comando manual `benchmark_alias_matchers` mostrava `0.0000` na coluna US$ para
modelo fora da tabela de preços. O aceite falha no main de antes por assertion:
`prices_for` devolvia `Price(0, 0)` e o relatório não dizia "custo desconhecido".
"""

from __future__ import annotations

from shopman.backstage.bi.matcher_benchmark import (
    BenchmarkResult,
    LLMMatcher,
    Scoreboard,
    prices_for,
    render_report,
)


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
