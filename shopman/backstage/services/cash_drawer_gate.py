"""A venda em dinheiro que o livro não prova ter passado com a gaveta fechada vira alerta (#5697).

A linha ``sale`` leva o fato da gaveta que liberou a venda (``payload.drawer``, DEV-2026-1528),
mas só o backstage sabe se o terminal abre a gaveta por software (``can_kick``, em
``pos_hardware``), e por isso a conferência mora aqui, não no ``shop``. :func:`sweep_unproven`
lê o livro: venda com dinheiro na gaveta, em terminal ``can_kick``, sem o fato ou com a leitura
``open`` ou ``unknown``, abre ``OperatorAlert`` (:data:`ALERT_TYPE`) uma vez por caixa e por
falta, para sempre, identificado no rastro técnico (``cash_shift=<id>;drawer=<falta>;``), como a
trava desligada (uma vez por turno e causa). A identidade mora no banco, nunca na memória do
processo. Não grava no livro e não fecha sozinho: a venda que passou não se desfaz.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from django.utils import timezone

from shopman.shop.services.pos_drawer import DRAWER_BLIND_CAUSES, DRAWER_LOCK_OFF_CAUSES

#: A venda em dinheiro sem a gaveta provada fechada (público operação).
ALERT_TYPE = "pos_cash_sale_drawer_unproven"

#: Só a venda recente: a de ontem já foi contada no fechamento.
WINDOW = timedelta(hours=24)

#: A varredura nasceu aqui (23/12/2026, 10h de Brasília), um dia depois de a linha passar a
#: levar o fato: a venda de antes é história, não aviso.
NOT_BEFORE = datetime(2026, 12, 23, 13, 0, tzinfo=UTC)

#: O que falta na linha, e o que a pessoa faz em cada caso.
MISSING, OPEN, UNREAD = "missing", "open", "unknown"

_GESTURES = {
    MISSING: "a tela do PDV não mandou a leitura da gaveta. Recarregue o PDV no balcão desse caixa.",
    OPEN: "a venda foi liberada com a gaveta aberta, pela autorização de um gerente. "
    "Confira com quem liberou o motivo e se a gaveta já fechou.",
    UNREAD: "a tela do PDV não leu a gaveta nessa venda. Se acontecer de novo, recarregue o PDV no balcão desse caixa.",
}
_BLIND = "o sensor da gaveta não respondeu. Confira o cabo da gaveta na impressora."


def sweep_unproven(*, now=None) -> int:
    """Alerta a venda em dinheiro sem a gaveta provada fechada; devolve quantos alertas nasceram."""
    from shopman.cashman.models import Entry

    now = now or timezone.now()
    sales = (
        Entry.objects.filter(kind=Entry.Kind.SALE, amount_q__gt=0, at__gte=max(now - WINDOW, NOT_BEFORE), at__lte=now)
        .select_related("shift__terminal", "operator")
        .order_by("at", "id")
    )
    kicks: dict[int, bool] = {}
    first: dict[tuple[int, str], object] = {}
    for sale in sales:
        terminal = sale.shift.terminal
        if terminal.pk not in kicks:
            kicks[terminal.pk] = _can_kick(terminal)
        gap = gap_of(sale.payload)
        if kicks[terminal.pk] and gap:
            first.setdefault((sale.shift_id, gap), sale)
    return sum(1 for (_shift, gap), sale in first.items() if _raise(sale, gap))


def gap_of(payload) -> str:
    """O que falta na linha ``sale`` para provar a gaveta fechada; vazio quando nada falta."""
    drawer = (payload or {}).get("drawer")
    if not isinstance(drawer, dict):
        return MISSING
    reading = drawer.get("reading")
    if reading == "closed":
        return ""
    return OPEN if reading == "open" else UNREAD


def _can_kick(terminal) -> bool:
    from shopman.backstage.services.pos_hardware import CashDrawerConfig

    return bool(CashDrawerConfig.from_terminal(terminal).surface_payload().get("can_kick"))


def _raise(sale, gap: str) -> bool:
    """Trava o caixa, revalida e só então cria: duas varreduras dão um alerta só."""
    from django.db import transaction
    from shopman.cashman.models import Shift

    from shopman.shop.adapters import alert as alert_adapter
    from shopman.shop.services.observability import create_operator_alert

    key = f"cash_shift={sale.shift_id};drawer={gap};"
    with transaction.atomic():
        locked = Shift.objects.select_for_update().filter(pk=sale.shift_id).select_related("terminal").first()
        # Um por caixa e falta para sempre: o alerta visto ou fechado também segura.
        if locked is None or alert_adapter.recent_exists(
            ALERT_TYPE, locked.opened_at, technical_detail_contains=key, active_only=False
        ):
            return False
        alert = create_operator_alert(
            type=ALERT_TYPE,
            severity="warning",
            stamp_dedupe=False,
            technical_detail=key,
            message=_message(sale, locked, gap),
        )
    return alert is not None


def _message(sale, shift, gap: str) -> str:
    from shopman.utils.formatting import format_clock

    who = sale.operator.get_username() if sale.operator_id else ""
    by = f" por {who}" if who else ""
    return (
        f"Caixa {shift.terminal}, venda em dinheiro do pedido {sale.order_ref} às {format_clock(sale.at)}{by}: "
        f"{_gesture(sale, gap)}"
    )


def _gesture(sale, gap: str) -> str:
    if gap != UNREAD:
        return _GESTURES[gap]
    cause = (sale.payload.get("drawer") or {}).get("cause")
    if cause in DRAWER_LOCK_OFF_CAUSES:
        return f"a trava da gaveta estava desligada, porque {DRAWER_LOCK_OFF_CAUSES[cause]}."
    if cause in DRAWER_BLIND_CAUSES or cause == "sensor_lost":
        return _BLIND
    return _GESTURES[UNREAD]
