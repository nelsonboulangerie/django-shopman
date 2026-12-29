"""O fundo de troco do turno, e o que NÃO é movimento de caixa.

O livro não edita (``cashman.Entry``), e o pacote só grava ``float_in`` ao abrir o turno. A
correção do fundo digitado errado entra então como ``cash_in`` ou ``cash_out`` da diferença,
marcada em ``payload["event"]``: ela é FUNDO, não entrada nem saída de caixa. Quem lê o livro
pergunta aqui, e não ao ``kind``; ``test_leitores_do_livro`` compara todos os leitores.
"""

from __future__ import annotations

from django.db import transaction
from shopman.utils.monetary import format_money

from shopman.backstage.services.exceptions import POSError

#: A marca da linha de correção (``Entry.payload["event"]``).
CORRECTION_EVENT = "float_correction"

TOO_LATE = (
    "O fundo só muda antes da primeira venda e de qualquer entrada ou saída de dinheiro. "
    "Conte certo no fechamento: a diferença aparece para o dono."
)


def is_correction(entry) -> bool:
    """A linha é a correção do fundo? Vale para o lançamento e para o evento do B.I."""
    return (entry.payload or {}).get("event") == CORRECTION_EVENT


def is_movement(entry) -> bool:
    """Isto é movimento de caixa (entrada ou saída, com comprovante)? A única resposta da casa."""
    return entry.kind in ("cash_in", "cash_out") and not is_correction(entry)


def float_q(entries) -> int:
    """O fundo que vale: o declarado na abertura e as correções dele."""
    return sum(int(entry.amount_q) for entry in entries if entry.kind == "float_in" or is_correction(entry))


def _money_moved(entries) -> bool:
    """Já houve venda (em qualquer forma) ou outro dinheiro na gaveta, além do fundo?"""
    from shopman.cashman.models import Entry

    return any(
        Entry.SIGN_BY_KIND.get(entry.kind) != "0" and entry.kind != Entry.Kind.FLOAT_IN and not is_correction(entry)
        for entry in entries
    )


def correctable_q(shift) -> int | None:
    """O fundo de agora enquanto ele ainda pode ser corrigido; ``None`` depois disso."""
    entries = list(shift.entries.all())
    return None if _money_moved(entries) else float_q(entries)


def correct(*, operator, amount_raw, reason: str, manager_approval: dict | None = None, terminal_ref: str = ""):
    """Corrige o fundo digitado errado, com motivo e a assinatura do gerente (dono, 28/12/2026)."""
    from shopman.cashman.models import Entry, Shift

    from shopman.backstage.services import pos as pos_service
    from shopman.shop.services.pos import validate_manager_override

    shift = pos_service._open_shift_or_raise(operator, terminal_ref)
    if not str(amount_raw or "").strip():
        raise POSError("Informe o valor certo.")
    corrected_q = pos_service.parse_money_to_q(amount_raw)
    if corrected_q < 0:
        raise POSError("O fundo de troco não pode ser negativo.")
    reason = str(reason or "").strip()[:120]
    if not reason:
        raise POSError("Informe o motivo da correção.")
    # Antes do PIN: o gerente não assina o que já não pode mudar.
    _previous_or_raise(shift, corrected_q)
    approved_by = validate_manager_override(
        manager_approval or {}, operator_username=operator.get_username(), action="cash_float_correction",
    )
    with transaction.atomic():
        # A trava é a mesma que toda linha do livro pega: a venda que chegar junto entra antes
        # (e a correção é recusada) ou depois (e já encontra o fundo certo).
        Shift.objects.select_for_update().get(pk=shift.pk)
        previous_q = _previous_or_raise(shift, corrected_q)
        return pos_service._record(
            Entry.Kind.CASH_IN if corrected_q > previous_q else Entry.Kind.CASH_OUT,
            shift=shift,
            operator=operator,
            approved_by=approved_by,
            amount_q=corrected_q - previous_q,
            parent=shift.entries.filter(kind=Entry.Kind.FLOAT_IN).first(),
            # O Admin do livro só mostra o motivo: ele diz sozinho o que foi esta "saída" ou "entrada".
            reason=f"Correção do fundo: de R$ {format_money(previous_q)} para R$ {format_money(corrected_q)}. {reason}",
            payload={"event": CORRECTION_EVENT, "previous_q": previous_q, "corrected_q": corrected_q},
        )


def _previous_or_raise(shift, corrected_q: int) -> int:
    previous_q = correctable_q(shift)
    if previous_q is None:
        raise POSError(TOO_LATE)
    if previous_q == corrected_q:
        raise POSError(f"O fundo já é R$ {format_money(previous_q)}. Digite outro valor.")
    return previous_q
