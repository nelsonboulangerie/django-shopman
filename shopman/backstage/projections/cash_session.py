"""CashSessionReportProjection — leitura X/Z e histórico de turnos do dia, sobre o livro.

Read model da antesala do PDV (ADMIN-ROLE-PLAN WP-ADM-4, benchmark Odoo POS):

- **Leitura X** — parcial do turno ABERTO do operador: fundo de troco, movimentos
  (sangria/suprimento), contagem de vendas e vendas por método.
- **Leitura Z** — fechamento de cada turno FECHADO do dia: fundo de troco, valor
  CONTADO (contagem cega), movimentos e totais operacionais de vendas.
- **Histórico do dia** — totais agregados de turnos e vendas.

Duas fontes, cada uma dona da sua pergunta (ADR-022):

- **``cashman``** (o livro do turno): fundo de troco (``float_in``), movimentos
  (``cash_out``/``cash_in``), contagem (``count`` + correções) e QUAIS vendas
  passaram por este turno (``sale``/``cod_settled``/``refund``, por ``order_ref``
  e ``payment_ref``).
- **``payman``** (o livro de pagamentos): QUANTO cada venda recebeu, por método.
  A linha ``sale`` aponta os intents (``payment_ref`` e ``payload.intents``); o
  valor e o método vêm de lá. Uma linha sem intent resolvível (dado antigo,
  seed) entra pelo efeito em dinheiro da própria linha, e só como dinheiro.

⚠️ BLIND COUNT (anti-fraude): o PDV NUNCA expõe o valor ESPERADO da gaveta —
nem no X (turno aberto), nem no Z (turno fechado). A conferência (esperado vs
contado vs diferença) é da retaguarda (Admin/Unfold, ``cashman.audit_shift``).
Aqui, o Z mostra o que o operador CONTOU e o que a operação registrou, nada
derivável do esperado. Por construção: esta projection nunca chama
``cashman.services.balance``/``expected_before_count``/``difference``.

Never imports from ``shopman.backstage.views.*``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from django.utils import timezone
from shopman.utils.monetary import format_money

from shopman.backstage.presentation.status import payment_method_label

logger = logging.getLogger(__name__)

_METHOD_ORDER = ("cash", "pix", "card", "external")


# ── Projections ────────────────────────────────────────────────────────


@dataclass(frozen=True)
class MovementRowProjection:
    """A manual drawer movement inside a shift."""

    #: A linha do livro (``cashman.Entry.pk``) — é por ela que a superfície pede
    #: a segunda via do comprovante (GET ``cash/entry/<id>/receipt/?reprint=1``).
    entry_id: int
    kind: str  # "sangria" | "suprimento" (vocabulário do balcão; o livro diz cash_out/cash_in)
    kind_label: str  # "Saída de caixa" | "Entrada de caixa"
    amount_q: int  # sempre positivo; a direção vem do `kind`
    amount_display: str
    reason: str
    created_by: str
    created_at: str  # ISO datetime


@dataclass(frozen=True)
class SalesByMethodRowProjection:
    """Sales received by one payment method within a shift."""

    method: str  # "cash" | "pix" | "card" | "external"
    method_label: str
    orders_count: int
    amount_q: int
    amount_display: str


@dataclass(frozen=True)
class ShiftReadingProjection:
    """One shift's operational reading (X when open, Z when closed).

    BLIND: never carries the expected drawer amount nor the variance — the
    reconciliation lives in the backoffice, not at the terminal.
    """

    shift_id: int
    status: str  # "open" | "closed"
    terminal_ref: str
    terminal_label: str
    operator: str
    opened_at: str  # ISO datetime
    closed_at: str  # ISO datetime, "" while open
    opening_amount_q: int
    opening_amount_display: str
    counted_amount_q: int | None  # blind count; None while open
    counted_amount_display: str  # "" while open
    movements: tuple[MovementRowProjection, ...]
    movements_in_q: int  # suprimentos
    movements_in_display: str
    movements_out_q: int  # sangrias
    movements_out_display: str
    sales_count: int
    sales_total_q: int
    sales_total_display: str
    sales_by_method: tuple[SalesByMethodRowProjection, ...]
    notes: str  # "" while open
    #: Vendas feitas sem conexão que entraram com ajuste neste turno (valeu o
    #: cobrado, comanda mudada ou já paga em outro dispositivo): uma frase cada.
    #: Fatos da venda, nunca o esperado da gaveta.
    offline_notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class DayTotalsProjection:
    """Aggregated shift/sales history for the day (closed shifts)."""

    shifts_count: int
    sales_count: int
    sales_total_q: int
    sales_total_display: str
    counted_total_q: int
    counted_total_display: str
    sales_by_method: tuple[SalesByMethodRowProjection, ...]


@dataclass(frozen=True)
class CashSessionReportProjection:
    """Top-level read model for the session report page (/session/report)."""

    date: str  # ISO date
    date_display: str  # "17/07/2026"
    x_reading: ShiftReadingProjection | None  # operator's OPEN shift, or None
    has_open_shift: bool
    z_readings: tuple[ShiftReadingProjection, ...]  # today's CLOSED shifts
    has_closed_shifts: bool
    day_totals: DayTotalsProjection


# ── Builder ────────────────────────────────────────────────────────────


def build_cash_session_report(*, operator, terminal_ref: str = "") -> CashSessionReportProjection:
    """Leitura X/Z de hoje. O X é da GAVETA em que se está; o Z, do dia inteiro.

    O X pertencia ao "turno do operador que pergunta". Não existe mais turno de
    operador: a custódia é do terminal, e a leitura parcial que interessa ao
    balcão é a da gaveta que está aberta ali. Por isso ``terminal_ref``.

    ⚠️ Sem ``terminal_ref``, cai no primeiro terminal ativo por ``ref`` — exato
    com uma gaveta só, e ERRADO no dia em que houver balcão + totem. Quem chama
    de uma superfície de terminal deve passar o ref; foi assim que um teste de
    dois terminais pegou a troca (``test_x_reading_ignores_sales_of_another_shift``).

    Nem X nem Z expõem esperado ou variância (fechamento cego).
    """
    from shopman.cashman.models import Shift

    from shopman.backstage.services import pos as pos_service

    today = timezone.localdate()

    open_shift = pos_service.current_shift(terminal_ref)
    x_reading = _shift_reading(open_shift) if open_shift else None

    closed = (
        Shift.objects.filter(status=Shift.Status.CLOSED, closed_at__date=today)
        .select_related("terminal", "opened_by")
        .order_by("closed_at")
    )
    z_readings = tuple(_shift_reading(shift) for shift in closed)

    return CashSessionReportProjection(
        date=today.isoformat(),
        date_display=today.strftime("%d/%m/%Y"),
        x_reading=x_reading,
        has_open_shift=x_reading is not None,
        z_readings=z_readings,
        has_closed_shifts=bool(z_readings),
        day_totals=_day_totals(z_readings),
    )


# ── Internals ──────────────────────────────────────────────────────────


def _shift_reading(shift) -> ShiftReadingProjection:
    from shopman.cashman import services as cash
    from shopman.cashman.models import Entry

    from shopman.backstage.services.pos import MOVEMENT_API_BY_KIND

    entries = list(cash.timeline(shift))
    Kind = Entry.Kind

    opening_amount_q = sum(e.amount_q for e in entries if e.kind == Kind.FLOAT_IN)

    movements = tuple(
        MovementRowProjection(
            entry_id=e.pk,
            kind=MOVEMENT_API_BY_KIND[e.kind],
            kind_label=str(e.get_kind_display()),
            amount_q=abs(int(e.amount_q)),
            amount_display=format_money(abs(int(e.amount_q))),
            reason=e.reason,
            created_by=e.operator.get_username() if e.operator_id else "",
            created_at=e.at.isoformat() if e.at else "",
        )
        for e in entries
        if e.kind in (Kind.CASH_OUT, Kind.CASH_IN)
    )
    movements_in_q = sum(row.amount_q for row in movements if row.kind == "suprimento")
    movements_out_q = sum(row.amount_q for row in movements if row.kind == "sangria")

    sales_count, sales_total_q, by_method = _shift_sales(entries)
    is_open = shift.is_open
    # O que o operador CONTOU (com correções gerenciais posteriores). Nunca o
    # esperado: ``counted`` é a única leitura do pacote que esta tela pode fazer.
    counted_q = None if is_open else cash.counted(shift)
    notes = "" if is_open else _count_notes(entries)

    return ShiftReadingProjection(
        shift_id=shift.pk,
        status="open" if is_open else "closed",
        terminal_ref=shift.terminal.ref,
        terminal_label=shift.terminal.label or shift.terminal.ref,
        operator=shift.opened_by.get_username(),
        opened_at=shift.opened_at.isoformat() if shift.opened_at else "",
        closed_at=shift.closed_at.isoformat() if shift.closed_at else "",
        opening_amount_q=opening_amount_q,
        opening_amount_display=format_money(opening_amount_q),
        counted_amount_q=counted_q,
        counted_amount_display="" if counted_q is None else format_money(counted_q),
        movements=movements,
        movements_in_q=movements_in_q,
        movements_in_display=format_money(movements_in_q),
        movements_out_q=movements_out_q,
        movements_out_display=format_money(movements_out_q),
        sales_count=sales_count,
        sales_total_q=sales_total_q,
        sales_total_display=format_money(sales_total_q),
        sales_by_method=_method_rows(by_method),
        notes=notes,
        offline_notes=_offline_notes(shift, entries),
    )


def _offline_notes(shift, entries) -> tuple[str, ...]:
    """As frases das vendas sem conexão deste turno (``pos_offline_sale.manager_notes``).

    Duas origens: as vendas do turno (linha ``sale`` do livro) que nasceram sem
    conexão, e a cobrança em dobro de uma comanda que já estava paga, que não
    vira venda e por isso não tem linha no livro: ela mora no pedido pago, com o
    turno de quem cobrou.
    """
    from shopman.cashman.models import Entry
    from shopman.orderman.models import Order

    from shopman.shop.services import pos_offline_sale

    refs = {e.order_ref for e in entries if e.kind == Entry.Kind.SALE and e.order_ref}
    orders = list(Order.objects.filter(ref__in=refs, data__pos__has_key="offline")) if refs else []
    notes: list[str] = []
    for order in orders:
        notes.extend(pos_offline_sale.sale_notes(order))
    since = shift.opened_at
    duplicates = Order.objects.filter(data__pos__has_key="offline_duplicates")
    if since:
        duplicates = duplicates.filter(updated_at__gte=since)
    for order in duplicates:
        rows = [row for row in (order.data.get("pos") or {}).get("offline_duplicates") or [] if row.get("shift_id") == shift.pk]
        if rows:
            notes.extend(pos_offline_sale.duplicate_notes(order, rows))
    return tuple(notes)


def _count_notes(entries) -> str:
    """As observações do fechamento moram no payload da contagem."""
    for entry in entries:
        if entry.kind == "count":
            return str((entry.payload or {}).get("notes") or "")
    return ""


def is_receipt(entry) -> bool:
    """A linha diz que o turno recebeu uma venda, em dinheiro ou não?

    ``sale`` e ``cod_settled``, e a nota do cartão e do Pix atestado recebidos na
    porta ou na retirada, que não mexem na gaveta. A mesma nota no acerto da conta da
    casa (:func:`is_account_settlement`) não é venda: ela já contou no turno que vendeu.
    """
    from shopman.cashman.models import Entry

    from shopman.shop.services.operator_orders import HANDOFF_NONCASH_EVENT

    if entry.kind == Entry.Kind.NOTE:
        return (entry.payload or {}).get("event") == HANDOFF_NONCASH_EVENT and not is_account_settlement(entry)
    return entry.kind in (Entry.Kind.SALE, Entry.Kind.COD_SETTLED)


def is_account_settlement(entry) -> bool:
    """A nota é do cartão ou do Pix de um acerto da conta da casa? Ela diz de qual cliente."""
    from shopman.cashman.models import Entry

    from shopman.shop.services.operator_orders import HANDOFF_NONCASH_EVENT

    payload = entry.payload or {}
    return (
        entry.kind == Entry.Kind.NOTE
        and payload.get("event") == HANDOFF_NONCASH_EVENT
        and bool(payload.get("customer_ref"))
    )


def _shift_sales(entries) -> tuple[int, int, dict[str, dict]]:
    """Vendas do turno: QUAIS vêm do livro, QUANTO e POR MÉTODO vêm do ``payman``.

    Cada recebimento (:func:`is_receipt`) aponta seus intents (``payment_ref`` e
    ``payload.intents``); o valor líquido (captura − estornos) e o método são
    do intent. Uma linha cujo intent não resolve entra pelo efeito em dinheiro
    da própria linha — é o que o livro sabe sozinho, e só como ``cash``.
    ``refund`` já está descontado no ``payman`` quando o intent resolve; sem
    intent, é o efeito negativo da linha, também em dinheiro.
    """
    from shopman.cashman.models import Entry

    Kind = Entry.Kind
    money_entries = [e for e in entries if e.kind == Kind.REFUND or is_receipt(e)]

    refs_by_entry: dict[int, list[str]] = {}
    all_refs: set[str] = set()
    for entry in money_entries:
        refs = _intent_refs(entry)
        refs_by_entry[entry.pk] = refs
        all_refs.update(refs)

    intents = _intents_by_ref(all_refs)
    simulated_refs = _provider_simulated_intent_refs(all_refs)

    by_method: dict[str, dict] = {}
    seen_refs: set[str] = set()
    for entry in money_entries:
        resolved = [ref for ref in refs_by_entry[entry.pk] if ref in intents]
        if resolved:
            # ``refund`` com intent: o estorno já está líquido no intent da venda.
            if entry.kind == Kind.REFUND:
                continue
            for ref in resolved:
                if ref in seen_refs:
                    continue  # duas linhas do mesmo intent (tenders): conta uma vez
                seen_refs.add(ref)
                method, amount_q = intents[ref]
                _tally(by_method, method, amount_q)
            continue
        # A linha de caixa continua sendo evidência operacional da venda, mas
        # uma confirmação ``provider_simulated`` não pode cair no fallback de
        # dinheiro e reaparecer como receita real da gaveta.
        if any(ref in simulated_refs for ref in refs_by_entry[entry.pk]):
            continue
        if entry.amount_q != 0:
            _tally(by_method, "cash", int(entry.amount_q))

    sales_count = len({e.order_ref or f"#{e.pk}" for e in money_entries if e.kind == Kind.SALE})
    sales_total_q = sum(int(bucket["amount_q"]) for bucket in by_method.values())
    return sales_count, sales_total_q, by_method


def _intent_refs(entry) -> list[str]:
    payload = entry.payload or {}
    refs: list[str] = []
    if entry.payment_ref:
        refs.append(str(entry.payment_ref))
    intents = payload.get("intents") or {}
    if isinstance(intents, dict):
        refs.extend(str(ref) for ref in intents.values() if ref)
    # Ordem estável, sem repetição.
    return list(dict.fromkeys(refs))


def _intents_by_ref(refs: set[str]) -> dict[str, tuple[str, int]]:
    """``ref → (método, valor líquido)`` para os intents que liquidaram."""
    if not refs:
        return {}
    from django.db.models import Sum
    from shopman.payman.models import PaymentIntent, PaymentTransaction

    settled = (PaymentIntent.Status.CAPTURED, PaymentIntent.Status.REFUNDED)
    from shopman.shop.services.payment_provenance import exclude_provider_simulated

    intents = exclude_provider_simulated(
        PaymentIntent.objects.filter(ref__in=refs, status__in=settled)
    ).values_list("ref", "method", "amount_q")
    refunded = dict(
        PaymentTransaction.objects.filter(intent__ref__in=refs, type=PaymentTransaction.Type.REFUND)
        .values("intent__ref")
        .annotate(total=Sum("amount_q"))
        .values_list("intent__ref", "total")
    )
    return {
        ref: (str(method or "").strip().lower() or "external", int(amount_q or 0) - int(refunded.get(ref) or 0))
        for ref, method, amount_q in intents
    }


def _provider_simulated_intent_refs(refs: set[str]) -> set[str]:
    if not refs:
        return set()
    from shopman.payman.models import PaymentIntent

    from shopman.shop.services.payment_provenance import PROVIDER_SIMULATED_CONFIRMATION_MODE

    return set(
        PaymentIntent.objects.filter(
            ref__in=refs,
            gateway_data__confirmation_mode=PROVIDER_SIMULATED_CONFIRMATION_MODE,
        ).values_list("ref", flat=True)
    )


def _tally(by_method: dict[str, dict], method: str, amount_q: int) -> None:
    bucket = by_method.setdefault(method, {"orders_count": 0, "amount_q": 0})
    bucket["orders_count"] += 1
    bucket["amount_q"] += amount_q


def _method_rows(by_method: dict[str, dict]) -> tuple[SalesByMethodRowProjection, ...]:
    ordered = sorted(
        by_method.items(),
        key=lambda pair: (
            _METHOD_ORDER.index(pair[0]) if pair[0] in _METHOD_ORDER else len(_METHOD_ORDER),
            pair[0],
        ),
    )
    return tuple(
        SalesByMethodRowProjection(
            method=method,
            method_label=payment_method_label(method),
            orders_count=int(bucket["orders_count"]),
            amount_q=int(bucket["amount_q"]),
            amount_display=format_money(int(bucket["amount_q"])),
        )
        for method, bucket in ordered
    )


def _day_totals(z_readings: tuple[ShiftReadingProjection, ...]) -> DayTotalsProjection:
    sales_total_q = sum(reading.sales_total_q for reading in z_readings)
    counted_total_q = sum(reading.counted_amount_q or 0 for reading in z_readings)

    merged: dict[str, dict] = {}
    for reading in z_readings:
        for row in reading.sales_by_method:
            bucket = merged.setdefault(row.method, {"orders_count": 0, "amount_q": 0})
            bucket["orders_count"] += row.orders_count
            bucket["amount_q"] += row.amount_q

    return DayTotalsProjection(
        shifts_count=len(z_readings),
        sales_count=sum(reading.sales_count for reading in z_readings),
        sales_total_q=sales_total_q,
        sales_total_display=format_money(sales_total_q),
        counted_total_q=counted_total_q,
        counted_total_display=format_money(counted_total_q),
        sales_by_method=_method_rows(merged),
    )
