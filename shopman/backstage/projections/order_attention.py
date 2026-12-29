"""A Fila "Precisa de você" do Gestor (V4-G4, prévia v4 ``gestor-fila4.html``).

Duas leituras que o quadro de três colunas não tinha, na MESMA projeção do quadro
(``order_queue.build_two_zone_queue``), sem endpoint paralelo:

1. **O que espera um fato humano** (``card_attention``). Cada cartão diz se há algo
   que só uma pessoa pode fazer agora (aceitar, entregar, despachar, o "Pronto" da
   estação sem tela, receber o entregador, acertar o dinheiro) ou se o pedido está
   bloqueado esperando um fato de fora (o Pix cair). O resto está em andamento, e a
   Fila o resume num número. A régua lê as AÇÕES que o cartão já oferece (as mesmas
   ``operator_orders.operational_actions`` que decidem o botão): o que é botão
   primário é fato humano; nenhuma segunda régua de estado.

2. **A meta de tempo por etapa** (``stage_goal``). O pedido novo usa o prazo da
   confirmação do canal (``ChannelConfig.confirmation``); as outras etapas, a
   meta do canal em ``ChannelConfig.fulfillment.stage_goal_minutes``, que herda
   os padrões decididos pelo dono em 04/10/2026 (``config.STAGE_GOAL_DEFAULTS``:
   iniciar 5, estação 15, balcão 10, despacho 30 da chegada, entregador 45,
   acerto 15).

3. **A consciência ao lado** (``build_queue_awareness``): o que o sistema fez nos
   últimos 15 minutos (pronto automático, aceite e recusa por prazo, aviso do
   canal), com o desfazer onde a janela ainda vale, e o estado do cardápio
   (esgotados e pausas abertos em ``ShelfOutage``) e dos canais de venda
   (ligado/desligado, ``channel_switch``).

Chaves em inglês; frases em português, prontas para a tela.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import NamedTuple

from django.utils import timezone
from shopman.orderman.models import Order
from shopman.utils.formatting import format_clock

from shopman.backstage.projections import order_promise
from shopman.backstage.projections.feeds import ChannelSwitchProjection, ManagerOptionProjection
from shopman.shop.services.kitchen_eta import PrepExpectation, stage_minutes

logger = logging.getLogger(__name__)

#: O fato humano que o pedido espera, ou ``""`` quando não espera ninguém.
ATTENTION_KINDS = (
    "negotiation",   # responder a negociação do iFood antes do prazo dele
    "ifood_accept",  # o aceite não chegou ao iFood: tentar de novo antes do prazo dele
    "confirm",       # aceitar ou recusar o pedido novo
    "blocked",       # bloqueado por um fato de fora (pagamento): avança sozinho
    "start",         # iniciar o preparo (canal com ``prep_start=operator``)
    "station",       # "Pronto de X": a estação sem tela terminou no papel
    "mark_ready",    # marcar pronto à mão (sem a Cozinha para concluir)
    "handoff",       # entregar ao cliente no balcão
    "dispatch",      # despachar a entrega
    "courier_back",  # o entregador voltou com dinheiro ou maquininha
    "settle",        # acertar o dinheiro da entrega
    "promise",       # promessa em risco (WP-G08): avisar o cliente, remarcar ou cancelar
)

#: O fato de quem não espera mais nada da etapa, mas teve a promessa quebrada.
PROMISE_ATTENTION = "promise"

#: Meta padrão do pedido novo (e do bloqueado por pagamento), em minutos, quando o
#: canal não tem prazo de confirmação próprio.
CONFIRM_GOAL_MINUTES = 5

#: Qual meta do canal (``fulfillment.stage_goal_minutes``) vale para cada fato.
#: ``mark_ready`` é a mesma etapa da estação (o preparo terminar); ``blocked``
#: fora do pedido novo espera o pagamento, com a meta do pedido novo.
_GOAL_STAGE = {
    "start": "start",
    "station": "station",
    "mark_ready": "station",
    "handoff": "handoff",
    "dispatch": "dispatch",
    "courier_back": "courier_back",
    "settle": "settle",
}

#: Janela de "O sistema fez".
SYSTEM_WINDOW_MINUTES = 15


def _iso(moment) -> str:
    return moment.isoformat() if moment else ""


def _action(card, ref: str):
    return next((action for action in card.actions if action.ref == ref), None)


def stage_goal(kind: str, channel_config=None) -> int:
    """A meta, em minutos, da etapa que o fato ``kind`` espera, no canal do pedido.

    O canal manda (``fulfillment.stage_goal_minutes``, já com a cascata loja e
    padrões); sem config, valem os padrões do dono (``kitchen_eta.stage_minutes``).
    """
    stage = _GOAL_STAGE.get(kind)
    if stage is None:
        return CONFIRM_GOAL_MINUTES
    return stage_minutes(stage, channel_config)


class AcceptanceTimer(NamedTuple):
    """O timer de aceite agendado para um pedido novo (``confirmation.timeout``)."""

    expires_at_iso: str
    action: str
    #: O prazo que o timer conta, gravado na hora de agendar; 0 quando não há.
    timeout_minutes: int = 0


def acceptance_timer_goal(timer: AcceptanceTimer | None) -> tuple[int, datetime] | None:
    """A meta e o "desde" tirados do timer agendado, ou ``None`` sem timer.

    A meta é o prazo que o timer conta e o "desde" é o fim dele menos o prazo:
    o número do card chega à meta no mesmo instante em que o relógio "cancela
    sozinho em" zera. Contar da criação do pedido deixava o Pix pago aos 7 min
    nascer atrasado numa meta de 5, com o prazo recém-começado; reler a data do
    pedido na hora da leitura trocava a meta da encomenda de 60 para 5 na virada
    do dia, com o timer ainda contando 60.
    """
    if timer is None or timer.timeout_minutes <= 0 or not timer.expires_at_iso:
        return None
    try:
        expires = datetime.fromisoformat(timer.expires_at_iso)
    except ValueError:
        # O prazo do aceite gravado ficou torto: o card fica sem a meta do timer.
        logger.warning("order_attention.timer_expiry_unreadable value=%r", timer.expires_at_iso)
        return None
    return timer.timeout_minutes, expires - timedelta(minutes=timer.timeout_minutes)


def _confirmation_goal(order: Order, channel_config) -> int:
    """O prazo do pedido novo SEM timer agendado: o de aceite deste pedido ou o do marketplace."""
    goal = CONFIRM_GOAL_MINUTES
    if channel_config is None:
        return goal
    from shopman.shop.lifecycle import acceptance_timeout_minutes

    confirmation = channel_config.confirmation
    candidates = []
    if confirmation.mode in ("auto_confirm", "auto_cancel"):
        timeout = acceptance_timeout_minutes(order, channel_config, now=order.created_at)
        if timeout > 0:
            candidates.append(timeout)
    if confirmation.external_sla_minutes > 0:
        candidates.append(confirmation.external_sla_minutes)
    return min(candidates) if candidates else goal


def goal_minutes_label(minutes: int) -> str:
    """A meta da etapa como a Fila a escreve: "meta 5 min".

    Com a unidade: "meta 5" ao lado de "27 min" obrigava a completar o sentido
    (5 o quê?). A Central já escrevia "meta 10 min" da mesma grandeza.
    """
    return f"meta {minutes} min"


def attention_kind(order: Order, card, *, waits_the_queue: bool = False) -> str:
    """O fato humano que o pedido espera agora (``ATTENTION_KINDS``) ou ``""``.

    O fato da etapa vem primeiro (aceitar, iniciar, despachar). Quando a etapa
    não pede ninguém e a promessa do pedido está em risco (WP-G08), é ela o
    fato: a encomenda de amanhã que perdeu o lote não tem etapa a cumprir hoje
    e, mesmo assim, precisa de alguém agora.

    ``waits_the_queue``: o aceite do pedido novo espera a fila da fornada
    (``order_payment.WAITS_QUEUE``, #5185).
    """
    kind = _stage_attention(order, card, waits_the_queue=waits_the_queue)
    if kind:
        return kind
    promise = getattr(card, "promise", None)
    return PROMISE_ATTENTION if promise is not None and promise.state == order_promise.STATE_AT_RISK else ""


def _stage_attention(order: Order, card, *, waits_the_queue: bool = False) -> str:
    """O fato humano da ETAPA em que o pedido está, ou ``""``."""
    # Negociação aberta vence tudo: o iFood decide sozinho no prazo, inclusive em
    # pedido já entregue (o cliente reclama depois).
    if any(negotiation.can_respond for negotiation in (card.ifood_negotiations or ())):
        return "negotiation"
    # O aceite não chegou ao iFood: a cozinha trabalha e o iFood cancela no prazo
    # dele. Vence as etapas da casa, porque sem ele elas viram desperdício.
    if getattr(card, "ifood_accept_failed", False):
        return "ifood_accept"
    status = card.status
    advance = _action(card, "advance")
    advance_ready = bool(advance and advance.enabled and advance.priority == "primary")
    if status == Order.Status.NEW:
        if getattr(card, "awaits_online_payment", False):
            # Esperando o dinheiro online (Pix ou cartão que ainda não caiu): não
            # há o que fazer até ele cair, e o Gestor não o mostra como pendência,
            # nem toca (dono, 25/11/2026, DEV-2026-091). Quando o pagamento cai, o
            # pedido vira "confirm" pela primeira vez, e é ESSE o toque de pedido
            # novo. Só volta a pedir alguém quando o prazo do pagamento venceu e o
            # pedido não cancelou sozinho: aí há o "Cancelar não pago".
            return "blocked" if getattr(card, "payment_lapsed", False) else ""
        if waits_the_queue:
            # Na fila de espera, sem cobrança: o pedido espera o lote ou o gesto do
            # cliente, e não há o que fazer até a vaga se confirmar (#5185). Fica em
            # Novos com o selo da fila, sem tocar; quando o cliente confirma, a
            # cobrança nasce e ele passa a esperar o Pix como qualquer outro. A
            # promessa em risco (``attention_kind``) segue valendo: é outro fato.
            return ""
        # Qualquer outra recusa do aceite (falta de estoque, por exemplo) pede uma
        # pessoa: recusar ou resolver. O cartão já autorizado não espera mais nada
        # de fora: o aceite é que cobra.
        return "confirm"
    if status == Order.Status.ACCEPTED:
        if advance_ready and card.next_status == Order.Status.PREPARING:
            return "start"
        return "blocked" if card.payment_pending and card.advance_block_reason else ""
    if status == Order.Status.PREPARING:
        stations = card.kitchen.stations if card.kitchen else ()
        if any(station.can_mark_ready for station in stations):
            return "station"
        return "mark_ready" if advance_ready else ""
    if status == Order.Status.READY:
        if _action(card, "undo-handoff") or advance_ready:
            return "dispatch" if card.fulfillment_type == "delivery" else "handoff"
        return "blocked" if card.advance_block_reason else ("dispatch" if card.fulfillment_type == "delivery" else "handoff")
    if status in (Order.Status.DISPATCHED, Order.Status.DELIVERED):
        if _action(card, "courier-back"):
            return "courier_back"
        if card.can_settle_delivery_cash:
            return "settle"
    return ""


def card_attention(
    order: Order, card, channel_config=None, *, acceptance_timer: AcceptanceTimer | None = None,
    today=None, waits_the_queue: bool = False,
) -> dict:
    """Os campos de atenção do cartão: o fato, desde quando conta e a meta.

    ``acceptance_timer`` é o prazo de aceite já agendado para o pedido novo: com
    ele, a meta e o "desde" saem do próprio timer (``acceptance_timer_goal``).
    ``today`` é o dia da leitura do quadro (um por projeção); sem ele, o de agora.
    ``waits_the_queue``: o aceite espera a fila da fornada (``attention_kind``).
    """
    kind = attention_kind(order, card, waits_the_queue=waits_the_queue)
    if not kind:
        return {}
    if kind == "negotiation":
        from shopman.shop.services.ifood_handshake import open_deadline

        received, expires = open_deadline(order)
        goal = max(1, math.ceil((expires - received).total_seconds() / 60))
        return {
            "attention": kind,
            "attention_since_iso": _iso(received),
            "goal_minutes": goal,
            "goal_label": f"responder até {format_clock(expires)}",
        }
    if kind == "ifood_accept":
        from shopman.shop.services import ifood_accept_sync

        expires = ifood_accept_sync.deadline(order)
        if expires is not None:
            # O relógio é o do iFood: conta do ``createdAt`` deles até o prazo.
            goal = max(1, math.ceil((expires - order.created_at).total_seconds() / 60))
            return {
                "attention": kind,
                "attention_since_iso": _iso(order.created_at),
                "goal_minutes": goal,
                "goal_label": f"aceite até {format_clock(expires)}",
            }
        return {
            "attention": kind,
            "attention_since_iso": _iso(order.created_at),
            "goal_minutes": CONFIRM_GOAL_MINUTES,
            "goal_label": goal_minutes_label(CONFIRM_GOAL_MINUTES),
        }
    if kind == PROMISE_ATTENTION:
        # Conta de quando a reserva perdeu o lastro, quando há esse instante; a
        # meta é o combinado com o cliente, quando há hora combinada.
        since_iso = card.promise.since_iso or _iso(order.accepted_at or order.created_at)
        agreed = _agreed_goal(order, kind, since_iso, 0, channel_config, today=today)
        return {"attention": kind, "attention_since_iso": since_iso, **(agreed or {"goal_minutes": 0, "goal_label": ""})}
    if kind in ("confirm",) or (kind == "blocked" and order.status == Order.Status.NEW):
        goal, since = acceptance_timer_goal(acceptance_timer) or (
            _confirmation_goal(order, channel_config), order.created_at,
        )
    else:
        goal = stage_goal(kind, channel_config)
        # A encomenda só passa a pedir "Iniciar preparo" quando chega à Cozinha
        # (WP-G02): o relógio conta dali, não do aceite de dias atrás.
        released = _parse(getattr(card, "kitchen_released_at_iso", ""))
        since = {
            "blocked": order.accepted_at or order.created_at,
            "start": released or order.accepted_at or order.created_at,
            "station": order.preparing_at or order.created_at,
            "mark_ready": order.preparing_at or order.created_at,
            # A entrega promete o tempo todo, da chegada à saída ("27 min · meta 30 min").
            "dispatch": order.created_at,
            "courier_back": order.dispatched_at or order.created_at,
            "settle": order.delivered_at or order.dispatched_at or order.created_at,
        }.get(kind)
    since_iso = _iso(since)
    if kind == "handoff":
        # No balcão o relógio é o do pronto ("6 min no balcão").
        since_iso = card.ready_at_iso or _iso(order.ready_at) or _iso(order.created_at)
    agreed = _agreed_goal(order, kind, since_iso, goal, channel_config, today=today)
    if agreed is not None:
        return {"attention": kind, "attention_since_iso": since_iso, **agreed}
    return {
        "attention": kind,
        "attention_since_iso": since_iso,
        "goal_minutes": goal,
        "goal_label": "no balcão" if kind == "handoff" else goal_minutes_label(goal),
    }


#: As etapas cujo prazo, num pedido com hora combinada, é a hora combinada.
_AGREED_STAGES = ("start", "station", "mark_ready", "dispatch", "handoff", PROMISE_ATTENTION)


def _agreed_goal(order: Order, kind: str, since_iso: str, goal: int, channel_config, *, today=None) -> dict | None:
    """A meta do pedido com hora combinada: o atraso se mede contra o combinado.

    Sem isto, a retirada combinada para as 18h aceita às 10h nascia atrasada às
    10h05 ("iniciar, meta 5 min"), e a entrega das 18h ficava vermelha 30 min depois
    de chegar. A régua é a da Cozinha (``kds._build_ticket``): com hora combinada,
    o prazo é ela (``fulfillment_window.promised_at``). O "desde" continua o da
    etapa (o número diz há quanto tempo o pedido está nela); só a meta se estica
    até o prazo:

    - **iniciar**: o combinado menos o preparo (a meta da estação), para dar tempo;
    - **pronto** (estação ou à mão) e **despachar**: o próprio combinado;
    - **balcão**: a meta do balcão contada do combinado, não do pronto. Pronto
      antes da hora não é cliente atrasado.

    "Sem horário marcado" (pedido grande) tem prazo no fechamento do dia combinado.
    ``None`` quando o pedido não combinou hora: vale a meta da etapa.
    """
    if kind not in _AGREED_STAGES:
        return None
    from shopman.shop.policies.no_set_time import no_set_time_deadline
    from shopman.shop.services.fulfillment_window import promised_at

    closing = no_set_time_deadline(order)
    promised = closing or promised_at(order)
    since = _parse(since_iso)
    if promised is None or since is None:
        return None
    clock = timezone.localtime(promised)
    until = "combinado para" if closing is None else "sem horário marcado, prazo até"
    goal_label = f"{until} as {format_clock(clock)}"
    today = today or timezone.localdate()
    if clock.date() != today:
        # Outro dia diz o dia, com a mesma palavra do selo do combinado
        # ("Era para ontem · ..." ao lado de "combinado para ontem às 15h").
        goal_label = f"{until} {commitment_day_label(clock.date(), today=today)} às {format_clock(clock)}"
    if kind == "start":
        deadline = promised - timedelta(minutes=stage_goal("station", channel_config))
    elif kind == "handoff":
        deadline = max(since, promised) + timedelta(minutes=goal)
    else:
        deadline = promised
    minutes = max(1, math.ceil((deadline - since).total_seconds() / 60))
    return {
        "goal_minutes": minutes,
        "goal_label": "no balcão" if kind == "handoff" else goal_label,
    }


def commitment_day_label(day, *, today=None) -> str:
    """O dia do combinado como o operador fala: "hoje", "amanhã", "ontem" ou "qua, 18/11".

    Uma régua só para o selo do card (``order_queue._schedule``) e para a meta da
    Fila: duas leituras do mesmo pedido não podem discordar sobre o dia. ``today``
    é o dia da leitura de quem chama (um por projeção); sem ele, o de agora.
    """
    from django.utils import formats

    today = today or timezone.localdate()
    if day == today:
        return "hoje"
    if day == today + timedelta(days=1):
        return "amanhã"
    if day == today - timedelta(days=1):
        return "ontem"
    return f"{formats.date_format(day, 'D')}, {formats.date_format(day, 'd/m')}"


# ── A consciência ao lado da Fila ────────────────────────────────────────


@dataclass(frozen=True)
class SystemActionProjection:
    """Uma linha de "O sistema fez": o que mudou sozinho e por quê."""

    order_ref: str
    #: "Pronto" · "Aceito" · "Cancelado" · "Entregue"…
    verb: str
    #: "Cozinha concluiu" · "prazo de confirmação" · "iFood avisou"…
    reason: str
    at_iso: str
    #: "21:52"
    at_display: str
    #: ``undo-ready`` enquanto a janela do pronto automático vale (a ação mora no cartão).
    undo_action: str = ""
    undo_until_iso: str = ""


@dataclass(frozen=True)
class MenuOutageProjection:
    """Um produto que não dá para comprar agora (esgotado ou pausado)."""

    sku: str
    name: str
    #: "sold_out" · "paused"
    reason: str
    #: "Bichon au Citron esgotado"
    line: str
    #: "fora da Loja online e do iFood desde 21:40"
    detail: str


@dataclass(frozen=True)
class MenuChannelProjection:
    """Um canal de venda: recebe pedido agora?"""

    ref: str
    name: str
    active: bool
    #: "iFood ligado" · "Loja online desligada até 18:00"
    line: str
    focus_path: str
    #: O interruptor da linha (G09): o MESMO de Canais, que abre o
    #: ``ChannelSwitchDialog`` com período, motivo e a aprovação do gerente.
    switch: ChannelSwitchProjection | None = None


@dataclass(frozen=True)
class QueueAwarenessProjection:
    system_actions: tuple[SystemActionProjection, ...] = ()
    system_window_minutes: int = SYSTEM_WINDOW_MINUTES
    menu_outages: tuple[MenuOutageProjection, ...] = ()
    #: Quantos esgotados/pausas existem além dos listados.
    menu_outages_more: int = 0
    menu_channels: tuple[MenuChannelProjection, ...] = ()
    #: Quem gerencia o catálogo abre os canais a partir da linha.
    can_open_channels: bool = False
    #: De onde vem o "próximo pronto em ~N min" (a mediana real ou a meta).
    kitchen_eta_basis: str = ""
    #: Quem autoriza ligar/desligar um canal (a lista de Canais) e quem opera.
    managers: tuple[ManagerOptionProjection, ...] = ()
    viewer_name: str = ""


_VERBS = {
    Order.Status.ACCEPTED: "Aceito",
    Order.Status.PREPARING: "Em preparo",
    Order.Status.READY: "Pronto",
    Order.Status.DISPATCHED: "Saiu",
    Order.Status.DELIVERED: "Entregue",
    Order.Status.COMPLETED: "Concluído",
    Order.Status.CANCELLED: "Cancelado",
    Order.Status.RETURNED: "Devolvido",
}

MAX_SYSTEM_ACTIONS = 6
MAX_MENU_OUTAGES = 5


def _clock(moment) -> str:
    return format_clock(moment) if moment else ""


def _parse(value) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        # Carimbo gravado por nós e torto: conta como ausente.
        logger.warning("order_attention.timestamp_unreadable value=%r", value)
        return None
    return parsed if timezone.is_aware(parsed) else timezone.make_aware(parsed)


def _channel_names() -> dict[str, str]:
    from shopman.shop.models import Channel

    return {ref: name or ref for ref, name in Channel.objects.values_list("ref", "name")}


def _system_reason(event, order: Order, channel_names: dict[str, str]) -> str:
    """Por que o sistema fez, ou ``""`` quando quem fez foi uma pessoa."""
    actor = str(event.actor or "")
    payload = event.payload if isinstance(event.payload, dict) else {}
    new_status = payload.get("new_status", "")
    if actor == "confirmation.timeout":
        return "prazo de confirmação"
    if actor.startswith("auto_reject"):
        return "item indisponível"
    if actor == "fulfillment.sync":
        return f"{channel_names.get(order.channel_ref, order.channel_ref)} avisou"
    if new_status == Order.Status.READY:
        from shopman.shop.services import order_undo

        at = _parse(order_undo.auto_ready_record(order).get("at"))
        if at is not None and abs((event.created_at - at).total_seconds()) <= 10:
            return "Cozinha concluiu"
    return ""


def system_actions(*, now: datetime, channel_names: dict[str, str]) -> tuple[SystemActionProjection, ...]:
    """O que o sistema fez sozinho nos últimos minutos, o mais recente primeiro."""
    from shopman.orderman.models import OrderEvent

    from shopman.shop.services import order_undo
    from shopman.shop.services.pos_sales_mode import is_pos_counter_order

    since = now - timedelta(minutes=SYSTEM_WINDOW_MINUTES)
    rows: list[SystemActionProjection] = []
    events = (
        OrderEvent.objects.filter(type="status_changed", created_at__gte=since)
        .select_related("order")
        .order_by("-created_at", "-pk")[:200]
    )
    for event in events:
        order = event.order
        if is_pos_counter_order(order):
            continue
        reason = _system_reason(event, order, channel_names)
        if not reason:
            continue
        new_status = (event.payload or {}).get("new_status", "")
        undo_action, undo_until = "", ""
        if reason == "Cozinha concluiu":
            hold = order_undo.ready_hold(order, now=now)
            if hold and not order_undo.pending_handoff(order):
                undo_action, undo_until = "undo-ready", str(hold.get("undo_until") or "")
        rows.append(SystemActionProjection(
            order_ref=order.ref,
            verb=_VERBS.get(new_status, new_status),
            reason=reason,
            at_iso=event.created_at.isoformat(),
            at_display=_clock(event.created_at),
            undo_action=undo_action,
            undo_until_iso=undo_until,
        ))
        if len(rows) >= MAX_SYSTEM_ACTIONS:
            break
    return tuple(rows)


def _join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} e {names[-1]}"


def menu_outages(*, channel_names: dict[str, str]) -> tuple[tuple[MenuOutageProjection, ...], int]:
    """Os esgotados e pausas abertos, um por produto, o mais recente primeiro."""
    from shopman.offerman.models import Product

    from shopman.backstage.models import OutageReason, ShelfOutage

    open_rows = list(ShelfOutage.objects.filter(ended_at__isnull=True).order_by("-started_at"))
    by_sku: dict[str, list] = {}
    for row in open_rows:
        by_sku.setdefault(row.sku, []).append(row)
    names = dict(Product.objects.filter(sku__in=list(by_sku)).values_list("sku", "name"))
    # Só o que está no cardápio: a falta de um insumo (TOMATE, LEVAIN) não é item
    # "fora do ar", e contá-la fazia o "+N" passar do tamanho do catálogo (GES-08).
    by_sku = {sku: rows for sku, rows in by_sku.items() if sku in names}
    items = []
    for sku, rows in list(by_sku.items())[:MAX_MENU_OUTAGES]:
        paused = any(row.reason == OutageReason.PAUSED for row in rows)
        name = names.get(sku) or sku
        channels = [channel_names.get(row.channel_ref, row.channel_ref) for row in rows]
        started = min(row.started_at for row in rows)
        items.append(MenuOutageProjection(
            sku=sku,
            name=name,
            reason="paused" if paused else "sold_out",
            line=f"{name} {'pausado' if paused else 'esgotado'}",
            detail=f"fora de {_join(channels)} desde {_clock(started)}",
        ))
    return tuple(items), max(0, len(by_sku) - MAX_MENU_OUTAGES)


def menu_channels(*, now: datetime, user=None) -> tuple[MenuChannelProjection, ...]:
    """Os canais de venda com interruptor: ligados ou desligados agora, com o gesto."""
    from shopman.backstage.projections.feeds import _build_switch, switch_authority
    from shopman.shop.models import Channel
    from shopman.shop.services import business_calendar
    from shopman.shop.services import channel_switch as switches

    authorized, is_manager = switch_authority(user)
    state = business_calendar.current_business_state(now=now)
    rows = []
    for channel in Channel.objects.filter(commerce_policy=Channel.CommercePolicy.ORDER).order_by("display_order", "name"):
        if not switches.is_switchable(channel):
            continue
        name = channel.name or channel.ref
        active = switches.effective_active(channel, now=now)
        rows.append(MenuChannelProjection(
            ref=channel.ref,
            name=name,
            active=active,
            line=f"{name} {'recebendo pedidos' if active else 'sem receber pedidos'}",
            focus_path=f"/feeds?focus={channel.ref}",
            switch=_build_switch(channel, user=user, authorized=authorized, is_manager=is_manager, state=state, now=now),
        ))
    return tuple(rows)


def build_queue_awareness(*, user=None, now: datetime | None = None, expectation: PrepExpectation | None = None) -> QueueAwarenessProjection:
    now = now or timezone.now()
    names = _channel_names()
    try:
        outages, more = menu_outages(channel_names=names)
    except Exception:
        # Ausência de resposta não é resposta: sem a leitura, a seção some.
        logger.warning("order_attention.menu_outages_failed", exc_info=True)
        outages, more = (), 0
    try:
        channels = menu_channels(now=now, user=user)
    except Exception:
        logger.warning("order_attention.menu_channels_failed", exc_info=True)
        channels = ()
    from shopman.backstage.projections.feeds import switch_managers

    managers, viewer = switch_managers(user)
    return QueueAwarenessProjection(
        system_actions=system_actions(now=now, channel_names=names),
        menu_outages=outages,
        menu_outages_more=more,
        menu_channels=channels,
        can_open_channels=bool(user is not None and user.has_perm("shop.manage_catalog")),
        kitchen_eta_basis=expectation.basis if expectation is not None else "",
        managers=managers,
        viewer_name=viewer,
    )


__all__ = [
    "ATTENTION_KINDS",
    "CONFIRM_GOAL_MINUTES",
    "SYSTEM_WINDOW_MINUTES",
    "MenuChannelProjection",
    "MenuOutageProjection",
    "QueueAwarenessProjection",
    "SystemActionProjection",
    "acceptance_timer_goal",
    "attention_kind",
    "build_queue_awareness",
    "card_attention",
    "stage_goal",
]
