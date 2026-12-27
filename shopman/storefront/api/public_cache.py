"""Leitura pública cacheável na borda: estrutura pública, nunca estado de sessão.

A Cloudflare na frente do ``api.`` ignora ``Vary: Cookie``: uma resposta
``public`` é servida a QUALQUER requisição da mesma URL, com ou sem cookie
Por isso a mesma URL não pode ser pública para o anônimo e privada para
o cliente: o corpo de um iria para o outro.

A saída é por URL, não por cabeçalho:

- rota que não lê o request (``site/``, ``legal/``) é pública na própria URL;
- rota que personaliza (home, shell, catálogo) ganha uma GÊMEA em
  ``storefront/public/…`` que RECUSA cookie, credencial e query string. Sem
  cookie não há sessão nem cliente, então o corpo é o do visitante anônimo por
  construção, e é o mesmo para todos. O BFF do storefront manda para a gêmea só
  o GET que chega sem cookie de sessão; quem tem sessão continua na rota
  privada de sempre.

Cachear ``build_catalog`` com sessão foi rejeitado em 01/08/2026
(``docs/plans/completed/STOREFRONT-CATALOG-NPLUS1-PLAN.md``) por vazar preço,
favoritos e sacola entre clientes. A gêmea não cacheia a projeção: cacheia a
resposta de quem não tem sessão.

A borda guarda por endereço, e uma rajada (buscador, campanha) abre cada página de
produto UMA vez: todas chegam aqui. Preço, estoque e promessa do visitante sem sessão
são os mesmos em todas, então na rajada o produto e as sugestões tiram isso de uma
leitura só do cardápio anônimo, :func:`anonymous_cards` (#6031).
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import Future

from rest_framework import status
from rest_framework.exceptions import ParseError

from shopman.storefront.presentation import CatalogItemProjection, build_catalog

# TTL curto: a home e o catálogo mostram disponibilidade, preço de horário e se a
# loja está aberta. 30 s na borda, mais 30 s servindo o velho enquanto revalida,
# é o atraso máximo que o anônimo vê; sacola e checkout recalculam no servidor.
# É também o teto do X8: nenhuma resposta pública que carrega copy resolvida passa
# de 60 s somados na borda (``test_public_edge_cache.py`` reprova quem passar).
# O navegador não guarda nada (max-age=0): quem cacheia é a borda.
PUBLIC_EDGE_CACHE_CONTROL = (
    "public, max-age=0, s-maxage=30, stale-while-revalidate=30, stale-if-error=120"
)
# Na rajada, o produto e as sugestões saem dos cards guardados por
# ``ANONYMOUS_CARDS_TTL_S``. O X8 da Etapa III promete copy editada no Admin na loja em
# até 60 s, e o prazo é um só: 10 s aqui + 20 s na borda + 30 s de revalidação. Mexeu
# num, ajuste o outro.
ANONYMOUS_CARDS_TTL_S = 10
# Uma página são duas leituras, o produto e as sugestões: sozinha, ela lê ao vivo.
LIVE_READS_PER_WINDOW = 2
PRODUCT_EDGE_CACHE_CONTROL = (
    "public, max-age=0, s-maxage=20, stale-while-revalidate=30, stale-if-error=120"
)
PRIVATE_NO_STORE = "private, no-store"

_CREDENTIAL_HEADERS = (
    "Cookie",
    "Authorization",
    "Proxy-Authorization",
    "X-SSL-Client-Cert",
)


class _Window:
    """Uma janela de 10 s: quantas leituras chegaram e, na rajada, a leitura compartilhada."""

    def __init__(self, opened_at: float):
        self.opened_at = opened_at
        self.requests = 0
        self.reading: Future | None = None


_windows_lock = threading.Lock()
_windows: dict[str, _Window] = {}


def anonymous_cards(channel_ref: str) -> dict[str, CatalogItemProjection]:
    """Na rajada, os cards do cardápio de quem não tem sessão, por SKU; fora dela, vazio.

    Vazio quer dizer "leia ao vivo": ler o cardápio inteiro custa o dobro de uma página,
    e quem abre uma página sozinho não paga por isso. Passou de
    ``LIVE_READS_PER_WINDOW`` leituras na janela, um request lê o cardápio; os que chegam
    durante a leitura esperam por ela sem segurar conexão de banco, e os seguintes a
    usam até ela completar 10 s, contados do COMEÇO da leitura. Vence por tempo, e falha
    não fica guardada: quem esperava recebe o mesmo erro, e o próximo request recomeça.

    Fica na memória do processo (a loja roda em um): dividir pelo Redis pediria uma
    trava entre processos para o mesmo efeito. ``request=None`` é o visitante sem
    sessão, sem cliente, sacola nem favorito: nada de ninguém entra aqui.
    """
    with _windows_lock:
        now = time.monotonic()
        window = _windows.get(channel_ref)
        still_reading = window is not None and window.reading is not None and not window.reading.done()
        if window is None or (now - window.opened_at >= ANONYMOUS_CARDS_TTL_S and not still_reading):
            window = _windows[channel_ref] = _Window(now)
        window.requests += 1
        if window.requests <= LIVE_READS_PER_WINDOW:
            return {}
        reads = window.reading is None
        if reads:
            window.reading, window.opened_at = Future(), now
    if reads:
        try:
            catalog = build_catalog(channel_ref=channel_ref, request=None)
        except BaseException as exc:
            _windows.pop(channel_ref, None)
            window.reading.set_exception(exc)
            raise
        window.reading.set_result({item.sku: item for item in catalog.items})
    return window.reading.result()


def forget_anonymous_cards() -> None:
    _windows.clear()


def carries_credentials(request) -> bool:
    """A requisição traz algo que identifica alguém, ou varia a URL por parâmetro?"""
    return any(request.headers.get(name) for name in _CREDENTIAL_HEADERS) or bool(request.GET)


def mark_public(response, cache_control: str = PUBLIC_EDGE_CACHE_CONTROL):
    """Carimba cache de borda, e falha fechado se a resposta não for pública.

    Só 200 vira público. Resposta que define cookie é, por definição, de alguém:
    volta a ser privada em vez de ir para a borda.
    """
    if response.status_code == status.HTTP_200_OK and not response.cookies:
        response["Cache-Control"] = cache_control
    else:
        response["Cache-Control"] = PRIVATE_NO_STORE
    return response


class PublicReadMixin:
    """Rota que não lê o request: pública na própria URL."""

    # O TTL é da rota, não do mixin: leitura de estrutura (home, catálogo) e rail
    # de sugestões envelhecem em ritmos diferentes.
    edge_cache_control: str = PUBLIC_EDGE_CACHE_CONTROL

    def dispatch(self, request, *args, **kwargs):
        response = super().dispatch(request, *args, **kwargs)
        if request.method in ("GET", "HEAD"):
            return mark_public(response, self.edge_cache_control)
        return response


class PublicEdgeCacheMixin(PublicReadMixin):
    """Gêmea pública de uma rota que personaliza: recusa credencial, responde cacheável."""

    http_method_names = ["get", "head"]

    def initial(self, request, *args, **kwargs):
        if carries_credentials(request):
            raise ParseError("Esta leitura pública não aceita cookie, credencial nem parâmetros.")
        super().initial(request, *args, **kwargs)
