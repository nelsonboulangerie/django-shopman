"""O endereço da entrega montado NA CONVERSA, parte por parte.

Decisão do dono (25/09/2026): a entrega pelo WhatsApp não manda o cliente
para o site completar o endereço. A nota da entrega a domicílio exige rua,
número, bairro, cidade, UF e CEP separados (``delivery_fiscal_identity``, a
régua do #1118), e o concierge chega lá por cinco portas:

- **o cadastro** (``guestman.CustomerAddress`` do próprio cliente): oferecido
  antes de qualquer pergunta, o padrão primeiro; aceito, entra estruturado e
  com a coordenada que já tem;
- **a localização** (pin do WhatsApp): a geocodificação reversa do servidor
  (``geocoding.reverse_geocode``, o mesmo serviço do botão "usar minha
  localização" da loja) devolve rua, bairro, cidade, UF e CEP. O NÚMERO que
  ela devolve é interpolado pelo Google a partir do ponto e não entra: o
  número é o que o cliente diz. A coordenada da entrega é a do pin;
- **o texto**: a geocodificação direta (``geocoding.forward_geocode_structured``)
  separa as partes do que o cliente escreveu e dá a coordenada da taxa;
- **o CEP sem a rua** ("86010-450", "meu CEP é 86010-450, número 140"): a consulta do
  servidor (``cep_lookup.lookup_cep``, a mesma da loja) dá rua, bairro, cidade e UF, e
  falta perguntar o número. CEP geral de cidade vem sem rua: ela é perguntada;
- **as partes ditas depois** ("é o 45", "apto 12", "o CEP é 86010-000"):
  entram por cima do que já está na sacola, e o que o cliente diz vence o
  que o Google deduziu.

O que falta é perguntado com a MESMA régua da porta do pedido
(``recipient_gaps``), nunca com uma cópia dela.
"""

from __future__ import annotations

import logging
import re
import unicodedata

logger = logging.getLogger(__name__)

#: Parâmetro da ferramenta → chave de ``delivery_address_structured``.
PART_KEYS = {
    "street": "route",
    "street_number": "street_number",
    "complement": "complement",
    "neighborhood": "neighborhood",
    "postal_code": "postal_code",
    "city": "city",
    "state": "state_code",
}

#: Partes que mudam ONDE fica o endereço (e, portanto, a coordenada da taxa).
_LOCATING_KEYS = ("route", "street_number", "neighborhood", "postal_code", "city", "state_code")

#: As chaves do endereço estruturado que esta montagem escreve.
_STRUCTURED_KEYS = (
    "route", "street_number", "complement", "neighborhood", "city", "state_code",
    "postal_code", "place_id", "formatted_address", "latitude", "longitude",
    "is_verified", "coordinates_source", "delivery_instructions",
)

#: "Não tem complemento", dito de algumas formas. Vira ``complement == ""``
#: gravado: a pergunta foi respondida (ausente = ainda não perguntado).
_NO_COMPLEMENT = frozenset({
    "sem", "sem complemento", "nenhum", "nao", "nao tem", "nao ha", "-", "nada", "n/a",
})
_NO_NUMBER = frozenset({"sn", "s/n", "s n", "sem numero", "sem nº", "sem no", "sem n"})

#: Um CEP dito na fala: "86010-450", "86.010-450", "86010450".
_CEP_SAID = re.compile(r"(?<!\d)\d{2}\.?\d{3}[- ]?\d{3}(?!\d)")
#: O que só anuncia o CEP ou o número, no começo de um trecho ("o meu CEP é ...", "número ...").
#: "Para" fica de fora: sem acento, é também a Rua Pará.
_LEAD = frozenset({
    "a", "agora", "aqui", "cep", "da", "daqui", "de", "do", "e", "endereco", "entrega", "entregar", "esse", "este", "fica",
    "meu", "n", "na", "no", "num", "numero", "o", "outro",
})
#: O número da casa com a letra dele, sozinho no trecho: "140", "140B", "140-A", "140 a".
_NUMBER_ONLY = re.compile(r"\d{1,6}(?:\s?-?\s?[A-Za-z])?")
_COMPLEMENT = r"(?:ap|apto|apartamento|bloco|bl|casa|fundos|sala|andar|torre|conjunto|conj|cj|loja|lote|quadra)\b.*"
#: "140 apto 12", "140 A apto 12". O "a" solto minúsculo pode ser só o artigo, e não entra.
_NUMBER_AND_COMPLEMENT = re.compile(rf"(\d{{1,6}}(?:\s?-?\s?[A-Z]|-?[a-z])?)\s+((?i:{_COMPLEMENT}))")

PIN = "pin"
GEOCODED = "geocoded"


class AddressNotLocated(Exception):
    """O endereço não tem coordenada: sem ela não há taxa honesta."""


class PostalCodeNotFound(AddressNotLocated):
    """O cliente deu só o CEP, e ele não existe: o que se confere são os números dele."""


def _fold(value: str) -> str:
    text = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode()
    return " ".join(text.casefold().split()).strip(" .")


def _clean(value) -> str:
    return " ".join(str(value or "").split()).strip()


def _postal_code(value: str) -> str:
    digits = "".join(ch for ch in str(value or "") if ch.isdigit())
    return f"{digits[:5]}-{digits[5:]}" if len(digits) == 8 else _clean(value)


def normalize_parts(parts: dict) -> dict:
    """As partes ditas pelo cliente, com as chaves do endereço estruturado.

    Vazio = não informado nesta chamada (não apaga). ``complement`` "sem
    complemento" grava ``""`` (respondido); número "sem número" grava ``S/N``,
    que a nota aceita quando dito explicitamente.
    """
    out: dict = {}
    for param, key in PART_KEYS.items():
        raw = _clean(parts.get(param))
        if not raw:
            continue
        if key == "complement":
            out[key] = "" if _fold(raw) in _NO_COMPLEMENT else raw
        elif key == "street_number":
            out[key] = "S/N" if _fold(raw) in _NO_NUMBER else raw
        elif key == "postal_code":
            out[key] = _postal_code(raw)
        elif key == "state_code":
            out[key] = raw.upper()
        else:
            out[key] = raw
    return out


def formatted(structured: dict) -> str:
    """O endereço numa linha, montado das partes: é o que o entregador lê."""
    street = ", ".join(p for p in (structured.get("route"), structured.get("street_number")) if p)
    complement = structured.get("complement") or ""
    first = f"{street} - {complement}" if street and complement else street or complement
    city = " - ".join(p for p in (structured.get("city"), structured.get("state_code")) if p)
    second = ", ".join(p for p in (structured.get("neighborhood"), city) if p)
    head = " - ".join(p for p in (first, second) if p)
    postal = structured.get("postal_code") or ""
    return ", ".join(p for p in (head, f"CEP {postal}" if postal else "") if p)


def _from_pin(latitude: float, longitude: float) -> dict:
    from shopman.shop.services.geocoding import GeocodingError, reverse_geocode

    base: dict = {}
    try:
        result = reverse_geocode(latitude, longitude)
    except GeocodingError:
        # A falha já virou alerta de integração dentro do serviço. O pin
        # continua valendo (a taxa sai da coordenada): o cliente dita as partes.
        logger.info("concierge.address pin_reverse_unavailable")
    else:
        base = {
            key: value
            for key, value in result.to_dict().items()
            if key in ("route", "neighborhood", "city", "state_code", "postal_code", "place_id") and value
        }
    # O número do reverso é interpolado pelo Google a partir do ponto: não é
    # o número da casa. A coordenada é a do pin, não a do resultado.
    base.update(latitude=float(latitude), longitude=float(longitude), coordinates_source=PIN)
    return base


def cep_said(text: str) -> tuple[dict, bool] | None:
    """O que uma fala com CEP e sem logradouro diz: ``(partes, entendi_tudo)``; ``None`` para as outras.

    Tudo ou nada: "meu CEP é 86010-450, número 140-A, apto 12" → CEP, número, complemento e ``True``.
    Com qualquer trecho que não se sabe ler ("Londrina", "Pará 140") aproveita-se SÓ o CEP, com
    ``False``: pode ser a rua sem o "Rua", a geocodificação responde primeiro, e o número se pergunta.
    """
    from .effect_site import _NEW_ADDRESS

    found = _CEP_SAID.findall(text)
    rest = re.sub(r"\bpor favor\b", ",", _CEP_SAID.sub(",", text), flags=re.IGNORECASE)
    pieces = [_without_lead(piece) for piece in re.split(r"[,;:!?]|\s+e\s+(?=\S)", rest)]
    if len(found) != 1 or _NEW_ADDRESS.search(_fold(rest)) or any(re.match(r"r\.?\s+\w", _fold(p)) for p in pieces):
        return None
    cep = {"postal_code": _postal_code(found[0])}
    numbers, extras = [], []
    for piece in filter(None, pieces):
        both = _NUMBER_AND_COMPLEMENT.fullmatch(piece)
        if both:
            numbers.append(both[1])
            extras.append(both[2])
        elif _NUMBER_ONLY.fullmatch(piece) or _fold(piece) in _NO_NUMBER:
            numbers.append(piece)
        elif re.fullmatch(_COMPLEMENT, _fold(piece)) or _fold(piece) in _NO_COMPLEMENT:
            extras.append(piece)
        else:
            return cep, False
    if len(numbers) > 1:
        return cep, False
    said = normalize_parts({"street_number": "".join(numbers).upper(), "complement": ", ".join(extras)})
    return {**cep, **said}, True


def _without_lead(piece: str) -> str:
    """O trecho sem o que só o anuncia: "o número é 140" → "140", "nº140" → "140"."""
    words = re.sub(r"^\s*n[º°o.]*\s*(?=\d)", "", piece, flags=re.IGNORECASE).split()
    while words and _fold(words[0]).strip(".-") in _LEAD | {""}:
        words.pop(0)
    return " ".join(words).strip(" .-")


def _from_cep(cep: str, base: dict) -> dict:
    """O que o CEP sabe do endereço, no lugar do que a sacola tinha (ela não tinha a rua).

    A localização enviada fica: é onde a pessoa está. Sem resposta da consulta, vale o que o
    Google souber do CEP, como antes; a falha já virou aviso de integração no serviço.
    """
    from shopman.shop.services.cep_lookup import CepLookupUnavailable, CepNotFound, lookup_cep

    try:
        found = lookup_cep(cep)
    except CepNotFound as exc:
        raise PostalCodeNotFound(cep) from exc
    except CepLookupUnavailable:
        logger.info("concierge.address cep_lookup_unavailable")
        return base or _from_text(cep)
    kept = base if base.get("coordinates_source") == PIN else {
        key: base[key] for key in ("street_number", "complement", "delivery_instructions") if key in base
    }
    parts = ("route", "neighborhood", "city", "state_code", "postal_code")
    return {**kept, **{key: value for key in parts if (value := getattr(found, key))}}


def _from_text(text: str, near: dict | None = None) -> dict:
    """O endereço escrito, separado pelo Google. ``near``: a sacola que só tem a cidade.

    Quem deu um CEP geral e depois a rua não repete a cidade: ela entra na consulta, e o CEP
    geral vale enquanto o Google não der o da rua.
    """
    from shopman.shop.services.geocoding import forward_geocode_structured

    near = near or {}
    town = (
        near.get("city") and near.get("postal_code") and not near.get("route")
        and near.get("coordinates_source") != PIN and not _CEP_SAID.search(_fold(text))
    )
    result = forward_geocode_structured(f"{text}, {formatted({**near, 'neighborhood': ''})}" if town else text)
    if result is None:
        return {}
    data = result.to_dict()
    base = {
        key: data[key]
        for key in ("route", "street_number", "neighborhood", "city", "state_code", "postal_code", "place_id")
        if data.get(key)
    }
    if town and base.get("city") == near["city"]:
        base.setdefault("postal_code", near["postal_code"])
    base.update(latitude=data["latitude"], longitude=data["longitude"], coordinates_source=GEOCODED)
    return base


def compose(*, current: dict | None, pin: tuple[float, float] | None, text: str, parts: dict) -> dict:
    """O endereço estruturado da entrega depois desta chamada.

    ``pin`` recomeça pela localização; ``text`` recomeça pelo texto; nenhum dos
    dois continua o que já está na sacola (``current``). ``parts`` vão por
    cima. CEP sem rua, dita ou achada, é completado pela consulta de CEP.
    Levanta ``AddressNotLocated`` quando não há coordenada.
    """
    said = normalize_parts(parts)
    text = _clean(text)
    if pin is not None:
        base = _from_pin(*pin)
    elif text and (with_cep := cep_said(text)):
        parts_said, understood = with_cep
        base = {} if understood else _from_text(text)
        if not base.get("route"):
            said = {**parts_said, **said}
    elif text:
        base = _from_text(text, near=current)
        if not base:
            raise AddressNotLocated(text)
    else:
        base = {key: value for key, value in (current or {}).items() if key in _STRUCTURED_KEYS}

    if "postal_code" in said and not (said.get("route") or base.get("route")):
        base = _from_cep(said["postal_code"], base)

    structured = {**base, **said}
    changed = [key for key in _LOCATING_KEYS if key in said and said[key] != base.get(key)]
    if "route" in said and said["route"] != base.get("route"):
        structured.pop("place_id", None)
    if (changed or "latitude" not in structured) and structured.get("coordinates_source") != PIN:
        # O cliente disse ou corrigiu onde fica: a coordenada da taxa segue o que ele disse.
        # O pin não se move — é onde a pessoa está e o que o entregador abre.
        from shopman.shop.services.geocoding import forward_geocode

        coords = forward_geocode(formatted({**structured, "complement": ""}))
        if coords:
            structured["latitude"], structured["longitude"] = coords
            structured["coordinates_source"] = GEOCODED
        elif "route" in changed or "city" in changed:
            # Outra rua sem coordenada: a taxa antiga seria de outro lugar.
            structured.pop("latitude", None)
            structured.pop("longitude", None)
    if "latitude" not in structured:
        raise AddressNotLocated(formatted(structured))
    structured["formatted_address"] = formatted(structured)
    structured["is_verified"] = False
    return structured


def gaps(structured: dict) -> list:
    """As lacunas de endereço pela régua da nota (``recipient_gaps``)."""
    from shopman.shop.services import delivery_fiscal_identity as identity

    return [gap for gap in identity.recipient_gaps(tax_id="", address=structured) if gap.field == identity.ADDRESS_FIELD]


def missing_words(structured: dict) -> list[str]:
    from shopman.shop.services import delivery_fiscal_identity as identity

    return identity.address_gap_words(gaps(structured))


def question(structured: dict, *, from_pin: bool) -> str:
    """A pergunta ao cliente sobre o endereço, ou ``""`` quando está completo.

    Uma pergunta por mensagem: o que falta para a nota primeiro; o complemento
    (opcional para a nota, decisivo para o entregador) quando o resto fechou.
    Vindo da localização, o que ela deu é mostrado para o cliente conferir.
    """
    from shopman.shop.services import delivery_fiscal_identity as identity

    words = identity.join_words(missing_words(structured))
    seen = formatted({**structured, "street_number": "", "complement": ""}) if from_pin else ""
    prefix = f"Pela sua localização: {seen}. " if seen else ""
    if words and seen:
        return f"{prefix}Se estiver certo, me diga {words}."
    if words:
        return f"Para a entrega, me diga {words}."
    if "complement" not in structured:
        return f"{prefix}Tem complemento (apartamento, bloco, fundos)? Se não tiver, é só dizer \"sem complemento\"."
    return ""


# ── O endereço que o cliente já cadastrou ─────────────────────────────
#
# Decisão do dono (25/09/2026): quem escolhe entrega e já tem endereço
# cadastrado ouve primeiro esse endereço, antes de qualquer pergunta. Só o
# cadastro do PRÓPRIO cliente da conversa (``customer_ref``, que só existe com
# identidade verificada) é lido; nenhum outro endereço sai daqui.

SAVED = "saved"

#: O que o modelo pode passar para dizer "o padrão".
_DEFAULT_WORDS = frozenset({"", "padrao", "o padrao", "principal", "default", "cadastrado", "o cadastrado"})


def saved_addresses(customer_ref: str) -> list:
    """Os endereços cadastrados do cliente: o padrão primeiro, depois o mais recente."""
    if not customer_ref:
        return []
    from shopman.guestman.services import address as address_service

    found = [saved for saved in address_service.addresses(customer_ref) if short_line(saved)]
    return sorted(found, key=lambda saved: (not saved.is_default, -saved.updated_at.timestamp(), saved.pk))


def short_line(saved) -> str:
    """"Rua X, 120 - Centro": o que o cliente reconhece de relance."""
    street = ", ".join(p for p in (_clean(saved.route), _clean(saved.street_number)) if p)
    if not street:
        return _clean(saved.formatted_address)
    return " - ".join(p for p in (street, _clean(saved.neighborhood)) if p)


def saved_tag(saved) -> str:
    """A etiqueta que o cliente deu ao endereço ("Casa", "Mãe"), ou vazio quando não há.

    "Outro" sem nome não é etiqueta: é o endereço que ninguém etiquetou, como o que
    um pedido de entrega grava sozinho (#2775). Nesse caso quem fala é o endereço.
    """
    if _clean(saved.label) == "other":
        return _clean(saved.label_custom)
    return _clean(saved.display_label)


def saved_name(saved) -> str:
    """Como o endereço é chamado na conversa: a etiqueta, ou a própria rua."""
    return saved_tag(saved) or short_line(saved)


def matching_saved(saved_list: list, label: str) -> list:
    """Os endereços cadastrados que respondem ao que o cliente disse.

    A etiqueta só casa com o endereço que a tem; sem etiqueta, o endereço é
    chamado pela rua. Mais de um resultado é pergunta ("qual?"), nunca escolha
    no escuro.
    """
    wanted = _fold(label)
    if wanted in _DEFAULT_WORDS:
        return saved_list[:1]
    by_tag = [saved for saved in saved_list if saved_tag(saved) and _fold(saved_tag(saved)) == wanted]
    if by_tag:
        return by_tag
    by_line = [saved for saved in saved_list if _fold(short_line(saved)) == wanted]
    if by_line:
        return by_line
    return [saved for saved in saved_list if wanted in _fold(short_line(saved))]


def pick_saved(saved_list: list, label: str):
    """O endereço cadastrado escolhido: o padrão, ou o único que responde ao que o cliente disse."""
    matches = matching_saved(saved_list, label)
    return matches[0] if len(matches) == 1 else None


def from_saved(saved) -> dict:
    """O endereço estruturado da entrega a partir do cadastro.

    Complemento vazio no cadastro é resposta (não tem), não pergunta pendente.
    Sem coordenada no cadastro, a coordenada da taxa sai do texto; sem
    nenhuma, levanta ``AddressNotLocated``.
    """
    structured = {
        "route": _clean(saved.route), "street_number": _clean(saved.street_number),
        "neighborhood": _clean(saved.neighborhood), "city": _clean(saved.city),
        "state_code": _clean(saved.state_code).upper(), "postal_code": _postal_code(saved.postal_code),
        "place_id": _clean(saved.place_id), "delivery_instructions": _clean(saved.delivery_instructions),
    }
    structured = {key: value for key, value in structured.items() if value}
    structured["complement"] = _clean(saved.complement)
    if saved.latitude is not None and saved.longitude is not None:
        structured.update(latitude=float(saved.latitude), longitude=float(saved.longitude))
    else:
        from shopman.shop.services.geocoding import forward_geocode

        coords = forward_geocode(formatted({**structured, "complement": ""}) or _clean(saved.formatted_address))
        if not coords:
            raise AddressNotLocated(short_line(saved))
        structured["latitude"], structured["longitude"] = coords
    structured["coordinates_source"] = SAVED
    # O texto do cadastro, como o checkout do site: é por ele que o pedido
    # reconhece o endereço já cadastrado (e não cria uma cópia).
    structured["formatted_address"] = _clean(saved.formatted_address) or formatted(structured)
    structured["is_verified"] = bool(saved.is_verified)
    return structured


def saved_offer(saved_list: list) -> str:
    """A oferta do endereço cadastrado, antes de pedir qualquer coisa."""
    text = f"Entregamos no endereço do seu cadastro, {short_line(saved_list[0])}?"
    if len(saved_list) > 1:
        text += " Se preferir outro endereço cadastrado, é só dizer qual."
    return text


def saved_listing(saved_list: list) -> str:
    """Os endereços do cliente, quando ele pede para escolher: a etiqueta (se houver) e a rua."""
    rows = "; ".join(
        f"{saved_tag(saved)}: {short_line(saved)}" if saved_tag(saved) else short_line(saved)
        for saved in saved_list
    )
    return f"Seus endereços cadastrados: {rows}. Em qual entregamos?"
