"""O que o iFood já disse sobre o fim do pedido: a resposta única que todas as portas leem."""

from __future__ import annotations

from enum import StrEnum

from shopman.utils.formatting import format_clock

#: O código de entrega validado: o cliente recebeu a sacola do entregador do iFood.
DELIVERED_STEP = "DELIVERY_DROP_CODE_VALIDATION_SUCCESS"
#: O que a tela diz do pedido que o iFood cancelou e aqui não pôde ser cancelado (#6070).
CANCELLED_THERE = (
    "O iFood cancelou este pedido, e ele não fecha como venda. Se a sacola ainda está na loja, "
    "não entregue. Confira no Portal do iFood e chame o gerente."
)


class RemoteAnswer(StrEnum):
    """Avançar, cancelar, avisar o iFood e o texto da tela saem daqui, nunca de conta própria."""

    CANCELLED = "cancelled"  # nunca fecha como venda
    CONCLUDED = "concluded"  # encerra aqui; não há mais o que recusar, cancelar nem avisar lá
    SILENT = "silent"  # o dia passou sem o fim, e não se espera mais: encerra aqui, sem avisar lá
    WAITING = "waiting"  # a loja pediu o cancelamento e o iFood ainda não respondeu
    OPEN = ""  # sem fim: inclusive o cancelamento recusado e o que não chegou lá

    @property
    def ended(self) -> bool:
        """O iFood já deu o fim, ou não dá mais: nada nosso vai mais para lá."""
        return self in (RemoteAnswer.CANCELLED, RemoteAnswer.CONCLUDED, RemoteAnswer.SILENT)


def remote_answer(order) -> RemoteAnswer:
    """O fim que o iFood já deu vale mais que o cancelamento que a loja pediu e espera.

    O silêncio é fato gravado (``ifood_events.note_silence``): nenhuma porta lê o relógio, e o
    fim que chegar depois dele prevalece.
    """
    data = getattr(order, "data", None) or {}
    facts = data.get("ifood") or {}
    if facts.get("remote_cancelled"):
        return RemoteAnswer.CANCELLED
    if conclusion_fact(facts):
        return RemoteAnswer.CONCLUDED
    if facts.get("remote_silent"):
        return RemoteAnswer.SILENT
    return RemoteAnswer.WAITING if cancellation_requested(order) else RemoteAnswer.OPEN


def order_cancelled(order) -> bool:
    """O pedido foi cancelado: aqui, ou só no iFood, com ele travado aqui (#6070)."""
    return order.status == "cancelled" or remote_answer(order) == RemoteAnswer.CANCELLED


def cancelled_refusal(order) -> str:
    """Por que não se chama mais entregador: a frase, ou ``""`` quando o iFood não cancelou."""
    return CANCELLED_THERE if remote_answer(order) == RemoteAnswer.CANCELLED else ""


def cancellation_requested(order) -> bool:
    """A loja pediu o cancelamento e o pedido segue sem resposta gravada (não diz se já houve fim)."""
    request = (getattr(order, "data", None) or {}).get("ifood_cancellation_request") or {}
    state = request.get("state")
    return state in {"queued", "sent"} or (state == "error" and request.get("retryable") is True)


def conclusion_fact(facts: dict) -> str:
    """Qual fato diz que o iFood já encerrou o pedido: ``"CON"``, ``"DELIVERED"`` ou ``""``.

    Com entregador do iFood, o código de entrega validado é o mesmo fim que o CON:
    o cliente recebeu (IFOOD-261205-2013 ficou "Aceito" com o CON perdido).
    """
    if facts.get("remote_concluded"):
        return "CON"
    by_ifood = str(facts.get("delivered_by") or "").upper() == "IFOOD"
    if by_ifood and (facts.get("logistics") or {}).get(DELIVERED_STEP):
        return "DELIVERED"
    return ""


def concluded_refusal(order, *, verb: str = "cancelar") -> str:
    """Recusa de antemão quando o iFood já CONCLUIU o pedido (:func:`remote_answer`).

    Depois do CON o iFood não lista mais motivos de cancelamento nem aceita o
    pedido de cancelar: tentar mesmo assim só chegava à leitura dos motivos, que
    falhava, e a tela via um 503 sem sentido (alpha, 07/11/2026, IFOOD-261107-3761).
    Devolve a frase para o operador, ou ``""`` quando nada impede.
    """
    if getattr(order, "channel_ref", "") != "ifood" or remote_answer(order) != RemoteAnswer.CONCLUDED:
        return ""
    facts = order.data["ifood"]
    fact = facts.get("remote_concluded") or facts["logistics"][DELIVERED_STEP]
    when = ""
    observed_at = fact.get("observed_at") if isinstance(fact, dict) else None
    if observed_at:
        from datetime import datetime

        from django.utils import timezone

        try:
            moment = datetime.fromisoformat(str(observed_at))
            if timezone.is_aware(moment):
                when = f" às {format_clock(moment)}"
        except ValueError:
            when = ""
    return f"O iFood já concluiu este pedido{when}. Não dá mais para {verb}."


__all__ = [
    "CANCELLED_THERE", "DELIVERED_STEP", "RemoteAnswer", "cancellation_requested", "cancelled_refusal",
    "concluded_refusal", "conclusion_fact", "order_cancelled", "remote_answer",
]
