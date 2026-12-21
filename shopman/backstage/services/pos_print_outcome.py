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
- :func:`mark_requested`: compor os bytes de um papel para o balcão é pedir o
  papel; o pedido fica ``requested`` até a tela contar o fim.
- :func:`sweep_unanswered`: o Watchman do papel. O papel ``requested`` sem
  resposta da tela (aba fechada, agente pendurado, espera interrompida) vira
  falha e o mesmo alerta. A tela pode morrer; o servidor não esquece o que
  prometeu ao cliente.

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

#: ``printed``: a impressora confirmou o papel. ``sent``: o agente entregou à fila, sem confirmação. ``failed``: não saiu.
STATUSES = ("printed", "sent", "failed")

#: Os que dizem que o papel saiu do agente: com (``printed``) ou sem confirmação da impressora.
OUT = ("printed", "sent")

#: Composto para o balcão e ainda sem resposta da tela.
REQUESTED = "requested"

#: O que resolve um relato recusado.
RECOVERY = "Envie document danfe ou receipt e status printed, sent ou failed; a falha leva o motivo em detail."

#: O motivo que a varredura grava quando a tela nunca respondeu.
UNANSWERED = "o papel foi composto e a impressora do balcão nunca respondeu"

#: Composta e sem resposta da tela depois disto: a tela não vai mais responder.
ANSWER_GRACE = timedelta(minutes=2)


class PrintOutcomeError(ValueError):
    """Relato que não descreve um papel do balcão; ``field`` diz qual campo corrigir."""

    def __init__(self, message: str, *, field: str):
        super().__init__(message)
        self.field = field


def record(
    order_ref: str,
    *,
    document: str,
    status: str,
    detail: str = "",
    terminal_ref: str = "",
    only_if_unchanged: dict | None = None,
) -> dict | None:
    """Grava o que aconteceu com o papel e abre ou resolve o alerta.

    ``detail`` vai até 200 caracteres, espaços colapsados (é uma linha de alerta).
    Com ``only_if_unchanged`` (a varredura), só grava se o papel segue igual ao
    que ela leu, sob a trava: o relato da tela ou o pedido de nova via que chegou
    antes vence, e devolve None.
    """
    if document not in DOCUMENTS:
        raise PrintOutcomeError("Papel desconhecido: use danfe ou receipt.", field="document")
    if status not in STATUSES:
        raise PrintOutcomeError("Resultado desconhecido: use printed, sent ou failed.", field="status")
    detail = " ".join(str(detail or "").split())[:200]
    if status == "failed" and not detail:
        # Falha sem motivo deixaria o operador sem saber o que fazer (O1).
        raise PrintOutcomeError("Diga em detail por que o papel não saiu.", field="detail")
    fact = {
        "status": status,
        "detail": detail,
        "at": timezone.now().isoformat(),
        "terminal_ref": str(terminal_ref or "")[:80],
    }
    # O alerta nasce e morre sob a mesma trava do fato, e segue o fato como ele
    # está DEPOIS da escrita (relido): o relato que chegou no meio vence.
    with transaction.atomic():
        if _write(order_ref, document, fact, only_if=only_if_unchanged) is None:
            return None
        papers = _papers(order_ref)
        if (papers.get(document) or {}).get("status") == "failed":
            _alert(order_ref, DOCUMENTS[document], papers[document].get("detail") or detail)
            papers = _papers(order_ref)  # o relato que entrou enquanto o alerta nascia
        # O alerta é do pedido: fecha quando nenhum papel segue sem sair (``requested`` não saiu).
        if all(paper.get("status") in OUT for paper in papers.values()):
            _resolve(order_ref)
    return fact


def _papers(order_ref: str) -> dict:
    from shopman.orderman.models import Order

    data = Order.objects.filter(ref=order_ref).values_list("data", flat=True).first() or {}
    return dict(data.get(DATA_KEY) or {})


def mark_requested(order_ref: str, document: str) -> None:
    """Os bytes do papel foram compostos para o balcão: falta a tela contar o fim."""
    _write(order_ref, document, {"status": REQUESTED, "at": timezone.now().isoformat()})


def on_nfce_authorized(sender, order=None, **kwargs) -> None:
    """A NFC-e da venda do balcão autorizou e a venda pediu papel: a DANFE fica devida.

    A rede de baixo do caminho da tela: se ela nunca compuser a DANFE (Pix
    confirmado depois de um recarregar, aba fechada), a varredura alerta. A
    entrega imprime no despacho (``order_danfe``) e fica de fora.
    """
    ref = getattr(order, "ref", "")
    if ref:
        transaction.on_commit(lambda: _danfe_due(ref))


def _danfe_due(order_ref: str) -> None:
    from shopman.orderman.models import Order

    from shopman.shop.services.order_helpers import get_fulfillment_type

    order = Order.objects.filter(ref=order_ref, channel_ref=POS_CHANNEL_REF).first()
    if order is None or get_fulfillment_type(order) == "delivery":
        return
    receipt = (order.data or {}).get("receipt")
    if "print" not in ((receipt if isinstance(receipt, dict) else {}).get("channels") or []):
        return
    # Só quando a tela ainda não pediu nem relatou: o que ela disse vale mais.
    _write(order_ref, "danfe", {"status": REQUESTED, "at": timezone.now().isoformat()}, only_if={})


def _write(order_ref: str, document: str, fact: dict, *, only_if: dict | None = None) -> dict | None:
    from shopman.orderman.models import Order

    with transaction.atomic():
        order = Order.objects.select_for_update().filter(ref=order_ref).first()
        if order is None:
            raise Order.DoesNotExist(order_ref)
        data = order.data or {}
        papers = dict(data.get(DATA_KEY) or {})
        if only_if is not None and (papers.get(document) or {}) != only_if:
            return None
        papers[document] = fact
        data[DATA_KEY] = papers
        order.data = data
        order.save(update_fields=["data", "updated_at"])
    return papers


def sweep_unanswered(*, now=None) -> int:
    """O papel pedido ao balcão e sem resposta da tela vira falha e alerta.

    A consulta é pelo próprio fato (``requested``), não por janela de tempo: o
    worker parado por horas não faz pedido nenhum escapar.
    """
    from django.db.models import Q
    from shopman.orderman.models import Order

    now = now or timezone.now()
    # Sem filtro de canal: a encomenda da loja retirada no balcão também é papel do balcão.
    pending = Order.objects.filter(
        Q(**{f"data__{DATA_KEY}__danfe__status": REQUESTED}) | Q(**{f"data__{DATA_KEY}__receipt__status": REQUESTED})
    )
    failed = 0
    for order in pending.iterator():
        for document, paper in ((order.data or {}).get(DATA_KEY) or {}).items():
            if document not in DOCUMENTS or paper.get("status") != REQUESTED:
                continue
            asked = _parse(paper.get("at"))
            if asked is not None and now - asked < ANSWER_GRACE:
                continue
            if record(order.ref, document=document, status="failed", detail=UNANSWERED, only_if_unchanged=paper):
                failed += 1
    return failed


def _parse(value):
    from django.utils.dateparse import parse_datetime

    try:
        return parse_datetime(str(value or "")) if value else None
    except ValueError:  # silêncio-deliberado: o carimbo é nosso (isoformat); ilegível conta como vencido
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
