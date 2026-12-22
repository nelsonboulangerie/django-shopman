"""O comprovante de caixa que o balcão nunca respondeu vira alerta (#5652).

Quem imprime é o navegador do balcão, e só ele sabe o que o agente respondeu: o
resultado entra no livro como ``receipt_result`` (``pos.record_receipt_result``).
Quando a tela não responde (aba fechada, rede caída, agente pendurado), a saída ou
entrada de caixa ficava sem resultado e sem aviso. Esta é a rede, o Watchman do
papel do caixa:

- :func:`sweep_unanswered`: lançamento sem NENHUM ``receipt_result`` depois de
  :data:`ANSWER_GRACE` vira ``OperatorAlert`` (:data:`ALERT_TYPE`), um por
  lançamento para sempre (o alerta reconhecido ou resolvido também conta).
- :func:`resolve`: qualquer resultado que chega fecha o alerta daquele lançamento.

Não grava no livro: o livro guarda o que o balcão disse, e "o balcão não disse"
já é a ausência de filho. O dinheiro nunca depende do papel.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from django.utils import timezone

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

    from shopman.shop.adapters import alert as alert_adapter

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
    alerted = 0
    for entry in pending:
        marker = _marker(entry)
        # Um por lançamento para sempre: o alerta que alguém já viu ou fechou também segura.
        if alert_adapter.recent_exists(ALERT_TYPE, entry.at, message_contains=marker, active_only=False):
            continue
        if _alert(entry, marker) is not None:
            alerted += 1
    return alerted


def resolve(entry) -> None:
    """O balcão respondeu (qualquer resultado): o alerta do comprovante deste lançamento fecha."""
    from shopman.shop.adapters import alert as alert_adapter

    alert_adapter.resolve_matching(ALERT_TYPE, message_contains=_marker(entry), actor="balcão respondeu o comprovante")


def _marker(entry) -> str:
    """O código do comprovante: o mesmo do papel e da conferência no Admin, único por lançamento."""
    from shopman.backstage.services.receipt_verify import code_for

    return f"comprovante {code_for(entry.pk)}"


def _alert(entry, marker: str):
    from shopman.utils.formatting import format_clock
    from shopman.utils.monetary import format_money

    from shopman.shop.services.observability import create_operator_alert

    who = entry.operator.get_username() if entry.operator_id else ""
    by = f" por {who}" if who else ""
    return create_operator_alert(
        type=ALERT_TYPE,
        severity="warning",
        dedupe_key=marker,
        message=(
            f"{entry.get_kind_display()} de R$ {format_money(abs(int(entry.amount_q)))} às "
            f"{format_clock(entry.at)}{by}: o balcão não respondeu se o {marker} saiu na impressora. "
            "Confira o papel; se não saiu, imprima a Segunda via no PDV, em Relatório de caixa."
        ),
    )
