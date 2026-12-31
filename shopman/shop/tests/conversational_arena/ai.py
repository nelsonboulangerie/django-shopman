"""A única função de IA da arena, igual para os dois lados: `(instrução, material, forma) -> JSON`.

`Paid` fala com o DeepSeek pelo HTTP da biblioteca padrão. A chave vem SÓ da variável de ambiente que
`concierge-loja/com-chave.py` põe no processo; nunca é lida de arquivo, impressa nem gravada.
`Budget` é o teto de gasto da execução; `Cache` guarda cada resposta num arquivo para a rodada retomar do
ponto em que parou; `Meter` conta idas, tokens e segundos de quem o usa.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from pathlib import Path

KEY_ENV = "CONCIERGE_PROVA_KEY"
#: Com esta variável dizendo um arquivo, cada pedido feito a uma IA paga fica anotado nele (a chave, quem, e o pedido inteiro).
#: Serve para refazer depois um pedido já respondido: rodar de novo a mesma rodada, sobre as respostas guardadas, não paga nada.
REQUESTS_ENV = "CONCIERGE_PROVA_PEDIDOS"
_requests_lock = threading.Lock()


def keep_request(row: dict) -> None:
    path = os.environ.get(REQUESTS_ENV)
    if path:
        with _requests_lock, open(path, "a", encoding="utf-8") as out:
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
URL = "https://api.deepseek.com/anthropic/v1/messages"
MODELS = {"pro": "deepseek-v4-pro", "flash": "deepseek-flash"}
#: US$ por milhão no pico (entrada, entrada que veio do cache, saída). Fora do pico, metade. Conferido em 29/12/2026 em
#: https://api-docs.deepseek.com/quick_start/pricing
PRICES = {"deepseek-v4-pro": (1.32, 0.044, 3.96), "deepseek-flash": (0.30, 0.006, 1.20)}
#: pensa: o padrão do provedor (esforço `high`); pensa-pouco: pensa com esforço `low`; direto: raciocínio desligado.
#: `budget_tokens` é ignorado pelo provedor: o esforço vai em `output_config` (guides/anthropic_api).
MODES = ("pensa", "pensa-pouco", "direto")
HOLIDAYS = {(1, 1)}              # feriado chinês de data fixa que o código conhece: o ano-novo. Os de data móvel NÃO estão aqui


def peak(now: float | None = None) -> bool:
    """A hora é de pico? De 1h a 4h e de 6h às 10h UTC, de segunda a sexta, fora de feriado chinês."""
    at = time.gmtime(now)
    return at.tm_wday < 5 and (at.tm_mon, at.tm_mday) not in HOLIDAYS and (1 <= at.tm_hour < 4 or 6 <= at.tm_hour < 10)
REVIEW_TOKENS = 2000             # o teto de saída de quem revisa (~10 s): cortada, a revisão volta como "não deu para conferir"
MAX_TOKENS = 6000                # o teto de saída inclui o raciocínio: com 800 o Pro gastava quase tudo pensando
Think = Callable[[str, str, Mapping], object]


class Truncated(RuntimeError):
    """A resposta foi cortada no teto de saída: falha técnica do campo, contada à parte, nunca erro de um lado."""


class OverBudget(RuntimeError):
    """O teto de gasto desta execução foi atingido: nenhuma ida nova à IA."""


class Budget:
    def __init__(self, cap_usd: float):
        self.cap, self.spent, self._lock = cap_usd, 0.0, threading.Lock()

    def check(self) -> None:
        if self.spent >= self.cap:
            raise OverBudget(f"teto de US$ {self.cap:.2f} atingido (gasto: US$ {self.spent:.4f})")

    def add(self, usd: float) -> None:
        with self._lock:
            self.spent += usd


class Meter:
    """Idas, tokens e segundos. Um por conversa ou por situação; seguro entre linhas de execução."""

    def __init__(self):
        self.calls = self.tokens_in = self.tokens_out = self.truncated = self.failed = 0
        self.seconds = self.usd = self.usd_peak = 0.0
        self.tokens_cache = self.incomplete = 0     # incomplete: idas pagas antes de o arquivo guardar o que veio do cache
        self.each: list[float] = []         # os segundos de cada ida, na ordem
        self.over = False                   # alguma ida foi barrada pelo teto de gasto
        self._lock = threading.Lock()

    def fail(self, truncated: bool) -> None:
        with self._lock:
            self.truncated += truncated
            self.failed += not truncated

    def add(self, tokens_in: int, tokens_out: int, seconds: float, usd: float, usd_peak: float | None = None, tokens_cache: int = 0) -> None:
        with self._lock:
            self.calls += 1
            self.tokens_cache += tokens_cache
            self.incomplete += usd_peak is None
            self.usd_peak += usd_peak or 0.0
            self.tokens_in += tokens_in
            self.tokens_out += tokens_out
            self.seconds += seconds
            self.usd += usd
            self.each.append(seconds)

    def as_dict(self) -> dict:
        return {"idas": self.calls, "tokens_entrada": self.tokens_in, "tokens_saida": self.tokens_out,
                "tokens_cache": self.tokens_cache, "segundos": round(self.seconds, 2), "usd": round(self.usd, 5),
                "usd_pico": round(self.usd_peak, 5), "custo_incompleto": self.incomplete, "cortadas": self.truncated,
                "falhas": self.failed}


class Cache:
    """Uma linha por resposta, num arquivo que só cresce. Serve só para RETOMAR uma rodada interrompida.

    Cada ida é um sorteio próprio: a chave leva a rodada, a conversa, o papel e o número da ida (ver `Paid`). Mesa igual,
    na mesma conversa ou em outra rodada, é outra ida e é paga de novo. `paid` e `reused` contam o que esta execução fez."""

    def __init__(self, path: str | Path | None):
        self.path, self._lock, self.known = (Path(path) if path else None), threading.Lock(), {}
        self.paid = self.reused = self.incomplete = 0
        self.usd = self.usd_peak = 0.0          # o que esta execução pagou agora, e quanto tudo o que ela usou custaria no pico
        if self.path and self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                row = json.loads(line)
                self.known[row["key"]] = row

    def get(self, key: str):
        with self._lock:
            row = self.known.get(key)
            if row is not None:
                self.reused += 1
                self.incomplete += "usd_peak" not in row
                self.usd_peak += row.get("usd_peak") or 0.0
        return row

    def put(self, key: str, row: dict) -> None:
        with self._lock:
            self.paid += 1
            self.usd += row["usd"]
            self.usd_peak += row.get("usd_peak") or 0.0
            self.incomplete += "usd_peak" not in row
            self.known[key] = row
            if self.path:
                with self.path.open("a", encoding="utf-8") as out:
                    out.write(json.dumps({"key": key, **row}, ensure_ascii=False) + "\n")


def asked(material: str) -> dict:
    """O que a chamada perguntou, quando é uma conferência: as frases conferidas, para se ler na própria linha do arquivo qual
    frase foi barrada e por quê (o motivo vem na resposta). Uma linha por chamada: a revisão frase por frase grava uma por frase."""
    try:
        lines = json.loads(material).get("lines")
    except (ValueError, AttributeError):
        return {}
    return {"lines": lines} if isinstance(lines, dict) else {}


class Paid:
    """Uma IA paga atrás da função única. Erro do provedor sobe: cada lado decide o que fazer sem resposta."""

    def __init__(self, model: str, *, budget: Budget, cache: Cache | None = None, meter: Meter | None = None,
                 mode: str = "pensa", max_tokens: int = MAX_TOKENS, timeout: float = 90.0, tries: int = 3, salt: str = "",
                 on_answer: Callable[[float], None] | None = None):
        name, _, named_mode = model.partition(":")          # "pro", "flash:direto"
        self.model, self.mode = MODELS.get(name, name), named_mode or mode
        assert self.mode in MODES, f"modo {self.mode!r}: use {MODES}"
        self.budget, self.cache, self.meter = budget, cache or Cache(None), meter or Meter()
        self.max_tokens, self.timeout, self.tries, self.salt = max_tokens, timeout, tries, salt
        self.on_answer = on_answer          # avisado dos segundos de cada ida (o relógio falso da conversa anda com ele)
        self._draw, self._lock = 0, threading.Lock()      # cada ida desta IA, nesta conversa e neste papel, é um sorteio próprio

    def __call__(self, instruction: str, material: str, shape: Mapping):
        form = json.dumps(shape, ensure_ascii=False, sort_keys=True, default=str)
        with self._lock:
            self._draw += 1
            draw = self._draw
        parts = (self.model, self.mode, str(self.max_tokens), self.salt, str(draw), instruction, material, form)
        key = hashlib.sha256("\x1f".join(parts).encode()).hexdigest()
        keep_request({"key": key, "who": self.salt, "draw": draw, "model": self.model, "mode": self.mode, "max_tokens": self.max_tokens,
                      "instruction": instruction, "material": material, "form": form})
        row = self.cache.get(key)
        if row is None:
            try:
                self.budget.check()
            except OverBudget:
                self.meter.over = True
                raise
            try:
                row = self._ask(instruction, material, form)
            except Exception:
                self.meter.fail(truncated=False)
                raise
            self.budget.add(row["usd"])
            self.cache.put(key, {"who": self.salt, "draw": draw, **row, **asked(material)})
        self.meter.add(row["tokens_in"], row["tokens_out"], row["seconds"], row["usd"], row.get("usd_peak"), row.get("tokens_cache", 0))
        if self.on_answer:
            self.on_answer(row["seconds"])
        if row.get("stop") == "max_tokens":
            self.meter.fail(truncated=True)
            raise Truncated(f"resposta cortada no teto de {self.max_tokens} tokens de saída")
        try:
            return parse(row["text"])
        except ValueError:
            self.meter.fail(truncated=False)
            raise

    def _ask(self, instruction: str, material: str, form: str) -> dict:
        system = f"{instruction}\n\nResponda com UM objeto JSON, e só ele, nesta forma:\n{form}"
        request = {"model": self.model, "max_tokens": self.max_tokens, "system": system,
                   "messages": [{"role": "user", "content": material}]}
        if self.mode == "direto":
            request["thinking"] = {"type": "disabled"}
        elif self.mode == "pensa-pouco":
            request["output_config"] = {"effort": "low"}
        body = json.dumps(request).encode()
        headers = {"content-type": "application/json", "x-api-key": os.environ[KEY_ENV], "anthropic-version": "2023-06-01"}
        last: Exception | None = None
        for attempt in range(self.tries):
            began = time.time()
            try:
                with urllib.request.urlopen(urllib.request.Request(URL, body, headers), timeout=self.timeout) as answer:
                    data = json.load(answer)
            except urllib.error.HTTPError as error:
                if error.code not in (408, 409, 429, 500, 502, 503, 504, 529):
                    raise RuntimeError(f"o provedor respondeu HTTP {error.code}") from None
                last = RuntimeError(f"o provedor respondeu HTTP {error.code}")
            except (urllib.error.URLError, TimeoutError) as error:
                last = RuntimeError(f"sem resposta do provedor: {type(error).__name__}")
            else:
                usage = data.get("usage") or {}
                tokens_in, tokens_out = int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0)
                cached = int(usage.get("cache_read_input_tokens") or 0)      # `input_tokens` não inclui o que veio do cache
                price_in, price_cache, price_out = PRICES.get(self.model, (0.0, 0.0, 0.0))
                at_peak = (tokens_in * price_in + cached * price_cache + tokens_out * price_out) / 1_000_000
                text = "".join(part.get("text", "") for part in data.get("content") or [] if part.get("type") == "text")
                return {"text": text, "stop": data.get("stop_reason") or "", "tokens_in": tokens_in, "tokens_cache": cached,
                        "tokens_out": tokens_out, "seconds": round(time.time() - began, 3), "peak": peak(began),
                        "usd": at_peak if peak(began) else at_peak / 2, "usd_peak": at_peak}
            time.sleep(1.5 * (attempt + 1))
        raise last or RuntimeError("sem resposta do provedor")


def parse(text: str):
    """O primeiro objeto JSON do texto. `ValueError` se não houver: quem chamou trata como IA sem resposta."""
    start = text.find("{")
    if start < 0:
        raise ValueError("a IA não devolveu JSON")
    value, _end = json.JSONDecoder().raw_decode(text[start:])
    return value


def has_key() -> bool:
    return bool(os.environ.get(KEY_ENV))


def drawn(cache: Cache, round_name: str) -> str:
    """A linha do alto de todo relatório: quantas respostas esta execução pagou e quantas só retomou do arquivo."""
    return (f"rodada {round_name!r}: {cache.paid} respostas pagas agora, {cache.reused} retomadas do arquivo"
            + (" (rodada interrompida antes; as retomadas não são sorteio novo)" if cache.reused else "")
            + f"\ncusto: US$ {cache.usd:.4f} pago agora ({'hora de pico' if peak() else 'fora do pico, metade do preço'}); "
              f"US$ {cache.usd_peak:.4f} pelo preço de pico, para comparar IAs"
            + (f"; INCOMPLETO: {cache.incomplete} respostas retomadas foram pagas sem o dado do cache e ficam fora desse valor" if cache.incomplete else ""))
