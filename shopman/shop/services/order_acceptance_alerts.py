"""O pedido que espera aceite chega no bolso de quem atende (issue #2324).

Dois avisos pessoais, pela mesma via dos outros (``user_notifications``: sino,
SSE e Web Push quando a pessoa ligou os avisos no dispositivo), os dois
``critical``: o Web Push sai com ``Urgency: high``, toca de novo na mesma
notificação e chega também ao dispositivo do PDV, que só recebe o crítico.

* **Pedido novo com prazo de fora** — o canal tem ``external_sla_minutes`` (o
  iFood cancela sozinho em 8 min, contados da criação lá) e o aceite é
  ``manual``. Sem push, o pedido entrava mudo: o som do Gestor só toca com a
  aba aberta e o som ligado, e dois pedidos já caíram assim (DEV-2026-012).
* **Pedido parado** — o ``order.stale_new_alert`` (aos 5 min no iFood) além do
  ``OperatorAlert`` da tela. Substitui o aviso do pedido novo: no bolso fica um
  aviso só por pedido, o mais recente.

Quem recebe: quem tem ``shop.manage_orders`` (a régua do Gestor de pedidos).
Os dois somem quando o pedido sai de ``new`` (aceito, recusado, cancelado pelo
iFood): ``resolve`` é chamado pelo ``lifecycle.dispatch`` a cada fase, e o
``reconcile`` é a rede da leitura do sino. Push ainda na fila de um aviso já
resolvido não sai (``NotificationPushHandler`` lê o lifecycle antes de enviar).

* **Cancelado pelo iFood** (DEV-2026-1154, #5100) — o iFood cancelou o pedido
  (``CAN``): por falta de aceite, a pedido do cliente ou por ele mesmo. Os dois
  avisos acima fecham com o motivo ``order_cancelled`` e este os segue, com o
  motivo que o iFood mandou, para ninguém preparar nem entregar o que já não
  existe. Em 12/12/2026 o 6868 caiu por falta de aceite e o balcão só soube
  depois. Não nasce quando foi a própria loja que pediu o cancelamento por aqui
  (quem pediu já sabe). Fica no sino por um turno (``CANCELLED_NOTICE_TTL``).
* **Cliente pediu cancelamento** (DEV-2026-1164, #5099): a negociação do iFood
  (``HANDSHAKE_DISPUTE``) abre um prazo e o iFood decide sozinho se a loja não
  responder. Antes o pedido só interrompia a tela do Gestor; quem atende pelo
  celular não via nada. Nasce com ``ifood_negotiation_open``, o mesmo prazo da
  negociação no título, e fecha quando o operador responde, o iFood decide, o
  prazo vence (a leitura do sino reconcilia) ou o iFood cancela o pedido
  (``order_cancelled``, DEV-2026-1171).

Corpo fica vazio no Web Push (categoria ``order`` é sensível, ver
``handlers/notification_push._push_payload``): o TÍTULO precisa dizer tudo.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from shopman.orderman.models import Order
from shopman.utils.formatting import format_clock

logger = logging.getLogger(__name__)

ORDER_NEW_AWAITING_ACCEPTANCE = "order_new_awaiting_acceptance"
ORDER_STALE_AWAITING_ACCEPTANCE = "order_stale_awaiting_acceptance"
ORDER_CANCELLED_BY_MARKETPLACE = "order_cancelled_by_marketplace"
IFOOD_NEGOTIATION_OPEN = "ifood_negotiation_open"
#: Os avisos que existem enquanto o pedido espera aceite.
AWAITING_CONDITIONS = (ORDER_NEW_AWAITING_ACCEPTANCE, ORDER_STALE_AWAITING_ACCEPTANCE)
CONDITIONS = (*AWAITING_CONDITIONS, ORDER_CANCELLED_BY_MARKETPLACE, IFOOD_NEGOTIATION_OPEN)
#: O aviso de cancelamento informa um fato: vale pelo resto do turno, contado de quando
#: nasceu, e depois expira.
CANCELLED_NOTICE_TTL = timedelta(hours=12)
#: UserNotification.title tem 200 caracteres; o motivo do iFood é cortado para caber.
_TITLE_MAX = 200
PERMISSION = "shop.manage_orders"
OWNER_ORDERS = "orders"


def source_ref(order_ref: str) -> str:
    return f"order:{order_ref}"


def order_ref_from_source(value: str) -> str:
    head, separator, raw = str(value or "").partition(":")
    return raw if head == "order" and separator and raw else ""


def deep_link(value: str) -> str:
    """O detalhe do pedido no Gestor (relativo à base do app)."""
    order_ref = order_ref_from_source(value)
    return f"/{order_ref}" if order_ref else ""


# ── Os dois avisos ─────────────────────────────────────────────────────


def notify_new_order(order, config) -> int:
    """Pedido novo cujo aceite tem prazo de fora: avisa quem atende. Devolve quantos avisos."""
    confirmation = config.confirmation
    if confirmation.mode != "manual" or int(confirmation.external_sla_minutes or 0) <= 0:
        return 0
    if order.status != Order.Status.NEW:
        return 0
    deadline = external_deadline(order)
    who = _order_label(order)
    if deadline is not None:
        clock = _clock(deadline)
        title = f"{who} novo: aceite até {clock}"
        message = (
            f"{who} chegou e espera aceite. Se ninguém aceitar até {clock}, "
            f"{_canceller(order)} cancela o pedido."
        )
    else:
        title = f"{who} novo: aceite no Gestor"
        message = f"{who} chegou e espera aceite no Gestor de pedidos."
    return _notify(
        order,
        condition=ORDER_NEW_AWAITING_ACCEPTANCE,
        title=title,
        message=message,
        deadline=deadline,
    )


def notify_stale_order(order, *, deadline: datetime | None = None) -> int:
    """O pedido continua em ``new`` na hora do aviso de pedido parado. Devolve quantos avisos.

    ``deadline`` é o prazo de aceite da casa (``auto_cancel``); sem ele, vale o do
    marketplace (``data.ifood.confirm_by``).
    """
    if order.status != Order.Status.NEW:
        return 0
    who = _order_label(order)
    own_deadline = deadline is not None
    deadline = deadline or external_deadline(order)
    if deadline is not None:
        clock = _clock(deadline)
        if own_deadline:
            title = f"{who} sem aceite: cancela sozinho às {clock}"
            message = (
                f"{who} espera aceite. Se ninguém aceitar até {clock}, ele é cancelado "
                "sozinho e o que o cliente pagou é devolvido."
            )
        else:
            canceller = _canceller(order)
            title = f"{who} sem aceite: {canceller} cancela às {clock}"
            message = (
                f"{who} espera aceite. Se ninguém aceitar até {clock}, {canceller} "
                "cancela o pedido."
            )
    else:
        minutes = max(1, int((timezone.now() - order.created_at).total_seconds() // 60))
        title = f"{who} espera aceite há {minutes} min"
        message = f"{who} espera aceite há {minutes} min. O cliente está esperando a resposta."
    created = _notify(
        order,
        condition=ORDER_STALE_AWAITING_ACCEPTANCE,
        title=title,
        message=message,
        deadline=deadline,
    )
    # No bolso fica um aviso só por pedido: o lembrete substitui o do pedido novo.
    _close(ORDER_NEW_AWAITING_ACCEPTANCE, order.ref, outcome_code="superseded_by_stale")
    return created


def notify_marketplace_cancellation(order, *, reason: str, applied: bool = True) -> int:
    """O iFood cancelou o pedido: quem atende fica sabendo na hora, com o motivo dele.

    reason é o motivo que o iFood mandou (CANCEL_REASON). applied=False
    quando o pedido não pôde ser cancelado aqui: ainda ativo (pode sair para
    entrega, o caso mais perigoso) ou já encerrado (concluído, devolvido). Devolve
    quantos avisos nasceram.
    """
    who = _order_label(order)
    reason = str(reason or "").strip().rstrip(".")
    reason = f"{reason[:1].lower()}{reason[1:]}"
    head = f"{who} cancelado: "
    # Só o título é cortado (limite do campo); a mensagem leva o motivo inteiro.
    short = reason
    if len(head) + len(short) > _TITLE_MAX:
        short = short[: _TITLE_MAX - len(head) - 1].rstrip() + "…"
    title = f"{head}{short}" if reason else f"{who} cancelado no iFood"
    said = f"{who} foi cancelado no iFood: {reason}." if reason else f"{who} foi cancelado no iFood."
    status = order.get_status_display().lower()
    if applied:
        message = f"{said} Não prepare nem entregue. Se o preparo já começou, pare."
    elif order.status in Order.TERMINAL_STATUSES:
        message = f"{said} Aqui ele já estava {status}: confira no Portal do iFood o que muda para a loja."
    else:
        message = (
            f"{said} Aqui ele ainda está {status}. "
            "Não entregue: confira no Portal do iFood e encerre o pedido aqui."
        )
    return _notify(
        order,
        condition=ORDER_CANCELLED_BY_MARKETPLACE,
        title=title,
        message=message,
        deadline=timezone.now() + CANCELLED_NOTICE_TTL,
    )


@transaction.atomic
def sync_negotiation(order) -> int:
    """O aviso pessoal acompanha a negociação do iFood: nasce, fecha e reabre.

    Chamado pelo ``ifood_handshake.sync_alert`` depois de cada mudança de estado e
    pela leitura do sino (``reconcile``), que é a rede quando o prazo vence sem
    evento. Devolve quantos avisos nasceram. Um aviso por pedido: a negociação
    nova substitui a anterior ainda ativa, com o prazo mais curto.
    """
    from shopman.shop.models import UserNotification
    from shopman.shop.models.user_notification import ACTIVE_NOTIFICATION_STATES
    from shopman.shop.services import ifood_handshake

    # Quem chama leu o pedido antes, e outra mudança pode ter sido gravada desde
    # então (o web respondendo uma negociação, o poll gravando outra): decidir sobre
    # a leitura antiga fecharia o aviso da negociação nova. A trava é a das escritas.
    order = Order.objects.select_for_update().filter(pk=order.pk).first()
    if order is None:
        return 0
    opened = ifood_handshake.open_negotiation(order)
    active = UserNotification.objects.filter(
        source_condition=IFOOD_NEGOTIATION_OPEN,
        source_ref=source_ref(order.ref),
        lifecycle__in=ACTIVE_NOTIFICATION_STATES,
    )
    alerted = _alerted_dispute(active)
    if opened is None:
        return _close(
            IFOOD_NEGOTIATION_OPEN,
            order.ref,
            outcome_code=ifood_handshake.negotiation_outcome(order, dispute_id=alerted),
        )
    dispute_id, raw, deadline = opened
    if dispute_id == alerted and active.exists():
        version = active.values_list("source_version", flat=True).first() or 1
    else:
        if active.exists():
            # O aviso anterior fecha pelo que de fato aconteceu com a disputa dele;
            # só a troca para outra negociação ainda aberta é que a substitui.
            outcome = ifood_handshake.negotiation_outcome(order, dispute_id=alerted)
            _close(
                IFOOD_NEGOTIATION_OPEN,
                order.ref,
                outcome_code="superseded_by_new_negotiation" if outcome == "negotiation_open" else outcome,
            )
        version = _next_negotiation_version(order)
    title, message = _negotiation_text(order, raw, deadline)
    return _notify(
        order,
        condition=IFOOD_NEGOTIATION_OPEN,
        title=title,
        message=message,
        deadline=deadline,
        version=version,
        action_data={"dispute_id": dispute_id},
    )


def _negotiation_text(order, raw, deadline) -> tuple[str, str]:
    """Título e mensagem da negociação aberta: o assunto, o prazo e o gesto."""
    who = _order_label(order)
    clock = _clock(deadline)
    partial = raw.get("action") == "PARTIAL_CANCELLATION"
    kind = "cancelamento parcial" if partial else "cancelamento"
    outcome = {
        "ACCEPT_CANCELLATION": "o iFood cancela",
        "REJECT_CANCELLATION": "o pedido segue",
    }.get(raw.get("timeoutAction"), "o iFood decide sozinho")
    if partial and outcome == "o iFood cancela":
        outcome = "o iFood cancela o que o cliente pediu"
    title = f"{who}: cliente pediu {kind}, responda até {clock}"
    message = (
        f"O cliente pediu o {kind} deste pedido. Se ninguém responder até {clock}, "
        f"{outcome}. Abra o Gestor de pedidos e responda."
    )
    return title, message


def resolve(order) -> int:
    """O pedido saiu de ``new``: os avisos de aceite fecham com o motivo (``order_<status>``)."""
    if order.status == Order.Status.NEW:
        return 0
    from shopman.shop.models import UserNotification
    from shopman.shop.models.user_notification import ACTIVE_NOTIFICATION_STATES

    outcome = f"order_{order.status}"
    # Roda a cada etapa de todo pedido, e quase nunca há aviso: só trava o que existe.
    still_open = set(
        UserNotification.objects.filter(
            source_condition__in=AWAITING_CONDITIONS,
            source_ref=source_ref(order.ref),
            lifecycle__in=ACTIVE_NOTIFICATION_STATES,
        ).values_list("source_condition", flat=True)
    )
    return sum(
        _close(condition, order.ref, outcome_code=outcome) for condition in AWAITING_CONDITIONS if condition in still_open
    )


def reconcile(source_condition: str, value: str) -> int:
    """Rede de recuperação na leitura do sino: fecha o aviso cuja causa acabou."""
    from shopman.shop.models import NotificationLifecycle
    from shopman.shop.services.user_notifications import reconcile_condition

    order_ref = order_ref_from_source(value)
    order = Order.objects.filter(ref=order_ref).first() if order_ref else None
    if order is None:
        return reconcile_condition(
            source_condition=source_condition,
            source_ref=value,
            state=NotificationLifecycle.EXPIRED,
            outcome_code="order_missing",
        )
    if source_condition == IFOOD_NEGOTIATION_OPEN:
        return _reconcile_negotiation(order.pk, value)
    if source_condition == ORDER_CANCELLED_BY_MARKETPLACE:
        # O fato não acaba: o aviso vale pelo turno, contado de quando nasceu, e então expira.
        from django.db.models import Min

        from shopman.shop.models import UserNotification

        born = UserNotification.objects.filter(
            source_condition=source_condition, source_ref=value,
        ).aggregate(first=Min("created_at"))["first"]
        if born is not None and timezone.now() - born < CANCELLED_NOTICE_TTL:
            return 0
        return reconcile_condition(
            source_condition=source_condition,
            source_ref=value,
            state=NotificationLifecycle.EXPIRED,
            outcome_code="notice_ttl",
        )
    if order.status != Order.Status.NEW:
        return reconcile_condition(
            source_condition=source_condition,
            source_ref=value,
            state=NotificationLifecycle.RESOLVED,
            outcome_code=f"order_{order.status}",
        )
    return 0


@transaction.atomic
def _reconcile_negotiation(order_pk, value: str) -> int:
    """A rede do sino para a negociação, sob a mesma trava do ``sync_negotiation``."""
    from shopman.shop.models import NotificationLifecycle, UserNotification
    from shopman.shop.models.user_notification import ACTIVE_NOTIFICATION_STATES
    from shopman.shop.services import ifood_handshake
    from shopman.shop.services.user_notifications import reconcile_condition

    order = Order.objects.select_for_update().filter(pk=order_pk).first()
    if order is None or ifood_handshake.open_negotiation(order) is not None:
        return 0
    active = UserNotification.objects.filter(
        source_condition=IFOOD_NEGOTIATION_OPEN, source_ref=value,
        lifecycle__in=ACTIVE_NOTIFICATION_STATES,
    )
    outcome = ifood_handshake.negotiation_outcome(order, dispute_id=_alerted_dispute(active))
    return reconcile_condition(
        source_condition=IFOOD_NEGOTIATION_OPEN,
        source_ref=value,
        state=NotificationLifecycle.EXPIRED if outcome == "negotiation_expired"
        else NotificationLifecycle.RESOLVED,
        outcome_code=outcome,
    )


def external_deadline(order) -> datetime | None:
    """Quando o marketplace cancela o pedido sozinho (``data.ifood.confirm_by``)."""
    raw = str(((order.data or {}).get("ifood") or {}).get("confirm_by") or "").strip()
    if not raw:
        return None
    moment = parse_datetime(raw)
    if moment is None:
        return None
    return moment if timezone.is_aware(moment) else timezone.make_aware(moment)


# ── Internos ───────────────────────────────────────────────────────────


def _alerted_dispute(active) -> str:
    """A disputa que o aviso ativo acompanhava, para fechar pelo motivo certo."""
    row = active.only("action_data").order_by("pk").first()
    return str(((row.action_data or {}) if row else {}).get("dispute_id") or "")


def _next_negotiation_version(order) -> int:
    """A versão do próximo aviso: a maior já vista neste pedido mais um.

    Não deriva do id da disputa: hash colide e deixaria o prazo da negociação
    anterior no sino. O contador do pedido é único e cresce a cada troca."""
    from django.db.models import Max

    from shopman.shop.models import UserNotification

    top = UserNotification.objects.filter(
        source_condition=IFOOD_NEGOTIATION_OPEN,
        source_ref=source_ref(order.ref),
    ).aggregate(top=Max("source_version"))["top"]
    return int(top or 0) + 1


def _notify(order, *, condition: str, title: str, message: str, deadline: datetime | None,
            version: int = 1, action_data: dict | None = None) -> int:
    from django.contrib.auth import get_user_model

    from shopman.shop.models import NotificationCategory, NotificationSeverity
    from shopman.shop.services.user_notifications import create_condition_alert

    managers = get_user_model().objects.with_perm(
        PERMISSION,
        is_active=True,
        backend="django.contrib.auth.backends.ModelBackend",
    )
    created = 0
    for manager in managers.iterator():
        result = create_condition_alert(
            user=manager,
            category=NotificationCategory.ORDER,
            title=title,
            message=message,
            source_condition=condition,
            source_ref=source_ref(order.ref),
            source_version=version,
            action_data={"order_ref": order.ref, **(action_data or {})},
            severity=NotificationSeverity.CRITICAL,
            owner_role=OWNER_ORDERS,
            expires_at=deadline,
        )
        created += int(result.created)
    return created


def _close(condition: str, order_ref: str, *, outcome_code: str) -> int:
    from shopman.shop.models import NotificationLifecycle
    from shopman.shop.services.user_notifications import reconcile_condition

    return reconcile_condition(
        source_condition=condition,
        source_ref=source_ref(order_ref),
        state=NotificationLifecycle.RESOLVED,
        outcome_code=outcome_code,
    )


def _order_label(order) -> str:
    """Como quem atende chama o pedido: o número do iFood, ou o ref da casa."""
    ifood = (order.data or {}).get("ifood") or {}
    display_id = str(ifood.get("display_id") or "").strip()
    if ifood:
        return f"Pedido iFood {display_id or order.ref}"
    return f"Pedido {order.ref}"


def _canceller(order) -> str:
    return "o iFood" if (order.data or {}).get("ifood") else "o marketplace"


def _clock(moment: datetime) -> str:
    return format_clock(moment)


__all__ = [
    "AWAITING_CONDITIONS",
    "CANCELLED_NOTICE_TTL",
    "CONDITIONS",
    "IFOOD_NEGOTIATION_OPEN",
    "ORDER_CANCELLED_BY_MARKETPLACE",
    "ORDER_NEW_AWAITING_ACCEPTANCE",
    "ORDER_STALE_AWAITING_ACCEPTANCE",
    "deep_link",
    "external_deadline",
    "notify_marketplace_cancellation",
    "notify_new_order",
    "notify_stale_order",
    "reconcile",
    "resolve",
    "source_ref",
    "sync_negotiation",
]
