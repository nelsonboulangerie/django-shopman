"""A fila das filas da Central (SUITE-UX §4.1 e §6, UX-H1).

A Central soma as filas dos papéis do operador: "Pedido K7Q2 para aceitar", "Pedido F15
atrasado", "Lote de Croissant passou do tempo". Nenhum item viaja no JSON da Central (dono,
09/10/2026: "Precisa de você" saiu; #2134: a linha do app virou um número só, e o detalhe
mora dentro do app); da fila sai só ``total_count``.

**Só fontes que já existem.** Nada aqui é regra nova: cada fonte é a mesma leitura que o app
de destino já faz, recortada para o que pede alguém agora.

- Gestor: pedido NOVO esperando aceite (a Entrada do quadro, `order_queue`), com o prazo da
  confirmação otimista (`confirmation.timeout`) ou o do marketplace (`data.ifood.confirm_by`).
- Cozinha: pedido de estação que passou da meta da estação (a régua do card do KDS).
- PDV: encomenda de retirada para hoje cuja janela começa na próxima hora (Encomendas do PDV).
- Produção: lote aberto que passou do tempo da receita (o "atrasado" do painel da Produção).
- Marketing: anúncio esperando decisão, antes de caducar (o "Hoje" do Marketing).
- Avisos: alerta operacional ainda não visto, de erro ou crítico, que tem lugar num app
  (o sino do Gestor ou o contexto da Produção).

**Só estado (sem item na fila)**, a linha do bloco de cada app (V4-HUB2): o caixa aberto
do PDV (``cashman.Shift``, nunca valor), as decisões e as campanhas ligadas do Marketing
(``marketing_decisions``), os pedidos para enviar e a caminho do Compras
(``metadata.purchase.request_status``), as vendas da janela padrão do B.I.
(``sales_series``) e a Loja aberta ou fechada (horário do ``Shop`` e canal ligado) com os
pedidos de hoje. O estado bom e sabido vai em ``positive`` (o ponto verde do bloco).

**Permissão é por item, não por tela.** Cada fonte só entra para quem pode AGIR nela, com o
mesmo predicado que guarda a porta do app (e, no Marketing, a permissão de aprovar). Se o app
de destino não tem URL configurada, o item também não entra: nunca um gesto para link morto.

**Uma fonte que falha não derruba a Central.** A Central é a home do operador: cada fonte
roda isolada e, se quebrar, sai do resultado com um aviso no log.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from urllib.parse import quote, urlencode

from django.utils import timezone
from django.utils.dateparse import parse_datetime
from shopman.utils.formatting import format_clock

from shopman.backstage import permissions

logger = logging.getLogger(__name__)

#: Meta do aceite: o card do Gestor fica urgente aos 80% do prazo (`order_queue._timer_class`),
#: 4 min no prazo de 5 do pedido do dia.
ACCEPT_TARGET_SHARE = 0.8

#: Quanto à frente a Central olha as encomendas de retirada do PDV.
PREORDER_HORIZON = timedelta(hours=1)

#: Item com prazo fica âmbar quando falta menos que isto.
DUE_SOON_SECONDS = 15 * 60

#: Anúncio sem prazo de caducar: entra na fila, mas atrás do que tem relógio.
_NO_DEADLINE_SLACK = 6 * 3600

#: Alertas que repetiriam um item que a Central já mostra pela fonte própria.
_ALERTS_SHOWN_BY_THEIR_SOURCE = frozenset({"stale_new_order", "production_late"})


@dataclass(frozen=True)
class HubQueueItemProjection:
    """Um item que pede este operador agora, com o gesto que abre o lugar exato."""

    key: str
    app: str  # ref do tile de destino (gestor, kds, pos, production, marketing)
    app_label: str
    kind: str  # order_to_accept | ticket_late | preorder_pickup | work_order_late | announcement_review | alert
    title: str
    detail: str
    #: Começo da espera (ISO). A Central mostra "há N min" quando ``time_mode`` é ``since``.
    waiting_since: str
    #: O prazo que importa (ISO), ou vazio.
    due_at: str
    #: Como o prazo entra na frase: "aceita sozinho em" (contagem) ou "retira às" (relógio).
    due_label: str
    due_style: str  # "countdown" | "clock" | ""
    #: O prazo na hora da loja ("10:15"), para ``due_style == "clock"``.
    due_clock: str
    time_mode: str  # "since" (há quanto espera) | "until" (quanto falta para o prazo)
    #: Passou da meta, ou o prazo está perto: a Central pinta o tempo de âmbar.
    attention: bool
    action_label: str
    url: str
    #: Folga em segundos até estourar (negativa = estourou). Ordena entre apps.
    slack_seconds: int = 0


@dataclass(frozen=True)
class HubAppStatusProjection:
    """A linha de estado do bloco de um app, que concorda com a fila."""

    attention: str = ""  # o que pede alguém ("1 para aceitar"), pintado de âmbar
    #: O número no canto do ícone do app na Central (dono, 04/11/2026). Critério, numa
    #: frase: **quantas coisas estão paradas esperando um gesto de quem está operando,
    #: agora, que esta pessoa pode resolver.** Movimento e informação não contam (ativos,
    #: lotes finalizados, caixa aberto, pedido a caminho), e nem o que espera outra pessoa
    #: (a encomenda de retirada espera o cliente; a compra espera o fornecedor). Conta:
    #: pedido para aceitar e aviso do Gestor; pedido atrasado na estação; lote que passou
    #: do tempo e aviso da Produção; decisão do Marketing. A soma das partes que contam.
    attention_count: int = 0
    summary: str = ""  # o resto, calmo ("11 ativos")
    #: O estado bom e sabido ("Caixa aberto", "Aberta"): ponto verde quando nada pede alguém.
    positive: str = ""


@dataclass(frozen=True)
class HubQueueProjection:
    """O que a Central recebe da fila: quantas pendências e o relógio do servidor."""

    total_count: int
    server_now: str


@dataclass(frozen=True)
class HubQueueCollection:
    """O resultado da coleta: a projeção da fila, a linha de estado de cada app e a fila
    inteira, ordenada por urgência.

    ``items`` é a lista de "Precisa de você" da barra lateral da Central (dono, 01/12/2026:
    "poderia virar uma seção especial na barra lateral... mantém a home limpa"). Na home
    continua só o número no ícone de cada app.
    """

    queue: HubQueueProjection
    statuses: dict[str, HubAppStatusProjection]
    items: tuple[HubQueueItemProjection, ...]


@dataclass
class _Collected:
    items: list[HubQueueItemProjection] = field(default_factory=list)
    statuses: dict[str, HubAppStatusProjection] = field(default_factory=dict)


# ── Utilidades ─────────────────────────────────────────────────────────


def _iso(value: datetime | None) -> str:
    return value.isoformat() if value else ""


#: A hora como o cartão da encomenda a escreve ("9h", "12h45": `format_clock`).
_CLOCK_RE = re.compile(r"^(\d{1,2})h(\d{2})?$")


def _clock(value: datetime | None) -> str:
    return format_clock(value) if value else ""


def _plural(count: int, singular: str, plural: str) -> str:
    return f"{count} {singular if count == 1 else plural}"


def _called_code(ref: str) -> str:
    """O código que se chama em voz alta: o que vem depois do último hífen do ref."""
    value = str(ref or "").strip()
    return value.rsplit("-", 1)[-1] if "-" in value else value


def _join_url(base: str, path: str, query: dict[str, str] | None = None) -> str:
    url = base.rstrip("/") + "/" + path.lstrip("/")
    return f"{url}?{urlencode(query)}" if query else url


def _attention(slack: float, *, time_mode: str) -> bool:
    return slack <= 0 or (time_mode == "until" and slack <= DUE_SOON_SECONDS)


def _parse_iso(raw: str) -> datetime | None:
    value = parse_datetime(str(raw or "").strip()) if raw else None
    if value is not None and timezone.is_naive(value):
        value = timezone.make_aware(value, timezone.get_current_timezone())
    return value


def _truncate(text: str, limit: int = 140) -> str:
    value = " ".join(str(text or "").split())
    return value if len(value) <= limit else value[: limit - 3].rstrip() + "..."


# ── Fontes ─────────────────────────────────────────────────────────────


def _waits_outside_the_board(order) -> bool:
    """A encomenda aceita que ainda não é trabalho do dia no Gestor.

    Duas esperas, as mesmas do quadro: a de data futura, e a de HOJE que ainda
    não chegou à hora de ir para a Cozinha (``lifecycle.awaits_kitchen_release``:
    combinado − preparo − antecedência). Contar a segunda fazia a Central dizer
    "3 ativos" com o quadro do Gestor vazio (dono, 18/11/2026: a encomenda que
    espera mora em "Encomendas"). O agendado do iFood fica de fora da segunda
    régua: ele segue o relógio do iFood e o quadro o mantém à vista.
    """
    from shopman.backstage.projections import order_queue
    from shopman.shop import lifecycle
    from shopman.shop.services import ifood_schedule

    if order.status not in ("accepted", "preparing"):
        return False
    if order_queue._is_future_preorder(order):
        return True
    return (
        order.status == "accepted"
        and not ifood_schedule.is_scheduled(order)
        and lifecycle.awaits_kitchen_release(order)
    )


def _orders(user, base: str, label: str, now: datetime, out: _Collected) -> None:
    """Gestor: pedido novo esperando aceite (a Entrada do quadro)."""
    from shopman.orderman.models import Order

    from shopman.backstage.projections import order_queue
    from shopman.backstage.projections.preorders import _channel_labels, _fallback_channel_label
    from shopman.shop.policies.order_payment import accept_waits_for
    from shopman.shop.services import order_composition
    from shopman.shop.services.pos_sales_mode import is_pos_counter_order

    active = [
        order
        for order in Order.objects.filter(status__in=order_queue.ACTIVE_STATUSES).order_by("created_at")
        if not is_pos_counter_order(order)
    ]
    # Mesma régua do quadro: todo pedido novo espera aceite, inclusive a encomenda
    # (60 min de prazo, dono 09/11); a encomenda já aceita que ainda não chegou à
    # hora dela vive na lista "Encomendas" e não é trabalho do dia.
    today_work = [order for order in active if not _waits_outside_the_board(order)]
    # O pedido que espera o dinheiro online não é "para aceitar": ninguém consegue
    # aceitá-lo até o Pix ou o cartão cair (DEV-2026-091). Ele volta a contar no
    # instante em que o pagamento cai. O da fila de espera, sem cobrança, também
    # não: espera o lote ou o cliente confirmar a vaga (#5185).
    to_accept = [
        order for order in today_work
        if order.status == "new" and not accept_waits_for(order)
    ]
    deadlines = order_queue._confirmation_deadlines([order.ref for order in to_accept])
    channels = _channel_labels({order.channel_ref or "" for order in to_accept})

    for order in to_accept:
        # O prazo do aceite é o do timer do pedido (5 ou 60 min), como no cartão
        # do Gestor: urgente aos 80% dele.
        elapsed, window = order_queue._acceptance_clock(order, deadlines.get(order.ref), now)
        slack = window * ACCEPT_TARGET_SHARE - elapsed
        deadline_iso, deadline_action = (deadlines.get(order.ref) or order_queue._external_deadline(order) or ("", ""))[:2]
        deadline = _parse_iso(deadline_iso)
        due_label = ""
        if deadline is not None:
            due_label = "cancela sozinho em" if deadline_action == "cancel" else "aceita sozinho em"
            if deadline_action == "cancel":
                # Vencer aqui perde o pedido: é o prazo do marketplace que manda.
                slack = min(slack, (deadline - now).total_seconds())
        data = order.data or {}
        customer = data.get("customer") if isinstance(data.get("customer"), dict) else {}
        customer_name = order_queue._format_customer_display(
            customer.get("name", "") or customer.get("phone", "") or data.get("customer_phone", "") or order.handle_ref or ""
        )
        channel = channels.get(order.channel_ref or "", "") or _fallback_channel_label(order.channel_ref)
        detail = " · ".join(
            part
            for part in (
                channel,
                customer_name,
                order_queue._money(order_composition.effective_total_q(order)),
            )
            if part
        )
        out.items.append(
            HubQueueItemProjection(
                key=f"gestor:order:{order.ref}",
                app="gestor",
                app_label=label,
                kind="order_to_accept",
                title=f"Pedido {_called_code(order.ref)} para aceitar",
                detail=detail,
                waiting_since=_iso(order.created_at),
                due_at=_iso(deadline),
                due_label=due_label,
                due_style="countdown" if deadline is not None else "",
                due_clock="",
                time_mode="since",
                attention=_attention(slack, time_mode="since"),
                action_label="Abrir pedido",
                url=_join_url(base, quote(order.ref, safe="")),
                slack_seconds=int(slack),
            )
        )

    out.statuses["gestor"] = _merge_status(
        out.statuses.get("gestor"),
        HubAppStatusProjection(
            attention=f"{len(to_accept)} para aceitar" if to_accept else "",
            attention_count=len(to_accept),
            summary=_plural(len(today_work), "ativo", "ativos"),
        ),
    )


def _kds(user, base: str, label: str, now: datetime, out: _Collected) -> None:
    """Cozinha: pedido de estação que passou da meta da estação."""
    from shopman.backstage.models import KDSTicket
    from shopman.backstage.projections import kds as kds_projection

    today = timezone.localdate()
    tickets = list(
        KDSTicket.objects.filter(
            status__in=kds_projection.ACTIVE_TICKET_STATUSES,
            kds_instance__is_active=True,
        )
        .exclude(kds_instance__type="expedition")
        .select_related("kds_instance")
        .order_by("created_at")
    )
    # Origem e estoque em lote, como o quadro da estação: custa o mesmo com 3 ou 15 pedidos (#5276).
    by_session = kds_projection._resolve_ticket_sources(tickets)
    on_today = []
    for ticket in tickets:
        source = by_session.get(ticket.session_key) if ticket.session_key else None
        # Mesma régua do quadro da estação: hoje inclui backlog; encomenda futura não.
        if kds_projection._due_today(source, today=today):
            on_today.append((ticket, source))

    overdue = [
        (ticket, source)
        for ticket, source in on_today
        if (now - ticket.created_at).total_seconds() >= ticket.kds_instance.target_time_minutes * 60
    ]
    picking = [ticket for ticket, _ in overdue if ticket.kds_instance.type == "picking"]
    stock = (
        kds_projection._stock_snapshot(item.get("sku") for t in picking for item in (t.items or []))
        if picking
        else None
    )

    late = 0
    for ticket, source in overdue:
        instance = ticket.kds_instance
        target = instance.target_time_minutes * 60
        elapsed = (now - ticket.created_at).total_seconds()
        late += 1
        card = kds_projection._build_ticket(ticket, instance, source=source, stock=stock)
        items = ", ".join(f"{item.qty}x {item.name}" for item in card.items[:3])
        if len(card.items) > 3:
            items += "..."
        title = f"Pedido {_called_code(card.order_ref)} atrasado"
        out.items.append(
            HubQueueItemProjection(
                key=f"kds:ticket:{ticket.pk}",
                app="kds",
                app_label=label,
                kind="ticket_late",
                title=f"{title}: {items}" if items else title,
                detail=f"Estação {instance.name} · meta {instance.target_time_minutes} min",
                waiting_since=_iso(ticket.created_at),
                due_at="",
                due_label="",
                due_style="",
                due_clock="",
                time_mode="since",
                attention=True,
                action_label="Abrir estação",
                url=_join_url(base, quote(instance.ref, safe="")),
                slack_seconds=int(target - elapsed),
            )
        )

    out.statuses["kds"] = HubAppStatusProjection(
        attention=_plural(late, "pedido atrasado", "pedidos atrasados") if late else "",
        attention_count=late,
        summary=_plural(len(on_today), "pedido nas estações", "pedidos nas estações"),
    )


def _preorders(user, base: str, label: str, now: datetime, out: _Collected) -> None:
    """PDV: encomenda de retirada para hoje, com a janela começando na próxima hora."""
    from shopman.backstage.projections.preorders import build_preorder_list

    today = timezone.localdate()
    listing = build_preorder_list(date_from=today, date_to=today)
    cards = [card for day in listing.days for card in day.orders]
    open_pickups = [
        card
        for card in cards
        if card.fulfillment_type == "pickup" and card.situation not in ("delivered", "out_for_delivery")
    ]
    due_now = 0
    tz = timezone.get_current_timezone()
    for card in open_pickups:
        if not card.window_start:
            continue
        clock = _CLOCK_RE.match(card.window_start)
        if clock is None:
            continue
        hour, minute = int(clock.group(1)), int(clock.group(2) or 0)
        starts_at = timezone.make_aware(datetime.combine(today, time(hour, minute)), tz)
        slack = (starts_at - now).total_seconds()
        if starts_at - now > PREORDER_HORIZON:
            continue
        due_now += 1
        detail_parts = [card.items_summary]
        if card.payment_state == "to_receive" and card.balance_display:
            detail_parts.append(f"a receber {card.balance_display}")
        out.items.append(
            HubQueueItemProjection(
                key=f"pos:preorder:{card.ref}",
                app="pos",
                app_label=label,
                kind="preorder_pickup",
                title=f"Encomenda de {card.customer_name} para retirar" if card.customer_name else "Encomenda para retirar",
                detail=" · ".join(part for part in detail_parts if part),
                waiting_since="",
                due_at=_iso(starts_at),
                due_label="retira às",
                due_style="clock",
                due_clock=card.window_start,
                time_mode="until",
                attention=_attention(slack, time_mode="until"),
                action_label="Abrir encomenda",
                url=_join_url(base, f"preorders/{quote(card.ref, safe='')}"),
                slack_seconds=int(slack),
            )
        )

    out.statuses["pos"] = _merge_status(
        out.statuses.get("pos"),
        HubAppStatusProjection(
            # Fora do número da Central: a encomenda de retirada espera o CLIENTE chegar,
            # não um gesto de quem opera (o critério está em `HubAppStatusProjection`).
            attention=f"{due_now} para retirar na próxima hora" if due_now else "",
            summary=_plural(len(open_pickups), "encomenda para retirar hoje", "encomendas para retirar hoje"),
        ),
    )


def _production(user, base: str, label: str, now: datetime, out: _Collected) -> None:
    """Produção: lote em produção que passou do tempo da receita (o "atrasado" do painel)."""
    from shopman.craftsman.models import WorkOrder

    from shopman.backstage.projections import production as production_projection

    started = list(
        WorkOrder.objects.filter(status=WorkOrder.Status.STARTED).select_related("recipe").order_by("started_at", "created_at")
    )
    late = 0
    for wo in started:
        if not production_projection._is_late_started(wo):
            continue
        late += 1
        started_at = wo.started_at or wo.created_at
        target = production_projection._target_minutes(wo)
        elapsed = (now - started_at).total_seconds()
        recipe_name = wo.recipe.name or wo.recipe.output_sku or wo.recipe.ref
        query = {"q": wo.ref}
        if wo.target_date:
            query["date"] = wo.target_date.isoformat()
        out.items.append(
            HubQueueItemProjection(
                key=f"production:work_order:{wo.ref}",
                app="production",
                app_label=label,
                kind="work_order_late",
                title=f"Lote de {recipe_name} passou do tempo",
                detail=f"{wo.ref} · em produção desde {_clock(started_at)} · meta {target} min",
                waiting_since=_iso(started_at),
                due_at="",
                due_label="",
                due_style="",
                due_clock="",
                time_mode="since",
                attention=True,
                action_label="Finalizar o lote",
                url=_join_url(base, "close", query),
                slack_seconds=int(target * 60 - elapsed),
            )
        )

    today_orders = WorkOrder.objects.filter(target_date=timezone.localdate()).exclude(status=WorkOrder.Status.VOID)
    total = today_orders.count()
    finished = today_orders.filter(status=WorkOrder.Status.FINISHED).count()
    out.statuses["production"] = _merge_status(
        out.statuses.get("production"),
        HubAppStatusProjection(
            attention=_plural(late, "lote passou do tempo", "lotes passaram do tempo") if late else "",
            attention_count=late,
            # Todo bloco tem estado (prévia v4): dia sem lote também é um fato.
            summary=f"{finished} de {_plural(total, 'lote finalizado hoje', 'lotes finalizados hoje')}"
            if total
            else "Nenhum lote para hoje",
        ),
    )


def _marketing(user, base: str, label: str, now: datetime, out: _Collected) -> None:
    """Marketing: anúncio esperando decisão, antes de caducar."""
    if not (permissions.is_superuser(user) or user.has_perm("shop.approve_marketing_announcements")):
        # Quem só vê o Marketing não decide anúncio: o item não é dele.
        return
    from shopman.backstage.projections.marketing import _platform_label
    from shopman.shop.models import Announcement, AnnouncementStatus

    pending = [
        announcement
        for announcement in Announcement.objects.filter(status=AnnouncementStatus.PENDING_REVIEW)
        .select_related("rule", "template")
        .order_by("created_at")
        if not announcement.is_expired(now=now)
    ]
    for announcement in pending:
        name = (
            (announcement.rule.name if announcement.rule_id else "")
            or (announcement.template.name if announcement.template_id else "")
            or "anúncio avulso"
        )
        platforms = ", ".join(_platform_label(platform) for platform in (announcement.platforms or []))
        audience_total = int((announcement.audience or {}).get("total") or 0)
        detail_parts = [platforms]
        if audience_total:
            detail_parts.append(_plural(audience_total, "pessoa", "pessoas"))
        expires = announcement.expires_at
        if expires is not None:
            slack = (expires - now).total_seconds()
            time_mode = "until"
        else:
            slack = _NO_DEADLINE_SLACK
            time_mode = "since"
        out.items.append(
            HubQueueItemProjection(
                key=f"marketing:announcement:{announcement.pk}",
                app="marketing",
                app_label=label,
                kind="announcement_review",
                title=f"Anúncio para decidir: {name}",
                detail=" · ".join(part for part in detail_parts if part),
                waiting_since=_iso(announcement.created_at),
                due_at=_iso(expires),
                due_label="decide até" if expires is not None else "",
                due_style="clock" if expires is not None else "",
                due_clock=_clock(expires),
                time_mode=time_mode,
                attention=_attention(slack, time_mode=time_mode),
                action_label="Revisar",
                url=_join_url(base, f"announcements/{announcement.pk}"),
                slack_seconds=int(slack),
            )
        )



def _alerts(user, urls: dict[str, str], labels: dict[str, str], now: datetime, out: _Collected) -> None:
    """Avisos: alerta não visto, de erro ou crítico, que tem lugar num app."""
    from shopman.backstage.models import OperatorAlert
    from shopman.backstage.projections.alerts import _alert_actions, readable_message
    from shopman.backstage.services import alerts as alert_service

    can_orders = permissions.can_manage_orders(user) and urls.get("gestor")
    can_production = permissions.can_operate_production(user) and urls.get("production")
    if not (can_orders or can_production):
        return

    rows = (
        alert_service._active_for(user)
        .filter(acknowledged=False, severity__in=("error", "critical"))
        .exclude(type__in=_ALERTS_SHOWN_BY_THEIR_SOURCE)[:50]
    )
    counts: dict[str, int] = {}
    for alert in rows:
        app = ""
        surface = ""
        if alert.type in OperatorAlert.PRODUCTION_TYPES:
            # Alerta de produção carrega o ref do LOTE em ``order_ref``: nunca vira "Abrir o
            # pedido" no Gestor. Sem a Produção, ele fica no sino de quem a opera.
            app, surface = ("production", "production") if can_production else ("", "")
        elif can_orders and (alert.audience == "orders" or alert.order_ref) and alert.type not in alert_service.ORDERS_SCOPE_EXCLUDED:
            app, surface = "gestor", "orders"
        if not app:
            continue
        target_date = ""
        if app == "production" and alert.order_ref:
            from shopman.craftsman.models import WorkOrder

            wo_date = WorkOrder.objects.filter(ref=alert.order_ref).values_list("target_date", flat=True).first()
            target_date = wo_date.isoformat() if wo_date else ""
        open_actions = [
            action
            for action in _alert_actions(alert, target_date=target_date, surface=surface)
            if action.kind == "open_alert_context"
        ]
        if not open_actions:
            continue
        action = open_actions[0]
        counts[app] = counts.get(app, 0) + 1
        critical = alert.severity == "critical"
        out.items.append(
            HubQueueItemProjection(
                key=f"{app}:alert:{alert.pk}",
                app=app,
                app_label=labels[app],
                kind="alert",
                title=alert.get_type_display(),
                detail=_truncate(readable_message(alert.message)),
                waiting_since=_iso(alert.created_at),
                due_at="",
                due_label="",
                due_style="",
                due_clock="",
                time_mode="since",
                attention=critical,
                action_label=action.label,
                # O aviso que se resolve noutro app já vem com o endereço inteiro.
                url=action.href if action.href.startswith(("http://", "https://")) else _join_url(urls[app], action.href),
                # Crítico vai para o topo; erro entra no meio, atrás do que estourou a meta.
                slack_seconds=-3600 if critical else DUE_SOON_SECONDS,
            )
        )
    for app, count in counts.items():
        out.statuses[app] = _merge_status(
            out.statuses.get(app),
            HubAppStatusProjection(attention=_plural(count, "aviso", "avisos"), attention_count=count),
        )


# ── Só estado (o bloco do app, sem item na fila) ──────────────────────────────
#
# Estas fontes não põem item na fila: dizem o estado do app no bloco dele, com a MESMA
# leitura que o app de destino faz. Fonte que não existe não vira número.


def cash_desk_line() -> tuple[str, bool]:
    """A gaveta está aberta? ("Caixa aberto", ``True``) ou ("Caixa fechado", ``False``).

    ``cashman.Shift`` aberto; nunca valor, o fechamento é às cegas. É a mesma leitura no
    bloco do PDV e na faixa "Hoje" da Central.
    """
    from django.apps import apps

    Shift = apps.get_model("cashman", "Shift")
    open_shifts = Shift.objects.filter(status=Shift.Status.OPEN).count()
    if open_shifts:
        return ("Caixa aberto" if open_shifts == 1 else f"{open_shifts} caixas abertos"), True
    return "Caixa fechado", False


def _pos_cash(user, base: str, label: str, now: datetime, out: _Collected) -> None:
    """PDV: a gaveta está aberta?"""
    text, is_open = cash_desk_line()
    status = HubAppStatusProjection(positive=text) if is_open else HubAppStatusProjection(summary=text)
    # O caixa vem antes das encomendas na linha do bloco.
    current = out.statuses.get("pos")
    out.statuses["pos"] = status if current is None else _merge_status(status, current)


def _marketing_status(user, base: str, label: str, now: datetime, out: _Collected) -> None:
    """Marketing: quantas decisões a fila do app tem (#1420) e quantas campanhas estão ligadas."""
    from shopman.backstage.projections.marketing_decisions import build_decision_queue

    decisions = build_decision_queue(now=now)
    pending = len(decisions.items)
    out.statuses["marketing"] = _merge_status(
        out.statuses.get("marketing"),
        HubAppStatusProjection(
            attention=_plural(pending, "decisão", "decisões") if pending else "",
            attention_count=pending,
            summary=_plural(decisions.active_campaign_count, "campanha ligada", "campanhas ligadas")
            if decisions.active_campaign_count
            else "Nenhuma campanha ligada",
        ),
    )


def _purchase_status(user, base: str, label: str, now: datetime, out: _Collected) -> None:
    """Compras: solicitações abertas da Produção e pedidos aguardando entrega.

    A mesma marca que o quadro do Compras lê (``metadata.purchase.request_status``):
    ``sent`` é o pedido em aberto, que o recebimento ou o cancelamento encerram. Um
    pedido é um ``request_ref``; insumo enviado sem ``request_ref`` conta como um pedido.
    """
    from django.apps import apps

    from shopman.backstage.projections.purchase import _purchase_meta, _purchase_request_status
    from shopman.shop.services.receiving_position import is_uncounted

    Material = apps.get_model("buyman", "Material")
    on_the_way: set[str] = set()
    requested = 0
    for material in Material.objects.filter(is_active=True).only("sku", "metadata"):
        meta = _purchase_meta(material)
        if _purchase_request_status(material) == "sent":
            ref = str(meta.get("request_ref") or "").strip()
            on_the_way.add(ref or f"sku:{material.sku}")
        # A Produção solicitou e o Compras ainda não pediu ao fornecedor.
        if not is_uncounted(material):
            requested += sum(
                1
                for entry in meta.get("internal_requests") or ()
                if isinstance(entry, dict) and entry.get("status") == "open"
            )
    parts = []
    if requested:
        parts.append(_plural(requested, "solicitação da Produção", "solicitações da Produção"))
    if on_the_way:
        parts.append(_plural(len(on_the_way), "pedido a caminho", "pedidos a caminho"))
    out.statuses["purchase"] = HubAppStatusProjection(
        # Todo bloco tem estado (prévia v4): sem pedido, o estado calmo diz isso.
        summary=" · ".join(parts) if parts else "Nenhum pedido em andamento",
    )


#: Quanto tempo a Central guarda o número de vendas do B.I. (a fila relê a cada 30 s).
BI_STATUS_CACHE_SECONDS = 300


def _bi_status(user, base: str, label: str, now: datetime, out: _Collected) -> None:
    """B.I.: as vendas da janela padrão do app (28 dias até hoje) e a variação contra a anterior.

    É o faturamento conciliado da série diária (``sales_series.daily_sales``), a mesma
    leitura do painel de vendas. Nada de caixa: fechamento é às cegas.
    """
    from django.core.cache import cache

    from shopman.backstage.projections.bi_production import DEFAULT_WINDOW_DAYS, _normalize_window, _previous_window
    from shopman.backstage.projections.sales_series import daily_sales

    date_from, date_to = _normalize_window(None, None)
    key = f"hub:bi_sales:{date_from.isoformat()}:{date_to.isoformat()}"

    def compute() -> tuple[int, int]:
        prev_from, prev_to = _previous_window(date_from, date_to)
        current = sum(day.revenue_q for day in daily_sales(date_from, date_to).values())
        previous = sum(day.revenue_q for day in daily_sales(prev_from, prev_to).values())
        return current, previous

    current, previous = cache.get_or_set(key, compute, BI_STATUS_CACHE_SECONDS)
    if not current and not previous:
        out.statuses["bi"] = HubAppStatusProjection(summary=f"Sem vendas nos últimos {DEFAULT_WINDOW_DAYS} dias")
        return
    summary = f"{DEFAULT_WINDOW_DAYS}D: {_compact_money(current)}"
    if previous:
        change = round((current - previous) * 100 / previous)
        summary += f" ({_signed_percent(change)})"
    out.statuses["bi"] = HubAppStatusProjection(summary=summary)


def _store_status(user, base: str, label: str, now: datetime, out: _Collected) -> None:
    """Loja online: aberta agora (horário do ``Shop`` e o canal da loja ligado) e pedidos de hoje."""
    from django.conf import settings
    from shopman.orderman.models import Order

    from shopman.shop.projections.channel_state import accepting_orders
    from shopman.shop.services.business_calendar import current_business_state, format_next_opening

    channel_ref = settings.SHOPMAN_STOREFRONT_CHANNEL_REF
    state = current_business_state(now=now)
    local_now = timezone.localtime(now)
    day_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    orders_today = (
        Order.objects.filter(channel_ref=channel_ref, created_at__gte=day_start, created_at__lt=day_start + timedelta(days=1))
        .exclude(status__in=("cancelled", "returned"))
        .count()
    )
    orders = _plural(orders_today, "pedido hoje", "pedidos hoje")
    if not state.is_open:
        reopens = format_next_opening(state.next_open_at, now=now)
        out.statuses["loja"] = HubAppStatusProjection(
            summary=" · ".join(part for part in ("Fechada", f"abre {reopens}" if reopens else "", orders) if part),
        )
    elif not accepting_orders(channel_ref):
        out.statuses["loja"] = HubAppStatusProjection(summary=f"Aberta, pedidos online desligados · {orders}")
    else:
        out.statuses["loja"] = HubAppStatusProjection(positive="Aberta", summary=orders)


def _compact_money(value_q: int) -> str:
    """Centavos em R$ para o bloco: "R$ 208,6 mil", "R$ 1,2 mi", "R$ 950"."""
    reais = value_q / 100
    if abs(reais) >= 1_000_000:
        text, unit = f"{reais / 1_000_000:.1f}", " mi"
    elif abs(reais) >= 1_000:
        text, unit = f"{reais / 1_000:.1f}", " mil"
    else:
        return f"R$ {round(reais)}"
    return f"R$ {text.replace('.', ',').removesuffix(',0')}{unit}"


def _signed_percent(change: int) -> str:
    """A variação com sinal: "+12%", "−11%" (sinal de menos tipográfico), "0%"."""
    if change > 0:
        return f"+{change}%"
    if change < 0:
        return f"\u2212{abs(change)}%"
    return "0%"


def _merge_status(current: HubAppStatusProjection | None, extra: HubAppStatusProjection) -> HubAppStatusProjection:
    if current is None:
        return extra
    return HubAppStatusProjection(
        attention=" · ".join(part for part in (current.attention, extra.attention) if part),
        attention_count=current.attention_count + extra.attention_count,
        summary=" · ".join(part for part in (current.summary, extra.summary) if part),
        positive=" · ".join(part for part in (current.positive, extra.positive) if part),
    )


# ── Montagem ───────────────────────────────────────────────────────────

_Source = Callable[[object, str, str, datetime, _Collected], None]

#: (ref do app, predicado de quem pode agir, fonte). O predicado é o MESMO da porta do app.
_SOURCES: tuple[tuple[str, Callable[[object], bool], _Source], ...] = (
    ("gestor", permissions.can_manage_orders, _orders),
    ("kds", permissions.can_operate_kds, _kds),
    ("pos", permissions.can_operate_pos, _preorders),
    ("production", permissions.can_operate_production, _production),
    ("marketing", permissions.can_manage_campaigns, _marketing),
    # Só estado: o predicado é o mesmo que mostra o bloco do app (o registro da Central, em ``hub.py``).
    ("pos", permissions.can_operate_pos, _pos_cash),
    ("marketing", permissions.can_manage_campaigns, _marketing_status),
    ("purchase", permissions.can_operate_purchase, _purchase_status),
    ("bi", permissions.can_view_bi, _bi_status),
    ("loja", permissions.is_superuser, _store_status),
)


def collect_hub_queue(
    user,
    *,
    urls: dict[str, str],
    labels: dict[str, str],
    now: datetime | None = None,
) -> HubQueueCollection:
    """A fila das filas de ``user``, a linha de estado de cada app que ele abre e a
    pendência mais urgente de cada app (a ação direta da linha do app na Central).

    ``urls`` e ``labels`` vêm do registro da Central: só entra item de app que o operador
    pode abrir E que tem URL configurada.
    """
    now = now or timezone.now()
    out = _Collected()
    for app, can_act, source in _SOURCES:
        base = urls.get(app)
        if not base or not can_act(user):
            continue
        try:
            source(user, base, labels[app], now, out)
        except Exception:
            logger.warning("hub_queue.source_failed app=%s", app, exc_info=True)
    try:
        _alerts(user, urls, labels, now, out)
    except Exception:
        logger.warning("hub_queue.source_failed app=alerts", exc_info=True)

    ordered = tuple(
        sorted(out.items, key=lambda item: (item.slack_seconds, item.waiting_since or item.due_at, item.key))
    )
    return HubQueueCollection(
        queue=HubQueueProjection(total_count=len(ordered), server_now=_iso(now)),
        statuses=out.statuses,
        items=ordered,
    )
