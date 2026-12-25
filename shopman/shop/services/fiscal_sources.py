"""Busca as tabelas oficiais de CEST (CONFAZ) e NCM (Siscomex), com as travas de quem recebe dado de fora.

As duas fontes são estas, escritas aqui. HTTPS com o certificado sempre conferido; redirecionamento só para o mesmo
host, ainda em HTTPS; teto de bytes e de tempo; resposta compactada não se aceita (o teto valeria só para o pacote
fechado). O pedido é anônimo: sem cookie guardado, sem credencial da máquina (``trust_env`` desligado) e sem nada da
loja. O que chega é devolvido como veio: nada aqui o lê.

O CONFAZ não aceita conexão daqui (medido em 24/12/2026). Quem o alcança é um leitor nosso em São Paulo
(``tools/cest-reader``), que devolve a página crua. O endereço dele é dado da loja, em ``Shop.defaults`` (ADR-042), só
se aceita no Cloud Run, e a credencial que vai junto só abre aquele serviço. Sem ele, vale a tabela do pacote.

``check()`` diz no log, e guarda no cache, se cada fonte respondeu, quantos bytes e o digest. A tabela que respondeu vai
ao ``fiscalman`` (``table_versions``), que decide se ela passa a valer (DEV-2026-1605). A venda não depende disto, e
nenhum produto é alterado. Quem avisa são as sondas ``ncm_ingest``, ``cest_checked`` e ``fiscal_codes``.
"""

from __future__ import annotations

import hashlib
import logging
import re
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from urllib.parse import urljoin, urlsplit

import requests
import urllib3
from django.core.cache import cache
from django.utils import timezone
from shopman.fiscalman import table_versions
from shopman.fiscalman.official_sources import Suspicious

from shopman.shop.environment import environment_name
from shopman.shop.services.observability import operational_event

SOURCES = {
    "cest": "https://www.confaz.fazenda.gov.br/legislacao/convenios/2018/CV142_18",
    "ncm": "https://portalunico.siscomex.gov.br/classif/api/publico/nomenclatura/download/json",
}
MAX_BYTES = 12 * 1024 * 1024  # hoje: CONFAZ 0,9 MB, Siscomex 3,1 MB
MAX_SECONDS = 90
#: Conexão e cada espera por dado. Fonte que não aceita conexão se decide em 15 s; o leitor em São Paulo tem 40 s.
TIMEOUT = (15, 45)
MAX_REDIRECTS = 3
HEADERS = {"User-Agent": "fiscal-tables/1.0", "Accept-Encoding": "identity"}

CHECK_EVERY = timedelta(days=7)
RETRY_AFTER = timedelta(hours=6)


#: O que o leitor diz do CONFAZ, no cabeçalho ``Confaz-Error`` (``tools/cest-reader/main.py``).
CONFAZ_ERRORS = {
    "certificate": "teve o certificado recusado", "timeout": "demorou demais", "connection": "não aceitou a conexão",
    "too-big": "mandou uma página grande demais", "cut": "mandou a página cortada",
}


class SourceUnavailable(Exception):
    """A fonte não respondeu, ou respondeu de um jeito que não se aceita. O texto diz o motivo."""

    def __init__(self, reason: str, *, status: int = 0, confaz: str = "") -> None:
        super().__init__(reason)
        self.status, self.confaz = status, confaz


@dataclass(frozen=True)
class Fetched:
    body: bytes
    seconds: float

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.body).hexdigest()


def _next_hop(url: str, location: str) -> str:
    """O destino do redirecionamento, se continua no mesmo host e em HTTPS."""
    target = urljoin(url, location)
    # O netloc inteiro, e não parte por parte: usuário, senha ou porta no endereço já o fazem diferente.
    host, there = (urlsplit(each).netloc.lower().removesuffix(":443") for each in (url, target))
    if urlsplit(target).scheme != "https" or there != host:
        raise SourceUnavailable(f"redirecionou para fora de {host}")
    return target


def fetch(url: str, *, token: str = "", session: requests.Session | None = None) -> Fetched:
    """O corpo da fonte, dentro das travas. Qualquer outra coisa levanta ``SourceUnavailable`` com o motivo."""
    started = time.monotonic()
    headers = {**HEADERS, "Authorization": f"Bearer {token}"} if token else HEADERS
    with session or requests.Session() as http:
        http.trust_env = False  # nem proxy, nem .netrc, nem cadeia de certificado trocada por variável
        http.verify = True
        try:
            for _ in range(MAX_REDIRECTS + 1):
                with http.get(url, headers=headers, timeout=TIMEOUT, stream=True, allow_redirects=False) as response:
                    if response.is_redirect:
                        url = _next_hop(url, response.headers["Location"])
                        continue
                    if response.status_code != 200:
                        raise SourceUnavailable(f"respondeu HTTP {response.status_code}", status=response.status_code,
                                                confaz=response.headers.get("Confaz-Error", ""))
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


def reader_url(value: str) -> str:
    """O endereço do leitor, se é a raiz de um serviço do Cloud Run em HTTPS; senão, ``ValueError``."""
    url = str(value or "").strip().rstrip("/")
    if url and not re.fullmatch(r"https://[a-z0-9-]+(\.[a-z0-9-]+)*\.run\.app", url):
        raise ValueError("não é o endereço de um serviço do Cloud Run")
    return url


def fetch_cest() -> Fetched:
    """A página do CONFAZ pelo leitor. O motivo separa o que falhou: o leitor, a credencial ou o CONFAZ."""
    from shopman.shop.adapters import catalog_projection_google as google
    from shopman.shop.models import Shop

    shop = Shop.load()
    try:
        url = reader_url((((shop and shop.defaults) or {}).get("fiscal_sources") or {}).get("cest_reader_url"))
    except ValueError as error:
        raise SourceUnavailable(f"o endereço do leitor em São Paulo {error}") from error
    if not url:
        raise SourceUnavailable("o leitor em São Paulo ainda não foi configurado")
    try:
        token = google.identity_token(url)
    except (requests.exceptions.RequestException, google.jwt.PyJWTError, KeyError, ValueError) as error:
        raise SourceUnavailable(f"o Google não deu a credencial do leitor em São Paulo ({type(error).__name__})") from error
    try:
        return fetch(url, token=token)
    except SourceUnavailable as error:
        if error.confaz:
            status = re.fullmatch(r"http-(\d{3})", error.confaz)
            said = f"respondeu HTTP {status[1]}" if status else CONFAZ_ERRORS.get(error.confaz, "falhou por motivo que não conheço")
            raise SourceUnavailable(f"o CONFAZ {said}, pelo leitor em São Paulo") from error
        if error.status in {401, 403}:
            email = google._service_account(google._get_config())["client_email"]
            raise SourceUnavailable(f"o Google recusou a conta {email} no leitor em São Paulo (HTTP {error.status})") from error
        raise SourceUnavailable(f"o leitor em São Paulo falhou: {error}") from error


def last_check(name: str) -> dict | None:
    """O registro da última conferência da fonte ``name``: quando, se respondeu, bytes, digest e motivo."""
    return cache.get(f"fiscal_sources:last:{name}")


@dataclass(frozen=True)
class Reading:
    """O que se sabe da leitura de uma fonte: o último resultado, a que começou e não terminou, e a próxima vez."""

    last: dict | None
    unfinished_at: datetime | None
    #: ``None`` = a vez está aberta: o próximo ciclo do ``maintenance_worker`` lê.
    next_at: datetime | None


def reading(name: str) -> Reading:
    """Sai do cache que a rotina deixa. Cache limpo devolve tudo vazio, e quem mostra não pode chamar isso de em dia."""
    last, started = last_check(name), cache.get(f"fiscal_sources:started:{name}")
    # A leitura que o servidor matou no meio (troca de deploy) começou e não deixou resultado.
    unfinished = started if started and (last is None or started > last["at"]) else None
    since = datetime.fromisoformat(unfinished or last["at"]) if unfinished or last else None
    every = RETRY_AFTER if unfinished or not _settled(last or {}) else CHECK_EVERY
    open_turn = since is None or cache.get(f"fiscal_sources:ingest:{name}") is None
    return Reading(last, datetime.fromisoformat(unfinished) if unfinished else None, None if open_turn else since + every)


def _settled(result: dict) -> bool:
    """A leitura chegou ao fim: a próxima é na outra semana, e não em 6 horas."""
    return bool(result.get("reached")) and result.get("outcome") != "unreadable"


def enabled() -> bool:
    """Só no deploy (alpha ou produção): máquina de desenvolvimento e teste não batem no site do governo."""
    return environment_name() not in {"development", "dev", "local"}


def last_good(name: str) -> date:
    """O último dia em que a fonte foi lida e a leitura deu certo. Cache limpo: a data da tabela que vale."""
    day = cache.get(f"fiscal_sources:good:{name}")
    return max(date.fromisoformat(day or date.min.isoformat()), table_versions.last_read_on(name))


def _ingest(name: str, body: bytes) -> dict:
    """Entrega a tabela ao ``fiscalman`` e diz no que deu: igual, em uso, retida, recusada antes, velha ou ilegível."""
    ingest = {"cest": table_versions.ingest_cest, "ncm": table_versions.ingest_ncm}[name]
    try:
        done = ingest(body.decode("utf-8"), timezone.localdate())
    except (Suspicious, UnicodeDecodeError) as error:
        return {"outcome": "unreadable", "reason": str(error)[:300]}
    cache.set(f"fiscal_sources:good:{name}", max(done.read_on, last_good(name)).isoformat(), None)
    return {"outcome": done.outcome, "version": done.version and done.version.pk,
            "changes": {kind: len(codes) for kind, codes in done.changes.items()}}


def check() -> dict[str, dict]:
    """Confere as fontes cuja vez chegou: semanal; de 6 em 6 horas enquanto não responde ou não se lê."""
    if not enabled():
        return {}
    found = {}
    for name, url in SOURCES.items():
        # A vez é de ingerir. A chave `turn`, de quando a rotina só media, segurou a semana de 24/12/2026 sem ingerir.
        turn = f"fiscal_sources:ingest:{name}"
        # `add` é atômico no Redis: dois workers sobrepostos num deploy não pedem duas vezes.
        if not cache.add(turn, True, timeout=int(RETRY_AFTER.total_seconds())):
            continue
        result = {"at": timezone.now().isoformat(), "host": urlsplit(url).hostname}
        cache.set(f"fiscal_sources:started:{name}", result["at"], None)
        try:
            fetched = fetch_cest() if name == "cest" else fetch(url)
        except SourceUnavailable as error:
            result |= {"reached": False, "reason": str(error)}
        else:
            result |= {"reached": True, "bytes": len(fetched.body), "sha256": fetched.sha256, "seconds": fetched.seconds}
            result |= _ingest(name, fetched.body)
            if _settled(result):
                cache.set(turn, True, timeout=int(CHECK_EVERY.total_seconds()))
        cache.set(f"fiscal_sources:last:{name}", result, None)
        operational_event("fiscal_sources.checked", level=logging.INFO if "reason" not in result else logging.WARNING,
                          source=name, **result)
        found[name] = result
    return found
