"""Busca as fontes oficiais de CEST (CONFAZ) e NCM (Siscomex), com as travas de quem recebe dado de fora.

Só dois endereços, escritos aqui: nada de Admin nem de variável de ambiente. HTTPS com o certificado sempre
conferido; redirecionamento só para o mesmo host, ainda em HTTPS; teto de bytes e de tempo; resposta compactada
não se aceita (o teto valeria só para o pacote fechado). O pedido é anônimo: sem cookie guardado, sem credencial
da máquina (``trust_env`` desligado) e sem nada da loja. O que chega é devolvido como veio: nada aqui o lê.

``check()`` mede o acesso de onde a produção roda (DEV-2026-1608): diz no log, e guarda no cache, se cada fonte
respondeu, quantos bytes e o digest. A venda não depende disto, e nada muda de aviso nem de produto.
"""

from __future__ import annotations

import hashlib
import logging
import time
from dataclasses import dataclass
from datetime import timedelta
from urllib.parse import urljoin, urlsplit

import requests
import urllib3
from django.core.cache import cache
from django.utils import timezone

from shopman.shop.environment import environment_name
from shopman.shop.services.observability import operational_event

SOURCES = {
    "cest": "https://www.confaz.fazenda.gov.br/legislacao/convenios/2018/CV142_18",
    "ncm": "https://portalunico.siscomex.gov.br/classif/api/publico/nomenclatura/download/json",
}
MAX_BYTES = 12 * 1024 * 1024  # hoje: CONFAZ 0,9 MB, Siscomex 3,1 MB
MAX_SECONDS = 90
#: Conexão e cada espera por dado. Fonte que não aceita conexão se decide em 15 s.
TIMEOUT = (15, 20)
MAX_REDIRECTS = 3
HEADERS = {"User-Agent": "fiscal-tables/1.0", "Accept-Encoding": "identity"}

CHECK_EVERY = timedelta(days=7)
RETRY_AFTER = timedelta(hours=6)


class SourceUnavailable(Exception):
    """A fonte não respondeu, ou respondeu de um jeito que não se aceita. O texto diz o motivo."""


@dataclass(frozen=True)
class Fetched:
    body: bytes
    seconds: float

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.body).hexdigest()


def _next_hop(url: str, location: str) -> str:
    """O destino do redirecionamento, se continua no mesmo host e em HTTPS."""
    host = urlsplit(url).netloc
    try:
        target = urljoin(url, location)
        there = urlsplit(target)
    except ValueError as error:
        raise SourceUnavailable("redirecionou para um endereço que não existe") from error
    # O netloc inteiro, e não parte por parte: usuário, senha ou porta no endereço já o fazem diferente.
    if there.scheme != "https" or there.netloc.lower().removesuffix(":443") != host:
        raise SourceUnavailable(f"redirecionou para fora de {host}")
    return target


def fetch(url: str, *, session: requests.Session | None = None) -> Fetched:
    """O corpo da fonte, dentro das travas. Qualquer outra coisa levanta ``SourceUnavailable`` com o motivo."""
    started = time.monotonic()
    with session or requests.Session() as http:
        http.trust_env = False  # nem proxy, nem .netrc, nem cadeia de certificado trocada por variável
        http.verify = True
        try:
            for _ in range(MAX_REDIRECTS + 1):
                with http.get(url, headers=HEADERS, timeout=TIMEOUT, stream=True, allow_redirects=False) as response:
                    if response.is_redirect:
                        url = _next_hop(url, response.headers["Location"])
                        continue
                    if response.status_code != 200:
                        raise SourceUnavailable(f"respondeu HTTP {response.status_code}")
                    return Fetched(_read(response, started), round(time.monotonic() - started, 1))
        except (requests.exceptions.SSLError, urllib3.exceptions.SSLError) as error:
            raise SourceUnavailable("certificado recusado") from error
        except requests.exceptions.ConnectTimeout as error:
            raise SourceUnavailable(f"não aceitou conexão em {TIMEOUT[0]} s") from error
        except (requests.exceptions.RequestException, urllib3.exceptions.HTTPError, OSError, ValueError) as error:
            raise SourceUnavailable(f"a conexão falhou ({type(error).__name__})") from error
    raise SourceUnavailable(f"redirecionou mais de {MAX_REDIRECTS} vezes")


def _read(response: requests.Response, started: float) -> bytes:
    if response.headers.get("Content-Encoding", "identity").lower() != "identity":
        raise SourceUnavailable("respondeu compactado, e o teto de tamanho não valeria")
    body = bytearray()
    while chunk := response.raw.read1(65536):
        body += chunk
        if len(body) > MAX_BYTES:
            raise SourceUnavailable(f"passou do teto de {MAX_BYTES} bytes")
        if time.monotonic() - started > MAX_SECONDS:
            raise SourceUnavailable(f"passou do teto de {MAX_SECONDS} s")
    if not body:  # a cortada no meio o próprio urllib3 recusa, pelo Content-Length ou pelo fim dos pedaços
        raise SourceUnavailable("a resposta veio vazia")
    return bytes(body)


def last_check(name: str) -> dict | None:
    """O registro da última conferência da fonte ``name``: quando, se respondeu, bytes, digest e motivo."""
    return cache.get(f"fiscal_sources:last:{name}")


def check() -> dict[str, dict]:
    """Confere as fontes cuja vez chegou (semanal; de 6 em 6 horas enquanto não responde). Só mede.

    Só no deploy (alpha ou produção): máquina de desenvolvimento e teste não batem no site do governo.
    """
    if environment_name() in {"development", "dev", "local"}:
        return {}
    found = {}
    for name, url in SOURCES.items():
        turn = f"fiscal_sources:turn:{name}"
        # `add` é atômico no Redis: dois workers sobrepostos num deploy não pedem duas vezes.
        if not cache.add(turn, True, timeout=int(RETRY_AFTER.total_seconds())):
            continue
        result = {"at": timezone.now().isoformat(), "host": urlsplit(url).hostname}
        try:
            fetched = fetch(url)
        except SourceUnavailable as error:
            result |= {"reached": False, "reason": str(error)}
        else:
            result |= {"reached": True, "bytes": len(fetched.body), "sha256": fetched.sha256, "seconds": fetched.seconds}
            cache.set(turn, True, timeout=int(CHECK_EVERY.total_seconds()))
        cache.set(f"fiscal_sources:last:{name}", result, None)
        operational_event("fiscal_sources.checked", level=logging.INFO if result["reached"] else logging.WARNING,
                          source=name, **result)
        found[name] = result
    return found
