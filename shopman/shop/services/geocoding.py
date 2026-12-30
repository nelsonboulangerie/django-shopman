"""Server-side Google Geocoding wrapper.

Reverse geocoding is done on the server so the Maps API key never leaks to
the client — only the canonical, structured address is sent back to the
browser. The forward (Places Autocomplete) path stays client-side because
that key is domain-restricted in Google Cloud Console.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import urllib.parse
import urllib.request
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass

from django.core.cache import cache

from shopman.shop.google_maps_credentials import server_api_key

logger = logging.getLogger(__name__)

GEOCODE_URL = "https://maps.googleapis.com/maps/api/geocode/json"
REQUEST_TIMEOUT_SECONDS = 5
CACHE_TTL_SECONDS = 60 * 60 * 24  # 24h — reverse geocode is stable for a coordinate.

#: Statuses do Google que denunciam problema DA INTEGRAÇÃO (chave, quota,
#: request malformado) — não do endereço. Esses nunca viram cache negativo:
#: uma janela de quota não pode congelar "sem coordenada" por 24h.
INTEGRATION_ERROR_STATUSES = frozenset(
    {
        "REQUEST_DENIED",
        "OVER_QUERY_LIMIT",
        "OVER_DAILY_LIMIT",
        "UNKNOWN_ERROR",
        "INVALID_REQUEST",
    }
)


def _record_failure(operation: str, detail: str, *, exc: BaseException | None = None) -> None:
    from shopman.shop.services.observability import record_integration_failure

    record_integration_failure(
        provider="google_geocoding", operation=operation, detail=detail, exc=exc
    )


def _record_success() -> None:
    """O Google respondeu com resultado: fecha os avisos do geocoding, inclusive o do
    antifraude que rodou cego por causa dele."""
    from shopman.shop.services.observability import record_integration_success

    record_integration_success("google_geocoding")


class GeocodingError(Exception):
    """Raised when reverse geocoding cannot produce a canonical result."""


class GeocodingDailyLimitReached(GeocodingError):
    """O teto diário de chamadas pagas ao Google no reverso foi atingido."""


#: Teto padrão de chamadas ao Google por dia no geocoding reverso, somadas em
#: todos os processos (cache compartilhado). 300/dia ≈ 9 mil/mês, dentro da faixa
#: gratuita do Geocoding. Ajuste em ``SHOPMAN_GEOCODE_REVERSE_DAILY_LIMIT``.
REVERSE_DAILY_LIMIT_DEFAULT = 300
REVERSE_DAILY_LIMIT_MESSAGE = (
    "A localização automática chegou ao limite de hoje. Digite o endereço, por favor."
)


def _reverse_daily_limit() -> int:
    from django.conf import settings

    try:
        return int(getattr(settings, "SHOPMAN_GEOCODE_REVERSE_DAILY_LIMIT", REVERSE_DAILY_LIMIT_DEFAULT))
    except (TypeError, ValueError):
        # O teto configurado não se lê: vale o padrão do código.
        logger.warning("geocoding.reverse_daily_limit_unreadable")
        return REVERSE_DAILY_LIMIT_DEFAULT


def _spend_reverse_daily_budget() -> None:
    """Gasta uma chamada do teto diário GLOBAL, ou recusa (falha fechada).

    O limite por IP do endpoint (30/min) não segura custo: mil IPs fazem mil
    chamadas pagas por minuto. Este teto é do Google inteiro, por dia de operação
    da loja. Só a chamada que vai ao Google gasta (acerto de cache é de graça).
    Contador ilegível (cache fora) também recusa: sem saber quanto já se gastou,
    não se gasta mais. Ao cruzar o teto, um alerta para a TI.
    """
    from django.utils import timezone

    limit = _reverse_daily_limit()
    key = f"geocode:rev:budget:{timezone.localdate().isoformat()}"
    try:
        cache.add(key, 0, timeout=60 * 60 * 48)
        used = cache.incr(key)
    except Exception as exc:  # noqa: BLE001 — sem contador, falha fechada
        logger.error("reverse_geocode_budget_unreadable", exc_info=True)
        _record_failure("reverse_geocode", "contador do teto diário ilegível; geocoding reverso recusado", exc=exc)
        raise GeocodingDailyLimitReached(REVERSE_DAILY_LIMIT_MESSAGE) from exc
    if used > limit:
        if used == limit + 1:
            _record_failure(
                "reverse_geocode",
                f"teto diário de {limit} chamadas atingido; geocoding reverso recusado até amanhã "
                "(SHOPMAN_GEOCODE_REVERSE_DAILY_LIMIT)",
            )
        raise GeocodingDailyLimitReached(REVERSE_DAILY_LIMIT_MESSAGE)


@dataclass(frozen=True)
class ReverseGeocodeResult:
    """Canonical address payload returned to the client.

    Mirrors the keys the storefront writes into `delivery_address_structured`
    (see docs/reference/data-schemas.md) so the same component can persist the
    result without reshaping.
    """

    formatted_address: str
    route: str
    street_number: str
    neighborhood: str
    city: str
    state: str
    state_code: str
    postal_code: str
    country: str
    country_code: str
    latitude: float
    longitude: float
    place_id: str

    def to_dict(self) -> dict:
        return asdict(self)


def _component(components: list[dict], *types: str) -> str:
    """Return the long_name of the first component matching any of `types`."""
    wanted = set(types)
    for comp in components:
        if wanted.intersection(comp.get("types", [])):
            return comp.get("long_name") or ""
    return ""


def _component_short(components: list[dict], *types: str) -> str:
    wanted = set(types)
    for comp in components:
        if wanted.intersection(comp.get("types", [])):
            return comp.get("short_name") or ""
    return ""


def _parse_result(result: dict, lat: float, lng: float) -> ReverseGeocodeResult:
    comps = result.get("address_components") or []
    loc = (result.get("geometry") or {}).get("location") or {}
    return ReverseGeocodeResult(
        formatted_address=result.get("formatted_address", ""),
        route=_component(comps, "route"),
        street_number=_component(comps, "street_number"),
        neighborhood=_component(
            comps, "sublocality_level_1", "sublocality", "neighborhood"
        ),
        city=_component(
            comps, "administrative_area_level_2", "locality"
        ),
        state=_component(comps, "administrative_area_level_1"),
        state_code=_component_short(comps, "administrative_area_level_1"),
        postal_code=_component(comps, "postal_code"),
        country=_component(comps, "country"),
        country_code=_component_short(comps, "country"),
        latitude=float(loc.get("lat", lat)),
        longitude=float(loc.get("lng", lng)),
        place_id=result.get("place_id", ""),
    )


_MEMORY_ONLY: ContextVar[bool] = ContextVar("geocoding_memory_only", default=False)


@contextmanager
def from_memory():
    """Aqui dentro o endereço em texto só se acha na memória: ninguém espera o mapa com a sacola trancada."""
    token = _MEMORY_ONLY.set(True)
    try:
        yield
    finally:
        _MEMORY_ONLY.reset(token)


def reverse_geocode(lat: float, lng: float) -> ReverseGeocodeResult:
    """Reverse-geocode (lat, lng) via Google. Raises GeocodingError on failure.

    Cached for 24h per (lat, lng) rounded to ~11m precision (6 decimals).
    Cache miss spends one call of the global daily cap
    (``SHOPMAN_GEOCODE_REVERSE_DAILY_LIMIT``); past it, raises
    ``GeocodingDailyLimitReached``.
    """
    api_key = server_api_key()
    if not api_key:
        raise GeocodingError("A localização não está disponível agora. Digite o endereço.")

    key = f"geocode:rev:{lat:.6f}:{lng:.6f}"
    cached = cache.get(key)
    if cached is not None:
        return ReverseGeocodeResult(**cached)

    _spend_reverse_daily_budget()

    params = {
        "latlng": f"{lat},{lng}",
        "key": api_key,
        "language": "pt-BR",
        "region": "br",
    }
    url = f"{GEOCODE_URL}?{urllib.parse.urlencode(params)}"

    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_SECONDS) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001 — network error surfaces as domain error
        # Coordenada do cliente é dado pessoal, e o texto da exceção pode trazer a URL
        # com a chave da API: o log leva só a classe do erro.
        logger.warning("reverse_geocode_http_failed err=%s", exc.__class__.__name__)
        _record_failure("reverse_geocode", f"falha de transporte ({exc.__class__.__name__})", exc=exc)
        raise GeocodingError("A localização não está disponível agora. Digite o endereço.") from exc

    status = payload.get("status", "")
    if status != "OK":
        logger.info("reverse_geocode_empty status=%s", status)
        _record_failure("reverse_geocode", f"status={status or '-'}")
        raise GeocodingError("Não encontramos o endereço desta localização. Digite o endereço.")

    results = payload.get("results") or []
    if not results:
        raise GeocodingError("Não encontramos o endereço desta localização. Digite o endereço.")

    parsed = _parse_result(results[0], lat, lng)
    cache.set(key, parsed.to_dict(), CACHE_TTL_SECONDS)
    _record_success()
    return parsed


def forward_geocode(address: str) -> tuple[float, float] | None:
    """Geocode um endereço em TEXTO → (lat, lng). Devolve None em qualquer falha.

    Caminho feliz da entrega: quando o endereço chega SEM coordenada (fallback ViaCEP /
    digitação manual), resolve lat/lng para o motor de distância — assim o cálculo por
    faixa funciona e a taxa-padrão fica como último recurso. É a coordenada do
    resultado de ``forward_geocode_structured``: uma chamada ao Google, um cache.
    NUNCA levanta: o chamador cai no fallback se vier None.
    """
    result = forward_geocode_structured(address)
    return (result.latitude, result.longitude) if result is not None else None


#: O raio em que a busca do site puxa para a loja (``AddressPicker``, ``locationBias``).
STORE_BIAS_KM = 30


def _store_bounds() -> str:
    """O quadro em volta da loja, para o Google preferir o endereço daqui. Prefere, não exclui.

    É a mesma fonte da busca do site: a coordenada da ``Shop``. Sem ela, sem preferência.
    """
    from shopman.shop.models import Shop

    shop = Shop.load()
    if shop is None or shop.latitude is None or shop.longitude is None:
        return ""
    lat, lng = float(shop.latitude), float(shop.longitude)
    tall = STORE_BIAS_KM / 111.32
    wide = tall / max(math.cos(math.radians(lat)), 0.01)
    return f"{lat - tall:.4f},{lng - wide:.4f}|{lat + tall:.4f},{lng + wide:.4f}"


def forward_geocode_structured(address: str) -> ReverseGeocodeResult | None:
    """Geocode um endereço em TEXTO → o endereço canônico (partes + coordenada).

    Mesma forma do reverso (``ReverseGeocodeResult``), para quem precisa das
    PARTES do endereço (rua, bairro, cidade, UF, CEP) e não só da coordenada: o
    concierge do WhatsApp recebe o endereço como texto e a nota da entrega exige
    as partes separadas. Cache 24h por endereço normalizado (inclui cache
    negativo p/ não martelar o Google). Usa a chave privada de servidor; ela
    nunca é projetada para o navegador. NUNCA levanta: devolve None.
    """
    address = " ".join((address or "").split()).strip()
    if not address:
        return None
    api_key = server_api_key()
    if not api_key:
        return None

    bounds = _store_bounds()
    key = "geocode:fwd:v3:" + hashlib.sha1(f"{bounds} {address.lower()}".encode()).hexdigest()
    cached = cache.get(key)
    if cached is not None:
        return ReverseGeocodeResult(**cached) if cached else None  # {} = negativo
    if _MEMORY_ONLY.get():
        return None

    params = {"address": address, "key": api_key, "language": "pt-BR", "region": "br"}
    if bounds:
        params["bounds"] = bounds
    url = f"{GEOCODE_URL}?{urllib.parse.urlencode(params)}"
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_SECONDS) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001 — rede falha vira "sem coordenada" (fallback)
        logger.warning("forward_geocode_http_failed err=%s", exc.__class__.__name__)
        _record_failure("forward_geocode", f"falha de transporte ({exc.__class__.__name__})", exc=exc)
        return None

    results = payload.get("results") or []
    location = ((results[0].get("geometry") or {}).get("location") or {}) if results else {}
    lat, lng = location.get("lat"), location.get("lng")
    status = payload.get("status", "")
    if status != "OK" or lat is None or lng is None:
        if status in INTEGRATION_ERROR_STATUSES:
            # Problema da INTEGRAÇÃO (chave/quota), não do endereço: sem cache
            # negativo — na próxima janela o mesmo endereço volta a resolver.
            _record_failure("forward_geocode", f"status={status}")
            return None
        cache.set(key, {}, CACHE_TTL_SECONDS)  # cache negativo: endereço sem coordenada
        return None

    parsed = _parse_result(results[0], float(lat), float(lng))
    cache.set(key, parsed.to_dict(), CACHE_TTL_SECONDS)
    _record_success()
    return parsed
