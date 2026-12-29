"""DayClosingProjection — read models for the day closing page (Fase 4).

Translates saleable stock, product classifications, and closing history into
immutable projections. Replaces the inline ``_build_items``
logic now consumed by ``shopman.backstage.admin_console.closing``.

Never imports from ``shopman.backstage.views.*``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Sum
from django.utils import timezone
from shopman.offerman.models import Product
from shopman.stockman import Quant
from shopman.utils.formatting import format_clock

from shopman.backstage.models import DayClosing

logger = logging.getLogger(__name__)


# ── Projections ────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ClosingItemProjection:
    """A single SKU row in the day closing form.

    A pele (badge/rótulo) é derivada de ``classification`` por cada superfície
    consumidora — a projection não carrega presentation.
    """

    sku: str
    name: str
    qty_available: int
    classification: str  # "keep" | "expired" | "mixed" — o LOTE decide (C4)
    qty_expiring: int  # em lotes vencendo hoje/vencidos (+ produto do dia sem lote)
    qty_nonconforming: int  # em lotes marcados — não vão para o dia seguinte


@dataclass(frozen=True)
class ClosingExpiredMaterialProjection:
    """O insumo da casa vencido fora da vitrine (massa, creme, recheio): quem fecha diz quanto foi para o lixo.

    Antes de fechar, ``outcome`` é vazio e nenhum número vai junto: a contagem é cega.
    """

    sku: str
    name: str
    unit: str
    outcome: str = ""  # depois: "Baixou 700 g. Ficou no estoque 300 g, com 300 g em reserva."


@dataclass(frozen=True)
class ReconciliationError:
    """A discrepancy between what was sold and what was available on closing.

    Recorded in `DayClosing.data["reconciliation_errors"]` as a list of dicts
    matching this shape. The deficit is the qty sold beyond what stock +
    production could supply for that SKU.
    """

    sku: str
    sold_qty: int
    available_qty: int
    deficit_qty: int

    @classmethod
    def from_dict(cls, raw: dict) -> ReconciliationError:
        return cls(sku=raw["sku"], sold_qty=int(raw["sold"]), available_qty=int(raw["available"]), deficit_qty=int(raw["deficit"]))


@dataclass(frozen=True)
class PendingReadyOrderProjection:
    """Um pedido de retirada pronto que ninguém veio buscar, no fechamento do dia (#2684).

    Nenhum segura o dia (decisão da coordenação em 22/11/2026, reversível).
    ``state``: ``resolve`` (o "Não retirado" já pode ser feito: sozinho, no Gestor,
    ou no gesto em lote do fechamento), ``in_time`` (ainda no prazo combinado) ou
    ``owner`` (o gesto não serve a este pedido: fica com o Dono). O valor é o DESTE
    pedido, nunca uma soma (regra do dono, 21/11/2026).
    """

    ref: str
    customer_name: str
    promised_display: str  # "Combinado para 15h" ou "Combinado para 20/11 às 15h"; "" sem hora
    state: str
    reason: str  # in_time e owner: o porquê, por extenso
    money_sentence: str  # resolve: o que o gesto faz com o dinheiro
    revision: str  # resolve: a base que a tela leu, devolvida na assinatura


@dataclass(frozen=True)
class PendingOpenOrderProjection:
    """Um pedido aberto que não ficou pronto, no fechamento do dia (#3169).

    Novo, aceito, em preparo ou a entrega. Aparece como aviso, com o caminho que o
    Gestor oferece a ele, e não segura o dia: o pedido segue aberto e aparece de
    novo no Gestor no dia seguinte.
    """

    ref: str
    customer_name: str
    status_label: str  # "Novo", "Aceito", "Em preparo", "Pronto", "Despachado"
    promised_display: str  # "Combinado para 15h"; "" sem hora
    path: str  # cancel_or_reschedule | cancel | conclude_or_cancel | conclude
    path_sentence: str  # "Cancele ou remarque no Gestor."


@dataclass(frozen=True)
class PendingProductionProjection:
    """An open WorkOrder surfaced at day closing (planned or started)."""

    ref: str
    output_sku: str
    recipe_name: str
    status: str  # "planned" | "started"
    status_label: str  # "Planejada" | "Em produção"
    quantity: str  # display (planned qty ou started qty)
    target_date: str  # ISO "2026-04-16" — a data que o link para a Produção precisa
    target_date_display: str  # "16/04"
    is_overdue: bool  # target_date < hoje


@dataclass(frozen=True)
class UpcomingPreorderRowProjection:
    """Encomendas confirmadas para uma data futura (WP-D).

    Informativo no fechamento: sai do estoque na data combinada — por isso NÃO
    entra na reconciliação do dia. Só a CONTAGEM de pedidos: o fechamento é
    cego para dinheiro (vendas, esperado, diferença), e o total em R$ das
    encomendas é venda. Quem audita valores é o relatório de caixa do Dono.
    """

    date: str  # ISO
    date_display: str  # "amanhã", "sáb, 19/07"
    orders_count: int


@dataclass(frozen=True)
class EpisodeOptionProjection:
    """Uma opção de resposta — o operador escolhe, não digita."""

    ref: str
    label: str
    hint: str


@dataclass(frozen=True)
class PendingEpisodeProjection:
    """Algo estranho que o sistema notou e ainda ninguém explicou.

    O texto do sinal é o que o sistema MEDIU; o motivo vem das opções. A
    pergunta só aparece quando há sinal — nada de formulário em branco todo dia.
    """

    id: int
    signal: str          # "nenhuma venda entre 14h e 16h"
    window_display: str  # "14:05 → 16:20"


@dataclass(frozen=True)
class CashCauseProjection:
    """Um fato do turno que pode explicar diferença na gaveta (WP-E11, salto 4).

    O sistema não sabe se houve diferença para quem não audita, e não diz: lista
    o que mediu no livro e que costuma explicar uma. Cada linha é UM registro,
    com o valor dele, nunca uma soma (regra do dono, 21/11/2026).

    ``kind``: ``high_change`` (troco maior que a venda), ``cancelled_no_refund``
    (venda em dinheiro cancelada e devolução ainda não registrada),
    ``cash_out_no_receipt`` (saída de caixa sem comprovante impresso),
    ``cash_out_receipt_unconfirmed`` (comprovante enviado sem confirmação de papel),
    ``cash_out_receipt_late`` (comprovante confirmado depois do fechamento),
    ``drawer_no_sale`` (gaveta aberta sem venda) ou ``cash_out_above_ledger``
    (saída que deixou o livro negativo; só para quem vê a diferença, #5239).
    """

    kind: str
    label: str
    detail: str


@dataclass(frozen=True)
class NoncashReviewProjection:
    """Um meio conferido às cegas no fechamento do turno: cartão ou Pix da venda mista (#5257).

    ``counted_display`` é o que quem fechou digitou (o relatório da maquininha, o
    Pix atestado): mostrá-lo a quem fecha não quebra a contagem cega. Esperado,
    diferença e veredito só para quem a loja deixa ver a diferença; vazios para o resto.
    """

    method: str  # "card" | "pix"
    label: str  # "Cartão" | "Pix conferido no balcão"
    counted_display: str  # "R$ 1.230,00"
    #: O mesmo contado em centavos, e (só no cartão) o total de cada maquininha: é
    #: deles que parte a correção (#5278), como ``counted_q`` da gaveta.
    counted_q: int = 0
    reports_q: tuple[int, ...] = ()
    expected_display: str = ""
    difference_display: str = ""  # "-R$ 20,00"
    verdict: str = ""  # "within" | "outside" | ""
    verdict_display: str = ""  # "Fora da tolerância de R$ 6,25"


@dataclass(frozen=True)
class ShiftCashReviewProjection:
    """Um turno de caixa fechado hoje, como o fechamento do dia o lê."""

    shift_id: int
    terminal_label: str
    closed_display: str  # "Fechado às 19:02 por joyce"
    causes: tuple[CashCauseProjection, ...]
    # Contado menos esperado e o veredito da tolerância, JUNTOS e só para quem a
    # loja deixa (``permissions.can_see_cash_difference``; padrão: só o dono,
    # decisão de 30/11/2026). Para o resto, vazios: a gerência fecha às cegas e
    # não confere, nem depois de fechar.
    difference_display: str = ""
    expected_display: str = ""  # o esperado da gaveta: só com o dia fechado, quando só o dono lê
    #: O que a gaveta tinha de fato, já com as correções: "R$ 480,00"; "" sem contagem.
    #: É o número que quem fechou digitou (ou o recontado), nunca o esperado: mostrá-lo
    #: a quem fecha não quebra a contagem cega, e é dele que parte a correção.
    counted_display: str = ""
    counted_q: int | None = None  # o mesmo número, em centavos; None sem contagem
    #: A última correção da contagem, se houve: "Corrigida às 19:40 por ana: nota achada sob a gaveta."
    correction_display: str = ""
    #: ``within`` · ``outside`` · "" (sem veredito gravado ou sem permissão). O
    #: veredito é o que ``services/cash_tolerance`` gravou no livro ao fechar.
    verdict: str = ""
    verdict_display: str = ""  # "Dentro da tolerância de R$ 2,00"
    #: A conferência às cegas do cartão e do Pix da venda mista, se quem fechou a fez.
    noncash: tuple[NoncashReviewProjection, ...] = ()
    #: A última correção do cartão e do Pix, se houve: "Corrigida às 19:45 por ana: ...".
    noncash_correction_display: str = ""


@dataclass(frozen=True)
class ClosingDayOption:
    """Um dia da pergunta "Qual dia você vai fechar?"."""

    date: str  # ISO
    closed: bool


@dataclass(frozen=True)
class DayClosingProjection:
    """Top-level read model for the day closing page."""

    today: str  # ISO date
    today_display: str  # "16/04/2026"
    items: tuple[ClosingItemProjection, ...]
    has_items: bool
    expired_materials: tuple[ClosingExpiredMaterialProjection, ...]
    nothing_to_count: bool  # fechado sem nada na vitrine nem insumo vencido
    # Os dias a fechar (``unclosed_days``) e, por último, hoje. Vazio quando a tela é a de
    # hoje e nenhum dia ficou para trás: aí não há o que perguntar.
    days_to_close: tuple[ClosingDayOption, ...]
    # O último dia fechado antes de hoje, ISO; "" sem nenhum. ``None``: quem lê não é o dono.
    last_closed_day: str | None
    already_closed: bool
    existing_closing_display: str  # "" if not closed, "Fechado por X às HH:MM"
    total_available: int
    production_summary: dict
    reconciliation_errors: tuple[ReconciliationError, ...]
    pending_production: tuple[PendingProductionProjection, ...]
    has_pending_production: bool
    upcoming_preorders: tuple[UpcomingPreorderRowProjection, ...] = ()
    has_upcoming_preorders: bool = False
    pending_episodes: tuple[PendingEpisodeProjection, ...] = ()
    episode_options: tuple[EpisodeOptionProjection, ...] = ()
    has_pending_episodes: bool = False
    # A forma do movimento por hora, hoje × o mesmo dia da semana típico (v4
    # "Explicar o dia estranho"): só a FORMA, valores relativos de 0 a 1, nunca
    # reais nem contagem. ``{hours, today, typical, typical_label, drop_after}``;
    # vazio quando não há histórico para comparar.
    hourly_shape: dict | None = None
    # Quem está fechando ("Admin · gerência"), para o chip do cabeçalho do corredor.
    operator_display: str = ""
    # Pedidos prontos que ninguém veio buscar (#2684) e os abertos que não ficaram
    # prontos (#3169). Avisos: nenhum segura o dia.
    pending_ready_orders: tuple[PendingReadyOrderProjection, ...] = ()
    pending_open_orders: tuple[PendingOpenOrderProjection, ...] = ()
    # Os turnos de caixa fechados hoje, cada um com as causas prováveis de
    # diferença que o livro mostra (WP-E11). ``None``: dia fechado e quem lê não é o dono.
    cash_review: tuple[ShiftCashReviewProjection, ...] | None = ()


# ── Builder ────────────────────────────────────────────────────────────


def build_day_closing(*, operator=None, day: date | None = None) -> DayClosingProjection:
    """O fechamento de ``day`` (hoje, sem ele): cada leitor se mede por esse dia, não pelo relógio.

    ``operator`` decide só uma coisa: se a diferença e o veredito de cada turno
    aparecem (``can_see_cash_difference``). Sem ele, nunca aparecem.
    """
    today = day or timezone.localdate()
    existing = DayClosing.objects.filter(date=today).first()

    items = _build_items(today)
    total_available = sum(it.qty_available for it in items)

    closing_display = ""
    production_summary = _today_production_summary(today)
    reconciliation_errors: tuple[ReconciliationError, ...] = ()
    if existing:
        by = existing.closed_by.get_username() if existing.closed_by else "?"
        # Hora da LOJA: o banco devolve UTC, e 08:33 em Brasília saía "11:33"
        # (beta 05/11, PDV-05). O Admin converte; a projeção também.
        at = format_clock(existing.closed_at) if existing.closed_at else ""
        if existing.closed_at and (closed_on := timezone.localdate(existing.closed_at)) != today:
            at += f" de {closed_on:%d/%m}"
        closing_display = f"Fechado por {by} às {at}"
        production_summary = _recorded_production(existing) or production_summary
        reconciliation_errors = tuple(map(ReconciliationError.from_dict, _read_lines(existing, "reconciliation_errors")[0]))

    pending_production = _pending_production(today)
    upcoming_preorders = _upcoming_preorders(today)
    pending_ready = () if existing else _pending_ready_orders(today)
    pending_open = () if existing else _pending_open_orders(today)

    pending_episodes = _pending_episodes(today)

    return DayClosingProjection(
        today=today.isoformat(),
        today_display=today.strftime("%d/%m/%Y"),
        items=tuple(items),
        has_items=bool(items),
        days_to_close=_days_to_close(today),
        last_closed_day=_last_closed_day(operator),
        expired_materials=_expired_materials(existing, today),
        nothing_to_count=bool(existing and _closing_data(existing).get("nothing_to_count")),
        already_closed=existing is not None,
        existing_closing_display=closing_display,
        total_available=total_available,
        production_summary=production_summary,
        reconciliation_errors=reconciliation_errors,
        pending_production=pending_production,
        has_pending_production=bool(pending_production),
        upcoming_preorders=upcoming_preorders,
        has_upcoming_preorders=bool(upcoming_preorders),
        pending_episodes=pending_episodes,
        episode_options=_episode_options() if pending_episodes else (),
        has_pending_episodes=bool(pending_episodes),
        hourly_shape=_hourly_shape(today),
        pending_ready_orders=pending_ready,
        pending_open_orders=pending_open,
        cash_review=_cash_review(today, operator=operator, closed=existing is not None),
    )


def _cash_review(today: date, *, operator=None, closed: bool = False) -> tuple[ShiftCashReviewProjection, ...] | None:
    """Os turnos do dia da tela já fechados e o que o livro de cada um mostra (WP-E11).

    Com o dia fechado, o quadro inteiro é só de quem audita o caixa (dono, 29/12/2026).
    Falha de leitura vira tupla vazia: o fechamento do dia não depende disto.
    """
    from shopman.backstage.permissions import can_audit_cash, can_see_cash_difference

    if closed and not (operator is not None and can_audit_cash(operator)):
        return None
    try:
        from shopman.backstage.services.closing import shifts_of_day

        audita = bool(operator is not None and can_see_cash_difference(operator))
        return tuple(_shift_review(shift, audita=audita, closed=closed) for shift in shifts_of_day(today))
    except Exception:
        logger.warning("day_closing_cash_review_failed", exc_info=True)
        return ()


def _shift_review(shift, *, audita: bool, closed: bool) -> ShiftCashReviewProjection:
    from shopman.cashman import services as cash
    from shopman.cashman.models import Entry

    entries = list(Entry.objects.filter(shift=shift).select_related("operator").order_by("at", "pk"))
    count = next((e for e in entries if e.kind == Entry.Kind.COUNT), None)
    closer = count.operator.get_username() if count is not None and count.operator_id else ""
    closed_display = f"Fechado às {format_clock(shift.closed_at)}" if shift.closed_at else "Fechado"
    if closer:
        closed_display += f" por {closer}"

    difference_display = ""
    verdict = verdict_display = ""
    if audita:
        diff = cash.difference(shift)
        if diff is not None:
            difference_display = _balance(diff, plus=True)
        verdict, verdict_display = _tolerance_verdict(entries)

    counted_q = cash.counted(shift)
    correction = next((e for e in reversed(entries) if e.kind == Entry.Kind.COUNT_CORRECTION), None)
    noncash_note = _last_noncash_note(entries)

    return ShiftCashReviewProjection(
        shift_id=shift.pk,
        terminal_label=str(shift.terminal) if shift.terminal_id else "",
        closed_display=closed_display,
        causes=tuple(_shift_causes(shift, entries, audita=audita)),
        difference_display=difference_display,
        expected_display=_balance(cash.expected_before_count(shift)) if closed and counted_q is not None else "",
        counted_display=_balance(counted_q) if counted_q is not None else "",
        counted_q=counted_q,
        correction_display=_correction_display(correction),
        verdict=verdict,
        verdict_display=verdict_display,
        noncash=_noncash_review(noncash_note, audita=audita),
        # A nota que corrige aponta para a que valia; a do fechamento não aponta para nada.
        noncash_correction_display=_correction_display(noncash_note if noncash_note and noncash_note.parent_id else None),
    )


def _last_closed_day(operator) -> str | None:
    """O dia que o dono abre em "Ver a conferência": o último com Fim do dia gravado, mesmo depois de folga."""
    from shopman.backstage.permissions import can_audit_cash

    if operator is None or not can_audit_cash(operator):
        return None
    last = DayClosing.objects.filter(date__lt=timezone.localdate()).order_by("-date").values_list("date", flat=True).first()
    return last.isoformat() if last else ""


def _days_to_close(shown: date) -> tuple[ClosingDayOption, ...]:
    from shopman.backstage.services.closing import unclosed_days

    today = timezone.localdate()
    forgotten = unclosed_days(today)
    if not forgotten and shown == today:
        return ()
    return (
        *(ClosingDayOption(date=day.isoformat(), closed=False) for day in forgotten),
        ClosingDayOption(date=today.isoformat(), closed=DayClosing.objects.filter(date=today).exists()),
    )


def _correction_display(entry) -> str:
    """A frase da correção ("Corrigida às 19:40 por ana: nota achada."), ou vazio sem correção."""
    if entry is None:
        return ""
    who = entry.operator.get_username() if entry.operator_id else ""
    display = f"Corrigida às {format_clock(entry.at)}{f' por {who}' if who else ''}"
    return display + (f": {entry.reason.rstrip('.')}." if entry.reason else ".")


def _last_noncash_note(entries):
    """A conferência de cartão e Pix que vale: a última nota ``noncash_count`` do livro."""
    from shopman.backstage.services.cash_noncash import NONCASH_EVENT

    note = None
    for entry in entries:
        if (entry.payload or {}).get("event") == NONCASH_EVENT:
            note = entry
    return note


def _noncash_review(note, *, audita: bool) -> tuple[NoncashReviewProjection, ...]:
    """A conferência de cartão e Pix que vale no turno (``cash_noncash``), um meio por linha."""
    from shopman.backstage.services.cash_noncash import METHOD_LABELS, METHODS

    if note is None:
        return ()
    methods = (note.payload or {}).get("methods") or {}
    reports_q = tuple(int(value) for value in (note.payload or {}).get("card_reports_q") or ())
    rows = []
    for method in METHODS:
        row = methods.get(method)
        if not isinstance(row, dict):
            continue
        counted_q = int(row.get("counted_q") or 0)
        counted = _balance(counted_q)
        seen = {"counted_q": counted_q, "reports_q": reports_q if method == "card" else ()}
        if not audita:
            rows.append(NoncashReviewProjection(
                method=method, label=METHOD_LABELS[method], counted_display=counted, **seen,
            ))
            continue
        diff = int(row.get("difference_q") or 0)
        within = bool(row.get("within"))
        rows.append(NoncashReviewProjection(
            method=method,
            label=METHOD_LABELS[method],
            counted_display=counted,
            **seen,
            expected_display=_balance(int(row.get("expected_q") or 0)),
            difference_display=_balance(diff, plus=True),
            verdict="within" if within else "outside",
            verdict_display=f"{'Dentro' if within else 'Fora'} da tolerância de {_money(int(row.get('tolerance_q') or 0))}",
        ))
    return tuple(rows)


def _tolerance_verdict(entries) -> tuple[str, str]:
    """O último veredito gravado no livro do turno (``cash_tolerance``), ou vazio.

    O último vale: a correção da contagem refaz o veredito, e a nota antiga fica
    como história (``services/cash_tolerance.record_verdict``).
    """
    from shopman.backstage.services.cash_tolerance import TOLERANCE_EVENT

    note = None
    for entry in entries:
        if (entry.payload or {}).get("event") == TOLERANCE_EVENT:
            note = entry
    if note is None:
        return "", ""
    payload = note.payload or {}
    tolerance = _money(int(payload.get("tolerance_q") or 0))
    if payload.get("within"):
        return "within", f"Dentro da tolerância de {tolerance}"
    return "outside", f"Fora da tolerância de {tolerance}"


def _balance(value_q: int, *, plus: bool = False) -> str:
    """Saldo (esperado, contado, diferença, livro) tem sinal; :func:`_money` é valor de movimento, sem."""
    return f"{'-' if value_q < 0 else '+' if plus and value_q else ''}{_money(value_q)}"


def _money(value_q: int) -> str:
    from shopman.utils.monetary import format_money

    return f"R$ {format_money(abs(int(value_q or 0)))}"


def _shift_causes(shift, entries, *, audita: bool = False) -> list[CashCauseProjection]:
    """O que o livro do turno mostra e que costuma explicar diferença, na ordem em que aconteceu.

    ``audita`` acrescenta a saída de caixa que deixou o livro negativo: a gerência
    lança a saída acima do saldo sem recusa (#5239, opção B), e é esta linha que
    explica ao dono a sobra da contagem. Para quem não vê a diferença ela não
    aparece, porque dizer "ficou negativo" é dizer o saldo.
    """
    from shopman.cashman.models import Entry

    refunds = _pending_refunds_by_order(shift)
    causes: list[CashCauseProjection] = []
    ledger_q = 0  # o saldo do livro até a linha, na ordem em que aconteceu
    for entry in entries:
        payload = entry.payload or {}
        if entry.kind not in (Entry.Kind.COUNT, Entry.Kind.COUNT_CORRECTION):
            ledger_q += int(entry.amount_q or 0)
        clock = format_clock(entry.at) if entry.at else ""
        if entry.kind == Entry.Kind.SALE:
            change_q = int(payload.get("change_q") or 0)
            received_q = int(payload.get("received_q") or 0)
            sale_q = abs(int(entry.amount_q or 0))
            if change_q > 0 and change_q > sale_q:
                causes.append(CashCauseProjection(
                    kind="high_change",
                    label="Troco maior que a venda",
                    detail=(
                        f"Venda {entry.order_ref} às {clock}: recebidos {_money(received_q)} "
                        f"para {_money(sale_q)}, troco de {_money(change_q)}."
                    ),
                ))
            if entry.order_ref in refunds:
                causes.append(CashCauseProjection(
                    kind="cancelled_no_refund",
                    label="Venda em dinheiro cancelada sem devolução",
                    detail=(
                        f"Venda {entry.order_ref}: {_money(refunds[entry.order_ref])} do cliente não saíram "
                        "pelo caixa. Se foram devolvidos na mão, faltam na gaveta."
                    ),
                ))
        elif entry.kind == Entry.Kind.CASH_OUT:
            if audita and ledger_q < 0:
                who = entry.operator.get_username() if entry.operator_id else ""
                by = f" por {who}" if who else ""
                reason = f" ({entry.reason})" if entry.reason else ""
                causes.append(CashCauseProjection(
                    kind="cash_out_above_ledger",
                    label="Saída de caixa maior que o saldo",
                    detail=(
                        f"{_money(entry.amount_q)} às {clock}{by}{reason}. O livro ficou em "
                        f"{_balance(ledger_q)}: a sobra da contagem vem daqui. Confira o valor digitado."
                    ),
                ))
            causes.extend(_cash_out_paper(shift, entry, clock))
        elif entry.kind == Entry.Kind.DRAWER_OPEN and payload.get("purpose") == "no_sale":
            who = entry.operator.get_username() if entry.operator_id else ""
            by = f" por {who}" if who else ""
            reason = f": {entry.reason}" if entry.reason else ""
            causes.append(CashCauseProjection(
                kind="drawer_no_sale",
                label="Gaveta aberta sem venda",
                detail=f"Às {clock}{by}{reason}.",
            ))
    return causes


def _cash_out_paper(shift, entry, clock: str) -> list[CashCauseProjection]:
    """O que o papel da saída de caixa diz ao fechamento (#5652), pelo estado mais forte do livro.

    Enviado sem confirmação não é "sem comprovante": o papel pode ter saído, e a
    frase diz exatamente o que se sabe. Impresso depois do fechamento diz a hora.
    """
    from shopman.backstage.services.pos import receipt_status_for

    result = receipt_status_for(entry)
    status = (result.payload or {}).get("status") if result is not None else None
    what = f"{_money(entry.amount_q)} às {clock}{f' ({entry.reason})' if entry.reason else ''}"
    if status == "sent":
        return [CashCauseProjection(
            kind="cash_out_receipt_unconfirmed",
            label="Saída de caixa com comprovante sem confirmação",
            detail=f"{what}, enviado à impressora sem confirmação de papel.",
        )]
    if status != "printed":
        return [CashCauseProjection(
            kind="cash_out_no_receipt",
            label="Saída de caixa sem comprovante",
            detail=f"{what}, sem comprovante impresso.",
        )]
    if shift.closed_at and result.at > shift.closed_at:
        return [CashCauseProjection(
            kind="cash_out_receipt_late",
            label="Comprovante da saída de caixa confirmado depois do fechamento",
            detail=f"{what}, comprovante confirmado depois do fechamento, às {format_clock(result.at)}.",
        )]
    return []


def _pending_refunds_by_order(shift) -> dict[str, int]:
    from shopman.shop.services import payment as payment_service

    channel_ref = getattr(getattr(shift, "terminal", None), "channel_ref", None)
    return {
        item.order_ref: int(item.amount_q)
        for item in payment_service.pending_cash_refunds(channel_ref=channel_ref)
    }


SHAPE_HOURS = tuple(range(7, 20))
_WEEKDAY_TYPICAL = (
    "segunda típica", "terça típica", "quarta típica", "quinta típica",
    "sexta típica", "sábado típico", "domingo típico",
)


def _orders_by_hour(day) -> dict[int, int]:
    from django.db.models import Count
    from django.db.models.functions import ExtractHour
    from shopman.orderman.models import Order

    rows = (
        Order.objects.filter(created_at__date=day)
        .exclude(status="cancelled")
        .annotate(hour=ExtractHour("created_at"))
        .values("hour")
        .annotate(n=Count("id"))
    )
    return {int(row["hour"]): int(row["n"]) for row in rows if row["hour"] is not None}


def _hourly_shape(today) -> dict | None:
    """Hoje × o mesmo dia da semana nas últimas 4 semanas, por hora, só a forma.

    Às cegas (fim do dia não mostra dinheiro): as duas séries saem divididas pelo
    maior valor do dia típico, então o que se lê é "a curva de hoje desceu
    antes", nunca quanto. ``drop_after`` é a primeira hora a partir da qual hoje
    fica abaixo de metade do típico até o fim (o "caiu depois das 14h").
    """
    from datetime import timedelta

    try:
        today_counts = _orders_by_hour(today)
        past = [_orders_by_hour(today - timedelta(days=7 * week)) for week in range(1, 5)]
    except Exception:
        # O fechamento perde o desenho do dia por hora.
        logger.warning("closing_hourly_shape_failed", exc_info=True)
        return None
    past = [counts for counts in past if counts]
    if not past:
        return None
    typical = [sum(c.get(h, 0) for c in past) / len(past) for h in SHAPE_HOURS]
    peak = max(typical) or 0
    if peak <= 0:
        return None
    now_hour = timezone.localtime().hour if today == timezone.localdate() else 24
    today_series = [round(today_counts.get(h, 0) / peak, 3) if h <= now_hour else None for h in SHAPE_HOURS]
    typical_series = [round(v / peak, 3) for v in typical]
    drop_after = ""
    for index, hour in enumerate(SHAPE_HOURS):
        tail = [
            (t, ty) for t, ty in zip(today_series[index:], typical_series[index:], strict=False)
            if t is not None and ty >= 0.15
        ]
        if len(tail) >= 2 and all(t < ty * 0.5 for t, ty in tail) and index > 0:
            drop_after = f"{hour}h"
            break
    return {
        "hours": [f"{h}h" for h in SHAPE_HOURS],
        "today": today_series,
        "typical": typical_series,
        "typical_label": _WEEKDAY_TYPICAL[today.weekday()],
        "drop_after": drop_after,
    }


# ── Internals ──────────────────────────────────────────────────────────


def _pending_episodes(day) -> tuple:
    """O que o sistema notou e ainda ninguém explicou.

    Vazio na esmagadora maioria dos dias — a pergunta só aparece quando houve
    sinal, e é isso que a mantém respondível.
    """
    from shopman.backstage.services.episodes import pending_for_day

    rows = []
    for episode in pending_for_day(day):
        start = timezone.localtime(episode.started_at)
        end = timezone.localtime(episode.ended_at) if episode.ended_at else None
        rows.append(
            PendingEpisodeProjection(
                id=episode.pk,
                signal=episode.detected_signal,
                window_display=(
                    f"{format_clock(start)} → {format_clock(end)}" if end else f"desde {format_clock(start)}"
                ),
            )
        )
    return tuple(rows)


def _episode_options() -> tuple:
    """As opções de resposta, do catálogo — escolher, nunca digitar."""
    from shopman.backstage.models import OperationEpisodeKind

    return tuple(
        EpisodeOptionProjection(ref=kind.ref, label=kind.label, hint=kind.hint)
        for kind in OperationEpisodeKind.objects.filter(is_active=True)
    )


def read_closed_day(closing: DayClosing) -> tuple[dict[str, list[dict]], int]:
    """O dia fechado para quem não audita o caixa: só o que está em ``_LINE_FIELDS``, e quantas linhas não deu para ler."""
    read = {key: _read_lines(closing, key) for key in _LINE_FIELDS}
    return {key: lines for key, (lines, _) in read.items()}, sum(unreadable for _, unreadable in read.values())


def _text(value) -> str:
    if not isinstance(value, str):
        raise ValueError("não é texto")
    return value


def _number(value) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal, str)):
        raise ValueError("não é número")
    number = Decimal(str(value))
    # ``1e999999`` é finito, e escrito por extenso teria um milhão de dígitos.
    if not number.is_finite() or number.adjusted() > 12 or number.as_tuple().exponent < -20:
        raise ValueError("não é quantidade")
    return number


def _held(value) -> Decimal:
    if not isinstance(value, list):
        raise ValueError("não é lista de reservas")
    return sum((_read_line(line, {"qty": _number}, {})["qty"] for line in value), Decimal("0"))


# As listas de ``DayClosing.data`` que a gerência lê, e quem valida cada campo.
_LINE_FIELDS = {
    "items": {"sku": _text, "qty_reported": _number, "qty_expired": _number, "qty_nonconforming": _number, "qty_loss": _number},
    "expired_materials": {"sku": _text, "name": _text, "unit": _text, "qty_expired": _number, "qty_remaining": _number, "reserved": _held},
    "production_summary": {"recipe_ref": _text, "output_sku": _text, "planned": _number, "finished": _number, "loss": _number},
    "reconciliation_errors": {"sku": _text, "sold": _number, "available": _number, "deficit": _number},
}
# A perda mudou de nome com o tempo: cada registro tem só os da época dele. Fora daqui, campo que falta reprova a linha.
_ZERO_WHEN_ABSENT = {"items": {"qty_expired": 0, "qty_nonconforming": 0, "qty_loss": 0}}


def _read_line(row, fields: dict, absent: dict) -> dict:
    """Valida todos os campos e só então devolve a linha; quem formata nunca recebe valor não validado."""
    if not isinstance(row, dict):
        raise ValueError("não é linha")
    return {name: read((absent | row)[name]) for name, read in fields.items()}


def _read_lines(closing: DayClosing, key: str) -> tuple[list[dict], int]:
    """As linhas válidas de uma lista do registro, e quantas não puderam ser lidas."""
    raw = _closing_data(closing).get(key, [])
    by_recipe = key == "production_summary" and isinstance(raw, dict)
    lines, unreadable = [], 0
    for place, row in raw.items() if by_recipe else enumerate(raw if isinstance(raw, list) else [raw]):
        try:
            line = _read_line(row, _LINE_FIELDS[key], _ZERO_WHEN_ABSENT.get(key, {}))
            if by_recipe and line["recipe_ref"] != place:
                raise ValueError("a receita da linha não é a da chave")
        except (ArithmeticError, KeyError, ValueError) as exc:
            logger.warning("closing.unreadable_line day=%s list=%s line=%r reason=%r", closing.date, key, place, exc)
            unreadable += 1
        else:
            lines.append(line)
    return lines, unreadable


def _build_items(today: date) -> list[ClosingItemProjection]:
    """SKUs PRODUZIDOS NA CASA com estoque vendável — o que se conta no fechamento.

    ⚠️ Só entra o que tem ficha ativa (``sku_roles_map(...).produced``). A
    revenda (o pote de geleia, o chá em lata, a água) não se conta todo dia:
    não vence de um dia para o outro, o estoque dela anda pela venda e pelo
    recebimento, e contá-la toda noite era a lista que o operador pulava
    digitando qualquer coisa — contagem cega que ninguém faz de verdade é
    pior que contagem nenhuma. Decisão do dono, 25/09/2026.
    """
    from shopman.shop.services.sku_records import sku_roles_map

    quants = list(
        Quant.objects.filter(
            position__is_saleable=True,
            _quantity__gt=0,
        )
        .values("sku")
        .annotate(total_qty=Sum("_quantity"))
        .order_by("sku")
    )
    roles = sku_roles_map(row["sku"] for row in quants)
    quants = [row for row in quants if roles.get(row["sku"]) and roles[row["sku"]].produced]

    from shopman.backstage.services.closing import (
        day_product_expires_on_close,
        expired_lot_refs,
        nonconforming_lot_refs,
    )

    items: list[ClosingItemProjection] = []
    for row in quants:
        sku = row["sku"]
        qty = row["total_qty"]

        try:
            product = Product.objects.get(sku=sku)
        except Product.DoesNotExist:
            product = None

        name = product.name if product else sku

        # O LOTE decide o destino da sobra (C4): mesma lei do
        # perform_day_closing, importada de lá — uma pergunta, um dono.
        bad_lots = nonconforming_lot_refs(sku)
        dying_lots = expired_lot_refs(sku, today)
        batchless_dies = day_product_expires_on_close(sku)
        qty_nonconforming = 0
        qty_expiring = 0
        for quant in Quant.objects.filter(
            sku=sku, position__is_saleable=True, _quantity__gt=0,
        ):
            amount = int(quant._quantity)
            if quant.batch and quant.batch in bad_lots:
                qty_nonconforming += amount
            elif (quant.batch and quant.batch in dying_lots) or (
                not quant.batch and batchless_dies
            ):
                qty_expiring += amount

        dying_total = qty_expiring + qty_nonconforming
        if dying_total == 0:
            classification = "keep"
        elif dying_total >= int(qty):
            classification = "expired"
        else:
            classification = "mixed"

        items.append(
            ClosingItemProjection(
                sku=sku,
                name=name,
                qty_available=int(qty),
                classification=classification,
                qty_expiring=qty_expiring,
                qty_nonconforming=qty_nonconforming,
            )
        )

    return items



def _expired_materials(existing: DayClosing | None, today: date) -> tuple[ClosingExpiredMaterialProjection, ...]:
    """O que perguntar, com o dia aberto; o que saiu e o que ficou, com ele fechado."""
    from shopman.backstage.services.closing import expired_materials

    if existing is None:
        return tuple(
            ClosingExpiredMaterialProjection(material.sku, material.name, material.unit)
            for material, _quants in expired_materials(today)
        )
    return tuple(map(expired_material, _read_lines(existing, "expired_materials")[0]))


def expired_material(row: dict) -> ClosingExpiredMaterialProjection:
    from shopman.backstage.projections.production import _amount_display

    unit = row["unit"]
    parts = [f"Baixou {_amount_display(unit, row['qty_expired'])}." if row["qty_expired"] else "Nada baixado."]
    if row["qty_remaining"]:
        held = f", com {_amount_display(unit, row['reserved'])} em reserva." if row["reserved"] else "."
        parts.append(f"Ficou no estoque {_amount_display(unit, row['qty_remaining'])}{held}")
    return ClosingExpiredMaterialProjection(row["sku"], row["name"], unit, " ".join(parts))


def _closing_data(closing: DayClosing) -> dict:
    if isinstance(closing.data, dict):
        return closing.data
    return {"items": closing.data or [], "production_summary": {}, "reconciliation_errors": []}


def _pending_production(today: date) -> tuple[PendingProductionProjection, ...]:
    """WOs abertas (planned/started) até hoje — o fechamento acusa, não bloqueia."""
    try:
        from shopman.craftsman.models import WorkOrder

        status_labels = {
            WorkOrder.Status.PLANNED: "Planejada",
            WorkOrder.Status.STARTED: "Em produção",
        }
        rows = []
        qs = (
            WorkOrder.objects.filter(
                status__in=(WorkOrder.Status.PLANNED, WorkOrder.Status.STARTED),
                target_date__lte=today,
            )
            .select_related("recipe")
            .order_by("status", "target_date", "ref")
        )
        for wo in qs:
            qty = wo.started_qty if wo.status == WorkOrder.Status.STARTED else wo.quantity
            rows.append(
                PendingProductionProjection(
                    ref=wo.ref,
                    output_sku=wo.output_sku,
                    recipe_name=wo.recipe.name or wo.recipe.ref,
                    status=str(wo.status),
                    status_label=status_labels.get(wo.status, str(wo.status)),
                    quantity=str(qty or wo.quantity),
                    target_date=wo.target_date.isoformat() if wo.target_date else "",
                    target_date_display=wo.target_date.strftime("%d/%m") if wo.target_date else "",
                    is_overdue=bool(wo.target_date and wo.target_date < today),
                )
            )
        return tuple(rows)
    except Exception:
        # O fechamento diz que não há produção pendente.
        logger.warning("closing.pending_production_failed", exc_info=True)
        return ()


def _promised_display(iso: str, today: date) -> str:
    if not iso:
        return ""
    from datetime import datetime

    from shopman.utils.formatting import format_local

    moment = timezone.localtime(datetime.fromisoformat(iso))
    clock = format_clock(moment)
    if moment.date() == today:
        return f"Combinado para {clock}"
    return f"Combinado para {format_local(moment, '%d/%m')} às {clock}"


def _pending_ready_orders(today: date) -> tuple[PendingReadyOrderProjection, ...]:
    """Os prontos não retirados do dia, com o que o fechamento faz com cada um (#2684)."""
    from shopman.backstage.services.closing import pending_ready_orders

    try:
        rows = pending_ready_orders(today)
    except Exception:
        # A lista some e o fechamento segue: é aviso, não portão. O gesto em lote
        # confere de novo no servidor antes de encerrar qualquer pedido.
        logger.warning("closing.pending_ready_orders_failed", exc_info=True)
        return ()
    return tuple(
        PendingReadyOrderProjection(
            ref=row["ref"],
            customer_name=row["customer_name"],
            promised_display=_promised_display(row["promised_at"], today),
            state=row["state"],
            reason=row["reason"],
            money_sentence=row["money_sentence"],
            revision=row["revision"],
        )
        for row in rows
    )


def _pending_open_orders(today: date) -> tuple[PendingOpenOrderProjection, ...]:
    """Os pedidos abertos que não ficaram prontos, com o caminho de cada um (#3169)."""
    from shopman.backstage.services.closing import pending_open_orders

    try:
        rows = pending_open_orders(today)
    except Exception:
        # Aviso que falha some: o fechamento não depende dele.
        logger.warning("closing.pending_open_orders_failed", exc_info=True)
        return ()
    return tuple(
        PendingOpenOrderProjection(
            ref=row["ref"],
            customer_name=row["customer_name"],
            status_label=row["status_label"],
            promised_display=_promised_display(row["promised_at"], today),
            path=row["path"],
            path_sentence=row["path_sentence"],
        )
        for row in rows
    )


def _upcoming_preorders(today: date) -> tuple[UpcomingPreorderRowProjection, ...]:
    """Encomendas vivas para datas futuras, agregadas por data combinada.

    ⚠️ Conta TODA encomenda a confirmar ou confirmada (``new``/``accepted``) com
    data combinada depois de hoje, qualquer que seja o dia em que foi feita — e
    não "as vendidas hoje", como a tela chegou a dizer. O fechamento informa
    para o operador saber o que já está comprometido nos próximos dias.
    """
    try:
        from shopman.orderman.models import Order

        from shopman.shop.services.order_helpers import get_commitment_date

        by_date: dict[date, int] = {}
        orders = (
            Order.objects.filter(
                status__in=("new", "accepted"),
                data__delivery_date__gt=today.isoformat(),
            )
        )
        for order in orders:
            commitment = get_commitment_date(order)
            if commitment is None or commitment <= today:
                continue
            by_date[commitment] = by_date.get(commitment, 0) + 1

        return tuple(
            UpcomingPreorderRowProjection(
                date=commitment.isoformat(),
                date_display=_upcoming_date_display(commitment, timezone.localdate()),
                orders_count=by_date[commitment],
            )
            for commitment in sorted(by_date)
        )
    except Exception:
        # O fechamento diz que não há encomenda para os próximos dias.
        logger.warning("closing.upcoming_preorders_failed", exc_info=True)
        return ()


def _upcoming_date_display(commitment: date, today: date) -> str:
    from django.utils import formats

    if commitment in (today, today + timedelta(days=1)):
        return "hoje" if commitment == today else "amanhã"
    return f"{formats.date_format(commitment, 'D')}, {formats.date_format(commitment, 'd/m')}"


def _recorded_production(existing: DayClosing) -> dict[str, dict]:
    """O resumo gravado, por receita, só com os campos de ``_LINE_FIELDS`` e o nome do produto; quantidade sai como número."""
    from shopman.craftsman.models import Recipe

    from shopman.backstage.services.closing import _json_qty

    rows = _read_lines(existing, "production_summary")[0]
    skus = [row["output_sku"] for row in rows]
    # O nome é o do catálogo; massa e recheio não se vendem, e aí vale o da receita.
    names = dict(Recipe.objects.filter(output_sku__in=skus).values_list("output_sku", "name"))
    names |= dict(Product.objects.filter(sku__in=skus).values_list("sku", "name"))
    return {
        row["recipe_ref"]: {key: _json_qty(value) if isinstance(value, Decimal) else value for key, value in row.items()}
        | {"name": names.get(row["output_sku"]) or row["output_sku"]}
        for row in rows
    }


def _today_production_summary(selected_date: date) -> dict:
    """Prévia do resumo que o fechamento vai persistir — a MESMA conta.

    Era uma cópia divergente (sem qualidade, truncando fracionários); a fonte
    única é ``services.closing.production_summary``.
    """
    try:
        from shopman.backstage.services.closing import production_summary

        return production_summary(selected_date)
    except Exception:
        # O fechamento sai sem o resumo da produção do dia.
        logger.warning("closing.production_summary_failed", exc_info=True)
        return {}
