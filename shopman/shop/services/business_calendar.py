"""Operational calendar helpers for customer-facing promises and automation."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.utils import timezone
from shopman.utils.formatting import format_clock

from shopman.shop.projections.opening_hours import closing_time, split_by_breaks

logger = logging.getLogger(__name__)

DAY_NAMES_PT = {
    "monday": "segunda",
    "tuesday": "terça",
    "wednesday": "quarta",
    "thursday": "quinta",
    "friday": "sexta",
    "saturday": "sábado",
    "sunday": "domingo",
}
DAY_ORDER = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


@dataclass(frozen=True)
class BusinessCalendarState:
    """Resolved operational state for one instant."""

    is_open: bool
    opens_at: str | None
    closes_at: str | None
    message: str
    next_open_at: datetime | None = None
    closed_reason: str = ""
    closure_source: str = ""
    resolved_at: datetime | None = None

    @property
    def is_closed(self) -> bool:
        return not self.is_open


def current_business_state(*, now: datetime | None = None, shop=None) -> BusinessCalendarState:
    """Return whether the shop is operational at ``now`` and when it opens next.

    The model is intentionally simple and canonical:
    regular weekly hours are stored in ``Shop.opening_hours``; closures such as
    holidays and collective vacations are date exceptions in
    ``Shop.defaults["closed_dates"]``.
    """
    shop = _load_shop(shop)
    if not shop:
        return BusinessCalendarState(is_open=True, opens_at=None, closes_at=None, message="")

    local_now = _localtime_for_shop(now or timezone.now(), shop)
    closed, closed_label, closure_source = closed_date_for(local_now.date(), _closed_dates(shop))
    day_window = _day_window(shop, local_now.date())
    next_open_at = _next_open_at(shop, local_now=local_now)

    if closed:
        message = f"Fechado hoje: {closed_label}" if closed_label else "Fechado hoje"
        return BusinessCalendarState(
            is_open=False,
            opens_at=None,
            closes_at=None,
            message=message,
            next_open_at=next_open_at,
            closed_reason=closed_label,
            closure_source=closure_source,
            resolved_at=local_now,
        )

    if day_window is None:
        if not _has_regular_hours(shop):
            return BusinessCalendarState(is_open=True, opens_at=None, closes_at=None, message="", resolved_at=local_now)
        return BusinessCalendarState(
            is_open=False,
            opens_at=None,
            closes_at=None,
            message="Fechado hoje",
            next_open_at=next_open_at,
            closure_source="weekly",
            resolved_at=local_now,
        )

    opens_at, closes_at = day_window
    current_time = local_now.time()
    if opens_at <= current_time < closes_at:
        shifts = _day_shifts(shop, local_now.date())
        shift = next((s for s in shifts if s[0] <= current_time < s[1]), None)
        if shift is None:
            # Intervalo entre turnos (almoço, por exemplo): fechado agora, volta
            # no começo do próximo turno do mesmo dia.
            resume = next(s[0] for s in shifts if s[0] > current_time)
            return BusinessCalendarState(
                is_open=False,
                opens_at=_fmt_hhmm(resume),
                closes_at=_fmt_hhmm(closes_at),
                message=f"Fechado. Voltamos às {_fmt_hour(resume)}",
                next_open_at=datetime.combine(local_now.date(), resume, tzinfo=local_now.tzinfo),
                closure_source="break",
                resolved_at=local_now,
            )
        return BusinessCalendarState(
            is_open=True,
            opens_at=_fmt_hhmm(shift[0]),
            closes_at=_fmt_hhmm(shift[1]),
            message=f"Aberto até {_fmt_hour(shift[1])}",
            next_open_at=None,
            resolved_at=local_now,
        )

    if current_time < opens_at:
        open_dt = datetime.combine(local_now.date(), opens_at, tzinfo=local_now.tzinfo)
        return BusinessCalendarState(
            is_open=False,
            opens_at=_fmt_hhmm(opens_at),
            closes_at=_fmt_hhmm(closes_at),
            message=f"Fechado. Abrimos às {_fmt_hour(opens_at)}",
            next_open_at=open_dt,
            closure_source="before_open",
            resolved_at=local_now,
        )

    return BusinessCalendarState(
        is_open=False,
        opens_at=_fmt_hhmm(opens_at),
        closes_at=_fmt_hhmm(closes_at),
        message="Fechado",
        next_open_at=next_open_at,
        closure_source="after_close",
        resolved_at=local_now,
    )


#: Quantos expedientes um prazo pode atravessar antes de a conta desistir. Prazo de
#: aceite cabe num expediente; o teto só impede um laço sem fim com agenda torta.
_MAX_DEADLINE_WINDOWS = 14


def next_operational_deadline(
    *,
    timeout: timedelta,
    now: datetime | None = None,
    shop=None,
) -> tuple[datetime | None, BusinessCalendarState]:
    """Return the truthful deadline for an operator timeout.

    O prazo gasta só tempo de LOJA ABERTA. Com a loja fechada, começa na próxima
    abertura; com a loja aberta, o que não couber até o fechamento continua na
    abertura seguinte (60 min pedidos às 19:30 com a casa fechando às 20:00
    vencem 30 min depois de ela reabrir, e não às 20:30 com a casa fechada).
    If there is no configured future opening, no automated deadline is returned.

    O estado devolvido é o de ``now`` (quem agenda precisa saber se o pedido
    chegou com a loja fechada), não o do instante em que o prazo vence.
    """
    local_now = now or timezone.now()
    state = current_business_state(now=local_now, shop=shop)
    cursor = local_now if state.is_open else state.next_open_at
    window = state
    remaining = timeout
    for _ in range(_MAX_DEADLINE_WINDOWS):
        if cursor is None:
            return None, state
        if window.is_closed:
            window = current_business_state(now=cursor, shop=shop)
        closes = _closing_moment(window)
        if closes is None or cursor + remaining <= closes:
            # Sem hora de fechar (casa sem grade): o relógio corre direto.
            return cursor + remaining, state
        remaining -= closes - cursor
        window = current_business_state(now=closes, shop=shop)
        cursor = closes if window.is_open else window.next_open_at
    return None, state


def _closing_moment(state: BusinessCalendarState) -> datetime | None:
    """A hora em que o expediente aberto de ``state`` fecha; ``None`` sem grade."""
    if not state.is_open or not state.closes_at or state.resolved_at is None:
        return None
    resolved = state.resolved_at
    closes = closing_time(state.closes_at)
    if closes is None:
        return None
    return datetime.combine(resolved.date(), closes, tzinfo=resolved.tzinfo)


def store_review_deferred_state(
    order,
    *,
    state: BusinessCalendarState | None = None,
) -> BusinessCalendarState | None:
    """O calendário quando o pedido aguarda a loja E a loja está fechada.

    Uma pergunta, uma resposta. O acompanhamento e a tela de pagamento precisam
    dizer a MESMA coisa sobre quando a loja vai olhar o pedido — e decidiam isso
    cada um por conta. Só o acompanhamento consultava o calendário, então quem
    ficava na tela de pagamento lia "estamos conferindo a disponibilidade" com a
    padaria fechada, enquanto o aceite automático só venceria na abertura
    (``next_operational_deadline``, que conta o prazo em tempo de loja aberta).

    Devolve o estado (para a superfície formar a frase da próxima abertura) ou
    ``None`` quando a loja já está olhando.
    """
    if str(getattr(order, "status", "") or "") != "new":
        return None
    state = state or current_business_state()
    return state if state.is_closed else None


def is_open_on(day: date, *, shop=None) -> bool:
    """Whether the shop operates on ``day`` (regular weekday + sem exceção).

    Considera o horário semanal (``Shop.opening_hours``) e as exceções de
    fechamento (feriados e férias coletivas em ``closed_dates``, inclusive
    ranges ``from/to``). Sem agenda configurada → degrada para aberto (não
    bloqueia deployments sem horário).
    """
    shop = _load_shop(shop)
    if not shop:
        return True
    if closed_date_for(day, _closed_dates(shop))[0]:
        return False
    if special_hours_for(day, _closed_dates(shop)) is not None:
        return True
    if not _has_regular_hours(shop):
        return True
    return _day_window(shop, day) is not None


def selling_hours_for(day: date, *, shop=None) -> tuple[time, time] | None:
    """O par (abre, fecha) declarado para o dia da semana de ``day``.

    Devolve None quando não há horário configurado ou quando o dia não tem
    expediente regular — quem consome decide o que fazer com a ausência, em vez
    de receber um expediente inventado.
    """
    shop = _load_shop(shop)
    if not shop:
        return None
    return _day_window(shop, day)


def has_special_hours(day: date, *, shop=None) -> bool:
    """Se ``day`` tem horário decidido só para ele. Nesse dia o intervalo da semana não vale, e nenhum outro foi declarado."""
    return special_hours_for(day, _closed_dates(_load_shop(shop))) is not None


def shifts_for(day: date, *, shop=None) -> list[tuple[time, time]]:
    """Os turnos de venda de ``day``: o expediente (``selling_hours_for``) menos os
    intervalos declarados no dia da semana (``Shop.opening_hours[dia]["breaks"]``).

    Dia sem intervalo devolve um turno só, igual ao expediente. Lista vazia = dia
    sem expediente. Horário especial (``closed_dates`` com hora) é um turno só.
    """
    shop = _load_shop(shop)
    if not shop:
        return []
    return _day_shifts(shop, day)


def closed_weekdays(*, shop=None) -> list[int]:
    """Índices de dia da semana (0=segunda … 6=domingo) sem expediente regular."""
    shop = _load_shop(shop)
    if not shop or not _has_regular_hours(shop):
        return []
    hours = getattr(shop, "opening_hours", {}) or {}
    out: list[int] = []
    for index, name in enumerate(DAY_ORDER):
        raw = hours.get(name)
        if not (isinstance(raw, dict) and raw.get("open") and raw.get("close")):
            out.append(index)
    return out


def available_dates(
    *, max_count: int = 3, horizon_days: int = 30, now: datetime | None = None, shop=None
) -> list[date]:
    """As próximas ``max_count`` datas em que a loja realmente opera.

    Pula dias da semana fechados e exceções (feriados/férias) — nunca devolve
    um dia fechado. Fonte da verdade para as opções de data do checkout.
    """
    shop = _load_shop(shop)
    base = now or timezone.now()
    local = _localtime_for_shop(base, shop) if shop else base
    today = local.date() if isinstance(local, datetime) else local
    # Hoje só conta se a loja ainda não fechou — depois do expediente, a próxima
    # data fulfillável é o próximo dia operante (eixo de HORA, par do is_open_on).
    today_done = current_business_state(now=base, shop=shop).closure_source == "after_close"
    out: list[date] = []
    for offset in range(0, max(0, horizon_days) + 1):
        candidate = today + timedelta(days=offset)
        if offset == 0 and today_done:
            continue
        if is_open_on(candidate, shop=shop):
            out.append(candidate)
            if len(out) >= max_count:
                break
    return out


#: De quanto em quanto tempo o balcão combina uma entrega. Meia hora é a menor
#: promessa que a casa consegue cumprir com um entregador só, e é a granularidade
#: que o dono pediu — mais fino vira compromisso que a rua não honra.
DELIVERY_SLOT_MINUTES = 30

#: Antecedência mínima entre AGORA e o começo do primeiro horário combinável.
#: Sem ela o balcão ofereceria "13:00" às 12:58 e o pedido nasceria atrasado.
DELIVERY_SLOT_LEAD_MINUTES = 30


def delivery_slots_for(
    day: date,
    *,
    now: datetime | None = None,
    shop=None,
) -> list[dict]:
    """As janelas de meia hora combináveis para entregar em ``day``.

    Fatia o EXPEDIENTE do dia (``selling_hours_for`` — a mesma fonte que a loja e
    o gestor leem) em intervalos de ``DELIVERY_SLOT_MINUTES``. Para HOJE, corta o
    que já passou e mais ``DELIVERY_SLOT_LEAD_MINUTES`` de antecedência: horário
    que não dá para cumprir não é oferta, é promessa quebrada no ato.

    Devolve ``[{"ref": "14:00-14:30", "label": "14:00 às 14:30"}, …]``. Lista
    vazia significa "não há janela neste dia" — dia fechado, feriado, ou o
    expediente de hoje já acabou. Quem consome decide o que dizer; aqui não se
    inventa expediente (é a mesma promessa de ``selling_hours_for``).

    O ``ref`` é o próprio par de horas porque ele já é estável e legível: vai
    para ``Order.data["delivery_time_slot"]``, e um pedido antigo continua se
    explicando sozinho mesmo que o expediente da casa mude depois.
    """
    window = selling_hours_for(day, shop=shop)
    if window is None or not is_open_on(day, shop=shop):
        return []
    opens_at, closes_at = window

    shop = _load_shop(shop)
    base = now or timezone.now()
    local = _localtime_for_shop(base, shop) if shop else base
    today = local.date() if isinstance(local, datetime) else local
    earliest: time | None = None
    if day == today and isinstance(local, datetime):
        cutoff = local + timedelta(minutes=DELIVERY_SLOT_LEAD_MINUTES)
        earliest = cutoff.time() if cutoff.date() == day else None
        if cutoff.date() > day:
            return []  # a antecedência já empurrou para depois da meia-noite

    slots: list[dict] = []
    cursor = datetime.combine(day, opens_at)
    end = datetime.combine(day, closes_at)
    step = timedelta(minutes=DELIVERY_SLOT_MINUTES)
    shifts = _day_shifts(shop, day) if shop else [window]
    while cursor + step <= end:
        starts = cursor.time()
        finishes = (cursor + step).time()
        inside_a_shift = any(s_start <= starts and finishes <= s_end for s_start, s_end in shifts)
        if inside_a_shift and (earliest is None or starts >= earliest):
            slots.append(
                {
                    "ref": f"{_fmt_hhmm(starts)}-{_fmt_hhmm(finishes)}",
                    "label": f"{_fmt_hour(starts)} às {_fmt_hour(finishes)}",
                }
            )
        cursor += step
    return slots


def has_regular_hours(*, shop=None) -> bool:
    """Se a casa declarou grade semanal. Sem ela, o calendário degrada para aberto."""
    shop = _load_shop(shop)
    return bool(shop) and _has_regular_hours(shop)


def weekly_windows(*, shop=None) -> dict[str, tuple[time, time]]:
    """A grade semanal declarada: ``{"monday": (abre, fecha), ...}``.

    Só entram os dias com expediente válido (abre antes de fechar), pela mesma
    leitura que ``current_business_state`` usa — quem espelha a grade em outro
    sistema (o iFood) não pode ter uma segunda interpretação dela.
    """
    shop = _load_shop(shop)
    if not shop:
        return {}
    out: dict[str, tuple[time, time]] = {}
    for name in DAY_ORDER:
        window = _weekday_window(shop, name)
        if window is not None:
            out[name] = window
    return out


def weekly_shifts(*, shop=None) -> dict[str, list[tuple[time, time]]]:
    """A grade semanal em turnos: ``{"sunday": [(09:00, 12:00), (13:00, 16:00)], ...}``.

    É a leitura que o iFood espelha (um turno do iFood por turno da casa). Mesma
    fonte de ``weekly_windows``: o turno é o expediente do dia menos os intervalos.
    """
    shop = _load_shop(shop)
    if not shop:
        return {}
    out: dict[str, list[tuple[time, time]]] = {}
    for name in DAY_ORDER:
        window = _weekday_window(shop, name)
        if window is not None:
            out[name] = split_by_breaks(window, (getattr(shop, "opening_hours", None) or {}).get(name))
    return out


def calendar_closure_on(day: date, *, shop=None) -> tuple[bool, str]:
    """``(True, rótulo)`` quando uma exceção do calendário fecha ``day``.

    Feriado, férias coletivas, fechamento pontual (``closed_dates`` e ranges).
    Não olha a grade semanal: é a pergunta "o calendário fechou este dia?".
    """
    shop = _load_shop(shop)
    if not shop:
        return False, ""
    closed, label, _source = closed_date_for(day, _closed_dates(shop))
    return closed, label


#: Quantos dias à frente o aviso de fechamento excepcional olha: a semana que o cliente planeja.
CLOSURE_HORIZON_DAYS = 7


def upcoming_closure(*, now: datetime | None = None, shop=None, horizon_days: int = CLOSURE_HORIZON_DAYS) -> dict | None:
    """O fechamento excepcional mais próximo, de hoje até ``horizon_days`` à frente.

    Só o que está CADASTRADO no calendário (feriado, férias coletivas, fechamento pontual em
    ``closed_dates``); a grade semanal não entra, porque o domingo fechado de toda semana não é
    exceção. Dias de exceção seguidos viram um intervalo só. Devolve ``{"from", "to", "label"}``
    (datas ISO) ou ``None``.
    """
    shop = _load_shop(shop)
    if not shop:
        return None
    closed_dates = _closed_dates(shop)
    if not closed_dates:
        return None
    today = _localtime_for_shop(now or timezone.now(), shop).date()
    for offset in range(horizon_days + 1):
        day = today + timedelta(days=offset)
        closed, label, _source = closed_date_for(day, closed_dates)
        if not closed:
            continue
        end = day
        while closed_date_for(end + timedelta(days=1), closed_dates)[0]:
            end += timedelta(days=1)
        return {"from": day.isoformat(), "to": end.isoformat(), "label": label}
    return None


def format_closure(closure: dict | None, *, today: date) -> str:
    """O fechamento dito ao cliente: "hoje (Feriado municipal)", "amanhã, 30/11 (Feriado municipal)",
    "qua. 02/12", "até 09/12 (Férias coletivas)", "de 01/12 a 09/12 (Férias coletivas)".

    Sem rótulo cadastrado, sai só o dia: o motivo nunca é inventado.
    """
    if not closure:
        return ""
    starts = date.fromisoformat(str(closure["from"]))
    ends = date.fromisoformat(str(closure["to"]))

    def _day(value: date) -> str:
        return f"{value.day:02d}/{value.month:02d}"

    if starts == ends:
        if starts == today:
            when = "hoje"
        elif starts == today + timedelta(days=1):
            when = f"amanhã, {_day(starts)}"
        else:
            when = f"{_WEEKDAY_ABBR_PT[starts.weekday()]} {_day(starts)}"
    else:
        when = f"até {_day(ends)}" if starts <= today else f"de {_day(starts)} a {_day(ends)}"
    label = str(closure.get("label") or "").strip()
    return f"{when} ({label})" if label else when


def closure_notice(*, now: datetime | None = None, shop=None) -> str:
    """A frase do fechamento excepcional que vem pela frente, para quem mostra a grade semanal: a grade
    sozinha diria "Segunda a Sábado" no meio das férias. Sem fechamento cadastrado, vazio."""
    shop = _load_shop(shop)
    closure = upcoming_closure(now=now, shop=shop)
    if not closure:
        return ""
    today = _localtime_for_shop(now or timezone.now(), shop).date()
    return f"Não abrimos {format_closure(closure, today=today)}."


def shop_timezone(*, shop=None):
    """O fuso da loja (``Shop.timezone``), com o fuso do Django como reserva."""
    shop = _load_shop(shop)
    return _localtime_for_shop(timezone.now(), shop).tzinfo if shop else timezone.get_current_timezone()


def local_now(*, now: datetime | None = None, shop=None) -> datetime:
    """O instante (agora, sem ``now``) no relógio da LOJA."""
    return _localtime_for_shop(now or timezone.now(), _load_shop(shop))


def today(*, now: datetime | None = None, shop=None) -> date:
    """O "hoje" da loja, no fuso dela."""
    return local_now(now=now, shop=shop).date()


def closures(*, shop=None) -> list[dict]:
    """As exceções que FECHAM a casa, como estão cadastradas. Expediente especial não é fechamento."""
    return [
        entry for entry in _closed_dates(_load_shop(shop))
        if isinstance(entry, dict) and entry.get("closed") is not False
    ]


def closed_date_for(day: date, closed_dates: list | tuple | None) -> tuple[bool, str, str]:
    """Return whether ``day`` is covered by a closure exception."""
    for entry in closed_dates or []:
        if not isinstance(entry, dict):
            continue
        label = str(entry.get("label") or "").strip()
        if entry.get("closed") is False:
            continue
        if "date" in entry:
            try:
                if day == date.fromisoformat(str(entry["date"])):
                    return True, label, "date"
            except ValueError:
                # O fechamento configurado não se lê: a loja abriria num dia fechado.
                logger.warning("business_calendar.closed_date_unreadable raw=%r", entry.get("date"))
                continue
        if "from" in entry and "to" in entry:
            try:
                starts = date.fromisoformat(str(entry["from"]))
                ends = date.fromisoformat(str(entry["to"]))
            except ValueError:
                logger.warning(
                    "business_calendar.closed_range_unreadable from=%r to=%r", entry.get("from"), entry.get("to")
                )
                continue
            if starts <= day <= ends:
                return True, label, "range"
    return False, "", ""


def special_hours_for(day: date, closed_dates: list | tuple | None) -> tuple[time, time] | None:
    """Return an explicit opening window for ``day``, when one was decided.

    Special hours share the existing exception list so storefront, checkout and
    Admin keep one source of truth.  ``closed=False`` without hours means
    "open with the regular weekly schedule" and therefore returns ``None``.
    """

    for entry in closed_dates or []:
        if not isinstance(entry, dict) or entry.get("closed") is not False:
            continue
        if str(entry.get("date") or "") != day.isoformat():
            continue
        opens_at = _calendar_time(entry.get("open"))
        closes_at = _calendar_time(entry.get("close"), closing=True)
        if opens_at is not None and closes_at is not None and opens_at < closes_at:
            return opens_at, closes_at
    return None


def format_next_opening(value: datetime | None, *, now: datetime | None = None) -> str:
    """Format a next-opening datetime for compact customer copy."""
    if not value:
        return ""
    tz = value.tzinfo or timezone.get_current_timezone()
    local = timezone.localtime(value, timezone=tz)
    reference = now or timezone.now()
    if not timezone.is_aware(reference):
        reference = timezone.make_aware(reference, timezone=tz)
    today = timezone.localtime(reference, timezone=tz).date()
    tomorrow = today + timedelta(days=1)
    hour = _fmt_hour(local.time())
    if local.date() == today:
        return f"hoje às {hour}"
    if local.date() == tomorrow:
        return f"amanhã às {hour}"
    weekday = DAY_NAMES_PT.get(local.strftime("%A").lower(), local.strftime("%A").lower())
    return f"{weekday} às {hour}"


#: Abreviações de dia da semana para o prazo que cai depois de amanhã: com data,
#: porque "sábado às 14h" sem o dia deixa dúvida de QUAL sábado num link de dias.
_WEEKDAY_ABBR_PT = ("seg.", "ter.", "qua.", "qui.", "sex.", "sáb.", "dom.")


def format_deadline(value: datetime | None, *, now: datetime | None = None) -> str:
    """Prazo em copy compacta: "hoje às 18h", "amanhã às 9h", "sáb. 6/9 às 14h".

    Vocabulário da `format_next_opening`, com uma diferença deliberada: depois de
    amanhã a frase leva a DATA. Abertura da loja é semanal e "quinta" basta;
    um prazo de pagamento é um instante único, e "quinta" sem dia é ambíguo.

    Prazo já vencido devolve vazio: dizer "vale até hoje às 9h" às 10h é
    promessa errada, e o aviso que não sabe o prazo cala a frase inteira
    (chave auto-suprimível de quem consome).
    """
    if not value:
        return ""
    tz = timezone.get_current_timezone()
    if not timezone.is_aware(value):
        value = timezone.make_aware(value, timezone=tz)
    reference = now or timezone.now()
    if not timezone.is_aware(reference):
        reference = timezone.make_aware(reference, timezone=tz)
    if value <= reference:
        return ""
    local = timezone.localtime(value, timezone=tz)
    today = timezone.localtime(reference, timezone=tz).date()
    hour = _fmt_hour(local.time())
    if local.date() == today:
        return f"hoje às {hour}"
    if local.date() == today + timedelta(days=1):
        return f"amanhã às {hour}"
    weekday = _WEEKDAY_ABBR_PT[local.weekday()]
    return f"{weekday} {local.day}/{local.month} às {hour}"


def _load_shop(shop):
    if shop is not None:
        return shop
    try:
        from shopman.shop.models import Shop

        return Shop.load()
    except Exception:
        # Sem a loja, o calendário não sabe horário nem dias fechados.
        logger.warning("business_calendar.load_shop_failed", exc_info=True)
        return None


def _localtime_for_shop(value: datetime, shop) -> datetime:
    if not timezone.is_aware(value):
        value = timezone.make_aware(value)
    tz_name = getattr(shop, "timezone", "") or timezone.get_current_timezone_name()
    if not isinstance(tz_name, str):
        tz_name = timezone.get_current_timezone_name()
    try:
        tz = ZoneInfo(tz_name)
    except (ValueError, ZoneInfoNotFoundError):
        tz = timezone.get_current_timezone()
    return timezone.localtime(value, timezone=tz)


def _closed_dates(shop) -> list:
    defaults = getattr(shop, "defaults", None) or {}
    if not isinstance(defaults, dict):
        return []
    calendar = defaults.get("calendar") if isinstance(defaults.get("calendar"), dict) else {}
    dates = []
    for key in ("closed_dates", "closures", "holidays"):
        value = defaults.get(key)
        if isinstance(value, list):
            dates.extend(value)
    for key in ("closed_dates", "closures", "holidays"):
        value = calendar.get(key)
        if isinstance(value, list):
            dates.extend(value)
    return dates


def _has_regular_hours(shop) -> bool:
    """Se a casa declarou a grade semanal: algum dia da semana está nela.

    Grade declarada é a que nomeia os dias, abertos ou não: o Admin grava os sete,
    e o dia fechado vale ``null``. Só ``{}`` (ou nada) é "horário não configurado",
    que degrada para aberto. A semana toda fechada (férias, reforma) é grade
    declarada sem dia aberto: a loja fica fechada, nunca "sem restrição".
    """
    hours = getattr(shop, "opening_hours", None)
    return isinstance(hours, dict) and any(day in hours for day in DAY_ORDER)


def _day_window(shop, day: date) -> tuple[time, time] | None:
    special = special_hours_for(day, _closed_dates(shop))
    if special is not None:
        return special
    return _weekday_window(shop, DAY_ORDER[day.weekday()])


def _day_shifts(shop, day: date) -> list[tuple[time, time]]:
    window = _day_window(shop, day)
    if window is None:
        return []
    if special_hours_for(day, _closed_dates(shop)) is not None:
        return [window]
    entry = (getattr(shop, "opening_hours", None) or {}).get(DAY_ORDER[day.weekday()])
    return split_by_breaks(window, entry)


def _calendar_time(value, *, closing: bool = False) -> time | None:
    if closing and (closes_at := closing_time(value)) is not None:
        return closes_at
    try:
        return time.fromisoformat(str(value))
    except (TypeError, ValueError):
        # A hora configurada no calendário não se lê: a janela some.
        logger.warning("business_calendar.time_unreadable raw=%r", value)
        return None


def _weekday_window(shop, weekday: str) -> tuple[time, time] | None:
    hours = getattr(shop, "opening_hours", None)
    if not isinstance(hours, dict) or not hours:
        return None
    raw = hours.get(weekday)
    if not isinstance(raw, dict):
        return None
    try:
        opens_at = time.fromisoformat(str(raw["open"]))
        closes_at = closing_time(raw["close"])
    except (KeyError, TypeError, ValueError):
        closes_at = None
    if closes_at is None:
        # O horário do dia na grade da loja não se lê: o dia fica sem horário.
        logger.warning("business_calendar.weekday_hours_unreadable weekday=%s raw=%r", weekday, raw)
        return None
    if opens_at >= closes_at:
        return None
    return opens_at, closes_at


def _next_open_at(shop, *, local_now: datetime) -> datetime | None:
    """A próxima abertura que existe, ou None quando o calendário não tem nenhuma.

    Depois da última exceção do calendário (feriado, férias, horário especial) só a
    grade semanal vale, e ela se repete a cada 7 dias: olhar até a última exceção
    mais uma semana acha toda abertura que existe. Férias longas e a semana toda
    fechada com um horário especial daqui a 20 dias não somem da promessa. Teto de
    um ano: passado isso, a casa não promete hora.
    """
    if not _has_regular_hours(shop):
        return None
    today = local_now.date()
    last = today
    for entry in _closed_dates(shop):
        for key in ("date", "to"):
            try:
                last = max(last, date.fromisoformat(str(entry[key])))
            except (KeyError, TypeError, ValueError):  # silêncio-deliberado: data ilegível já grita em closed_date_for
                continue
    for offset in range(0, min(max(15, (last - today).days + 8), 366)):
        candidate_date = local_now.date() + timedelta(days=offset)
        closed, _, _ = closed_date_for(candidate_date, _closed_dates(shop))
        if closed:
            continue
        window = _day_window(shop, candidate_date)
        if window is None:
            continue
        opens_at, closes_at = window
        candidate = datetime.combine(candidate_date, opens_at, tzinfo=local_now.tzinfo)
        if candidate <= local_now:
            if local_now.date() == candidate_date and local_now.time() < closes_at:
                return candidate
            continue
        return candidate
    return None


def _fmt_hhmm(value: time) -> str:
    """O ``"HH:MM"`` do contrato (``opens_at``, ``closes_at``, ref do horário): quem lê é código."""
    return value.strftime("%H:%M")  # hora-ok: contrato HH:MM, lido por código


def _fmt_hour(value: time) -> str:
    return format_clock(value)
