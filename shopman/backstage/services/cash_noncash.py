"""A conferência às cegas de cartão e Pix misto no fechamento do turno.

Decisão do dono, 16/12/2026 (#5257, opção A): "no fechamento, a gerência digita
às cegas o total do relatório de cada maquininha e o Pix misto; o dono vê
esperado, contado e diferença, com a tolerância de 0,5% e alerta acima dela".

O dinheiro já era contado às cegas pelo ``cashman``. O cartão do balcão é
atestado pelo operador, sem integração com a maquininha (#5097, pós go-live), e o
Pix da venda mista também: o operador conferiu e tocou em "Recebi o Pix". Nada
os conferia. O Pix pelo QR da venda fica fora: quem o confirma é a Efí.

O Core só conta dinheiro e continua assim. A conferência mora no livro do turno
como uma ``note`` (``payload.event = "noncash_count"``), gravada na MESMA
transação da contagem do dinheiro, já com o veredito: o esperado sai do Payman
(as vendas do turno apontam os intents), e a régua é a do dinheiro
(``cash_tolerance.policy_for``) aplicada ao esperado de cada meio. Quem fecha
nunca recebe esperado nem diferença; o dono os lê no Fim do dia do PDV, e fora
da régua recebe o alerta ``noncash_out_of_tolerance`` (público ``finance``).
"""

from __future__ import annotations

from shopman.backstage.services.exceptions import POSError

#: A nota do livro com a conferência e o veredito.
NONCASH_EVENT = "noncash_count"

#: O alerta de fora da tolerância (público ``finance``: só quem audita o caixa).
ALERT_TYPE = "noncash_out_of_tolerance"

#: Os meios conferidos, na ordem em que a tela e o dono os leem.
METHODS = ("card", "pix")
METHOD_LABELS = {"card": "Cartão", "pix": "Pix conferido no balcão"}

#: Os métodos do Payman que passam pela maquininha do balcão.
CARD_METHODS = frozenset({"card", "credit", "debit"})


def parse_count(raw) -> dict | None:
    """O que a tela mandou (``{"card": ["1.230,00", ...], "pix": "0"}``) em centavos.

    ``None`` quando a tela não mandou a conferência: nada se grava. Um valor
    ilegível recusa o fechamento ANTES de tocar no livro, como na contagem do
    dinheiro: digitação torta não vira diferença calada.
    """
    from shopman.backstage.services.pos import parse_money_to_q

    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise POSError("A conferência do cartão e do Pix não chegou inteira. Digite os totais de novo.")
    card_raw = raw.get("card")
    if card_raw in (None, ""):
        card_raw = []
    elif not isinstance(card_raw, (list, tuple)):
        card_raw = [card_raw]
    try:
        card_reports_q = [parse_money_to_q(value) for value in card_raw if str(value or "").strip()]
        pix_q = parse_money_to_q(raw.get("pix") or "0")
    except POSError as exc:
        raise POSError("Um total do cartão ou do Pix está ilegível. Confira o valor digitado.") from exc
    if any(value < 0 for value in card_reports_q) or pix_q < 0:
        raise POSError("O total do cartão ou do Pix não pode ser negativo. Confira o valor digitado.")
    return {"card_reports_q": card_reports_q, "counted": {"card": sum(card_reports_q), "pix": pix_q}}


def expected_by_method(shift) -> dict[str, int]:
    """Quanto o turno recebeu em cartão e em Pix conferido no balcão, líquido de estornos.

    QUAIS recebimentos são do turno vem do livro: a venda, o acerto na retirada ou
    na entrega e a nota do cartão e do Pix do acerto da conta da casa
    (``shop.services.noncash_receipts``). QUANTO e COMO vêm do Payman. Do Pix entra
    só o atestado no balcão (``gateway_data.asserted_at_terminal``). O intent da
    conta da casa diz em ``settled_with`` com que o cliente acertou, e só conta no
    turno que recebeu o acerto, não no que fez a venda.
    """
    from django.db.models import Q, Sum
    from shopman.cashman.models import Entry
    from shopman.payman.models import PaymentIntent, PaymentTransaction

    from shopman.backstage.projections.cash_session import _intent_refs
    from shopman.shop.services.noncash_receipts import NONCASH_RECEIVED_EVENT, SOURCE_HOUSE_ACCOUNT
    from shopman.shop.services.payment_provenance import exclude_provider_simulated

    expected = dict.fromkeys(METHODS, 0)
    refs: set[str] = set()
    account_refs: set[str] = set()
    received = Q(kind__in=(Entry.Kind.SALE, Entry.Kind.COD_SETTLED)) | Q(
        kind=Entry.Kind.NOTE, payload__event=NONCASH_RECEIVED_EVENT
    )
    for entry in Entry.objects.filter(received, shift=shift):
        entry_refs = _intent_refs(entry)
        refs.update(entry_refs)
        if (entry.payload or {}).get("source") == SOURCE_HOUSE_ACCOUNT:
            account_refs.update(entry_refs)
    if not refs:
        return expected
    settled = (PaymentIntent.Status.CAPTURED, PaymentIntent.Status.REFUNDED)
    intents = exclude_provider_simulated(PaymentIntent.objects.filter(ref__in=refs, status__in=settled))
    refunded = dict(
        PaymentTransaction.objects.filter(intent__ref__in=refs, type=PaymentTransaction.Type.REFUND)
        .values("intent__ref")
        .annotate(total=Sum("amount_q"))
        .values_list("intent__ref", "total")
    )
    for ref, method, amount_q, gateway_data in intents.values_list("ref", "method", "amount_q", "gateway_data"):
        gateway_data = gateway_data or {}
        method = str((gateway_data.get("settled_with") if ref in account_refs else method) or "").strip().lower()
        if method in CARD_METHODS:
            bucket = "card"
        elif method == "pix" and (ref in account_refs or gateway_data.get("asserted_at_terminal")):
            bucket = "pix"
        else:
            continue
        expected[bucket] += int(amount_q or 0) - int(refunded.get(ref) or 0)
    return expected


def last_count(shift):
    """A conferência que vale: a última nota ``noncash_count`` do turno, ou ``None``.

    A correção não apaga a anterior: grava outra nota que aponta para ela
    (``parent``), e a última vale. O histórico fica no livro.
    """
    from shopman.cashman.models import Entry

    return (
        Entry.objects.filter(shift=shift, kind=Entry.Kind.NOTE, payload__event=NONCASH_EVENT)
        .order_by("-at", "-pk")
        .first()
    )


def counted_of(note) -> dict[str, int]:
    """O contado por meio de uma nota ``noncash_count``: ``{"card": 123000, "pix": 3000}``."""
    methods = (note.payload or {}).get("methods") or {}
    return {method: int((methods.get(method) or {}).get("counted_q") or 0) for method in METHODS}


def record_count(shift, *, actor, count: dict, approved_by=None, reason: str = "", corrects=None):
    """Grava a conferência e o veredito no livro do turno; fora da régua, avisa o dono.

    Chamado por ``pos.close_cash_shift`` dentro da transação do fechamento:
    ou a gaveta e a conferência entram juntas, ou nenhuma. A correção do Fim do
    dia (``closing.correct_shift_count``) chama o mesmo, com ``corrects`` (a nota
    que valia), o motivo e a assinatura do gerente: esperado e veredito se refazem,
    e o alerta da nota corrigida se resolve (se ainda vale, nasce outro com os
    números novos).
    """
    from shopman.cashman import services as cash
    from shopman.cashman.models import Entry

    from shopman.backstage.services.cash_tolerance import policy_for

    # O alerta da nota corrigida se acha ANTES de nascer o novo: a busca pelo rastro
    # (nota de antes do ``alert_id``) não pode confundi-lo com o que nasce agora.
    previous_alert_id = _alert_id_of(corrects) if corrects is not None else None
    expected = expected_by_method(shift)
    policy = policy_for(shift.terminal)
    methods = {}
    for method in METHODS:
        counted_q = int(count["counted"][method])
        difference_q = counted_q - expected[method]
        tolerance_q = policy.tolerance_q(expected[method])
        methods[method] = {
            "expected_q": expected[method],
            "counted_q": counted_q,
            "difference_q": difference_q,
            "tolerance_q": tolerance_q,
            "within": abs(difference_q) <= tolerance_q,
        }
    outside = [method for method in METHODS if not methods[method]["within"]]
    alert = None
    if outside:
        alert = _alert(shift, methods={method: methods[method] for method in outside}, corrected=corrects is not None)
    payload = {
        "event": NONCASH_EVENT,
        "card_reports_q": [int(value) for value in count["card_reports_q"]],
        "methods": methods,
        "policy": policy.as_dict(),
    }
    if alert is not None:
        payload["alert_id"] = alert.pk
    note = cash.record(
        Entry.Kind.NOTE,
        shift=shift,
        operator=actor,
        approved_by=approved_by,
        parent=corrects,
        reason=reason or "Conferência do cartão e do Pix",
        payload=payload,
    )
    if previous_alert_id:
        from shopman.backstage.services.alerts import resolve_alert_pk

        # Os números do alerta antigo deixaram de valer: a nota corrigida não vale mais.
        resolve_alert_pk(int(previous_alert_id), actor=actor.get_username() if actor is not None else "sistema")
    return note


def _alert_id_of(note) -> int | None:
    """O alerta que a nota fez nascer: ``alert_id``, ou, na nota de antes dele, o mesmo alerta pelo rastro.

    A nota gravada antes do ``alert_id`` (16/12/2026, #5273) não guarda o alerta, mas
    ele nasceu na MESMA transação, segundos antes dela, com o caixa na frase: o tipo,
    o rótulo do caixa e o instante bastam para achá-lo sem pegar o de outro turno.
    """
    from datetime import timedelta

    from shopman.backstage.models import OperatorAlert

    payload = note.payload or {}
    if "alert_id" in payload:
        return payload.get("alert_id")
    methods = payload.get("methods") or {}
    if all((methods.get(method) or {}).get("within", True) for method in METHODS):
        return None
    label = str(note.shift.terminal.label or note.shift.terminal.ref)
    return (
        OperatorAlert.objects.filter(
            type=ALERT_TYPE,
            resolved_at__isnull=True,
            message__contains=f" do caixa do {label} de ",
            created_at__gte=note.at - timedelta(minutes=1),
            created_at__lte=note.at + timedelta(minutes=1),
        )
        .order_by("-created_at")
        .values_list("pk", flat=True)
        .first()
    )


def _alert(shift, *, methods: dict, corrected: bool = False):
    from django.utils import timezone
    from shopman.utils.monetary import format_money

    from shopman.backstage.services.alerts import create_alert

    label = str(shift.terminal.label or shift.terminal.ref)
    day = timezone.localtime(shift.closed_at or shift.opened_at).strftime("%d/%m")
    parts = []
    for method, row in methods.items():
        sign = "sobra" if row["difference_q"] > 0 else "falta"
        parts.append(
            f"{METHOD_LABELS[method]}: {sign} de R$ {format_money(abs(row['difference_q']))} "
            f"(esperado R$ {format_money(row['expected_q'])}, informado R$ {format_money(row['counted_q'])}, "
            f"tolerância R$ {format_money(row['tolerance_q'])})"
        )
    what = "A conferência corrigida" if corrected else "A conferência"
    verb = "ficou" if corrected else "fechou"
    return create_alert(
        type=ALERT_TYPE,
        severity="warning",
        message=(
            f"{what} do caixa do {label} de {day} {verb} fora da tolerância. {'; '.join(parts)}. "
            "Confira o relatório da maquininha e os Pix recebidos no Fim do dia do PDV."
        ),
    )

