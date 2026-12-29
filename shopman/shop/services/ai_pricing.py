"""Preço de modelo de IA para os placares dos pilotos — uma tabela só.

Os pilotos (de-para do B.I. no backstage, intenções da mensageria no
storefront) comparam custo entre concorrentes, e os dois precisam do MESMO
preço por modelo. Mora no orquestrador porque backstage e storefront não se
importam.

Tabela = preço público da Anthropic (24/06/2026; Sonnet 5.5 na tabela de
25/09/2026), em US$ por milhão de tokens (entrada, saída). É só o default do
placar: os comandos aceitam preço por argumento, e modelo fora da tabela sai com
custo desconhecido e aviso.

O cache de prompt tem preço próprio, derivado da entrada: ler do cache custa um
décimo (``CACHE_READ_FACTOR``) e escrever no cache de 5 minutos custa 1,25 vez
(``CACHE_WRITE_FACTOR``). ``usage_cost`` soma as quatro parcelas; é a conta da
régua da Concierge (``storefront/concierge/metrics.py``).

Quem cobra por horário mora em ``ai_prices.json``: cada modelo com as versões do preço
(``since``: o dia desde quando vale), o mais alto dela e as horas mais baratas, em UTC.
Hora que a tabela não diz, dia antes da versão ou chamada sem hora contam pelo mais
alto: o freio de gasto nunca erra para menos.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

DATED_PRICES: dict[str, list[dict]] = json.loads((Path(__file__).parent / "ai_prices.json").read_text(encoding="utf-8"))

LLM_PRICES = {
    "claude-haiku-4-5": (1.00, 5.00),
    "claude-sonnet-5": (2.00, 10.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5": (5.00, 25.00),
    "claude-opus-5-5": (4.00, 20.00),
    # Quem cobra por horário entra pelo mais alto: é o que a reserva do freio usa.
    **{
        model: tuple(max(version["highest"][part] for version in versions) for part in ("input", "output"))
        for model, versions in DATED_PRICES.items()
    },
}


def model_prices(model: str) -> tuple[float, float] | None:
    """(entrada, saída) em US$/M da tabela pública, ou ``None``: custo desconhecido.

    Preço de API é dado público de referência, não configuração da loja: mora aqui,
    no código, e não na conexão. Modelo fora da tabela tem custo desconhecido, e o
    teto de gasto dos placares o deixa de fora.
    """
    return LLM_PRICES.get(model)


@dataclass
class Price:
    """US$ por milhão de tokens."""

    input_per_m: float = 0.0
    output_per_m: float = 0.0

    def cost(self, input_tokens: int, output_tokens: int) -> float:
        return (input_tokens * self.input_per_m + output_tokens * self.output_per_m) / 1_000_000


#: Fração do preço de entrada cobrada por token lido do cache.
CACHE_READ_FACTOR = 0.10
#: Fração do preço de entrada cobrada por token escrito no cache (TTL de 5 minutos).
CACHE_WRITE_FACTOR = 1.25


def _rates_at(versions: list[dict], moment: datetime) -> list[dict]:
    """O preço de um instante; os mais altos de cada versão, se a tabela não diz o daquela hora."""
    utc = moment.astimezone(UTC)
    in_force = [version for version in versions if version["since"] <= utc.date().isoformat()]
    if not in_force:
        return [version["highest"] for version in versions]
    version, clock = max(in_force, key=lambda each: each["since"]), utc.strftime("%H:%M")  # hora-ok: comparação interna
    for rate in version["cheaper"]:
        if any(utc.weekday() in span["days"] and span["from"] <= clock < span["to"] for span in rate["utc"]):
            return [rate["usd"]]
    return [version["highest"]]


def rates(model: str, *moments: datetime) -> dict[str, float] | None:
    """US$/M de cada parcela (``input``, ``cache_read``, ``cache_write``, ``output``) na hora da chamada.

    ``moments``: o começo e o fim da chamada; se ela atravessa a virada, vale o mais
    alto. Sem hora, o mais alto do modelo. Modelo fora da tabela devolve ``None``.
    """
    versions = DATED_PRICES.get(model)
    if versions is None:
        prices = model_prices(model)
        return factored(prices) if prices else None
    found = [rate for moment in moments for rate in _rates_at(versions, moment)] or [version["highest"] for version in versions]
    return {part: max(rate[part] for rate in found) for part in found[0]}


def factored(prices: tuple[float, float]) -> dict[str, float]:
    """As quatro parcelas de quem cobra o cache como fração da entrada."""
    price_in, price_out = prices
    return {
        "input": price_in, "cache_read": price_in * CACHE_READ_FACTOR,
        "cache_write": price_in * CACHE_WRITE_FACTOR, "output": price_out,
    }


def usage_cost(model: str, usage: Mapping, *moments: datetime) -> float | None:
    """US$ de uma resposta do modelo, com as quatro parcelas do ``usage`` da API.

    ``usage`` tem as chaves da Anthropic (``input_tokens``, ``output_tokens``,
    ``cache_read_input_tokens``, ``cache_creation_input_tokens``); a que faltar
    conta zero. ``moments``: quando a chamada começou e terminou (:func:`rates`). Modelo
    fora da tabela devolve ``None``: custo desconhecido não é custo zero.
    """
    price = rates(model, *moments)
    if price is None:
        return None
    tokens = {key: int(usage.get(key) or 0) for key in (
        "input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens",
    )}
    return (
        tokens["input_tokens"] * price["input"]
        + tokens["cache_read_input_tokens"] * price["cache_read"]
        + tokens["cache_creation_input_tokens"] * price["cache_write"]
        + tokens["output_tokens"] * price["output"]
    ) / 1_000_000
