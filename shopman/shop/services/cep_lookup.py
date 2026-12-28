"""Consulta de CEP no servidor: uma só, para toda interface (Loja, Concierge, o que vier).

O provedor é o ViaCEP (público, sem chave), e ele recebe só os oito dígitos. Duas falhas
que não se confundem: ``CepNotFound`` (o ViaCEP disse que o CEP não existe: o cliente
confere os números) e ``CepLookupUnavailable`` (a consulta não respondeu: a falha é nossa).
"""

from __future__ import annotations

import json
import logging
import urllib.request
from dataclasses import asdict, dataclass

from django.core.cache import cache

logger = logging.getLogger(__name__)

PROVIDER = "viacep"
CEP_LOOKUP_URL = "https://viacep.com.br/ws"
REQUEST_TIMEOUT_SECONDS = 4
PROBE_CEP = "01001000"  # Praça da Sé, São Paulo: endereço público, de ninguém.
CACHE_TTL_SECONDS = 60 * 60 * 24  # 24h, como o geocoding; vale também para "não existe".


class CepLookupError(Exception):
    """A consulta não produziu um endereço."""


class CepNotFound(CepLookupError):
    """O CEP não existe (ou não tem oito dígitos)."""


class CepLookupUnavailable(CepLookupError):
    """O serviço não respondeu, ou respondeu algo que não se lê."""


@dataclass(frozen=True)
class CepAddress:
    """O endereço do CEP, com as chaves de ``delivery_address_structured``.

    CEP geral de cidade vem com ``route`` e ``neighborhood`` vazios: quem chama pede a rua.
    """

    route: str
    neighborhood: str
    city: str
    state_code: str
    postal_code: str
    formatted_address: str

    def to_dict(self) -> dict:
        return asdict(self)


def cep_digits(value: object) -> str:
    """Os oito dígitos do CEP, ou ``""`` quando o valor não é um CEP."""
    digits = "".join(ch for ch in str(value or "") if ch in "0123456789")
    return digits if len(digits) == 8 else ""


def lookup_cep(cep: str) -> CepAddress:
    """O endereço de um CEP, com ou sem máscara. Levanta ``CepNotFound`` ou ``CepLookupUnavailable``.

    A falha do serviço vira aviso de integração e não entra no cache.
    """
    digits = cep_digits(cep)
    if not digits:
        raise CepNotFound("CEP tem 8 dígitos.")

    key = f"cep:{digits}"
    cached = cache.get(key)
    if cached is None:
        cached = _fetch(digits)
        cache.set(key, cached, CACHE_TTL_SECONDS)
    if not cached:  # {} = o ViaCEP disse que não existe
        raise CepNotFound("Não achamos esse CEP.")
    return CepAddress(**cached)


def probe() -> bool:
    """O servidor alcança o ViaCEP agora? Pergunta um CEP público, sem passar pelo cache.

    A sonda ``cep_lookup`` do Watchman a chama sob demanda. ``False``: respondeu, mas disse que a
    Praça da Sé não existe. Sem resposta, levanta ``CepLookupUnavailable``, com o mesmo aviso do uso real.
    """
    return bool(_fetch(PROBE_CEP))


def _fetch(digits: str) -> dict:
    """Pergunta ao ViaCEP. ``{}`` = não existe; falha levanta ``CepLookupUnavailable``."""
    from shopman.shop.services.observability import record_integration_success

    request = urllib.request.Request(f"{CEP_LOOKUP_URL}/{digits}/json/", headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001 — rede ou resposta ilegível vira erro de domínio
        # O CEP é dado do cliente e está na URL: o log leva só a classe do erro.
        raise _unavailable(f"falha de transporte ({exc.__class__.__name__})", exc) from exc

    if not isinstance(payload, dict):
        raise _unavailable("resposta fora do formato")
    if payload.get("erro"):  # o ViaCEP manda "true" ou true
        record_integration_success(PROVIDER)
        return {}
    route, neighborhood, city, state_code = (
        str(payload.get(name) or "").strip() for name in ("logradouro", "bairro", "localidade", "uf")
    )
    state_code = state_code.upper()
    if not city or not state_code:
        raise _unavailable("resposta sem cidade ou UF")
    record_integration_success(PROVIDER)
    return CepAddress(
        route=route,
        neighborhood=neighborhood,
        city=city,
        state_code=state_code,
        postal_code=f"{digits[:5]}-{digits[5:]}",
        formatted_address=", ".join(part for part in (route, neighborhood, f"{city}/{state_code}") if part),
    ).to_dict()


def _unavailable(detail: str, exc: Exception | None = None) -> CepLookupUnavailable:
    from shopman.shop.services.observability import record_integration_failure

    logger.warning("cep_lookup_failed detail=%s", detail)
    record_integration_failure(provider=PROVIDER, operation="lookup_cep", detail=detail, exc=exc)
    return CepLookupUnavailable("A consulta de CEP não respondeu.")
