"""O comprovante de caixa que o balcão nunca respondeu vira alerta (#5652): o Watchman do papel do caixa.

Só o navegador do balcão sabe o que o agente respondeu, e o resultado entra no livro como
``receipt_result``. Se a tela não responde (aba fechada, rede caída), :func:`sweep_unanswered`
abre ``OperatorAlert`` (:data:`ALERT_TYPE`), um por lançamento para sempre, identificado pelo id
do lançamento; :func:`resolve` o fecha com qualquer resultado. Não grava no livro: "o balcão não
disse" já é a ausência de filho, e o dinheiro nunca depende do papel.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from django.utils import timezone

from shopman.backstage.services.cash_float import is_correction
from shopman.backstage.services.pos_print_outcome import ANSWER_GRACE

#: O comprovante de caixa sem resposta do balcão (público operação).
ALERT_TYPE = "cash_receipt_unanswered"

#: Só o lançamento recente: o comprovante de ontem não se imprime mais com proveito.
WINDOW = timedelta(hours=24)

#: A varredura nasceu aqui (22/12/2026, 10h de Brasília): o lançamento de antes é
#: história, não aviso. Sem este piso, o primeiro ciclo alertaria o dia inteiro.
NOT_BEFORE = datetime(2026, 12, 22, 13, 0, tzinfo=UTC)


def sweep_unanswered(*, now=None) -> int:
    """Alerta a saída e a entrada de caixa sem resposta do balcão; devolve quantos alertas nasceram."""
    from shopman.cashman.models import Entry

    now = now or timezone.now()
    pending = (
        Entry.objects.filter(
            kind__in=[Entry.Kind.CASH_OUT, Entry.Kind.CASH_IN],
            at__gte=max(now - WINDOW, NOT_BEFORE),
            at__lte=now - ANSWER_GRACE,
        )
        .exclude(children__kind=Entry.Kind.RECEIPT_RESULT)
        .select_related("operator")
        .order_by("at", "id")
    )
    # A correção do fundo não tem papel: a assinatura do gerente está na própria linha.
    return sum(1 for entry in pending if not is_correction(entry) and _raise(entry))


def _raise(entry) -> bool:
    """Trava a linha do lançamento, revalida e só então cria: duas varreduras dão um alerta só."""
    from django.db import transaction
    from shopman.cashman.models import Entry

    from shopman.shop.adapters import alert as alert_adapter

    key = _key(entry)
    with transaction.atomic():
        locked = Entry.objects.select_for_update().filter(pk=entry.pk).first()
        # Um por lançamento para sempre (o alerta visto ou fechado também segura), e só sem resposta.
        if locked is None or _answered(locked) or alert_adapter.recent_exists(
            ALERT_TYPE, entry.at, technical_detail_contains=key, active_only=False
        ):
            return False
        if _alert(entry, key) is None:
            return False
    # O resultado que entrou enquanto o alerta nascia: o `resolve` dele não achou alerta, fecha aqui.
    if _answered(entry):
        resolve(entry)
    return True


def resolve(entry) -> None:
    """O balcão respondeu (qualquer resultado): o alerta do comprovante deste lançamento fecha."""
    from shopman.shop.adapters import alert as alert_adapter

    key = _key(entry)
    for pk, _created, _resolved, detail in alert_adapter.rows_with_detail(ALERT_TYPE):
        if detail == key:
            alert_adapter.resolve_pk(pk, actor="balcão respondeu o comprovante")


def _key(entry) -> str:
    """A identidade do alerta é o id do lançamento, no rastro técnico (nunca na frase)."""
    return f"cash_entry={entry.pk};"


def _answered(entry) -> bool:
    from shopman.cashman.models import Entry

    return entry.children.filter(kind=Entry.Kind.RECEIPT_RESULT).exists()


def _alert(entry, key: str):
    from shopman.utils.formatting import format_clock

    from shopman.shop.services.observability import create_operator_alert

    who = entry.operator.get_username() if entry.operator_id else ""
    by = f" por {who}" if who else ""
    kind = entry.get_kind_display()
    return create_operator_alert(
        type=ALERT_TYPE,
        severity="warning",
        stamp_dedupe=False,
        technical_detail=key,
        message=(
            f"{kind} das {format_clock(entry.at)}{by}: o balcão não respondeu se o comprovante saiu. "
            "Confira na impressora do balcão. Se não saiu, a Segunda via sai no PDV, em Relatório de caixa, "
            "com quem audita o caixa."
        ),
    )
