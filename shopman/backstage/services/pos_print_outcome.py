"""O papel que o balcão pediu no fechamento: saiu, falhou, ou ninguém respondeu.

Prova do alpha (21/12/2026, PDV-261221-N85): a venda pediu "imprimir nota", o
servidor compôs a DANFE (``danfe_printed_at``) e daí em diante nada ficou
registrado em lugar nenhum. O resultado do papel vivia num toast de 7 s no
navegador; o dono não viu papel nem aviso. Falha calada é proibida.

Quem imprime no balcão é o navegador (bytes do servidor, agente na loopback), e
só ele sabe o que o agente respondeu. Por isso duas portas, e nenhuma depende da
outra:

- :func:`record`: a tela conta o resultado. Falha vira fato no pedido e
  ``OperatorAlert`` (``pos_print_failed``); papel enviado resolve o alerta.
- :func:`sweep_unanswered`: o Watchman do papel. Pedido do PDV que pediu papel,
  cuja DANFE foi composta e que nunca teve resposta (aba fechada, agente
  pendurado, espera interrompida) vira o mesmo alerta. A tela pode morrer; o
  servidor não esquece o que prometeu ao cliente.

O fato mora em ``Order.data["counter_print"]`` (data-schemas.md).
"""

from __future__ import annotations

from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from shopman.backstage.constants import POS_CHANNEL_REF

#: O alerta do papel do balcão que não saiu (público operação).
ALERT_TYPE = "pos_print_failed"

#: A chave do fato em ``Order.data``.
DATA_KEY = "counter_print"

#: Os papéis que a tela do balcão relata, como a frase do alerta os nomeia.
DOCUMENTS = {"danfe": "a DANFE", "receipt": "o recibo"}

#: ``sent``: o agente entregou os bytes à fila da impressora. ``failed``: não saiu.
STATUSES = ("sent", "failed")

#: Composta e sem resposta da tela depois disto: a tela não vai mais responder.
ANSWER_GRACE = timedelta(minutes=2)

#: Até quando para trás a varredura olha (o alerta já nasceu antes disso).
SWEEP_WINDOW = timedelta(hours=12)


class PrintOutcomeError(ValueError):
    """Relato que não descreve um papel do balcão; ``field`` diz qual campo corrigir."""

    def __init__(self, message: str, *, field: str):
        super().__init__(message)
        self.field = field


def record(order_ref: str, *, document: str, status: str, detail: str = "", terminal_ref: str = "") -> dict:
    """Grava o que aconteceu com o papel e abre ou resolve o alerta."""
    from shopman.orderman.models import Order

    if document not in DOCUMENTS:
        raise PrintOutcomeError("Papel desconhecido.", field="document")
    if status not in STATUSES:
        raise PrintOutcomeError("Resultado desconhecido.", field="status")
    detail = " ".join(str(detail or "").split())[:200]
    if status == "failed" and not detail:
        # Falha sem motivo deixaria o operador sem saber o que fazer (O1).
        raise PrintOutcomeError("Diga por que o papel não saiu.", field="detail")
    fact = {
        "status": status,
        "detail": detail,
        "at": timezone.now().isoformat(),
        "terminal_ref": str(terminal_ref or "")[:80],
    }
    with transaction.atomic():
        order = Order.objects.select_for_update().filter(ref=order_ref).first()
        if order is None:
            raise Order.DoesNotExist(order_ref)
        data = order.data or {}
        papers = dict(data.get(DATA_KEY) or {})
        papers[document] = fact
        data[DATA_KEY] = papers
        order.data = data
        order.save(update_fields=["data", "updated_at"])
    if status == "failed":
        _alert(order_ref, DOCUMENTS[document], detail)
    elif _all_papers_out(data, papers):
        _resolve(order_ref)
    return fact


def _all_papers_out(data: dict, papers: dict) -> bool:
    """O alerta é do pedido: fecha quando nenhum papel dele segue sem sair.

    A DANFE composta e ainda sem relato conta como papel sem sair: o recibo
    enviado depois não fecha o alerta da varredura.
    """
    if data.get("danfe_printed_at") and "danfe" not in papers:
        return False
    return all(paper.get("status") == "sent" for paper in papers.values())


def sweep_unanswered(*, now=None) -> int:
    """A DANFE pedida no balcão, composta, e sem resposta da tela vira alerta."""
    from shopman.orderman.models import Order

    now = now or timezone.now()
    alerted = 0
    recent = Order.objects.filter(
        channel_ref=POS_CHANNEL_REF,
        created_at__gte=now - SWEEP_WINDOW,
    )
    for order in recent.iterator():
        data = order.data or {}
        receipt = data.get("receipt") if isinstance(data.get("receipt"), dict) else {}
        if "print" not in (receipt.get("channels") or []):
            continue
        if (data.get(DATA_KEY) or {}).get("danfe"):
            continue
        composed = _parse(data.get("danfe_printed_at"))
        if composed is None or now - composed < ANSWER_GRACE:
            continue
        _alert(
            order.ref,
            DOCUMENTS["danfe"],
            "a nota foi composta e a impressora do balcão nunca respondeu",
        )
        alerted += 1
    return alerted


def _parse(value):
    from django.utils.dateparse import parse_datetime

    try:
        return parse_datetime(str(value or "")) if value else None
    except ValueError:  # silêncio-deliberado: o carimbo é nosso (isoformat); ilegível, não há composição a vigiar
        return None


def _alert(order_ref: str, paper: str, reason: str) -> None:
    from shopman.shop.services.observability import create_operator_alert

    create_operator_alert(
        type=ALERT_TYPE,
        severity="warning",
        order_ref=order_ref,
        dedupe_key=f"Papel do balcão {order_ref}",
        message=(
            f"Papel do balcão {order_ref}: {paper} não saiu na impressora ({reason}). "
            "Imprima de novo em Últimas vendas do PDV."
        ),
    )


def _resolve(order_ref: str) -> None:
    from shopman.shop.adapters import alert as alert_adapter

    alert_adapter.resolve(ALERT_TYPE, order_ref=order_ref, actor="papel do balcão enviado")
