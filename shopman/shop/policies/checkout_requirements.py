"""O que falta, ou ficou inválido, para o pedido fechar: uma resposta para toda superfície.

O checkout da loja mostra a primeira pendência; a conversa pode dizer todas, em qualquer ordem.
O rascunho chega como dado, no formato de ``Session.data``, porque no site o dia, a hora e o
pagamento só chegam no envio. Área de entrega, mínimo, estoque e total continuam no fechamento
(``rules.validation`` e ``CommitService``): dependem da sacola já precificada.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

MISSING = "missing"
INVALID = "invalid"
#: A casa não atende nesse dia: a tela pode sugerir a próxima data.
CLOSED = "closed"

FULFILLMENT_REQUIRED = "Escolha entrega ou retirada."
DATE_REQUIRED = "Escolha a data."
ADDRESS_REQUIRED = "Informe o endereço de entrega."
DELIVERY_NOT_OFFERED = "Por aqui não fazemos entrega. Você pode retirar na loja."
PICKUP_NOT_OFFERED = "Este canal não oferece retirada."
PAYMENT_REQUIRED = "Escolha uma forma de pagamento disponível neste canal."


@dataclass(frozen=True)
class Requirement:
    field: str
    code: str
    message: str


def pending(draft: dict, lines, *, channel_ref: str, payment_methods, session_key: str = "") -> list[Requirement]:
    """As pendências do rascunho; vazio quando nada falta.

    Primeiro o que não tem conserto aqui (recebimento e pagamento que não se oferecem): ninguém
    corrige o horário para só então descobrir que o pagamento não dá. Depois, o que falta.
    ``lines``: as linhas da sacola, em dict ou objeto. ``payment_methods``: o que esta superfície
    oferece, que pode ser menos que o canal (a conversa não recebe em dinheiro).
    """
    method = str((draft.get("payment") or {}).get("method") or "")
    payment = [Requirement("payment_method", INVALID if method else MISSING, PAYMENT_REQUIRED)]
    return [
        *_receiving(draft, channel_ref),
        *(payment if method and method not in payment_methods else []),
        *_when(draft, list(lines or []), channel_ref, session_key),
        *_address_and_document(draft, channel_ref),
        *(payment if not method else []),
        *_gift(draft),
    ]


#: O que sai do rascunho quando a escolha deixa de valer. O dia leva o horário, que era dele.
_DROPS = {
    "delivery_date": {"delivery_date": "", "delivery_time_slot": ""},
    "delivery_time_slot": {"delivery_time_slot": ""},
    "payment_method": {"payment": {}},
}


def settle(draft: dict, lines, *, asked=(), **where) -> tuple[Requirement | None, dict, list[Requirement]]:
    """O rascunho depois de uma mudança: ``(a recusa, as chaves a limpar, o que dizer)``.

    O que se pediu agora (``asked``, nomes de campo) e não vale recusa a mudança inteira. O que já
    estava escolhido e deixou de valer se limpa, e se diz. O que só falta não é uma coisa nem outra.
    ``where``: os argumentos de ``pending``.
    """
    drops, told = {}, []
    for found in pending(draft, lines, **where):
        if found.code != MISSING and found.field in asked:
            return found, {}, []
        if found.code != MISSING and found.field in _DROPS:
            drops |= _DROPS[found.field]
            told.append(found)
    return None, drops, told


def lapsed_day(draft: dict) -> dict:
    """As chaves a limpar quando o dia combinado já passou; ``{}`` se não passou."""
    from shopman.shop.services import business_calendar

    day = str(draft.get("delivery_date") or "")
    return dict(_DROPS["delivery_date"]) if day and day < business_calendar.today().isoformat() else {}


def _receiving(draft: dict, channel_ref: str) -> list[Requirement]:
    from shopman.shop.services.channel_policy import resolve_channel_policy

    chosen = draft.get("fulfillment_type")
    if chosen not in ("pickup", "delivery"):
        return [Requirement("fulfillment_type", MISSING, FULFILLMENT_REQUIRED)]
    if chosen in resolve_channel_policy(channel_ref).fulfillment_types:
        return []
    refusal = DELIVERY_NOT_OFFERED if chosen == "delivery" else PICKUP_NOT_OFFERED
    return [Requirement("fulfillment_type", INVALID, refusal)]


def _when(draft: dict, lines: list, channel_ref: str, session_key: str) -> list[Requirement]:
    """O dia e a hora. Hora só se confere num dia que serve; a que falta se diz sempre."""
    from shopman.shop.policies import slot_choice
    from shopman.shop.policies.order_date_before_batch import line_value

    raw_day, slot = str(draft.get("delivery_date") or ""), str(draft.get("delivery_time_slot") or "").strip()
    delivery = draft.get("fulfillment_type") == "delivery"
    day, problem = _day(raw_day, lines, channel_ref, session_key)
    found = [problem] if problem else []
    if not slot:
        message = slot_choice.DELIVERY_SLOT_REQUIRED if delivery else slot_choice.PICKUP_SLOT_REQUIRED
        return [*found, Requirement("delivery_time_slot", MISSING, message)]
    if problem:
        return found
    wanted = [(str(line_value(line, "sku")), line_value(line, "qty")) for line in lines if line_value(line, "sku")]
    error = slot_choice.slot_refusal(slot, day=day, cart_lines=wanted, delivery=delivery, channel_ref=channel_ref)
    return [Requirement("delivery_time_slot", INVALID, error)] if error else []


def _day(raw: str, lines: list, channel_ref: str, session_key: str) -> tuple[date | None, Requirement | None]:
    from shopman.shop.policies.preorder_date import DATE_UNREADABLE, cart_day_refusal, preorder_date_errors
    from shopman.shop.services import business_calendar

    if not raw:
        return None, Requirement("delivery_date", MISSING, DATE_REQUIRED)
    try:
        day = date.fromisoformat(raw)
    except ValueError:  # silêncio-deliberado: a recusa volta ao cliente com a frase
        return None, Requirement("delivery_date", INVALID, DATE_UNREADABLE)
    today = business_calendar.today()
    refusal = preorder_date_errors(
        raw, cart_lines=lines, channel_ref=channel_ref, session_key=session_key,
    ).get("delivery_date")
    closed = day >= today and not business_calendar.is_open_on(day)
    if refusal is None and day == today:
        refusal = cart_day_refusal(day, today=today)
        closed = refusal is not None
    return day, Requirement("delivery_date", CLOSED if closed else INVALID, refusal) if refusal else None


def _address_and_document(draft: dict, channel_ref: str) -> list[Requirement]:
    """O documento da nota, se veio, tem de estar certo; a entrega tem de ter endereço."""
    from shopman.utils.documents import is_valid_tax_id

    from shopman.shop.services import delivery_fiscal_identity as fiscal

    found = []
    tax_id = (draft.get("fiscal") or {}).get("tax_id")
    if tax_id and not is_valid_tax_id(tax_id):
        found.append(Requirement(fiscal.TAX_ID_FIELD, INVALID, fiscal.TAX_ID_INVALID_MESSAGE))
    if draft.get("fulfillment_type") != "delivery":
        return found
    if not str(draft.get("delivery_address") or "").strip():
        found.append(Requirement(fiscal.ADDRESS_FIELD, MISSING, ADDRESS_REQUIRED))
        return found
    gaps = [
        gap for gap in fiscal.delivery_fiscal_gaps(fiscal.order_view(data=draft, channel_ref=channel_ref))
        if gap.field == fiscal.ADDRESS_FIELD
    ]
    if gaps:
        found.append(Requirement(fiscal.ADDRESS_FIELD, INVALID, fiscal.address_gap_message(gaps)))
    return found


def _gift(draft: dict) -> list[Requirement]:
    """O presente entregue precisa de quem recebe: a retirada trocada por entrega não o tem."""
    from shopman.shop.policies.gift import build_gift_data

    recipient = draft.get("recipient") or {}
    given = {"recipient_name": recipient.get("name"), "recipient_phone": recipient.get("phone")}
    _data, errors = build_gift_data(
        is_gift=bool(draft.get("is_gift")), fulfillment_type=str(draft.get("fulfillment_type") or ""), **given,
    )
    return [
        Requirement(field, INVALID if str(given[field] or "").strip() else MISSING, message)
        for field, message in errors.items()
    ]
