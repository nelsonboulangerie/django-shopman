"""KDSBoardProjection — read models for the Kitchen Display System (Fase 4).

Translates KDS instances and the tickets of the preparation stations into immutable
projections. A Saída não tem quadro aqui (SUITE-UX §15 e §16: a Saída é uma só, no
Gestor); deste módulo ela só leva as estações de cada pedido
(``kitchen_station_chips``), que o cartão do Gestor mostra.

O quadro é sempre o de HOJE: a prévia de outra data foi para a Produção/Encomendas
(SUITE-UX §9, "quem executa o hoje não planeja").

Never imports from ``shopman.backstage.views.*``.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.db.models import Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone
from shopman.orderman.models import Order
from shopman.utils.formatting import format_clock, format_local

from shopman.shop.services import operator_orders, order_undo
from shopman.shop.services.fulfillment_window import promised_at, window_label
from shopman.shop.services.order_helpers import get_commitment_date, get_fulfillment_type, json_quantity
from shopman.shop.services.pos import display_tab_ref, is_numeric_tab_ref

from .order_queue import (
    _DEFAULT_CHANNEL_ICON,
    CHANNEL_ICONS,
    _test_order_label,
)

logger = logging.getLogger(__name__)

ACTIVE_TICKET_STATUSES = ("pending", "in_progress")
RECENT_DONE_WINDOW = timedelta(minutes=30)
RECENT_DONE_LIMIT = 12
#: O Histórico de hoje mostra no máximo isto (os mais recentes); a busca pelo
#: código alcança o resto do dia.
HISTORY_LIMIT = 100


# ── Projections ────────────────────────────────────────────────────────


@dataclass(frozen=True)
class KDSItemProjection:
    """A single item within a KDS ticket."""

    sku: str
    name: str
    qty: int | str
    notes: str
    stock_warning: str  # "" = no warning
    # A identidade da linha da venda: é por ela que o quadro sabe que o item
    # cancelado VOLTOU (outra quantidade, outra observação) em vez de ter saído.
    line_id: str = ""


@dataclass(frozen=True)
class KDSChangeProjection:
    """Uma mudança no que já estava na cozinha, ainda sem Visto da estação.

    Decisão do dono (10/10/2026): o PDV ajusta sozinho o que já foi enviado, e a
    cozinha recebe cada mudança "com alarde, a cada mudança. Jamais
    silenciosamente!". O card mostra a mudança até alguém da estação dar Visto.

    ``kind``: ``cancelled`` (o item saiu: não preparar) · ``qty`` (a quantidade
    mudou) · ``note`` (a observação do item, ou a nota do pedido, mudou) ·
    ``resent`` (o item foi enviado de novo, igual) · ``moved`` (o pedido mudou de nome: a comanda foi paga e virou
    pedido, foi transferida ou renomeada).
    """

    kind: str
    text: str


@dataclass(frozen=True)
class KDSTicketProjection:
    """A KDS ticket card (prep/picking station)."""

    pk: int
    order_ref: str
    channel_icon: str
    customer_name: str
    fulfillment_icon: str
    created_at_display: str
    elapsed_seconds: int
    target_seconds: int  # target SLA in seconds (for K12 timer context)
    timer_class: str  # "timer-ok", "timer-warning", "timer-late"
    items: tuple[KDSItemProjection, ...]
    status: str
    # Comanda disparada antes do pagamento muda de dono quando o Order nasce:
    # o pedido vira a referência principal; a comanda permanece riscada apenas
    # para conferência visual e para deixar claro que já foi liberada.
    previous_tab_ref: str = ""
    status_label: str = ""
    is_cancelled: bool = False
    cancelled_at_display: str = ""
    completed_at_display: str = ""
    # Order-level notes shown to the kitchen: the operator's kitchen note (from the
    # gestor) and the customer's checkout note (order_notes). Empty when absent.
    kitchen_note: str = ""
    customer_note: str = ""
    # Venda de balcão: "Consumir aqui" ou "Para levar" (#3193), o que o PDV marcou
    # na comanda. É a linha de cima do card no lugar de "Retirada": a cozinha sabe
    # se monta no prato ou embala. Vazio fora do balcão, ou se o balcão não disse.
    service_label: str = ""
    # Pedido de teste da homologação do iFood NÃO vira ticket (``kds.dispatch``
    # o suprime). O crachá existe para o que já está no painel: ticket criado
    # antes desta trava, ou disparado por outro caminho. Vazio no pedido de
    # verdade — quem vê o crachá sabe que aquilo não se produz.
    test_order_label: str = ""
    # A gêmea do gate no card da estação (prévia v4, cozinha-estacao4.html, K11):
    # quando o servidor vai recusar o Pronto (pedido sem confirmação, pagamento
    # digital ainda não capturado), o card diz ANTES do toque. Era um toast 5 s
    # depois de tocar, quando a janela de "Desfazer" fechava e o POST voltava
    # recusado. Iniciar continua livre ("pode adiantar"). "" quando libera.
    finish_block_label: str = ""
    finish_block_reason: str = ""
    # Volumes do pedido (sacolas, caixas), declarados por quem embalou: aqui na
    # estação, no posto Saída ou no Gestor (``Order.data["volumes"]``, 0 = não
    # declarado). ``volumes_order_ref`` é o ``Order.ref`` de verdade para o POST
    # ``orders/<ref>/volumes/`` e ``volumes_revision`` a base da intenção; os dois
    # vazios quando o ticket ainda é de comanda (sem pedido) ou é prévia agendada,
    # e aí o gesto não aparece.
    volumes: int = 0
    volumes_order_ref: str = ""
    volumes_revision: str = ""
    # Quem iniciou este ticket e a que horas ("Rafael", "21:56"), de
    # ``Order.data["kds_started"]``: o nome de chamada do operador (o primeiro nome
    # da conta), nunca o login. Vazio antes do início e no ticket de comanda.
    started_by: str = ""
    started_at_display: str = ""
    # Encomenda (pedido com data combinada, feito antes do dia): o card diz
    # "Encomenda · <cliente>" (prévia v4, nota 6). Venda do dia não mostra cliente,
    # canal nem telefone: o código chama o pedido.
    is_preorder: bool = False
    # Hora combinada com o cliente, quando o pedido tem uma, na régua da janela
    # (``fulfillment_window``): "retira a partir das 17h" / "entrega das 14:00 às
    # 14:30" / "entrega às 17:30" (iFood agendado). Vazio sem hora combinada.
    due_time_display: str = ""
    # A mesma hora, curta, para o relógio do card: "17h" / "14h30". Com ela o
    # relógio diz "para 17h" em vez do tempo desde que o ticket nasceu: a
    # encomenda chega à cozinha às 00:05 e contar dali era acusar atraso de horas
    # num pedido que ainda está no prazo (P2-16).
    due_clock_display: str = ""
    # Segundos até a hora combinada (negativo quando passou), no instante da
    # projeção; ``None`` sem hora combinada. É a chave da fila: a cozinha trabalha
    # pelo que vence antes.
    due_in_seconds: int | None = None
    # Alguém da estação já deu "Visto" neste ticket (ou já o iniciou): o aviso de
    # pedido novo para em todas as telas da estação juntas (K20, registrado no
    # servidor por estação). No cancelado, é o "Visto" DEPOIS do cancelamento.
    seen: bool = False
    # As mudanças neste pedido que a estação ainda não viu (``KDSChangeProjection``),
    # e os tickets cancelados que elas resumem: o Visto do card dá baixa neles
    # (``kds/tickets/<pk>/changes/seen/``) e só então o Pronto destrava.
    changes: tuple[KDSChangeProjection, ...] = ()
    change_ticket_pks: tuple[int, ...] = ()
    # Quando o PEDIDO entrou ("05:43") e há quantos segundos, que não é o mesmo que
    # o ticket: o pedido sem estação espera no Gestor até alguém tocar "Iniciar
    # preparo", e o card dizia "1m · Novo" a um cliente que já esperava 33 min
    # (beta 05/11, KDS-04). O relógio e a régua do alvo seguem no tempo de cozinha;
    # isto é o contexto. Vazio/``None`` sem origem.
    order_created_at_display: str = ""
    order_elapsed_seconds: int | None = None


@dataclass(frozen=True)
class KDSExitStationChipProjection:
    """Uma estação do pedido, vista da Saída: em que pé ela está com ele.

    A estação de tela dá baixa sozinha — o chip só mostra o estado. A estação
    SEM tela (tem impressora, ``KDSInstance.print_terminal``) recebeu o pedido
    em papel, e quem dá a baixa dela é a Saída: o chip diz quando o papel saiu
    e oferece "Pronto" (decisão do dono, 26/09/2026).
    """

    station_ref: str
    station_name: str
    #: A estação recebe o pedido impresso (não tem tela).
    prints: bool
    #: "pending" · "in_progress" · "done" — o MENOS avançado dos tickets da
    #: estação neste pedido: ela só está pronta quando todos estão.
    state: str
    #: "na fila" · "em preparo" · "pronto"
    state_label: str
    #: Só na estação sem tela, com ticket aberto: "impresso às 10:42" ·
    #: "na fila da impressora" · "não imprimiu" · "não se sabe se imprimiu".
    #: Vazio quando não há papel.
    paper_label: str = ""
    #: True quando o papel não saiu (falhou, expirou) ou não se sabe se saiu:
    #: a Saída avisa a estação.
    paper_failed: bool = False
    #: True quando o agente pegou o papel e caiu antes de responder: pode ter
    #: saído. A Saída pede para conferir na bancada.
    paper_uncertain: bool = False
    #: Itens desta estação retirados do pedido depois do disparo (o papel
    #: CANCELADO saiu na bancada). Zero quando não há.
    cancelled_items: int = 0
    #: A Saída pode dar "Pronto" por esta estação agora.
    can_mark_ready: bool = False
    #: O papel desta estação pode ser mandado de novo (estação sem tela, ticket
    #: aberto): o "Reimprimir" de quando o papel não saiu ou não se sabe.
    can_reprint: bool = False
    #: Estação pronta num pedido que ainda está na casa: o ticket que o Gestor
    #: devolve à cozinha ("Voltar para Lanches", ``kds/tickets/<pk>/recall/``).
    #: ``None`` quando não há o que devolver.
    recall_ticket_pk: int | None = None
    #: O que foi para esta estação ("2x Croissant"), dos tickets vivos: é como o
    #: Gestor confere se cada item chegou onde devia (dono, 07/10/2026).
    items: tuple[str, ...] = ()


@dataclass(frozen=True)
class KDSInstanceSummaryProjection:
    """A KDS instance in the index (station selector)."""

    ref: str
    name: str
    type: str
    type_display: str
    # ATIVOS: pendentes MAIS em preparo. O campo já se chamava `pending_count` e
    # sempre foi preenchido com o total do board — "6 na fila" mandava o cozinheiro
    # para a estação onde cinco daqueles seis já tinham dono. É a mesma grandeza que
    # o board mostra, e agora com o mesmo nome (um nome por conceito).
    active_count: int


@dataclass(frozen=True)
class KDSBoardProjection:
    """Top-level read model for a KDS display."""

    instance_ref: str
    instance_name: str
    instance_type: str
    tickets: tuple[KDSTicketProjection, ...]
    counts: dict[str, int]  # "pending", "in_progress", "total"
    cancelled_tickets: tuple[KDSTicketProjection, ...] = ()
    recent_done: tuple[KDSTicketProjection, ...] = ()  # para recall (desfazer o Pronto)
    # Como a estação provisionada se mostra (prévia v4, nota 1: "densidade e som
    # saem do botão: vêm da estação provisionada"). É da BANCADA, não do toque de
    # quem passa: o cadastro guarda (``KDSInstance.sound_enabled`` e
    # ``KDSInstance.config["density"]``) e todas as telas da estação seguem.
    density: str = "cozy"
    sound_enabled: bool = True
    # O relógio do card anda na tela (#5263): ``generated_at`` é o instante desta
    # leitura, a âncora do relógio do kit (``useNowTick``). A tela soma ao tempo do
    # card e tira do prazo o que passou desde ela, e recalcula a cor pela meta da
    # estação (``target_seconds``), sem esperar outra leitura.
    generated_at: str = ""
    # Daqui a quantos segundos o quadro muda sem evento: o Pronto passa da janela
    # de desfazer (``RECENT_DONE_WINDOW``) e sai, ou o dia vira (a encomenda vira
    # trabalho, o cancelado de ontem sai). A tela relê nesse instante.
    next_turn_in_seconds: int | None = None


@dataclass(frozen=True)
class KDSHistoryEntryProjection:
    """Um pedido que passou pela estação hoje e já saiu do quadro (Histórico de hoje).

    Decisão do dono (13/10/2026): só o turno de hoje e só desta estação; o que
    já saiu da cozinha só se VÊ (refazer nasce no PDV ou no Gestor). ``steps``
    é a trilha pronta, na ordem: "recebido 21:40", "iniciado 21:42 Rafael",
    "Pronto 21:51 Rafael (tela)" ou "Cancelado 21:45", "ciente 21:47 Ana".
    ``undone`` são os Prontos desfeitos ("Pronto 21:51 → desfeito 21:58 Ana").
    """

    #: O card do ticket, para o detalhe em só leitura.
    ticket: KDSTicketProjection
    #: "done" · "cancelled"
    state: str
    #: Os itens numa linha ("2x Croissant, 1x Café coado").
    items_summary: str
    steps: tuple[str, ...]
    undone: tuple[str, ...] = ()
    #: Do início (ou da chegada, sem início) ao Pronto: "9 min". Vazio no cancelado.
    prep_display: str = ""
    #: Reabrir devolve o ticket à fila (a mesma régua do servidor, ``recall_block_reason``).
    can_reopen: bool = False
    #: Por que não reabre, quando o Pronto já não volta ("Pedido despachado: ...").
    reopen_block_reason: str = ""


@dataclass(frozen=True)
class KDSHistoryProjection:
    """O Histórico de hoje de uma estação (``GET kds/<ref>/history/``).

    Fora do quadro de propósito: o quadro vai a cada push e a cada 15 s, e o
    histórico só quando alguém abre. ``total`` conta o dia inteiro (com a busca);
    ``entries`` traz no máximo ``HISTORY_LIMIT``, os mais recentes primeiro.
    """

    instance_ref: str
    instance_name: str
    entries: tuple[KDSHistoryEntryProjection, ...]
    total: int
    query: str = ""


@dataclass(frozen=True)
class KDSCustomerOrderProjection:
    """Privacy-safe order status for a customer-facing ready board."""

    ref: str
    status: str
    status_label: str
    updated_at_display: str


@dataclass(frozen=True)
class KDSCustomerStatusProjection:
    """Customer-facing KDS status split by preparation and pickup readiness."""

    preparing: tuple[KDSCustomerOrderProjection, ...]
    ready: tuple[KDSCustomerOrderProjection, ...]
    updated_at_display: str


# ── Builders ───────────────────────────────────────────────────────────


def build_kds_index() -> tuple[KDSInstanceSummaryProjection, ...]:
    """Build the KDS instance selector (index page)."""
    from shopman.backstage.models import KDSInstance

    instances = KDSInstance.objects.filter(is_active=True).order_by("name")
    result: list[KDSInstanceSummaryProjection] = []

    for inst in instances:
        if inst.type == "expedition":
            # A Saída mora no Gestor (SUITE-UX §15): a lista só a aponta, com
            # quantos pedidos estão prontos para sair hoje.
            count = sum(
                1
                for order in Order.objects.filter(status=Order.Status.READY)
                if _due_today(order, today=timezone.localdate())
            )
        else:
            # A mesma conta do board de hoje: encomenda futura não é trabalho do turno.
            count = int(build_kds_board(inst.ref).counts.get("total", 0))

        result.append(
            KDSInstanceSummaryProjection(
                ref=inst.ref,
                name=inst.name,
                type=inst.type,
                type_display=inst.get_type_display(),
                active_count=count,
            )
        )

    return tuple(result)


def build_kds_board(instance_ref: str) -> KDSBoardProjection:
    """Build the KDS board projection for a preparation station, today."""
    from shopman.backstage.models import KDSInstance, KDSTicket
    from shopman.backstage.services.exceptions import KDSInstanceNotFound

    instance = KDSInstance.objects.filter(ref=instance_ref, is_active=True).first()
    if instance is None:
        raise KDSInstanceNotFound(f"Estação de KDS não encontrada: {instance_ref}.")
    if instance.type == "expedition":
        # A Saída é uma só, no Gestor (SUITE-UX §15 e §16): a Cozinha não tem
        # quadro para ela. A lista de estações já leva quem a escolhe para lá.
        raise KDSInstanceNotFound("A Saída fica no Gestor.")

    today = timezone.localdate()
    active_all = list(
        KDSTicket.objects.filter(
            kds_instance=instance,
            status__in=ACTIVE_TICKET_STATUSES,
        )
        .order_by("created_at")
    )
    active_session_keys = {ticket.session_key for ticket in active_all if ticket.session_key}
    now = timezone.now()
    # O cancelado fica no quadro até alguém da estação dar ciência. Antes ele
    # sumia sozinho depois de 10 minutos, e a cozinha que não olhou a tela nesse
    # intervalo nunca sabia que o pedido tinha caído (decisão do dono, 10/10/2026:
    # jamais em silêncio). O limite é o turno: cancelado de outro dia não volta.
    start_of_today = timezone.make_aware(datetime.combine(today, time.min))
    cancelled_all = list(
        KDSTicket.objects.filter(
            kds_instance=instance,
            status="cancelled",
            acknowledged_at__isnull=True,
        )
        .filter(
            Q(cancelled_at__gte=start_of_today)
            | Q(session_key__in=active_session_keys)
        )
        .order_by("-cancelled_at", "-created_at")
    )
    done_all = list(
        KDSTicket.objects.filter(
            kds_instance=instance,
            status="done",
            completed_at__gte=now - RECENT_DONE_WINDOW,
        )
        .order_by("-completed_at")[:RECENT_DONE_LIMIT]
    )

    all_rows = [*active_all, *cancelled_all, *done_all]
    # A origem de todos os tickets em duas consultas, e o estoque da separação numa
    # rodada só: o quadro custa o mesmo com 3 ou 30 cards na fila do pico.
    by_session = _resolve_ticket_sources(all_rows)
    sources = {ticket.pk: by_session.get(ticket.session_key) for ticket in all_rows}
    # Ticket de encomenda disparado antes da data não é trabalho do turno: ele
    # aparece (e toca) no dia combinado.
    active = [ticket for ticket in active_all if _due_today(sources[ticket.pk], today=today)]
    cancelled = [ticket for ticket in cancelled_all if _due_today(sources[ticket.pk], today=today)]
    from shopman.shop.services import kds as kds_core

    # A lista de concluídos existe só para o "desfazer o Pronto": ticket de
    # pedido que já saiu da cozinha (despachado, concluído, cancelado) não entra,
    # porque o servidor recusaria o desfazer (``recall_block_reason``).
    done = [
        ticket for ticket in done_all
        if _due_today(sources[ticket.pk], today=today)
        and not kds_core.recall_block_reason(sources[ticket.pk])
    ]

    names = _operator_names(active, sources)
    absorbed, changes_by_pk = _changes_on_live_tickets(active, cancelled)
    stock = (
        _stock_snapshot(item.get("sku") for t in (*active, *cancelled, *done) for item in (t.items or []))
        if instance.type == "picking"
        else None
    )
    tickets = tuple(
        _build_ticket(
            t, instance, source=sources[t.pk], names=names, changes=changes_by_pk.get(t.pk), stock=stock,
        )
        for t in active
    )
    # O cancelado que não tem card vivo da mesma venda nesta estação (o pedido
    # inteiro caiu, a comanda foi liberada) vira card próprio na grade.
    cancelled_tickets = tuple(
        _build_ticket(t, instance, source=sources[t.pk], stock=stock) for t in cancelled if t.pk not in absorbed
    )
    recent_done = tuple(_build_ticket(t, instance, source=sources[t.pk], stock=stock) for t in done)
    pending = sum(1 for t in tickets if t.status == "pending")
    in_progress = sum(1 for t in tickets if t.status == "in_progress")
    turns = [
        timezone.make_aware(datetime.combine(today + timedelta(days=1), time.min)),
        *(t.completed_at + RECENT_DONE_WINDOW for t in done if t.completed_at),
    ]

    return KDSBoardProjection(
        instance_ref=instance.ref,
        instance_name=instance.name,
        instance_type=instance.type,
        tickets=tickets,
        counts={
            "pending": pending,
            "in_progress": in_progress,
            "total": len(tickets),
            "cancelled_recent": len(cancelled_tickets),
            "done_recent": len(recent_done),
        },
        cancelled_tickets=cancelled_tickets,
        recent_done=recent_done,
        density=station_density(instance),
        sound_enabled=bool(instance.sound_enabled),
        generated_at=timezone.localtime(now).isoformat(timespec="milliseconds"),
        # Um segundo depois da virada: a leitura já cai do outro lado dela.
        next_turn_in_seconds=int((min(turns) - now).total_seconds()) + 1,
    )


#: As densidades da grade que a estação pode guardar (``KDSInstance.config["density"]``).
STATION_DENSITIES = ("compact", "cozy", "roomy")


def station_density(instance) -> str:
    """A densidade guardada no cadastro da estação; a padrão quando não há."""
    value = str((instance.config or {}).get("density") or "")
    return value if value in STATION_DENSITIES else "cozy"


#: Por onde o Pronto veio, na voz da trilha ("Pronto 21:51 Rafael (tela)").
_COMPLETED_VIA_LABELS = {
    "station": "tela",
    "exit": "Saída",
    "pos": "PDV",
    "scanner": "leitor",
    "order_advanced": "Gestor",
}


def build_kds_history(instance_ref: str, *, query: str = "", limit: int = HISTORY_LIMIT) -> KDSHistoryProjection:
    """O Histórico de hoje da estação: concluídos e cancelados desde 0h (hora da loja).

    A régua do dia é a mesma do cancelado no quadro (``start_of_today``). A busca
    olha o código do pedido, a comanda anterior e o nome do cliente.
    """
    from shopman.backstage.models import KDSInstance, KDSTicket
    from shopman.backstage.services.exceptions import KDSInstanceNotFound

    instance = KDSInstance.objects.filter(ref=instance_ref, is_active=True).first()
    if instance is None or instance.type == "expedition":
        raise KDSInstanceNotFound(f"Estação de KDS não encontrada: {instance_ref}.")

    today = timezone.localdate()
    start_of_today = timezone.make_aware(datetime.combine(today, time.min))
    rows = list(
        KDSTicket.objects.filter(kds_instance=instance).filter(
            Q(status="done", completed_at__gte=start_of_today)
            | Q(status="cancelled", cancelled_at__gte=start_of_today)
        )
    )
    rows.sort(key=lambda t: (t.completed_at or t.cancelled_at or t.created_at, t.pk), reverse=True)
    sources = _resolve_ticket_sources(rows)

    needle = " ".join(str(query or "").split()).lower()
    matched: list[tuple] = []
    for ticket in rows:
        source = sources.get(ticket.session_key)
        if needle and needle not in _history_haystack(ticket, source):
            continue
        matched.append((ticket, source))
    shown = matched[: max(0, int(limit))]

    logins: set[str] = set()
    for ticket, _source in shown:
        logins.update((ticket.completed_by, ticket.acknowledged_by))
        for record in ticket.reopenings or []:
            if isinstance(record, dict):
                logins.update((str(record.get("completed_by") or ""), str(record.get("undone_by") or "")))
    names = {**_first_names(logins), **_operator_names([t for t, _ in shown], {t.pk: s for t, s in shown})}

    return KDSHistoryProjection(
        instance_ref=instance.ref,
        instance_name=instance.name,
        entries=tuple(
            _history_entry(ticket, instance, source=source, names=names, today=today)
            for ticket, source in shown
        ),
        total=len(matched),
        query=needle,
    )


def _history_haystack(ticket, source) -> str:
    """O que a busca do histórico olha: o código, a comanda anterior e o cliente."""
    source_data = (getattr(source, "data", None) or {}) if source is not None else {}
    order_ref, previous = _ticket_order_refs(ticket, source)
    customer = str((source_data.get("customer") or {}).get("name") or "")
    return " ".join((order_ref, previous, customer)).lower()


def _history_entry(ticket, instance, *, source, names, today) -> KDSHistoryEntryProjection:
    from shopman.shop.services import kds as kds_core

    card = _build_ticket(ticket, instance, source=source, names=names)
    steps = [f"recebido {_format_time(ticket.created_at)}"]
    if card.started_at_display:
        steps.append(_join("iniciado", card.started_at_display, card.started_by))
    undone = tuple(
        _join(
            "Pronto",
            _format_iso_time(record.get("completed_at")),
            _who(record.get("completed_by"), names),
            _via(record.get("completed_via")),
        )
        + " → "
        + _join("desfeito", _format_iso_time(record.get("undone_at")), _who(record.get("undone_by"), names))
        for record in (ticket.reopenings or [])
        if isinstance(record, dict)
    )
    prep_display = ""
    can_reopen = False
    reopen_block_reason = ""
    if ticket.status == "done":
        steps.append(
            _join(
                "Pronto",
                _format_time(ticket.completed_at),
                _who(ticket.completed_by, names),
                _via(ticket.completed_via),
            )
        )
        if ticket.completed_at is not None:
            began = _started_at(ticket, source) or ticket.created_at
            prep_display = _duration_display((ticket.completed_at - began).total_seconds())
        if kds_core.recall_block_reason(source):
            reopen_block_reason = (
                f"Pedido {source.get_status_display().lower()}: não volta à cozinha. "
                "Para refazer, peça pelo PDV ou pelo Gestor."
            )
        elif _due_today(source, today=today):
            can_reopen = True
    else:
        steps.append(_join("Cancelado", _format_time(ticket.cancelled_at)))
        if ticket.acknowledged_at is not None:
            steps.append(_join("ciente", _format_time(ticket.acknowledged_at), _who(ticket.acknowledged_by, names)))
    return KDSHistoryEntryProjection(
        ticket=card,
        state=ticket.status,
        # O histórico é da Cozinha e fala como o card dela ("2× Croque"), não como o
        # resumo do Gestor ("2x"): duas grafias na mesma tela (beta 05/11, KDS-18).
        items_summary=", ".join(_station_items([ticket], times="×")),
        steps=tuple(steps),
        undone=undone,
        prep_display=prep_display,
        can_reopen=can_reopen,
        reopen_block_reason=reopen_block_reason,
    )


def _join(*parts) -> str:
    return " ".join(str(part) for part in parts if part)


def _who(login, names: dict[str, str]) -> str:
    """O nome de chamada de quem agiu. O ator do sistema ("system:...", "kds.all_done")
    não é gente e não aparece."""
    login = str(login or "")
    if login in names:
        return names[login]
    if not login or ":" in login or "." in login:
        return ""
    return login


def _via(value) -> str:
    label = _COMPLETED_VIA_LABELS.get(str(value or ""), "")
    return f"({label})" if label else ""


def _parse_iso(value):
    if not value:
        return None
    try:
        at = datetime.fromisoformat(str(value))
    except ValueError:
        # Carimbo gravado por nós e torto: conta como ausente.
        logger.warning("kds.timestamp_unreadable value=%r", value)
        return None
    return timezone.make_aware(at) if timezone.is_naive(at) else at


def _format_iso_time(value) -> str:
    return _format_time(_parse_iso(value))


def _started_at(ticket, source):
    """Quando o ticket foi iniciado (``Order.data["kds_started"]``); None sem registro."""
    started = ((getattr(source, "data", None) or {}) if source is not None else {}).get("kds_started")
    record = started.get(str(ticket.pk)) if isinstance(started, dict) else None
    return _parse_iso(record.get("at")) if isinstance(record, dict) else None


def _duration_display(seconds: float) -> str:
    """ "9 min", "1 h 05 min"; abaixo de um minuto, "menos de 1 min"."""
    minutes = int(max(0, seconds) // 60)
    if minutes < 1:
        return "menos de 1 min"
    if minutes < 60:
        return f"{minutes} min"
    return f"{minutes // 60} h {minutes % 60:02d} min"


def _resolve_ticket_sources(tickets) -> dict:
    """``session_key → origem`` (o pedido mais novo, senão a comanda aberta), em duas consultas.

    A mesma régua de ``_resolve_ticket_source``, para muitos tickets de uma vez.
    """
    from shopman.orderman.models import Session

    keys = {ticket.session_key for ticket in tickets if ticket.session_key}
    if not keys:
        return {}
    sources: dict = {}
    for order in Order.objects.filter(session_key__in=keys).order_by("id"):
        sources[order.session_key] = order
    missing = keys - set(sources)
    if missing:
        for session in Session.objects.filter(session_key__in=missing, state="open").order_by("id"):
            sources[session.session_key] = session
    return sources


def _operator_names(tickets, sources: dict) -> dict[str, str]:
    """``login → nome de chamada`` de quem iniciou estes tickets, numa consulta só.

    ``Order.data["kds_started"][pk]["by"]`` guarda o login (o ator da API); o card
    diz o primeiro nome da conta ("iniciado por Rafael"). Sem nome, o login.
    """
    logins: set[str] = set()
    for ticket in tickets:
        source = sources.get(ticket.pk)
        started = ((getattr(source, "data", None) or {}) if source is not None else {}).get("kds_started")
        record = started.get(str(ticket.pk)) if isinstance(started, dict) else None
        if isinstance(record, dict) and record.get("by"):
            logins.add(str(record["by"]))
    return _first_names(logins)


def _first_names(logins) -> dict[str, str]:
    """``login → nome de chamada`` (o primeiro nome da conta; sem nome, o login)."""
    from django.contrib.auth import get_user_model

    logins = {str(login) for login in logins if login}
    if not logins:
        return {}
    names: dict[str, str] = {}
    for username, first_name in get_user_model().objects.filter(username__in=logins).values_list(
        "username", "first_name"
    ):
        names[username] = (first_name or "").strip().split(" ")[0] or username
    return names


def build_kds_ticket(ticket_pk: int) -> KDSTicketProjection:
    """Build a single ticket projection (for HTMX partial re-renders)."""
    from shopman.backstage.models import KDSTicket

    ticket = KDSTicket.objects.select_related("kds_instance").get(pk=ticket_pk)
    return _build_ticket(ticket, ticket.kds_instance)


@dataclass(frozen=True)
class KitchenPaperProjection:
    """O card do KDS, para o posto que não tem tela: a Via Cozinha impressa.

    Nasce do MESMO ``_build_ticket`` que monta o card da tela — referência do
    pedido, comanda anterior, nome de chamada, itens, observações e as duas
    notas —, para o papel nunca chamar o pedido por um nome e a tela por outro.
    O que só o papel precisa (nome do posto, canal por extenso, recebimento)
    vem ao lado. Nenhum valor: preço na cozinha não decide nada.
    """

    station_name: str
    card: KDSTicketProjection
    channel_label: str
    #: "ENTREGA" · "RETIRADA" · "" — o mesmo corte do ícone do card
    #: (``fulfillment_icon``), com a retirada dita só quando o pedido a declara.
    fulfillment_label: str
    fired_at_display: str


#: O que o balcão marcou na comanda (``Session.data.pos.counter_service``, #3193).
_COUNTER_SERVICE_LABELS = {"here": "Consumir aqui", "to_go": "Para levar"}


def counter_service_label(source_data: dict) -> str:
    """"Consumir aqui" / "Para levar" da venda de balcão; vazio fora dela."""
    pos_data = source_data.get("pos") or {}
    if (pos_data.get("sales_mode") or "counter") != "counter":
        return ""
    return _COUNTER_SERVICE_LABELS.get(str(pos_data.get("counter_service") or ""), "")


def build_kitchen_paper(ticket) -> KitchenPaperProjection:
    """O que a Via Cozinha deste ticket imprime (``receipt_escpos.kitchen_ticket``)."""
    from shopman.shop.models import Channel

    instance = ticket.kds_instance
    source = _resolve_ticket_source(ticket)
    card = _build_ticket(ticket, instance, source=source)
    source_data = (getattr(source, "data", None) or {}) if source is not None else {}
    channel_ref = str(getattr(source, "channel_ref", "") or "")
    channel_label = ""
    if channel_ref:
        channel_label = (
            Channel.objects.filter(ref=channel_ref).values_list("name", flat=True).first() or channel_ref
        )
    fulfillment_type = source_data.get("fulfillment_type") or source_data.get("delivery_method", "")
    if fulfillment_type == "delivery":
        fulfillment_label = "ENTREGA"
    elif card.service_label:
        # O papel diz o mesmo que o card: no balcão, comer aqui ou levar (#3193).
        fulfillment_label = card.service_label.upper()
    elif fulfillment_type == "pickup":
        fulfillment_label = "RETIRADA"
    else:
        fulfillment_label = ""
    return KitchenPaperProjection(
        station_name=str(instance.name),
        card=card,
        channel_label=str(channel_label),
        fulfillment_label=fulfillment_label,
        fired_at_display=_format_time(ticket.created_at),
    )


@dataclass(frozen=True)
class KDSPrintedTicketReceiptProjection:
    """O que o balcão diz depois do "Pronto" de uma estação sem tela.

    O PDV e o leitor de código fecham o ticket sem olhar para ele: o aviso
    precisa dizer, numa linha, QUAL pedido de QUAL estação ficou pronto —
    "Lanches pronto · Ana · #1234". ``completed_now`` separa a baixa de agora
    do ticket que outra porta já tinha concluído.
    """

    ticket_pk: int
    station_name: str
    order_ref: str
    #: O código curto que o balcão fala ("1234", "A47") — o fim do ref.
    order_code: str
    customer_name: str
    status: str
    completed_now: bool
    #: A linha do aviso, pronta: "Lanches pronto · Ana · #1234".
    message: str


def build_printed_ticket_receipt(ticket, *, completed_now: bool) -> KDSPrintedTicketReceiptProjection:
    """O aviso do "Pronto" dado pelo PDV ou pelo leitor (``api/kds.py``)."""
    from shopman.shop.services.operator_orders import short_ref

    instance = ticket.kds_instance
    card = _build_ticket(ticket, instance)
    order_code = short_ref(card.order_ref) if card.order_ref else ""
    verb = "pronto" if completed_now else "já estava pronto"
    parts = [f"{instance.name} {verb}"]
    if card.customer_name:
        parts.append(card.customer_name)
    if order_code:
        parts.append(f"#{order_code}")
    return KDSPrintedTicketReceiptProjection(
        ticket_pk=ticket.pk,
        station_name=str(instance.name),
        order_ref=card.order_ref,
        order_code=order_code,
        customer_name=card.customer_name,
        status=ticket.status,
        completed_now=completed_now,
        message=" · ".join(parts),
    )


def build_kds_customer_status(*, limit: int = 24) -> KDSCustomerStatusProjection:
    """Build a public pickup board without customer names, phones, totals, or addresses.

    Shows committed pickup Orders (READY vs em preparo) **plus** open POS comandas that
    were fired to the kitchen before payment. Those exist only as open ``Session`` rows
    (no ``Order`` yet), so an Order-fed board never showed the customer that their order
    is already being made. Pre-commit comandas join the "em preparo" column with a
    privacy-safe numeric/opaque code only (never the named tab — ``tab_display`` can be a
    customer name on this public screen) and are de-duplicated against committed Orders by
    ``session_key`` so a just-paid comanda is not listed twice.
    """
    from shopman.orderman.models import Session

    from shopman.backstage.models import KDSTicket
    from shopman.shop.services.kds import kitchen_done_session_keys

    # O painel é do DIA: pedido de outro dia que ficou aberto (esquecido em
    # "pronto", ticket que nunca recebeu o Pronto) não é chamada para o cliente do salão,
    # e encomenda de amanhã também não. O dia do pedido é a data do compromisso
    # quando há, senão o dia em que ele nasceu — pelo relógio da loja
    # (``localdate``), o mesmo do quadro do KDS. Mais recentes primeiro.
    today = timezone.localdate()
    day_start = timezone.make_aware(datetime.combine(today, time.min))
    # Nada se corta aqui: entrega, encomenda de outro dia e sacola da loja só saem da conta
    # adiante, e um corte antes disso tirava da TV quem está esperando no salão. O que cabe
    # na tela se decide no fim (``limit``).
    orders_qs = (
        Order.objects.filter(
            status__in=[
                Order.Status.ACCEPTED,
                Order.Status.PREPARING,
                Order.Status.READY,
            ]
        )
        .filter(Q(data__delivery_date=today.isoformat()) | Q(created_at__gte=day_start))
        .order_by("-ready_at", "-updated_at", "-created_at")
    )

    preparing: list[KDSCustomerOrderProjection] = []
    ready: list[KDSCustomerOrderProjection] = []
    committed_session_keys: set[str] = set()

    orders = list(orders_qs)
    # Pedido aceito que ninguém começou a fazer não é "Em preparo" para o cliente:
    # o painel prometia preparo que não tinha começado (beta 05/11, KDS-05). Desde
    # 06/11 o ticket nasce no aceite e espera "Iniciar preparo" no posto, então ter
    # ticket não basta: Aceito entra quando alguma estação iniciou o preparo.
    accepted_keys = {
        order.session_key for order in orders if order.status == Order.Status.ACCEPTED and order.session_key
    }
    in_kitchen_keys = (
        set(
            KDSTicket.objects.filter(session_key__in=accepted_keys)
            .exclude(status__in=["pending", "cancelled"])
            .values_list("session_key", flat=True)
        )
        if accepted_keys
        else set()
    )

    for order in orders:
        if order.session_key:
            committed_session_keys.add(order.session_key)
        if (get_commitment_date(order) or timezone.localdate(order.created_at)) != today:
            continue
        if get_fulfillment_type(order) == "delivery":
            continue
        if order.status == Order.Status.ACCEPTED and order.session_key not in in_kitchen_keys:
            continue
        # O pronto com a janela de desfazer aberta (#3167, F-3 do laudo do Gestor)
        # ainda não é "Pronto para retirar" para o cliente: o aviso de pronto
        # espera a mesma janela (``order_undo.ready_hold``), e o desfazer devolve o
        # pedido ao preparo. Antes o número subia na TV e sumia de novo.
        shows_ready = order.status == Order.Status.READY and not order_undo.ready_hold(order)
        projection = KDSCustomerOrderProjection(
            ref=order.ref,
            status=order.status if shows_ready or order.status != Order.Status.READY else Order.Status.PREPARING,
            status_label="Pronto para retirar" if shows_ready else "Em preparo",
            updated_at_display=_format_time(order.ready_at or order.updated_at or order.created_at),
        )
        if shows_ready:
            ready.append(projection)
        else:
            preparing.append(projection)

    # Pre-commit POS comandas fired to the kitchen but not yet paid (open Sessions).
    sessions = [
        session
        for session in Session.objects.filter(
            state="open", updated_at__gte=day_start, data__has_key="fired_lines",
        ).order_by("-updated_at")
        if session.session_key not in committed_session_keys  # dedup on payment
    ]
    # A comanda não tem Order para virar READY: quem diz que ficou pronta é a
    # cozinha, pela mesma conta do pedido (``kitchen_done_session_keys``). Antes
    # ela ficava em "Em preparo" até o pagamento, e o painel parecia parado
    # (alpha, 13/10/2026).
    ready_keys = kitchen_done_session_keys([s.session_key for s in sessions])
    for session in sessions:
        data = session.data or {}
        if not data.get("fired_lines"):
            continue  # nothing fired to the kitchen yet → not "em preparo"
        if (data.get("fulfillment_type") or data.get("delivery_method") or "pickup") == "delivery":
            continue  # pickup/counter only — delivery never shows on the pickup board
        if session.session_key in ready_keys:
            ready.append(
                KDSCustomerOrderProjection(
                    ref=_public_comanda_code(session),
                    status=Order.Status.READY,
                    status_label="Pronto para retirar",
                    updated_at_display=_format_time(session.updated_at),
                )
            )
            continue
        preparing.append(
            KDSCustomerOrderProjection(
                ref=_public_comanda_code(session),
                status=Order.Status.PREPARING,
                status_label="Em preparo",
                updated_at_display=_format_time(session.updated_at),
            )
        )

    # Apply the display budget without starving READY (the pickup priority): keep the
    # ready column first, then fill "em preparo" with whatever slots remain.
    ready = ready[:limit]
    preparing = preparing[: max(0, limit - len(ready))]

    return KDSCustomerStatusProjection(
        preparing=tuple(preparing),
        ready=tuple(ready),
        updated_at_display=_format_time(timezone.now()),
    )


def _public_comanda_code(session) -> str:
    """A privacy-safe public code for a pre-commit POS comanda.

    The pickup board is a PUBLIC screen, so it must never leak a named tab
    (``tab_display`` / ``tab_ref`` can be a customer name like "João"). A comanda
    that has the shape of a NUMBER OF THIS HOUSE shows its unpadded number
    ("1012"); anything else falls back to a short, stable, non-identifying code
    derived from the session key — deterministic so it stays put across the
    board's 10s refresh.

    ⚠️ A pergunta é ``is_numeric_tab_ref``, e NÃO ``isdigit()``. Um telefone tem
    onze dígitos e é ``isdigit()``; o balcão abre comanda com o telefone do cliente
    o tempo todo (é o identificador que ele já pediu para o WhatsApp), e a
    normalização só faz ``zfill`` em numéricos de até oito — acima disso guarda o
    valor cru. Somando: o telefone ia inteiro para a TV do salão, em fonte de 7rem,
    por uma função cujo docstring promete proteger contra exatamente isso.

    O assert-negativo de PII que existia não pegava: ele testa nome, não dígito.
    """
    data = session.data or {}
    for candidate in (data.get("tab_ref"), session.handle_ref):
        text = str(candidate or "").strip()
        if is_numeric_tab_ref(text):
            return display_tab_ref(text)
    digest = hashlib.blake2s(str(session.session_key).encode("utf-8"), digest_size=2).hexdigest().upper()
    return f"#{digest}"


# ── Internals ──────────────────────────────────────────────────────────


_EXIT_STATE_LABELS = {"pending": "na fila", "in_progress": "em preparo", "done": "pronto"}


def _station_items(tickets, *, times: str = "x") -> tuple[str, ...]:
    """Os itens dos tickets de uma estação, na régua do resumo do card ("2x Croissant")."""
    from shopman.shop.services.order_helpers import json_quantity

    return tuple(
        f"{json_quantity(item.get('qty', 1))}{times} {item.get('name') or item.get('sku') or ''}".strip()
        for ticket in tickets
        for item in (ticket.items or [])
        if isinstance(item, dict)
    )


def exit_station_chips(order: Order, tickets, *, papers) -> tuple[KDSExitStationChipProjection, ...]:
    """Em que pé cada estação está com este pedido (a Saída e o cartão do Gestor).

    Uma régua só para as duas telas da saída: quem falta, o papel da estação sem
    tela, o "Pronto" que a Saída dá por ela e o ticket que volta à cozinha.
    """
    from shopman.shop.services import kds as kds_core

    by_station: dict[int, list] = {}
    for ticket in tickets:
        by_station.setdefault(ticket.kds_instance_id, []).append(ticket)

    recallable = not kds_core.recall_block_reason(order)
    chips: list[KDSExitStationChipProjection] = []
    for station_tickets in by_station.values():
        station = station_tickets[0].kds_instance
        live = [ticket for ticket in station_tickets if ticket.status != "cancelled"]
        if not live:
            continue  # estação que só tem item retirado não espera nada
        cancelled_items = sum(
            len(ticket.items or [])
            for ticket in station_tickets
            if ticket.status == "cancelled" and ticket.acknowledged_at is None
        )
        open_tickets = [ticket for ticket in live if ticket.status in ACTIVE_TICKET_STATUSES]
        if any(ticket.status == "pending" for ticket in open_tickets):
            state = "pending"
        elif open_tickets:
            state = "in_progress"
        else:
            state = "done"
        prints = bool(station.print_terminal_id)
        paper_label = ""
        paper_failed = False
        paper_uncertain = False
        if prints and open_tickets:
            # Cada leva do pedido tem o próprio papel. A pílula mostra o que pede ação: o que
            # não saiu, depois o incerto; sem nenhum deles, o mais recente.
            station_papers = [papers[ticket.pk] for ticket in reversed(open_tickets) if ticket.pk in papers]
            if station_papers:
                paper = min(station_papers, key=lambda state: (not state.failed, state.uncertain))
                paper_label, paper_failed, paper_uncertain = paper.label, paper.failed, paper.uncertain
        recall_ticket_pk = None
        if state == "done" and recallable:
            done = [ticket for ticket in live if ticket.status == "done"]
            recall_ticket_pk = max(done, key=lambda ticket: (ticket.completed_at or ticket.created_at, ticket.pk)).pk
        chips.append(
            KDSExitStationChipProjection(
                station_ref=station.ref,
                station_name=station.name,
                prints=prints,
                state=state,
                state_label=_EXIT_STATE_LABELS[state],
                paper_label=paper_label,
                paper_failed=paper_failed,
                paper_uncertain=paper_uncertain,
                cancelled_items=cancelled_items,
                can_mark_ready=prints and bool(open_tickets),
                can_reprint=prints and bool(open_tickets),
                recall_ticket_pk=recall_ticket_pk,
                items=_station_items(live),
            )
        )
    # Quem ainda falta vem primeiro; a ordem entre estações é a do nome.
    chips.sort(key=lambda chip: (chip.state == "done", chip.station_name))
    return tuple(chips)


def kitchen_station_chips(orders) -> dict[str, tuple[KDSExitStationChipProjection, ...]]:
    """As estações de cada pedido, numa leitura só (o quadro do Gestor).

    ``{order.ref: chips}``; pedido sem ticket de cozinha não entra. Duas
    consultas (tickets e papéis) para o quadro inteiro, não uma por cartão.
    """
    from shopman.backstage.models import KDSTicket
    from shopman.backstage.services import kitchen_ticket_print

    keyed = {order.session_key: order for order in orders if order.session_key}
    if not keyed:
        return {}
    tickets_by_key: dict[str, list] = {}
    for ticket in (
        KDSTicket.objects.filter(session_key__in=list(keyed))
        .exclude(kds_instance__type="expedition")
        .select_related("kds_instance")
        .order_by("created_at", "pk")
    ):
        tickets_by_key.setdefault(ticket.session_key, []).append(ticket)
    if not tickets_by_key:
        return {}
    papers = kitchen_ticket_print.paper_states([
        ticket.pk
        for tickets in tickets_by_key.values()
        for ticket in tickets
        if ticket.status in ACTIVE_TICKET_STATUSES and ticket.kds_instance.print_terminal_id
    ])
    chips: dict[str, tuple[KDSExitStationChipProjection, ...]] = {}
    for key, tickets in tickets_by_key.items():
        order = keyed[key]
        order_chips = exit_station_chips(order, tickets, papers=papers)
        if order_chips:
            chips[order.ref] = order_chips
    return chips


def _due_today(source, *, today: date) -> bool:
    """Trabalho de hoje: sem data combinada, ou com a data combinada já chegada."""
    commitment = get_commitment_date(source)
    return commitment is None or commitment <= today


def _resolve_ticket_source(ticket):
    """Resolve a ticket's ``session_key`` to its current source for display.

    Returns the committed Order when it exists, otherwise the open Session
    (comanda fired progressively before commit). Both expose ``data`` /
    ``handle_ref`` / ``channel_ref``; ``ref`` only exists on Order, so the
    pre-commit comanda falls back to its handle (tab label) for the heading.

    An empty ``session_key`` is invalid (a real source always has one): it must
    never resolve, or every empty-key ticket would collapse onto the same
    arbitrary ``filter(session_key="").first()`` source.
    """
    from shopman.orderman.models import Session

    if not ticket.session_key:
        return None

    order = (
        Order.objects.filter(session_key=ticket.session_key)
        .order_by("-id")
        .first()
    )
    if order is not None:
        return order
    return (
        Session.objects.filter(session_key=ticket.session_key, state="open")
        .order_by("-id")
        .first()
    )


def _display_order_refs(source, source_data: dict, handle_ref: str, session_key: str) -> tuple[str, str]:
    """Resolve current order ref plus the former comanda reference.

    Prefers the operator-chosen POS tab label (``tab_display`` — e.g. "Mesa 5",
    or "1012" already stripped of the 8-digit storage padding), so a *named* tab
    surfaces on the KDS instead of a bare id (B6-14). ``tab_display`` lives in the
    open ``Session.data`` (comanda fired before payment) and is copied into
    ``Order.data`` at commit, so it is stable across the fire→pay transition.

    Falls back to the normalized ``tab_ref``, then the order ref / handle / session
    key. Numeric values are shown without their leading-zero padding so the kitchen
    calls "1012", never "00001012" (B2-6). Web/iFood refs (e.g.
    ``WEB-20260713-1012``) are non-numeric and pass through unchanged; the surface
    still splits the {channel-date-} prefix from the called code.
    """
    tab_display = str(source_data.get("tab_display") or "").strip()
    tab_ref = str(source_data.get("tab_ref") or "").strip()
    tab_label = tab_display or (display_tab_ref(tab_ref) if tab_ref else "")
    committed_ref = str(getattr(source, "ref", "") or "").strip()
    if committed_ref:
        return display_tab_ref(committed_ref), tab_label
    return tab_label or display_tab_ref(handle_ref or session_key), ""


def _ticket_order_refs(ticket, source) -> tuple[str, str]:
    """O nome da venda no ticket. A comanda descartada no PDV já não tem de onde ler: vale
    o nome com que a Cozinha a conhece desde o envio, nunca a chave interna da sessão."""
    if source is None and ticket.known_ref:
        return ticket.known_ref, ""
    data = getattr(source, "data", None) or {}
    return _display_order_refs(source, data, getattr(source, "handle_ref", "") or "", ticket.session_key)


def _changes_on_live_tickets(active: list, cancelled: list) -> tuple[set[int], dict[int, tuple]]:
    """As mudanças que cada card vivo carrega, a partir dos cancelados sem ciência.

    Desfazer o envio de uma linha (PDV: remover, diminuir, observação nova,
    cancelar o envio; iFood: o cliente alterou o pedido) sempre deixa um ticket
    ``cancelled`` com a linha como estava (``unfire_session_lines``). Se a mesma
    linha (``line_id``) está de novo num ticket vivo da venda, ela MUDOU; se não
    está, ela SAIU. O cancelado da mesma venda vai inteiro para UM card vivo desta
    estação (o que tem a linha de volta, senão o mais antigo), para o Visto dele
    dar baixa no cancelado inteiro.

    Devolve os pks dos cancelados absorvidos e ``{pk do card: (mudanças, pks)}``.
    """
    live_by_session: dict[str, list] = {}
    for ticket in active:
        live_by_session.setdefault(ticket.session_key, []).append(ticket)

    absorbed: set[int] = set()
    found: dict[int, tuple[list[KDSChangeProjection], list[int]]] = {}
    for cancelled_ticket in sorted(cancelled, key=lambda t: (t.cancelled_at or t.created_at, t.pk)):
        live = live_by_session.get(cancelled_ticket.session_key)
        if not live:
            continue
        line_ids = {str(it.get("line_id") or "") for it in cancelled_ticket.items or []} - {""}
        target = next(
            (t for t in live if line_ids & {str(it.get("line_id") or "") for it in t.items or []}),
            live[0],
        )
        live_items = {
            str(it.get("line_id")): it for t in live for it in (t.items or []) if it.get("line_id")
        }
        changes, pks = found.setdefault(target.pk, ([], []))
        for item in cancelled_ticket.items or []:
            changes.append(_item_change(item, live_items.get(str(item.get("line_id") or ""))))
        pks.append(cancelled_ticket.pk)
        absorbed.add(cancelled_ticket.pk)
    return absorbed, {pk: (tuple(changes), tuple(pks)) for pk, (changes, pks) in found.items()}


def _item_change(before: dict, now: dict | None) -> KDSChangeProjection:
    """O que aconteceu com uma linha que saiu de um ticket vivo, em palavras da cozinha."""
    name = before.get("name") or before.get("sku") or "item"
    qty = json_quantity(before.get("qty", 1))
    if now is None:
        return KDSChangeProjection(kind="cancelled", text=f"Cancelado: {qty}× {name}")
    new_qty = json_quantity(now.get("qty", 1))
    if before.get("partial_cancel"):
        # O comprovante só leva a diferença: o que era é o que ficou mais ela.
        qty = json_quantity(Decimal(str(new_qty)) + Decimal(str(qty)))
    if str(new_qty) != str(qty):
        return KDSChangeProjection(kind="qty", text=f"{name}: agora {new_qty}, eram {qty}")
    old_note = str(before.get("notes") or "").strip()
    new_note = str(now.get("notes") or "").strip()
    if new_note != old_note:
        if new_note:
            return KDSChangeProjection(kind="note", text=f"Observação nova em {name}: {new_note}")
        return KDSChangeProjection(kind="note", text=f"{name}: observação retirada")
    return KDSChangeProjection(kind="resent", text=f"{name}: enviado de novo")


#: As notas do pedido que o card mostra: ``campo do card → (chave em data, nova, retirada)``.
_ORDER_NOTES = {
    "kitchen_note": ("kitchen_note", "Nota nova para a cozinha", "Nota para a cozinha retirada"),
    "customer_note": ("order_notes", "Observação nova no pedido", "Observação do pedido retirada"),
}


def order_notes_on_card(source_data: dict) -> dict[str, str]:
    """As notas do PEDIDO como o card as mostra, por campo do card."""
    return {field: str(source_data.get(key) or "") for field, (key, _new, _gone) in _ORDER_NOTES.items()}


def _order_note_changes(known: dict | None, notes: dict[str, str]) -> tuple[KDSChangeProjection, ...]:
    """A nota do pedido que mudou depois do envio (ou do último Visto), em palavras da cozinha."""
    if not isinstance(known, dict):
        return ()
    found = []
    for field, (_key, new, gone) in _ORDER_NOTES.items():
        now = notes[field].strip()
        if now != str(known.get(field) or "").strip():
            found.append(KDSChangeProjection(kind="note", text=f"{new}: {now}" if now else gone))
    return tuple(found)


def current_display_ref_and_notes(session_key: str) -> tuple[str, dict[str, str] | None]:
    """O nome ("Mesa 5", "0042") e as notas que o quadro mostra hoje para esta venda.

    O mesmo cálculo do card (``_display_order_refs``, ``order_notes_on_card``), para o
    ``known_ref`` e o ``known_notes`` gravados no envio poderem ser comparados com o que
    a estação vê depois. Sem origem, não há referência: ``("", None)``.
    """
    from types import SimpleNamespace

    source = _resolve_ticket_source(SimpleNamespace(session_key=session_key))
    if source is None:
        return "", None
    source_data = getattr(source, "data", None) or {}
    order_ref, _previous = _display_order_refs(
        source, source_data, getattr(source, "handle_ref", "") or "", session_key
    )
    return order_ref, order_notes_on_card(source_data)


#: "A origem não foi resolvida ainda": ``None`` já é resposta (comanda descartada no PDV,
#: sem pedido nem comanda aberta) e não pode pedir outra leitura por card.
_UNRESOLVED = object()


def _build_ticket(
    ticket,
    instance,
    *,
    source=_UNRESOLVED,
    names: dict[str, str] | None = None,
    changes: tuple | None = None,
    stock: tuple[dict, set[str]] | None = None,
) -> KDSTicketProjection:
    now = timezone.now()
    is_cancelled = ticket.status == "cancelled"
    elapsed_until = ticket.cancelled_at if is_cancelled and ticket.cancelled_at else now
    elapsed = (elapsed_until - ticket.created_at).total_seconds()
    target_sec = instance.target_time_minutes * 60

    if source is _UNRESOLVED:
        source = _resolve_ticket_source(ticket)
    promised = promised_at(source)
    due_in = int((promised - now).total_seconds()) if promised is not None else None

    if due_in is not None:
        # Com hora combinada, o prazo é ela, não a meta da estação contada desde
        # que o ticket nasceu (a encomenda nasce às 00:05).
        timer_class = "timer-ok" if due_in > 0 else "timer-late"
    elif elapsed < target_sec:
        timer_class = "timer-ok"
    elif elapsed < target_sec * 2:
        timer_class = "timer-warning"
    else:
        timer_class = "timer-late"

    source_data = (getattr(source, "data", None) or {}) if source is not None else {}
    handle_ref = getattr(source, "handle_ref", "") if source is not None else ""
    order_ref, previous_tab_ref = _ticket_order_refs(ticket, source)
    channel_ref = getattr(source, "channel_ref", "") if source is not None else ""
    # O telefone não é nome: sem nome, o card fica com o código do pedido (beta
    # 05/11, KDS-07: o detalhe mostrava "+5543993333333" a quem só prepara).
    customer_name = (
        source_data.get("customer", {}).get("name", "")
        or ("" if _looks_like_phone(handle_ref) else handle_ref)
        or ""
    )
    source_created_at = getattr(source, "created_at", None) if source is not None else None
    fulfillment_type = source_data.get("fulfillment_type") or source_data.get("delivery_method", "")
    is_delivery = fulfillment_type == "delivery"
    fulfillment_icon = "local_shipping" if is_delivery else "storefront"

    raw_items = ticket.items
    if instance.type == "picking":
        raw_items = _add_stock_warnings(raw_items, stock=stock)

    items = tuple(
        KDSItemProjection(
            sku=it.get("sku", ""),
            name=it.get("name", it.get("sku", "")),
            qty=json_quantity(it.get("qty", 1)),
            notes=it.get("notes", ""),
            stock_warning=it.get("stock_warning", ""),
            line_id=str(it.get("line_id") or ""),
        )
        for it in raw_items
    )

    item_changes, change_ticket_pks = changes or ((), ())
    notes = order_notes_on_card(source_data)
    if ticket.status in ACTIVE_TICKET_STATUSES and source is not None:
        item_changes = (*_order_note_changes(ticket.known_notes, notes), *item_changes)
    if ticket.status in ACTIVE_TICKET_STATUSES and ticket.known_ref and ticket.known_ref != order_ref:
        # O pedido mudou de nome na cozinha (comanda paga, transferida ou renomeada).
        item_changes = (
            KDSChangeProjection(kind="moved", text=f"Era a comanda {ticket.known_ref}"),
            *item_changes,
        )

    return KDSTicketProjection(
        pk=ticket.pk,
        order_ref=order_ref,
        channel_icon=CHANNEL_ICONS.get(channel_ref or "", _DEFAULT_CHANNEL_ICON),
        customer_name=customer_name,
        fulfillment_icon=fulfillment_icon,
        created_at_display=_format_datetime(ticket.created_at),
        elapsed_seconds=int(elapsed),
        target_seconds=int(target_sec),
        timer_class=timer_class,
        items=items,
        status=ticket.status,
        previous_tab_ref=previous_tab_ref,
        status_label=_ticket_status_label(ticket.status),
        is_cancelled=is_cancelled,
        cancelled_at_display=_format_time(ticket.cancelled_at),
        completed_at_display=_format_time(ticket.completed_at),
        **notes,
        service_label=counter_service_label(source_data),
        test_order_label=_test_order_label(source) if source is not None else "",
        is_preorder=_is_preorder(source),
        due_time_display=_due_time_display(source, promised, is_delivery=is_delivery),
        due_clock_display=_clock(promised),
        due_in_seconds=due_in,
        seen=ticket_seen(ticket),
        changes=tuple(item_changes),
        change_ticket_pks=tuple(change_ticket_pks),
        **_finish_block(ticket, source),
        **_volumes_fields(source),
        **_start_fields(ticket, source_data, names or {}),
        order_created_at_display=_format_time(source_created_at),
        order_elapsed_seconds=(
            int((elapsed_until - source_created_at).total_seconds()) if source_created_at else None
        ),
    )


def _looks_like_phone(value) -> bool:
    """``+5543993333333`` / ``(43) 99333-3333``: só dígitos e pontuação de telefone."""
    text = str(value or "").strip()
    return len([ch for ch in text if ch.isdigit()]) >= 8 and all(ch.isdigit() or ch in "+()-. " for ch in text)


def ticket_seen(ticket) -> bool:
    """Alguém da estação já viu este ticket (K20): o aviso para nas telas dela.

    Ticket aberto: um "Visto" registrado, ou alguém já o iniciou (quem tocou no
    card viu o pedido). Cancelado: o "Visto" precisa ser DEPOIS do cancelamento,
    porque o cancelamento é um aviso novo sobre um pedido que a estação já viu.
    """
    if ticket.status == "cancelled":
        return bool(ticket.seen_at and ticket.cancelled_at and ticket.seen_at >= ticket.cancelled_at)
    if ticket.status == "pending":
        return ticket.seen_at is not None
    return True


def _is_preorder(source) -> bool:
    """Encomenda: a régua única do shop (``order_helpers.is_preorder``, #3163)."""
    from shopman.shop.services.order_helpers import is_preorder

    return is_preorder(source)


def _due_time_display(source, promised, *, is_delivery: bool) -> str:
    """ "retira a partir das 17h" / "entrega das 14:00 às 14:30"; vazio sem hora.

    O rótulo é o da janela combinada (``window_label``, o mesmo do Gestor, do
    papel e do aviso ao cliente); o iFood agendado não tem janela da casa e diz
    a hora que prometeu.
    """
    if promised is None:
        return ""
    verb = "entrega" if is_delivery else "retira"
    slot = str(((getattr(source, "data", None) or {}).get("delivery_time_slot")) or "").strip()
    label = window_label(slot) if slot else ""
    if not label:
        return f"{verb} às {format_clock(promised)}"
    if label[:2].isdigit():
        return f"{verb} das {label}"
    return f"{verb} {label[:1].lower()}{label[1:]}"


def _clock(moment) -> str:
    """ "17h" / "14h30": a hora como a casa fala; vazio sem hora."""
    return format_clock(moment)


def _volumes_fields(source) -> dict:
    """Os volumes do pedido e a base para declará-los da estação (só pedido de verdade)."""
    if not isinstance(source, Order):
        return {}
    value = (source.data or {}).get("volumes")
    return {
        "volumes": value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0,
        "volumes_order_ref": source.ref,
        "volumes_revision": operator_orders.operational_revision(source, field="volumes"),
    }


def _start_fields(ticket, source_data: dict, names: dict[str, str]) -> dict:
    """Quem iniciou o ticket e quando (``Order.data["kds_started"][str(pk)]``)."""
    started = source_data.get("kds_started")
    record = started.get(str(ticket.pk)) if isinstance(started, dict) else None
    if not isinstance(record, dict):
        return {}
    try:
        at = datetime.fromisoformat(str(record.get("at") or ""))
    except ValueError:
        at = None
    if at is not None and timezone.is_naive(at):
        at = timezone.make_aware(at)
    return {
        "started_by": names.get(str(record.get("by") or ""), str(record.get("by") or "")),
        "started_at_display": _format_time(at) if at is not None else "",
    }


def _finish_block(ticket, source) -> dict[str, str]:
    """Por que o Pronto deste ticket seria recusado agora, na voz da cozinha.

    A mesma régua de ``kds.complete_ticket``: pedido NEW ainda não foi confirmado;
    pedido ACCEPTED só entra em preparo quando o ``payment_gate`` deixa. Comanda
    pré-commit (Session) e pedido já em preparo não têm bloqueio aqui.
    """
    empty = {"finish_block_label": "", "finish_block_reason": ""}
    if ticket.status not in ACTIVE_TICKET_STATUSES or not isinstance(source, Order):
        return empty
    if source.status == Order.Status.NEW:
        return {
            "finish_block_label": "Pedido não confirmado",
            "finish_block_reason": "Pode adiantar; o botão Pronto libera quando o pedido for confirmado.",
        }
    if source.status != Order.Status.ACCEPTED:
        return empty
    from shopman.shop.services import payment_gate

    if not payment_gate.payment_blocks_transition(
        source, current_status=Order.Status.ACCEPTED, target_status=Order.Status.PREPARING
    ):
        return empty
    from shopman.backstage.presentation.status import payment_method_label

    method = str(((source.data or {}).get("payment") or {}).get("method") or "")
    name = payment_method_label(method) if method else "Pagamento"
    return {
        "finish_block_label": f"{name} não confirmado",
        "finish_block_reason": "Pode adiantar; o botão Pronto libera quando o pagamento entrar.",
    }


def _ticket_status_label(status: str) -> str:
    labels = {
        "pending": "Pendente",
        "in_progress": "Em preparo",
        "done": "Concluído",
        "cancelled": "Cancelado",
    }
    return labels.get(status, status)


def _stock_snapshot(skus) -> tuple[dict, set[str]]:
    """``(saldo físico por SKU, SKUs acabando)`` de uma vez, para todos os cards do quadro."""
    from shopman.stockman.models import Quant

    from shopman.shop.services.running_low import running_low_skus

    skus = sorted({sku for sku in skus if sku})
    if not skus:
        return {}, set()
    quant_qs = (
        Quant.objects.filter(sku__in=skus)
        .filter(Q(target_date__isnull=True) | Q(target_date__lte=timezone.localdate()))
        .values("sku")
        .annotate(total=Coalesce(Sum("_quantity"), Decimal("0")))
    )
    stock_by_sku = {row["sku"]: row["total"] for row in quant_qs}
    low = running_low_skus({sku: int(qty) for sku, qty in stock_by_sku.items() if qty > 0})
    return stock_by_sku, low


def _add_stock_warnings(items: list[dict], *, stock: tuple[dict, set[str]] | None = None) -> list[dict]:
    """Avisa no item da Cozinha quando o estoque físico zerou ou está acabando.

    "Acabando" é a régua única do balcão e da Cozinha (DEV-2026-077,
    ``shop/services/running_low.py``): a porcentagem do SKU sobre o que o dia
    teve. O ``StockAlert.min_quantity`` do Stockman NÃO entra aqui: ele é o
    alerta de reposição do painel, outro significado.

    ``stock`` é o retrato já lido pelo quadro (``_stock_snapshot``); sem ele, o
    card avulso lê o próprio.
    """
    skus = [item.get("sku") for item in items if item.get("sku")]
    if not skus:
        return items

    stock_by_sku, low = stock if stock is not None else _stock_snapshot(skus)

    enriched = []
    for item in items:
        item = dict(item)
        sku = item.get("sku", "")
        available = stock_by_sku.get(sku, Decimal("0"))

        if available <= 0:
            item["stock_warning"] = "Sem estoque"
        elif sku in low:
            item["stock_warning"] = f"Últimas {int(available)} un."

        enriched.append(item)

    return enriched


def _format_datetime(dt) -> str:
    if dt is None:
        return ""
    local = timezone.localtime(dt)
    return format_local(local, "%d/%m às {clock}")


def _format_time(dt) -> str:
    if dt is None:
        return ""
    local = timezone.localtime(dt)
    return format_clock(local)
