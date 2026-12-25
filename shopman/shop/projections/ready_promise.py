"""Quando o item fica pronto: UM fato, para a Loja e para o Google.

A Loja escreve a frase ("Fica pronto amanhã, terça, a partir das 15h") em
``storefront/presentation/promise.py``; o envio ao Google
(``adapters/catalog_projection_google``) manda o ``pickupSla`` de cada item. Os
dois leem o dia daqui, de :func:`ready_window`, e por isso nunca divergem: o
Google cruza o inventário local com a página do produto, e a divergência sozinha
nega a "retirada no mesmo dia" (recusa de 01/11/2026, issue #2652).

Mora no ``shop`` porque o ``storefront`` importa o ``shop``, nunca o contrário; e
em ``projections`` porque a apresentação da Loja só lê ``shop.projections``
(regra R-A de ``test_import_boundaries``). Só lê: nenhuma escrita, nenhuma
reserva.

Os fatos vêm dos MESMOS serviços que o checkout e o envio do pedido consultam:

- **o dia da fornada**: ``waitlist.next_batch_availability_for_skus``, a mesma
  pergunta que a reserva faz (``reserve_target_date``) quando o pronto de hoje
  não cobre;
- **o pronto de hoje**: a leitura de estoque de hoje do canal
  (``availability.stock_on_dates``);
- **a hora de pronto**: ``product_readiness.ready_times_for``, a régua que corta
  os horários do checkout;
- **a grade do dia**: ``fulfillment_window.annotate``, a chamada que monta os
  horários de retirada do checkout (meia hora hoje, turno da casa nos outros
  dias, nada em dia fechado ou depois do corte).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal

logger = logging.getLogger(__name__)

#: Até quantos dias à frente se procura um dia com horário para entregar a
#: promessa. Passado disso não há promessa: ninguém diz "hoje" nem inventa data.
SEARCH_DAYS = 14


@dataclass(frozen=True)
class PromiseFacts:
    """O que a promessa precisa saber, para um conjunto de SKUs, num instante."""

    now: datetime
    today: date
    #: SKU → dia da primeira fornada planejada elegível do canal.
    next_batch: dict[str, date] = field(default_factory=dict)
    #: SKU → há o que vender HOJE (pronto ou em produção) para uma unidade.
    today_orderable: dict[str, bool] = field(default_factory=dict)
    #: SKU → hora a partir da qual o checkout aceita a retirada.
    ready_at: dict[str, time] = field(default_factory=dict)
    #: SKU que HOJE só se vende pelo lote aberto (nada na vitrine) → quando o
    #: lote deve fechar, ou ``None`` sem previsão (#5074).
    lot_eta: dict[str, datetime | None] = field(default_factory=dict)
    #: A prontidão não pôde ser apurada. O checkout recusa todo horário nesse
    #: caso, então nenhuma promessa sai.
    readiness_unavailable: bool = False
    #: Grade lida por dia, memorizada nesta leitura (o dicionário muda, o fato não).
    _grids: dict[date, tuple[time, ...]] = field(default_factory=dict)

    def grid(self, day: date) -> tuple[time, ...]:
        """Os inícios dos horários que o checkout oferece em ``day``, sem o carrinho.

        Vazio: não há horário nesse dia (fechado, feriado, ou hoje depois do
        corte). O corte da prontidão é aplicado por quem pergunta, com a mesma
        comparação de ``fulfillment_window.annotate`` (começo ≥ hora de pronto).
        """
        if day not in self._grids:
            self._grids[day] = _read_grid(day, now=self.now)
        return self._grids[day]

    def first_window(self, day: date, ready_at: time | None) -> tuple[date, time] | None:
        """O primeiro horário oferecível a partir de ``day``, para um item que fica pronto às ``ready_at``.

        Dia sem horário (casa fechada, corte do dia, dia sem expediente) passa
        para o próximo dia com horário. ``None`` quando nenhum dia da busca tem.
        """
        for offset in range(SEARCH_DAYS + 1):
            candidate = day + timedelta(days=offset)
            for start in self.grid(candidate):
                if ready_at is None or start >= ready_at:
                    return candidate, start
        return None


@dataclass(frozen=True)
class ReadyWindow:
    """O primeiro horário em que a casa entrega o item.

    ``target`` é o dia em que o item existe (hoje, ou o da fornada); ``day`` é o
    dia do primeiro horário com retirada a partir dele, que pode ser posterior
    (casa fechada, corte do dia).
    """

    target: date
    day: date
    start: time
    ready_at: time | None


def ready_window(
    sku: str,
    facts: PromiseFacts,
    *,
    orderable: bool,
    planned_for: date | None = None,
) -> ReadyWindow | None:
    """Quando ``sku`` fica pronto para retirada, ou ``None`` quando não há promessa.

    ``orderable`` é a decisão de venda que quem pergunta já tomou (o botão
    Adicionar acende; o item vai disponível ao Google). ``planned_for`` é o dia
    da fornada que uma linha da sacola já reservou: ali a data é fato da
    reserva, não estimativa.

    Sem promessa: item que não se vende, prontidão que não pôde ser apurada,
    fornada que não se achou, ou nenhum dia com horário na busca. Nunca "hoje"
    por falta de dado.

    Hoje sem nada na vitrine, o item espera o lote aberto (``lot_eta``): "agora"
    só vale com estoque físico. A hora é a mais tarde entre a declarada (piso,
    não teto) e a previsão do lote. Sem previsão e com a hora declarada já
    vencida, não há promessa: o dado que falta fecha a promessa (#5074).
    """
    if not orderable or facts.readiness_unavailable:
        return None

    if planned_for is not None:
        target = max(planned_for, facts.today)
    elif facts.today_orderable.get(sku, True):
        target = facts.today
    else:
        target = facts.next_batch.get(sku)
        if target is None:
            return None

    ready_at = facts.ready_at.get(sku)
    # Hoje sem horário (casa fechada, corte do dia) não é promessa de hoje: o
    # lote de hoje não muda o próximo dia, que segue a régua de sempre.
    on_lot = target == facts.today and sku in facts.lot_eta and bool(facts.grid(facts.today))
    if on_lot:
        ready_at = _behind_open_lot(ready_at, facts.lot_eta[sku], facts=facts)
        if ready_at is None:
            return None
    found = facts.first_window(target, ready_at)
    if on_lot and (found is None or found[0] != facts.today):
        # O lote de hoje fecha depois do último horário: amanhã é o lote de amanhã.
        found = facts.first_window(facts.today + timedelta(days=1), facts.ready_at.get(sku))
    if found is None:
        return None
    day, start = found
    return ReadyWindow(target=target, day=day, start=start, ready_at=ready_at)


def _behind_open_lot(declared: time | None, eta: datetime | None, *, facts: PromiseFacts) -> time | None:
    """A hora de hoje de um item que espera o lote aberto, ou ``None`` (sem promessa).

    Com previsão ainda à frente: vence o mais tarde entre declarada e previsão.
    Sem previsão, ou com o lote atrasado: só a declarada que ainda não chegou
    segura a promessa; vencida, ninguém diz "agora" por falta de dado.
    """
    from django.utils import timezone

    now = timezone.localtime(facts.now) if timezone.is_aware(facts.now) else facts.now
    if eta is not None:
        local = timezone.localtime(eta) if timezone.is_aware(eta) else eta
        if local > now:
            if local.date() != facts.today:
                return time.max  # fecha depois da meia-noite: nenhum horário de hoje serve
            # Minuto cheio para cima: o horário oferecido nunca começa antes do lote.
            ceil = (local + timedelta(seconds=59, microseconds=999999)).replace(second=0, microsecond=0).time()
            return max(declared, ceil) if declared is not None else ceil
    if declared is not None and declared > now.time().replace(second=0, microsecond=0):
        return declared
    return None


def lot_floor(
    skus: list[str],
    *,
    channel_ref: str,
    now: datetime | None = None,
    on_lot: list[str] | None = None,
) -> tuple[datetime, str] | None:
    """O começo mais cedo de um horário de HOJE para quem leva ``skus``: o da promessa (#5417).

    É a promessa que a ficha e a sacola dizem (:func:`ready_window`), lida para
    os itens que hoje só se vendem pelo lote aberto; vale a do item que fica
    pronto mais tarde. Devolve ``(instante, sku)``: o começo do primeiro
    horário da promessa, no dia dela (amanhã, quando o lote fecha depois do
    último horário de hoje).

    ``on_lot``: quem pergunta já sabe quais itens esperam o lote (as linhas da
    sacola reservadas contra ele, a mesma leitura da sacola); sem ele, a
    vitrine de hoje diz quais, como na ficha.

    ``None``: nenhum item espera o lote, ou nenhum tem promessa. Sem previsão,
    só a hora declarada que ainda não chegou segura, e ela já é o corte da
    régua de prontidão; vencida, não há trava extra (DEV-2026-1363).
    """
    from django.utils import timezone

    if on_lot is not None and not on_lot:
        return None
    facts = read_promise_facts(
        list(skus), channel_ref=channel_ref, now=now, day_known=on_lot is not None, on_lot=on_lot,
    )
    latest: tuple[datetime, str] | None = None
    for sku in facts.lot_eta:
        window = ready_window(sku, facts, orderable=True)
        if window is None:
            continue
        instant = datetime.combine(window.day, window.start, tzinfo=timezone.get_current_timezone())
        if latest is None or instant > latest[0]:
            latest = (instant, sku)
    return latest


def lot_ready_instants(skus: list[str], *, now: datetime | None = None) -> dict[str, datetime]:
    """O instante de HOJE em que o lote aberto põe cada SKU na vitrine, para quem vende na hora (o balcão).

    Quem pergunta já sabe que a vitrine não cobre e o lote do dia sim: aqui não
    se relê o estoque. A hora é a mesma da ficha da loja (:func:`ready_window`):
    a mais tarde entre a declarada e a previsão do lote, no começo do horário de
    retirada que a serve. Passado o último horário do dia, o balcão ainda vende,
    e vale a hora do próprio lote.

    SKU sem hora à frente (lote atrasado, sem previsão, ou que fecha depois da
    meia-noite) não aparece: ninguém diz uma hora que já passou.
    """
    from django.utils import timezone

    facts = read_promise_facts(list(skus), channel_ref="", now=now, day_known=True, on_lot=list(skus))
    if facts.readiness_unavailable:
        return {}
    out: dict[str, datetime] = {}
    for sku, eta in facts.lot_eta.items():
        hour = _behind_open_lot(facts.ready_at.get(sku), eta, facts=facts)
        if hour is None or hour == time.max:
            continue
        start = next((slot for slot in facts.grid(facts.today) if slot >= hour), hour)
        out[sku] = datetime.combine(facts.today, start, tzinfo=timezone.get_current_timezone())
    return out


_WEEKDAYS = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")


def day_label_for(day: date, *, today: date) -> str:
    """O dia como a loja o diz: "hoje", "amanhã, terça", "quinta, 26/11".

    Fonte única: a promessa da loja (``storefront/presentation/promise``) e a frase
    da troca de dia da sacola (``policies.preorder_date``) dizem o dia daqui.
    """
    weekday = _WEEKDAYS[day.weekday()]
    if day == today:
        return "hoje"
    if day == today + timedelta(days=1):
        return f"amanhã, {weekday}"
    return f"{weekday}, {day:%d/%m}"


def opening_slot(day: date, *, now: datetime | None = None) -> time | None:
    """O primeiro horário que o checkout oferece em ``day``, ou ``None`` (dia sem horário).

    É a "abertura" do dia escolhido no cardápio (OC-33 B1): o item que fica
    disponível nesse horário não ganha frase; o que fica depois diz a hora.
    """
    from django.utils import timezone

    grid = _read_grid(day, now=now or timezone.now())
    return grid[0] if grid else None


def _read_grid(day: date, *, now: datetime) -> tuple[time, ...]:
    from shopman.shop.services import fulfillment_window

    try:
        context = fulfillment_window.annotate(day, [], now=now)
    except Exception:
        logger.warning("ready_promise: grid unavailable for %s", day, exc_info=True)
        return ()
    starts: list[time] = []
    for window in context.get("windows") or []:
        start = fulfillment_window.slot_start(window)
        if start is not None and window.get("enabled"):
            starts.append(start.replace(second=0, microsecond=0))
    return tuple(sorted(starts))


def read_promise_facts(
    skus: list[str],
    *,
    channel_ref: str,
    session_key: str = "",
    now: datetime | None = None,
    day_known: bool = False,
    on_lot: list[str] | None = None,
) -> PromiseFacts:
    """Lê, em lote, os fatos da promessa para ``skus`` neste canal.

    ``session_key`` é a sessão de quem pergunta: o que esta cliente já reservou
    PARA HOJE continua sendo dela, e não empurra a promessa dela para a fornada
    de amanhã. Só a reserva de hoje entra: a encomenda dela para amanhã não é
    pronto de hoje, e contá-la fazia a ficha dizer "Disponível hoje" logo depois
    do "Encomendar para amanhã" (cliente fantasma 05/12, DEV-2026-1235).
    ``day_known``: quem pergunta já sabe o dia de cada item (a linha da sacola,
    pela reserva), e o estoque não é lido. ``on_lot``: os SKUs que quem
    pergunta já sabe que esperam o lote aberto de hoje (a linha da sacola
    reservada contra ele); sem ``day_known``, a vitrine de hoje diz quais são.
    """
    from django.utils import timezone

    current = now or timezone.now()
    today = timezone.localtime(current).date() if timezone.is_aware(current) else current.date()
    unique = list(dict.fromkeys(sku for sku in skus if sku))
    if not unique:
        return PromiseFacts(now=current, today=today)

    today_orderable: dict[str, bool] = {}
    next_batch: dict[str, date] = {}
    if not day_known:
        today_orderable = _today_orderable(unique, channel_ref=channel_ref, today=today, own_holds={})
        short = [sku for sku in unique if not today_orderable.get(sku, True)]
        if short and session_key:
            # O que falta hoje pode ser o que esta cliente já reservou PARA HOJE.
            # Só a reserva de hoje: a de outro dia não é pronto de hoje. Lida só
            # quando algo falta, e uma vez por request (memo de estoque).
            from shopman.shop import request_memo
            from shopman.shop.projections.checkout_context import session_held_qty

            bucket = request_memo.stock_bucket(("own_holds_on", session_key, today))
            if bucket is not None and "held" in bucket:
                own_holds = bucket["held"]
            else:
                own_holds = session_held_qty(session_key, target_date=today)
                if bucket is not None:
                    bucket["held"] = own_holds
            if any(own_holds.get(sku) for sku in short):
                today_orderable.update(
                    _today_orderable(short, channel_ref=channel_ref, today=today, own_holds=own_holds)
                )
        waiting = [sku for sku in unique if not today_orderable.get(sku, True)]
        if waiting:
            next_batch = _next_batches(waiting, channel_ref=channel_ref)
        on_lot = _waiting_on_lot(
            [sku for sku in unique if today_orderable.get(sku, True)], channel_ref=channel_ref, today=today
        )

    from shopman.shop.services.product_readiness import ReadinessUnavailable, ready_times_for

    ready_at: dict[str, time] = {}
    readiness_unavailable = False
    try:
        ready_at = ready_times_for(unique)
    except ReadinessUnavailable:
        logger.warning("ready_promise: readiness unavailable for %s", unique, exc_info=True)
        readiness_unavailable = True
    lot_eta: dict[str, datetime | None] = {}
    if on_lot:
        try:
            found = _open_lot_eta(list(on_lot), day=today, now=current)
        except ReadinessUnavailable:
            logger.warning("ready_promise: open lots unavailable for %s", on_lot, exc_info=True)
            found = {}
        lot_eta = {sku: found.get(sku) for sku in on_lot}
    return PromiseFacts(
        now=current,
        today=today,
        next_batch=next_batch,
        today_orderable=today_orderable,
        ready_at=ready_at,
        lot_eta=lot_eta,
        readiness_unavailable=readiness_unavailable,
    )


def _today_orderable(
    skus: list[str],
    *,
    channel_ref: str,
    today: date,
    own_holds: dict[str, int | Decimal],
) -> dict[str, bool]:
    """Por SKU: dá para vender uma unidade com o que existe para HOJE.

    Mesma pergunta de ``waitlist.reserve_target_date``: a fornada só entra
    quando o pronto (e o em produção) de hoje não cobre. SKU sem leitura de
    estoque (bundle, sem ledger) é de hoje, como o cardápio já o trata.
    """
    from shopman.shop.projections.catalog_context import promised_ceiling
    from shopman.shop.services import waitlist
    from shopman.shop.services.availability import stock_on_dates

    try:
        reading = stock_on_dates(skus, [today], **waitlist.scope_kwargs(channel_ref))[today]
    except Exception:
        logger.warning("ready_promise: today stock unavailable for %s", skus, exc_info=True)
        return {}
    out: dict[str, bool] = {}
    for sku in skus:
        raw = reading.get(sku)
        if raw is None:
            out[sku] = True
            continue
        can_order, ceiling = promised_ceiling(raw)
        if ceiling is None:
            out[sku] = bool(can_order)
            continue
        own = Decimal(str(own_holds.get(sku) or 0))
        out[sku] = ceiling + own >= 1
    return out


def _open_lot_eta(skus: list[str], *, day: date, now: datetime) -> dict[str, datetime | None]:
    """Quando o lote ABERTO de ``day`` deve fechar, por SKU: a previsão pelo ritmo medido (#5074).

    O ritmo é a mediana da duração início→término dos lotes fechados do SKU nos
    últimos ``DEFAULT_HISTORY_DAYS`` antes de ``day``. O lote em produção fecha
    no início real mais o ritmo; o só planejado, no melhor caso, agora mais o
    ritmo. Com mais de um lote aberto, vale o primeiro que ainda vai fechar: é
    ele que põe o item na vitrine. Sem lote com previsão à frente (sem ritmo, ou
    atrasado), ``None``; SKU sem lote
    aberto em ``day`` não aparece. Falha de leitura sobe como
    ``ReadinessUnavailable``, nunca como "sem lote".
    """
    from statistics import median

    from shopman.shop.adapters import get_adapter
    from shopman.shop.services.product_readiness import DEFAULT_HISTORY_DAYS, ReadinessUnavailable

    try:
        production = get_adapter("production")
        lots = production.get_open_work_orders_for_day(skus, day)
        finished = production.get_finished_durations(skus, day - timedelta(days=DEFAULT_HISTORY_DAYS)) if lots else []
    except Exception as exc:
        raise ReadinessUnavailable("não deu para ler os lotes abertos do dia") from exc

    durations: dict[str, list[float]] = {}
    for sku, started_at, finished_at in finished:
        minutes = (finished_at - started_at).total_seconds() / 60
        if 0 < minutes < 24 * 60:
            durations.setdefault(str(sku), []).append(minutes)
    ahead: dict[str, list[datetime]] = {}
    for sku, started_at in lots:
        sku = str(sku)
        pace = durations.get(sku)
        eta = (started_at or now) + timedelta(minutes=median(pace)) if pace else None
        # Lote atrasado (previsão vencida) não prevê nada: conta como sem previsão.
        ahead.setdefault(sku, []).extend([eta] if eta is not None and eta > now else [])
    return {sku: min(etas) if etas else None for sku, etas in ahead.items()}


def _waiting_on_lot(skus: list[str], *, channel_ref: str, today: date) -> list[str]:
    """Os SKUs que HOJE só se vendem pelo lote aberto: nada livre na vitrine, saldo em produção ou planejado.

    Leitura que falha devolve todos: sem saber da vitrine, ninguém diz "agora".
    SKU sem leitura de estoque (bundle, sem ledger) não espera lote.
    """
    if not skus:
        return []
    from shopman.shop.services import waitlist
    from shopman.shop.services.availability import stock_on_dates

    try:
        reading = stock_on_dates(skus, [today], **waitlist.scope_kwargs(channel_ref))[today]
    except Exception:
        logger.warning("ready_promise: today shelf unavailable for %s", skus, exc_info=True)
        return list(skus)
    out: list[str] = []
    for sku in skus:
        raw = reading.get(sku)
        if raw is None:
            continue
        breakdown = raw.get("breakdown") or {}
        pending = Decimal(str(breakdown.get("in_production") or 0)) + Decimal(str(breakdown.get("planned") or 0))
        if Decimal(str(raw.get("available") or 0)) < 1 and pending > 0:
            out.append(sku)
    return out


def _next_batches(skus: list[str], *, channel_ref: str) -> dict[str, date]:
    from shopman.shop.services import waitlist

    try:
        found = waitlist.next_batch_availability_for_skus(skus, channel_ref=channel_ref)
    except Exception:
        logger.warning("ready_promise: next batch unavailable for %s", skus, exc_info=True)
        return {}
    return {sku: batch_day for sku, (batch_day, _info) in found.items()}
