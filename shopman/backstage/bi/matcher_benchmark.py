"""Piloto do de-para de produto: quem acerta, quanto demora, quanto custa.

Compara formas de responder "este item do histórico é qual produto do
catálogo?" contra o **gabarito que a casa já deu**: os ``ProductAlias``
confirmados no Admin (com produto, ou confirmados sem produto = extinto / fora
do catálogo). Nada aqui grava alias; o piloto só mede.

- ``fuzzy``: o que o ``suggest_aliases`` faz hoje (``rapidfuzz.token_set_ratio``
  sobre nome normalizado, corte ``DEFAULT_MIN_SCORE``). Custo zero, roda local.
- ``jev``: o modelo de decisão da TypeSafe. Recebe os K candidatos mais
  parecidos (a mesma lista curta do fuzzy) mais a opção ``other`` e devolve
  uma escolha com probabilidade. Cobra só entrada.
- ``llm:<modelo>``: o mesmo pedido a um modelo no formato Anthropic (conexão de
  IA do propósito ``benchmark``), com resposta em JSON — o do dia e o Haiku, lado a lado. É a
  linha de base que o Jev promete bater em custo e tempo.
- ``embed``: embeddings locais (``fastembed``), o produto mais próximo em
  significado no catálogo inteiro. Custo zero, nada sai da casa.

Todos olham **só o nome**: SKU exato continua ganhando antes de tudo no
sugestor, e não é ali que mora a dúvida. Jev e LLM veem apenas a lista
curta, então o teto deles é a "cobertura da lista curta" que o relatório mostra
— se o produto certo não está entre os K, nenhum dos dois tem como acertar.

Nenhum dado pessoal sai daqui: só nome de produto da origem e nome/SKU do
catálogo.
"""

from __future__ import annotations

import json
import logging
import re
import statistics
import time
from dataclasses import dataclass, field

from shopman.backstage.bi.mapping import DEFAULT_MIN_SCORE, normalize_name
from shopman.shop.services.ai_pricing import Price

logger = logging.getLogger(__name__)

DEFAULT_SHORTLIST = 10
OTHER = "other"


@dataclass(frozen=True)
class CatalogEntry:
    pk: int
    sku: str
    name: str
    normalized: str


@dataclass(frozen=True)
class Case:
    """Uma linha do gabarito: o nome da origem e o produto que a pessoa confirmou."""

    external_name: str
    expected_pk: int | None  # None = confirmado como fora do catálogo


@dataclass
class Verdict:
    product_pk: int | None
    confidence: float  # 0–1
    latency_ms: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    error: str = ""


class MatcherNotConfigured(Exception):
    """Falta credencial para este concorrente neste ambiente."""


class MatcherResponseError(Exception):
    """O provedor respondeu algo que não dá para ler como escolha."""


# ── Gabarito e catálogo ─────────────────────────────────────────────────────


def load_catalog() -> list[CatalogEntry]:
    from shopman.offerman.models import Product

    return [
        CatalogEntry(pk=pk, sku=sku, name=name, normalized=normalize_name(name))
        for pk, sku, name in Product.objects.order_by("sku").values_list("id", "sku", "name")
    ]


def gold_cases(source: str, *, limit: int | None = None) -> list[Case]:
    """Os de-paras confirmados da origem que têm nome para comparar."""
    from shopman.backstage.models import ProductAlias

    aliases = (
        ProductAlias.objects.confirmed()
        .filter(source=source)
        .exclude(external_name="")
        .order_by("id")
        .values_list("external_name", "product_id")
    )
    if limit:
        aliases = aliases[:limit]
    return [Case(external_name=name, expected_pk=product_id) for name, product_id in aliases]


def shortlist(name: str, catalog: list[CatalogEntry], k: int) -> list[tuple[CatalogEntry, int]]:
    """Os K produtos de nome mais parecido, com o score do fuzzy (0–100)."""
    from rapidfuzz import fuzz, process

    choices = {index: entry.normalized for index, entry in enumerate(catalog)}
    found = process.extract(normalize_name(name), choices, scorer=fuzz.token_set_ratio, limit=k)
    return [(catalog[index], int(round(score))) for _normalized, score, index in found]


# ── Concorrentes ────────────────────────────────────────────────────────────


class FuzzyMatcher:
    """O sugestor de hoje: o mais parecido, se passar do corte."""

    name = "fuzzy"

    def __init__(self, *, min_score: int = DEFAULT_MIN_SCORE):
        self.min_score = min_score

    def match(self, case: Case, candidates: list[tuple[CatalogEntry, int]]) -> Verdict:
        if not candidates:
            return Verdict(product_pk=None, confidence=0.0)
        entry, score = candidates[0]
        return Verdict(product_pk=entry.pk if score >= self.min_score else None, confidence=score / 100)


def _choice_keys(candidates: list[tuple[CatalogEntry, int]]) -> dict[str, CatalogEntry]:
    return {f"p{position}": entry for position, (entry, _score) in enumerate(candidates, start=1)}


QUESTION = "Qual produto do catálogo é este item do histórico de vendas?"
OTHER_DESCRIPTION = "Nenhum destes: produto fora do catálogo, extinto ou diferente de todos."


class JevMatcher:
    """TypeSafe Jev: uma pergunta de escolha entre os candidatos e ``other``.

    Formato da referência da API (https://docs.typesafe.ai/api.md, lida em
    02/10/2026): ``POST /v1/systemone`` com ``Authorization: Bearer``, corpo
    ``{state, model, questions}``; a pergunta é ``{"type": "choice",
    "instructions": ..., "criteria": {opção: descrição}}``, sempre com
    ``other``. A leitura mora em ``parse_jev_response``.
    """

    name = "jev"

    def __init__(self, *, timeout: float = 15.0, session=None):
        from shopman.shop import ai

        try:
            # Só nome de produto sai da casa: sem texto de cliente.
            self.url, self.api_key, self.model = ai.jev_endpoint(customer_text=False)
        except ai.AINotConfigured as exc:
            raise MatcherNotConfigured(f"Jev não configurado: {exc}.") from exc
        self.timeout = timeout
        if session is None:
            import requests

            session = requests.Session()
        self.session = session

    def build_request(self, case: Case, keyed: dict[str, CatalogEntry]) -> dict:
        choices = {key: f"{entry.name} (SKU {entry.sku})" for key, entry in keyed.items()}
        choices[OTHER] = OTHER_DESCRIPTION
        return {
            "model": self.model,
            "state": {"sales_history_item": case.external_name},
            "questions": {"product": {"type": "choice", "instructions": QUESTION, "criteria": choices}},
        }

    def match(self, case: Case, candidates: list[tuple[CatalogEntry, int]]) -> Verdict:
        keyed = _choice_keys(candidates)
        started = time.perf_counter()
        body = self.build_request(case, keyed)
        from shopman.shop import ai

        response = ai.jev_post(
            self.session, self.url, self.api_key, body, timeout=self.timeout, model=self.model
        )
        latency_ms = (time.perf_counter() - started) * 1000
        if response.status_code >= 400:
            raise MatcherResponseError(jev_http_error(response, body))
        choice, confidence, input_tokens = parse_jev_response(response.json(), question="product")
        entry = keyed.get(choice)
        if entry is None and choice != OTHER:
            raise MatcherResponseError(f"Jev escolheu {choice!r}, que não estava entre as opções.")
        return Verdict(
            product_pk=entry.pk if entry else None,
            confidence=confidence,
            latency_ms=latency_ms,
            input_tokens=input_tokens,
        )


def parse_jev_response(payload: dict, *, question: str) -> tuple[str, float, int]:
    """(escolha, probabilidade da escolha, tokens de entrada) de uma resposta do Jev.

    Formato da referência (https://docs.typesafe.ai/api.md#choice-answer)::

        {"model": "jev-1.13.0",
         "answers": {"department": {"type": "choice", "choice": "billing",
                                    "probabilities": {"billing": 0.88, ...},
                                    "confidence": 0.81}},
         "usage": {"input_tokens": 318, "output_tokens": 34}}

    Devolve a probabilidade da opção escolhida (é ela que o corte de confiança
    do placar compara); qualquer outro formato falha dizendo as chaves.
    """
    answers = payload.get("answers")
    answer = answers.get(question) if isinstance(answers, dict) else None
    if not isinstance(answer, dict):
        raise MatcherResponseError(f"Resposta do Jev sem '{question}'. Chaves recebidas: {sorted(payload)}")
    choice = answer.get("choice")
    probabilities = answer.get("probabilities")
    if not isinstance(choice, str) or not isinstance(probabilities, dict) or choice not in probabilities:
        raise MatcherResponseError(f"Resposta do Jev ilegível para '{question}'. Chaves: {sorted(answer)}")
    usage = payload.get("usage") or {}
    return choice, float(probabilities[choice]), int(usage.get("input_tokens") or 0)


def jev_http_error(response, body: dict) -> str:
    """Mensagem de falha HTTP do Jev: tipo e mensagem do erro e a forma do pedido."""
    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError):  # corpo sem JSON ou JSON que não é objeto
        detail = None
    if isinstance(detail, dict):
        reason = f"{detail.get('error_type', '?')}: {detail.get('message', '?')}"
    elif isinstance(detail, list):
        reason = "; ".join(
            f"{'.'.join(str(p) for p in item.get('loc', []))}: {item.get('msg', '?')}" if isinstance(item, dict) else str(item)
            for item in detail
        )
    else:
        reason = (getattr(response, "text", "") or "")[:200]
    questions = body.get("questions") or {}
    kinds = sorted({str(q.get("type")) for q in questions.values() if isinstance(q, dict)})
    sent = f"modelo {body.get('model')!r}, {len(questions)} pergunta(s) do tipo {', '.join(kinds) or '?'}"
    return f"Jev respondeu HTTP {response.status_code} ({reason}). Pedido: {sent}."


_JSON_OBJECT = re.compile(r"\{.*\}", re.S)


class LLMMatcher:
    """Um modelo no formato Anthropic (conexão de IA ``benchmark``) respondendo a escolha em JSON.

    Chama o SDK direto, e não ``copy_assist.suggest``, porque o piloto precisa do
    ``usage`` (tokens) que o transporte de texto descarta. Um concorrente por
    modelo (``llm:<modelo>``), para pôr o Haiku e o modelo do dia no mesmo placar.
    Escolher entre opções é tarefa curta: esforço ``low`` onde o modelo aceita
    (o Haiku 4.5 recusa o parâmetro).
    """

    def __init__(self, *, model: str | None = None, timeout: float = 60.0, client=None):
        from shopman.shop import ai

        try:
            if client is None:
                client, default_model = ai.anthropic_client("benchmark", timeout=timeout)
            else:
                default_model = "" if model else ai.resolve("benchmark").model
        except ai.AINotConfigured as exc:
            raise MatcherNotConfigured(f"LLM não configurado: {exc}.") from exc
        self.client = client
        self.model = model or default_model
        self.name = f"llm:{self.model}"

    def build_prompt(self, case: Case, keyed: dict[str, CatalogEntry]) -> str:
        options = "\n".join(f"- {key}: {entry.name} (SKU {entry.sku})" for key, entry in keyed.items())
        return (
            f"{QUESTION}\n\nItem do histórico: {case.external_name}\n\nOpções:\n{options}\n"
            f"- {OTHER}: {OTHER_DESCRIPTION}\n\n"
            'Responda só com JSON: {"choice": "<chave>", "confidence": <0 a 1>}'
        )

    def match(self, case: Case, candidates: list[tuple[CatalogEntry, int]]) -> Verdict:
        keyed = _choice_keys(candidates)
        started = time.perf_counter()
        extra = {} if self.model.startswith("claude-haiku") else {"output_config": {"effort": "low"}}
        message = self.client.messages.create(
            model=self.model,
            max_tokens=2048,
            messages=[{"role": "user", "content": self.build_prompt(case, keyed)}],
            **extra,
        )
        if getattr(message, "stop_reason", "") == "max_tokens":
            raise MatcherResponseError("LLM parou no limite de tokens: resposta cortada.")
        latency_ms = (time.perf_counter() - started) * 1000
        text = "".join(block.text for block in message.content if getattr(block, "type", "") == "text")
        found = _JSON_OBJECT.search(text)
        try:
            data = json.loads(found.group(0)) if found else {}
        except json.JSONDecodeError:
            data = {}
        choice, confidence = data.get("choice"), data.get("confidence")
        if not isinstance(choice, str) or not isinstance(confidence, (int, float)):
            raise MatcherResponseError(f"LLM não devolveu escolha em JSON: {text[:200]!r}")
        entry = keyed.get(choice)
        if entry is None and choice != OTHER:
            raise MatcherResponseError(f"LLM escolheu {choice!r}, que não estava entre as opções.")
        usage = getattr(message, "usage", None)
        return Verdict(
            product_pk=entry.pk if entry else None,
            confidence=float(confidence),
            latency_ms=latency_ms,
            input_tokens=int(getattr(usage, "input_tokens", 0) or 0),
            output_tokens=int(getattr(usage, "output_tokens", 0) or 0),
        )


DEFAULT_EMBEDDING_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
DEFAULT_MIN_SIMILARITY = 0.8


def _unit(vector) -> list[float]:
    values = [float(x) for x in vector]
    norm = sum(x * x for x in values) ** 0.5 or 1.0
    return [x / norm for x in values]


class EmbeddingMatcher:
    """Embeddings locais: o produto de nome mais próximo em SIGNIFICADO, no catálogo inteiro.

    Roda no próprio servidor (``fastembed``, modelo multilíngue aberto baixado
    uma vez), custo zero por consulta, nada sai da casa. Diferente de Jev e LLM,
    não depende da lista curta do fuzzy: compara com todos os produtos, então
    pode achar o que o fuzzy nem listou. Confiança = similaridade de cosseno,
    que não é probabilidade: o corte (``min_similarity``) se calibra no placar.

    ``fastembed`` não é dependência da imagem de deploy (puxa ``onnxruntime``);
    sem ele o concorrente fica de fora com o comando de instalação na mensagem.
    """

    name = "embed"

    def __init__(self, *, model: str = DEFAULT_EMBEDDING_MODEL, min_similarity: float = DEFAULT_MIN_SIMILARITY, embed=None):
        if embed is None:
            try:
                from fastembed import TextEmbedding
            except ImportError as exc:
                raise MatcherNotConfigured("Embeddings indisponíveis. Instale com: pip install fastembed") from exc
            try:
                encoder = TextEmbedding(model)
            except Exception as exc:  # download do modelo: rede, disco, nome errado
                logger.warning("bi.matcher_benchmark: modelo de embeddings não carregou: %s", type(exc).__name__)
                raise MatcherNotConfigured(f"Modelo de embeddings '{model}' não carregou: {type(exc).__name__}") from exc

            def embed(texts):
                return list(encoder.embed(texts))

        self.embed = embed
        self.min_similarity = min_similarity
        self.vectors: list[tuple[CatalogEntry, list[float]]] = []

    def prepare(self, catalog: list[CatalogEntry]) -> None:
        """Um vetor por produto, uma vez por rodada."""
        vectors = self.embed([entry.name.lower() for entry in catalog]) if catalog else []
        self.vectors = [(entry, _unit(vector)) for entry, vector in zip(catalog, vectors, strict=True)]

    def match(self, case: Case, candidates: list[tuple[CatalogEntry, int]]) -> Verdict:
        started = time.perf_counter()
        query = _unit(self.embed([case.external_name.lower()])[0])
        best_entry, best = None, -1.0
        for entry, vector in self.vectors:
            similarity = sum(a * b for a, b in zip(query, vector, strict=True))
            if similarity > best:
                best_entry, best = entry, similarity
        latency_ms = (time.perf_counter() - started) * 1000
        if best_entry is None:
            return Verdict(product_pk=None, confidence=0.0, latency_ms=latency_ms)
        confidence = max(0.0, min(1.0, best))
        product_pk = best_entry.pk if best >= self.min_similarity else None
        return Verdict(product_pk=product_pk, confidence=confidence, latency_ms=latency_ms)


# ── Placar ──────────────────────────────────────────────────────────────────


@dataclass
class Scoreboard:
    matcher: str
    price: Price | None  # ``None``: modelo sem preço cadastrado, custo desconhecido (N21)
    accept_at: float
    total: int = 0
    correct: int = 0
    accepted: int = 0
    accepted_wrong: int = 0
    errors: int = 0
    latencies: list = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    rows: list = field(default_factory=list)  # (nome, esperado, escolhido, confiança, certo, erro)

    def add(self, case: Case, verdict: Verdict) -> None:
        self.total += 1
        if verdict.error:
            self.errors += 1
            self.rows.append((case.external_name, case.expected_pk, None, None, False, verdict.error))
            return
        right = verdict.product_pk == case.expected_pk
        self.correct += right
        if verdict.confidence >= self.accept_at:
            self.accepted += 1
            self.accepted_wrong += not right
        if verdict.latency_ms:
            self.latencies.append(verdict.latency_ms)
        self.input_tokens += verdict.input_tokens
        self.output_tokens += verdict.output_tokens
        self.rows.append((case.external_name, case.expected_pk, verdict.product_pk, verdict.confidence, right, ""))

    @property
    def cost_usd(self) -> float | None:
        """US$ gastos na medição, ou ``None``: custo desconhecido não é custo zero."""
        if self.price is None:
            return None
        return self.price.cost(self.input_tokens, self.output_tokens)

    def latency(self, quantile: float) -> float | None:
        if not self.latencies:
            return None
        if len(self.latencies) == 1:
            return self.latencies[0]
        return statistics.quantiles(self.latencies, n=100, method="inclusive")[int(quantile * 100) - 1]


@dataclass
class BenchmarkResult:
    cases: int
    shortlist_size: int
    shortlist_hits: int  # casos com produto em que o certo estava entre os K
    cases_with_product: int
    boards: list[Scoreboard]
    #: Vazio quando mediu tudo; senão, por que parou antes (teto de gasto).
    stopped: str = ""

    @property
    def cost_usd(self) -> float | None:
        """US$ da medição inteira, ou ``None`` quando algum concorrente não tem preço."""
        costs = [board.cost_usd for board in self.boards]
        if any(cost is None for cost in costs):
            return None
        return sum(costs)


def run(
    cases: list[Case],
    catalog: list[CatalogEntry],
    matchers: list,
    *,
    prices: dict[str, Price],
    shortlist_size: int = DEFAULT_SHORTLIST,
    accept_at: float = 0.9,
    budget_usd: float | None = None,
) -> BenchmarkResult:
    """Cada caso, para cada concorrente, com a mesma lista curta. Erro de um caso não para a medição.

    ``budget_usd`` é o teto de gasto estimado (tokens × tabela de preço) da medição
    inteira: antes de cada caso, se o gasto já chegou nele, a medição para ali e o
    resultado diz por quê. ``None`` = sem teto (só para quem roda à mão e sabe).
    """
    boards = [Scoreboard(matcher=m.name, price=prices.get(m.name, Price()), accept_at=accept_at) for m in matchers]
    for matcher in matchers:
        if hasattr(matcher, "prepare"):
            matcher.prepare(catalog)
    shortlist_hits = cases_with_product = measured = 0
    stopped = ""
    for case in cases:
        # O teto só contabiliza o que tem preço; o relatório diz quando há custo desconhecido.
        spent = sum(board.cost_usd or 0.0 for board in boards)
        if budget_usd is not None and spent >= budget_usd:
            stopped = (
                f"parou no teto de gasto: US$ {spent:.2f} de US$ {budget_usd:.2f} "
                f"depois de {measured} de {len(cases)} casos"
            )
            logger.warning("bi.matcher_benchmark: %s", stopped)
            break
        measured += 1
        candidates = shortlist(case.external_name, catalog, shortlist_size)
        if case.expected_pk is not None:
            cases_with_product += 1
            shortlist_hits += any(entry.pk == case.expected_pk for entry, _score in candidates)
        for matcher, board in zip(matchers, boards, strict=True):
            try:
                verdict = matcher.match(case, candidates)
            except MatcherResponseError as exc:
                verdict = Verdict(product_pk=None, confidence=0.0, error=str(exc)[:300])
            except Exception as exc:  # rede, timeout: conta como erro do concorrente, não do piloto
                logger.warning("bi.matcher_benchmark: %s falhou num caso: %s", matcher.name, type(exc).__name__)
                verdict = Verdict(product_pk=None, confidence=0.0, error=f"{type(exc).__name__}: {exc}"[:300])
            board.add(case, verdict)
    return BenchmarkResult(
        cases=measured,
        shortlist_size=shortlist_size,
        shortlist_hits=shortlist_hits,
        cases_with_product=cases_with_product,
        boards=boards,
        stopped=stopped,
    )


# ── Relatório e medição automática ──────────────────────────────────────────


def _pct(value) -> str:
    return "—" if value is None else f"{value:.0%}"


def unknown_cost(boards: list[Scoreboard]) -> list[str]:
    """Os concorrentes de custo desconhecido: preço ``None``, nunca zero (N21)."""
    return sorted({board.matcher for board in boards if board.price is None})


def render_report(result: BenchmarkResult, *, source: str, accept_at: float) -> str:
    """O placar em texto corrido, um bloco por concorrente — o mesmo no console e no Admin.

    Custo desconhecido não vira zero (N21): o concorrente sem preço sai como
    "custo desconhecido", a lista deles abre o placar, e o placar se recusa a
    comparar custo enquanto ela não estiver vazia.
    """
    with_product = result.cases_with_product
    coverage = result.shortlist_hits / with_product if with_product else None
    lines = [
        f"{result.cases} de-paras confirmados de '{source}' ({with_product} com produto, "
        f"{result.cases - with_product} fora do catálogo).",
        f"O produto certo estava entre os {result.shortlist_size} mais parecidos em {_pct(coverage)} dos casos "
        "(é o teto de acerto de Jev e LLM, que escolhem só entre eles).",
        "",
    ]
    unknown = unknown_cost(result.boards)
    if unknown:
        lines += [
            f"Sem preço cadastrado, custo desconhecido: {', '.join(unknown)}.",
            "Comparação de custo vetada enquanto houver concorrente sem preço: este placar não diz "
            "quem sai mais barato. Cadastre o preço (ou passe --llm-price-in/--llm-price-out) e meça de novo.",
            "",
        ]
    for board in result.boards:
        p50, p95 = board.latency(0.5), board.latency(0.95)
        per_thousand = None if board.cost_usd is None else (
            board.cost_usd / board.total * 1000 if board.total else 0.0
        )
        cost_text = (
            "custo desconhecido (sem preço cadastrado)"
            if per_thousand is None else f"custo: US$ {per_thousand:.4f} por 1.000 itens"
        )
        latency = "—" if p50 is None else f"{p50:.0f} ms típico, {p95:.0f} ms no pior caso"
        lines.append(f"■ {board.matcher}")
        lines.append(
            f"  acertou: {board.correct} de {board.total} ({_pct(board.correct / board.total if board.total else None)})"
        )
        lines.append(
            f"  aceitaria sozinho (confiança ≥ {accept_at:g}): {board.accepted}, "
            f"dos quais errados: {board.accepted_wrong}"
        )
        lines.append(f"  tempo: {latency} · {cost_text}")
        if board.errors:
            first = next(row[5] for row in board.rows if row[5])
            lines.append(f"  falhas: {board.errors} (a primeira: {first})")
        lines.append("")
    lines.append(
        "\"Dos quais errados\" é o erro que passaria sem ninguém ver: o número que decide se um "
        "concorrente pode confirmar sozinho. Critério em docs/plans/BI-JEV-PILOT.md."
    )
    if result.cost_usd is None:
        lines.append("Gasto estimado desta medição: desconhecido (há concorrente sem preço).")
    else:
        lines.append(f"Gasto estimado desta medição: US$ {result.cost_usd:.2f}.")
    if result.stopped:
        lines.insert(0, f"⚠ Medição incompleta: {result.stopped}.")
    return "\n".join(lines)


#: O que a medição automática põe no placar: o barato e o forte.
DEFAULT_LLM_MODELS = ("claude-haiku-4-5", "claude-opus-5")
MIN_CONFIRMED_TO_MEASURE = 20
MEASURE_EVERY_DAYS = 7


def build_matchers(names, *, llm_models=None, min_score: int = DEFAULT_MIN_SCORE,
                   embedding_model: str = DEFAULT_EMBEDDING_MODEL,
                   min_similarity: float = DEFAULT_MIN_SIMILARITY):
    """(concorrentes montados, [(nome, motivo)] dos que ficaram de fora)."""
    matchers, skipped = [], []
    for name in names:
        try:
            if name == "fuzzy":
                matchers.append(FuzzyMatcher(min_score=min_score))
            elif name == "jev":
                matchers.append(JevMatcher())
            elif name == "llm":
                for model in llm_models or [None]:
                    matchers.append(LLMMatcher(model=model))
            elif name == "embed":
                matchers.append(EmbeddingMatcher(model=embedding_model, min_similarity=min_similarity))
            else:
                raise ValueError(f"concorrente desconhecido: {name}")
        except MatcherNotConfigured as exc:
            skipped.append((name, str(exc)))
    return matchers, skipped


def prices_for(matchers, *, llm_price_in=None, llm_price_out=None, jev_price_in=0.042, jev_price_out=0.0):
    """({nome: Price ou ``None``}, [modelos sem preço na tabela]).

    A distinção é a do freio (``ai_governor.prices_for``): fora da tabela o preço
    é *estimado*. O freio estima pelo mais caro para errar do lado seguro; o
    placar compara, e comparar com preço inventado mente. Aqui o estimado vira
    ``None``: custo desconhecido, nunca zero (N21).
    """
    from shopman.shop.ai_governor import prices_for as governor_prices

    prices: dict[str, Price | None] = {"jev": Price(jev_price_in, jev_price_out)}
    unpriced: list[str] = []
    for matcher in matchers:
        if isinstance(matcher, LLMMatcher):
            (table_in, table_out), estimated = governor_prices(matcher.model)
            if estimated:
                table_in = table_out = None
            price_in = llm_price_in if llm_price_in is not None else table_in
            price_out = llm_price_out if llm_price_out is not None else table_out
            if price_in is None or price_out is None:
                unpriced.append(matcher.model)
                prices[matcher.name] = None
            else:
                prices[matcher.name] = Price(price_in, price_out)
    return prices, unpriced


#: Tetos de uma medição. São constantes de código, e não settings, de propósito: nenhuma
#: variável de ambiente religa o gasto. Quem quer mais passa a flag no comando manual.
MAX_CASES = 60
BUDGET_USD = 1.0


def maybe_measure(
    *,
    source: str = "yooga",
    force: bool = False,
    accept_at: float = 0.9,
    paid: bool = False,
    max_cases: int = MAX_CASES,
    budget_usd: float = BUDGET_USD,
):
    """Mede e guarda o placar (``AliasBenchmarkReport``) quando há gabarito e o último está velho.

    Devolve ``(relatório ou None, motivo)``. Só nome de produto sai da casa;
    concorrente sem credencial ou pacote fica de fora e o placar diz por quê.

    Travas de custo (argumentos, nunca settings: env nenhum religa o gasto):

    - Concorrente pago (LLM, Jev) só entra com ``paid=True`` (``--paid`` no comando).
      Credencial presente não liga nada. Modelo sem preço na tabela fica de fora: sem
      preço, o teto não o enxergaria.
    - No máximo ``max_cases`` casos por medição (default ``MAX_CASES``).
    - Teto de gasto estimado ``budget_usd`` (default ``BUDGET_USD``; vale até com ``force``).
    - A vaga da semana é RESERVADA antes de medir. Antes, o placar só era gravado
      no fim. Cada deploy reiniciava o worker no meio de uma medição longa e ela
      recomeçava do zero, para sempre (28/10 a 11/11/2026, cerca de US$ 1.180). Agora,
      medição interrompida também conta para a semana, e o placar fica marcado como
      interrompido no Admin.
    """
    from datetime import timedelta

    from django.utils import timezone

    from shopman.backstage.models import AliasBenchmarkReport

    cases = gold_cases(source)
    if len(cases) < MIN_CONFIRMED_TO_MEASURE and not force:
        return None, f"gabarito com {len(cases)} de {MIN_CONFIRMED_TO_MEASURE} de-paras confirmados"
    if not cases:
        return None, "gabarito vazio"
    last = AliasBenchmarkReport.objects.filter(source=source).order_by("-created_at").first()
    if last and not force and timezone.now() - last.created_at < timedelta(days=MEASURE_EVERY_DAYS):
        return None, f"último placar de {last.created_at:%d/%m}; o próximo sai em até {MEASURE_EVERY_DAYS} dias"

    max_cases = max(1, int(max_cases))
    total_gold = len(cases)
    cases = cases[:max_cases]

    names = ("fuzzy", "embed", "llm", "jev") if paid else ("fuzzy", "embed")
    matchers, skipped = build_matchers(names, llm_models=list(DEFAULT_LLM_MODELS))
    if not paid:
        off = "concorrente pago desligado (rode à mão com --paid para incluí-lo)"
        skipped += [("llm", off), ("jev", off)]
    prices, unpriced = prices_for(matchers)
    if unpriced:
        matchers = [m for m in matchers if not (isinstance(m, LLMMatcher) and m.model in unpriced)]
        skipped += [(f"llm:{model}", "sem preço na tabela; o teto de gasto não o enxergaria") for model in unpriced]

    # Reserva a vaga ANTES de gastar: se o processo morrer no meio, a semana já conta.
    report = AliasBenchmarkReport.objects.create(
        source=source,
        cases=len(cases),
        contenders=", ".join(m.name for m in matchers)[:240],
        skipped="\n".join(f"{name}: {reason}" for name, reason in skipped),
        report=INTERRUPTED_REPORT,
    )
    result = run(cases, load_catalog(), matchers, prices=prices, accept_at=accept_at, budget_usd=budget_usd)
    text = render_report(result, source=source, accept_at=accept_at)
    if total_gold > len(cases):
        text += f"\nAmostra: {len(cases)} dos {total_gold} de-paras confirmados (teto de {max_cases} por medição)."
    report.cases = result.cases
    report.contenders = ", ".join(board.matcher for board in result.boards)[:240]
    report.report = text
    report.save(update_fields=["cases", "contenders", "report"])
    return report, "medido" if not result.stopped else f"medido em parte ({result.stopped})"


#: O texto que fica no placar reservado enquanto mede. Se ele continuar lá depois, a
#: medição morreu no meio (deploy, restart) e só volta na semana seguinte.
INTERRUPTED_REPORT = (
    "Medição interrompida antes de terminar (o processo reiniciou no meio). "
    "A próxima medição só sai depois do prazo semanal; para medir já, rode à mão: "
    "manage.py run_alias_benchmark --now"
)
