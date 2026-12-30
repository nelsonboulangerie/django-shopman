"""O horário que o cliente escolheu: pode ser prometido, ou por que não.

O cliente escolhe sozinho, sem a dona do lado, e por isso o horário tem de estar na grade que a
casa oferece para o dia (``services.fulfillment_window``), caber no prazo de aceite do canal
(#3266), no pedido grande sem horário marcado e na hora em que os itens ficam prontos. A tela
risca o que esta régua recusa (``storefront/services/pickup_slots``), com a mesma conta.
"""

from __future__ import annotations

from datetime import date, datetime

PICKUP_SLOT_REQUIRED = "Selecione um horário de retirada."
DELIVERY_SLOT_REQUIRED = "Escolha um horário."
PICKUP_SLOT_PASSED = "Este horário já passou. Selecione um horário futuro."
PICKUP_TODAY_OVER = "Não há mais horário de retirada hoje. Escolha outra data."
PICKUP_SLOT_UNKNOWN = "Esse horário não está na lista de retirada desse dia. Escolha um dos horários da lista."
LARGE_ORDER_NO_SET_TIME = "Para essa quantidade não marcamos horário. Confira a opção \"Sem horário marcado\" e envie de novo."


def day_from(delivery_date: str, *, now: datetime | None = None) -> date | None:
    """A data pedida; em branco é hoje. ``None`` quando a data não se lê."""
    from shopman.shop.services.fulfillment_window import _local_today

    if not delivery_date:
        return _local_today(now=now)
    try:
        return date.fromisoformat(delivery_date)
    except ValueError:  # silêncio-deliberado: data ilegível é None, e quem chama recusa a data (docstring)
        return None


def acceptance_deadline(day: date, channel_ref: str | None, *, now: datetime | None) -> tuple[datetime | None, str]:
    """Até quando a loja confirma um pedido enviado agora para ``day``, e a frase do motivo.

    ``(None, "")`` sem canal ou sem prazo a prometer (outro modo de aceite, casa
    sem próxima abertura): aí a grade é a de sempre.
    """
    if not channel_ref:
        return None, ""
    from shopman.utils.formatting import format_clock

    from shopman.shop.projections.checkout import acceptance_window
    from shopman.shop.services import business_calendar

    window = acceptance_window(channel_ref, order_date=day, now=now)
    if window is None:
        return None, ""
    deadline = business_calendar.local_now(now=window.deadline)
    one = deadline.hour == 1
    if deadline.date() == day:
        # "até as 10h", sem crase, como a casa escreve ("Confirme até as 9h").
        reason = f"A loja confirma o pedido até {'a' if one else 'as'} {format_clock(deadline)}."
    else:
        reason = f"A loja só confirma o pedido em {deadline:%d/%m}, {'à' if one else 'às'} {format_clock(deadline)}."
    return deadline, reason


def starts_before(window: dict, day: date, deadline: datetime) -> bool:
    """A janela começa antes do prazo? Janela sem hora (ref livre) não se mede."""
    from shopman.shop.services import business_calendar, fulfillment_window

    start = fulfillment_window.slot_start(window)
    if start is None:
        return False
    return datetime.combine(day, start, tzinfo=business_calendar.shop_timezone()) < deadline


def acceptance_slot_error(
    day: date,
    window_ref: str,
    channel_ref: str | None,
    *,
    now: datetime | None = None,
) -> str | None:
    """A frase do prazo quando a janela escolhida começa antes de a loja confirmar.

    A mesma conta da grade (``_cut_before_acceptance``), no envio do pedido: o
    horário riscado na tela não passa por uma aba antiga. O "agora" é o do envio,
    então a grade lida com a casa fechada e enviada depois que ela abriu (prazo
    curto) volta a aceitar o horário.
    """
    from shopman.shop.services import fulfillment_window

    ref = str(window_ref or "").strip()
    if not ref:
        return None
    deadline, reason = acceptance_deadline(day, channel_ref, now=now)
    if deadline is None:
        return None
    grid = fulfillment_window.delivery_windows_for(day, now=now)
    window = next((w for w in grid if w.get("ref") == ref), {"ref": ref})
    return reason if starts_before(window, day, deadline) else None


def set_time_error(day: date, window_ref: str, cart_lines) -> str | None:
    """O pedido grande só vai "Sem horário marcado", e o que não é grande escolhe um horário.

    ``cart_lines``: ``[(sku, quantidade)]``. A conta é refeita no envio: outra encomenda
    pode ter mudado o que cabe no dia desde que a tela abriu.
    """
    from shopman.shop.policies import no_set_time
    from shopman.shop.services import stock

    ref = str(window_ref or "").strip()
    if not ref or no_set_time.is_no_set_time(ref) == stock.beyond_suggestion(cart_lines, day):
        return None
    return PICKUP_SLOT_UNKNOWN if no_set_time.is_no_set_time(ref) else LARGE_ORDER_NO_SET_TIME


def slot_refusal(
    slot: str,
    *,
    day: date,
    cart_lines: list[tuple],
    delivery: bool,
    channel_ref: str | None = None,
    now: datetime | None = None,
) -> str | None:
    """Erro ao cliente quando o horário não pode ser aceito, na retirada ou na entrega."""
    from shopman.shop.policies import no_set_time
    from shopman.shop.services import fulfillment_window

    ref = str(slot or "").strip()
    if not ref:
        return DELIVERY_SLOT_REQUIRED if delivery else PICKUP_SLOT_REQUIRED
    error = set_time_error(day, ref, cart_lines)
    if error or no_set_time.is_no_set_time(ref):
        return error
    outside = fulfillment_window.delivery_window_error(day, ref, now=now)
    if outside and not delivery:
        outside = _pickup_words(outside, day, now)
    return (
        outside
        or acceptance_slot_error(day, ref, channel_ref, now=now)
        or fulfillment_window.validate(day, ref, [sku for sku, _qty in cart_lines], now=now)
    )


def _pickup_words(outside: str, day: date, now: datetime | None) -> str:
    """A mesma recusa da grade, na frase da retirada."""
    from shopman.shop.services import fulfillment_window

    if day == fulfillment_window._local_today(now=now) and not fulfillment_window.delivery_windows_for(day, now=now):
        return PICKUP_TODAY_OVER
    return PICKUP_SLOT_PASSED if outside == fulfillment_window.DELIVERY_WINDOW_PASSED else PICKUP_SLOT_UNKNOWN


def validate_pickup_slot_selection(
    delivery_time_slot: str,
    *,
    delivery_date: str = "",
    cart_skus: list[str] | None = None,
    channel_ref: str | None = None,
    now: datetime | None = None,
) -> str | None:
    """A régua da retirada para quem tem a data em texto e não diz a quantidade (a conversa de hoje)."""
    day = day_from(delivery_date, now=now)
    if day is None and str(delivery_time_slot or "").strip():
        return PICKUP_SLOT_UNKNOWN
    return slot_refusal(
        delivery_time_slot, day=day, cart_lines=[(sku, 0) for sku in cart_skus or []], delivery=False,
        channel_ref=channel_ref, now=now,
    )
