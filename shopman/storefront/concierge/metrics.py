"""A régua da Concierge: quanto custou e quanto demorou cada resposta.

Fatia 1 do estudo ``docs/plans/completed/CONCIERGE-ARQUITETURA-ALVO.md`` (OBS0310-K). O
cliente não vê nada mudar: o turno roda igual, e o que ele gastou fica gravado
em ``ConversationMessage.usage`` do primeiro bloco da resposta (formato em
``docs/reference/data-schemas.md``, "Régua da Concierge").

Um ``TurnMeter`` acompanha um turno:

- ``stage(nome)`` cronometra uma etapa (``triage``, ``intents``, ``tools``);
- ``wrap(cliente, etapa)`` devolve o cliente do modelo medido: cada
  ``messages.create`` soma tempo na etapa e tokens por (etapa, modelo),
  inclusive a ESCRITA de cache, que a conversa nunca gravou;
- ``wrap_jev(concorrente)`` faz o mesmo com o Jev (``scores``).

O medidor nunca derruba o turno: medir é efeito colateral, e qualquer coisa
estranha no ``usage`` vira zero.
"""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager, nullcontext
from datetime import datetime

from django.utils import timezone

from shopman.shop.services.ai_pricing import usage_cost

USAGE_VERSION = 1
TOKEN_KEYS = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
#: US$ por milhão de tokens de entrada do Jev (preço anunciado; saída grátis).
JEV_PRICE_IN_PER_M = 0.042

LAYER_CONTEXT = "context"  # a porta da casa, sem modelo: a entrada no site, a sacola da loja pelo código NB
LAYER_MEDIA = "media"  # C1: mídia sem texto, mensagem fixa
LAYER_TURN_LIMIT = "turn_limit"  # teto diário de turnos
LAYER_TEAM = "team"  # o motor não respondeu: a equipe assume, com aviso e cartão (O7)
LAYER_HANDOFF = "handoff"  # uma porta da casa chamou a equipe
LAYER_HOUSE_RULE = "house_rule"  # regra da casa: frase fixa (R7, R8) ou resposta segurada (equipe)
LAYER_FRAMEWORK = "framework"  # o turno do motor do framework, com molde da Nice (O7: o único)


def _int(value) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


class TurnMeter:
    """Tempo por etapa e tokens por (etapa, modelo) de um turno. Aguenta chamadas ao mesmo tempo."""

    def __init__(self):
        self._lock = threading.Lock()
        self._spans: dict[str, list[tuple[float, float]]] = {}
        self._started = time.perf_counter()
        self.stages_ms: dict[str, float] = {}
        self.calls: dict[tuple[str, str], dict] = {}
        self.layer = ""
        self.received_at: datetime | None = None
        self.triage_source = ""
        self.triage_classifier = ""
        #: Intenções no plural: as partes do turno e quem as leu (``intents.Plan.as_dict``).
        self.intents: dict = {}

    # ── Etapas ───────────────────────────────────────────────────────

    @contextmanager
    def stage(self, name: str):
        started = time.perf_counter()
        try:
            yield
        finally:
            self.add_time(name, (time.perf_counter() - started) * 1000)

    def add_time(self, name: str, ms: float) -> None:
        with self._lock:
            self.stages_ms[name] = self.stages_ms.get(name, 0.0) + ms

    def add_span(self, name: str, start: float, end: float) -> None:
        """O tempo de uma chamada, pelo relógio: o que ela passou junto de outra da mesma etapa conta uma vez."""
        with self._lock:
            spans = self._spans.setdefault(name, [])
            touching = [span for span in spans if span[0] <= end and span[1] >= start]
            whole = min([start, *(span[0] for span in touching)]), max([end, *(span[1] for span in touching)])
            added = whole[1] - whole[0] - sum(span[1] - span[0] for span in touching)
            self._spans[name] = [*(span for span in spans if span not in touching), whole]
            self.stages_ms[name] = self.stages_ms.get(name, 0.0) + added * 1000

    # ── Tokens ───────────────────────────────────────────────────────

    def add_call(self, stage: str, model: str, usage=None, *, provider: str = "anthropic") -> None:
        tokens = {key: _int(usage.get(key) if isinstance(usage, dict) else getattr(usage, key, 0)) for key in TOKEN_KEYS}
        with self._lock:
            row = self.calls.setdefault(
                (stage, model or "?"),
                {"stage": stage, "model": model or "?", "provider": provider, "calls": 0, **dict.fromkeys(TOKEN_KEYS, 0)},
            )
            row["calls"] += 1
            for key, value in tokens.items():
                row[key] += value

    def wrap(self, client, stage: str, *, factory=None):
        """O cliente do modelo, medido. ``factory`` cria o cliente só se for usado."""
        if client is None and factory is None:
            return None
        return _MeteredClient(self, stage, client, factory)

    def wrap_jev(self, contender):
        return None if contender is None else _MeteredJev(self, contender)

    # ── Registro ─────────────────────────────────────────────────────

    def as_usage(self, *, received_at: datetime | None = None, now: datetime | None = None) -> dict:
        """O que vai para ``ConversationMessage.usage`` (data-schemas, "Régua da Concierge")."""
        totals = dict.fromkeys(TOKEN_KEYS, 0)
        cost, unpriced, calls = 0.0, [], []
        with self._lock:        # a chamada que passou do prazo ainda pode chegar
            rows, stages = [dict(row) for row in self.calls.values()], sorted(self.stages_ms.items())
        for row in rows:
            for key in TOKEN_KEYS:
                totals[key] += row[key]
            if row["provider"] == "typesafe":
                row_cost = row["input_tokens"] * JEV_PRICE_IN_PER_M / 1_000_000
            else:
                row_cost = usage_cost(row["model"], row)
            if row_cost is None:
                unpriced.append(row["model"])
                row["cost_usd"] = None
            else:
                row["cost_usd"] = round(row_cost, 6)
                cost += row_cost
            calls.append(row)
        turn_ms = (time.perf_counter() - self._started) * 1000
        latency = {"turn": round(turn_ms)}
        if received_at is not None:
            now = now or timezone.now()
            latency["total"] = max(0, round((now - received_at).total_seconds() * 1000))
        for name, ms in stages:
            latency[name] = round(ms)
        payload = {
            "version": USAGE_VERSION,
            "layer": self.layer,
            "triage": {"classifier": self.triage_classifier, "source": self.triage_source},
            "calls": calls,
            **totals,
            "cost_usd": None if unpriced else round(cost, 6),
            "latency_ms": latency,
        }
        if unpriced:
            payload["unpriced_models"] = sorted(set(unpriced))
        if self.intents:
            payload["intents"] = self.intents
        return payload


class _Messages:
    def __init__(self, metered):
        self._metered = metered

    def create(self, **kwargs):
        metered = self._metered
        started = time.perf_counter()
        try:
            response = metered.target.messages.create(**kwargs)
        finally:
            metered.meter.add_span(metered.stage, started, time.perf_counter())
        model = str(kwargs.get("model") or getattr(response, "model", "") or "")
        metered.meter.add_call(metered.stage, model, getattr(response, "usage", None))
        return response


class _MeteredClient:
    """Repassa tudo ao cliente real; só ``messages.create`` é medido."""

    def __init__(self, meter: TurnMeter, stage: str, client, factory):
        self.meter, self.stage = meter, stage
        self._client, self._factory = client, factory
        self.messages = _Messages(self)

    @property
    def target(self):
        if self._client is None:
            self._client = self._factory()
        return self._client

    def __getattr__(self, name):
        return getattr(self.target, name)


class _MeteredJev:
    """O concorrente Jev medido: tempo da chamada e tokens de entrada."""

    def __init__(self, meter: TurnMeter, contender):
        self.meter, self.contender = meter, contender

    def scores(self, sample, categories):
        started = time.perf_counter()
        try:
            prediction = self.contender.scores(sample, categories)
        finally:
            # Parte da etapa de triagem (cronometrada inteira por quem chama).
            self.meter.add_time("jev", (time.perf_counter() - started) * 1000)
        self.meter.add_call(
            "jev",
            str(getattr(self.contender, "model", "") or "jev"),
            {"input_tokens": getattr(prediction, "input_tokens", 0), "output_tokens": getattr(prediction, "output_tokens", 0)},
            provider="typesafe",
        )
        return prediction

    def __getattr__(self, name):
        return getattr(self.contender, name)


def stage_of(conversation, name: str):
    """A etapa ``name`` do medidor do turno, ou nada quando o turno não é medido."""
    meter = getattr(conversation, "_meter", None)
    return meter.stage(name) if meter is not None else nullcontext()


