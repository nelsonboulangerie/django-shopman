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
URL = "https://api.deepseek.com/anthropic/v1/messages"
MODELS = {"pro": "deepseek-v4-pro", "flash": "deepseek-flash"}
PRICES = {"deepseek-v4-pro": (1.32, 3.96), "deepseek-flash": (0.30, 1.20)}      # US$ por milhão (entrada, saída), preço de pico
Think = Callable[[str, str, Mapping], object]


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
        self.calls = self.tokens_in = self.tokens_out = 0
        self.seconds = self.usd = 0.0
        self._lock = threading.Lock()

    def add(self, tokens_in: int, tokens_out: int, seconds: float, usd: float) -> None:
        with self._lock:
            self.calls += 1
            self.tokens_in += tokens_in
            self.tokens_out += tokens_out
            self.seconds += seconds
            self.usd += usd

    def as_dict(self) -> dict:
        return {"idas": self.calls, "tokens_entrada": self.tokens_in, "tokens_saida": self.tokens_out,
                "segundos": round(self.seconds, 2), "usd": round(self.usd, 5)}


class Cache:
    """Uma linha por resposta, num arquivo que só cresce. Rodar de novo reaproveita o que já foi pago."""

    def __init__(self, path: str | Path | None):
        self.path, self._lock, self.known = (Path(path) if path else None), threading.Lock(), {}
        if self.path and self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                row = json.loads(line)
                self.known[row["key"]] = row

    def get(self, key: str):
        return self.known.get(key)

    def put(self, key: str, row: dict) -> None:
        with self._lock:
            self.known[key] = row
            if self.path:
                with self.path.open("a", encoding="utf-8") as out:
                    out.write(json.dumps({"key": key, **row}, ensure_ascii=False) + "\n")


class Paid:
    """Uma IA paga atrás da função única. Erro do provedor sobe: cada lado decide o que fazer sem resposta."""

    def __init__(self, model: str, *, budget: Budget, cache: Cache | None = None, meter: Meter | None = None,
                 max_tokens: int = 800, timeout: float = 60.0, tries: int = 3, salt: str = ""):
        self.model = MODELS.get(model, model)
        self.budget, self.cache, self.meter = budget, cache or Cache(None), meter or Meter()
        self.max_tokens, self.timeout, self.tries, self.salt = max_tokens, timeout, tries, salt

    def metered(self, meter: Meter) -> Paid:
        """A mesma IA, contando num medidor próprio (uma conversa, uma situação)."""
        twin = Paid(self.model, budget=self.budget, cache=self.cache, meter=meter, max_tokens=self.max_tokens,
                    timeout=self.timeout, tries=self.tries, salt=self.salt)
        return twin

    def __call__(self, instruction: str, material: str, shape: Mapping):
        form = json.dumps(shape, ensure_ascii=False, sort_keys=True, default=str)
        key = hashlib.sha256("\x1f".join((self.model, self.salt, instruction, material, form)).encode()).hexdigest()
        row = self.cache.get(key)
        if row is None:
            self.budget.check()
            row = self._ask(instruction, material, form)
            self.budget.add(row["usd"])
            self.cache.put(key, row)
        self.meter.add(row["tokens_in"], row["tokens_out"], row["seconds"], row["usd"])
        return parse(row["text"])

    def _ask(self, instruction: str, material: str, form: str) -> dict:
        system = f"{instruction}\n\nResponda com UM objeto JSON, e só ele, nesta forma:\n{form}"
        body = json.dumps({"model": self.model, "max_tokens": self.max_tokens, "system": system,
                           "messages": [{"role": "user", "content": material}]}).encode()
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
                price_in, price_out = PRICES.get(self.model, (0.0, 0.0))
                text = "".join(part.get("text", "") for part in data.get("content") or [] if part.get("type") == "text")
                return {"text": text, "tokens_in": tokens_in, "tokens_out": tokens_out, "seconds": round(time.time() - began, 3),
                        "usd": (tokens_in * price_in + tokens_out * price_out) / 1_000_000}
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
