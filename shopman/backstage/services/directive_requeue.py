"""Reprocessar a tarefa de fundo (Directive) que falhou de vez.

O Core já deixa a tarefa ``failed`` voltar à fila (a trava de dedupe só vale para
``queued``/``running``) e o worker a roda pela régua do handler. Falta só o gesto
de gente, com recusa clara para o que não se refaz por aqui:

- o tópico com gesto próprio, que faz mais que devolver à fila (a NFC-e remonta a
  nota e consulta o emissor; o aceite do iFood confere o prazo);
- dinheiro (``payment.*``, ``courier.*``) e efeito público sem recibo por alvo (campanha);
- tópico sem handler: voltaria à fila para esperar para sempre;
- tarefa que não falhou, ou com uma igual viva ou concluída depois dela.

``attempts`` volta para 1, como no ``requeue_fiscal_emission``: a tentativa que
falhou conta, e o handler que consulta antes de refazer (``attempts > 1``) consulta.
"""

from __future__ import annotations

from django.db import IntegrityError, transaction
from django.utils import timezone

#: Tópico (ou prefixo terminado em ".") que não volta à fila por aqui, e o que fazer.
REFUSED_TOPICS: dict[str, str] = {
    "payment.": (
        "Tarefa de pagamento mexe em dinheiro e não se reprocessa por aqui. "
        "O estorno que não saiu se tenta de novo no pedido, no Gestor."
    ),
    "fiscal.emit_nfce": (
        "A NFC-e se reprocessa no pedido, no Gestor (Reprocessar NFC-e): ele remonta a "
        "nota e consulta o emissor antes de reenviar."
    ),
    "courier.": (
        "Corrida de entregador custa dinheiro e se resolve no pedido, no Gestor (Chamar de novo): "
        "ele confere antes o que a central recebeu."
    ),
    "announcement.": (
        "Publicar ou disparar campanha de novo pode repetir o que já saiu ao público. "
        "Confira no Marketing o que saiu antes de refazer por lá."
    ),
}

IFOOD_ACCEPT_REFUSAL = (
    "O aceite do iFood se reenvia no pedido, no Gestor: ele confere antes o prazo do iFood."
)


class RequeueRefused(Exception):
    """A tarefa não volta à fila; a mensagem diz por quê e o que fazer."""


def _topic_refusal(directive) -> str:
    for key, reason in REFUSED_TOPICS.items():
        if directive.topic == key or (key.endswith(".") and directive.topic.startswith(key)):
            return reason
    from shopman.shop.services import ifood_accept_sync

    order_ref = str((directive.payload or {}).get("order_ref") or "")
    if order_ref and directive.dedupe_key == ifood_accept_sync.dedupe_key(order_ref):
        return IFOOD_ACCEPT_REFUSAL
    return ""


def refusal(directive) -> str:
    """Por que esta tarefa não volta à fila agora; vazio quando volta."""
    from shopman.orderman import registry
    from shopman.orderman.models import Directive

    if directive is None:
        return "Esta tarefa não existe mais. Recarregue a lista."
    if directive.status != Directive.Status.FAILED:
        return {
            Directive.Status.QUEUED: "Esta tarefa já está na fila e roda sozinha.",
            Directive.Status.RUNNING: "Esta tarefa está rodando agora. Espere o resultado.",
        }.get(directive.status, "Esta tarefa já foi concluída. Não há o que reprocessar.")
    topic_refusal = _topic_refusal(directive)
    if topic_refusal:
        return topic_refusal
    if registry.get_directive_handler(directive.topic) is None:
        return (
            f"Nenhum processo do sistema roda o tópico {directive.topic}: de volta à fila, "
            "a tarefa esperaria para sempre. Avise a TI."
        )
    if directive.dedupe_key:
        twins = Directive.objects.filter(topic=directive.topic, dedupe_key=directive.dedupe_key).exclude(pk=directive.pk)
        live = twins.filter(status__in=(Directive.Status.QUEUED, Directive.Status.RUNNING)).order_by("-pk").first()
        if live is not None:
            return f"Uma tarefa igual (#{live.pk}) já está na fila e roda sozinha."
        done = twins.filter(status=Directive.Status.DONE, pk__gt=directive.pk).order_by("-pk").first()
        if done is not None:
            return f"Uma tarefa igual (#{done.pk}) já foi concluída depois desta. Não há o que refazer."
    return ""


@transaction.atomic
def requeue(directive_pk, *, reason: str):
    """Devolve a tarefa à fila e diz o que mudou; recusa com :class:`RequeueRefused`.

    Quem chama grava o fato (quem, quando, por quê) com o retrato devolvido.
    """
    from shopman.orderman.models import Directive

    reason = (reason or "").strip()
    if not reason:
        raise RequeueRefused("Diga por que reprocessar: o motivo fica no histórico da tarefa.")
    directive = Directive.objects.select_for_update().filter(pk=directive_pk).first()
    refused = refusal(directive)
    if refused:
        raise RequeueRefused(refused)
    before = {"attempts": directive.attempts, "error_code": directive.error_code, "last_error": directive.last_error}
    directive.status = Directive.Status.QUEUED
    directive.attempts = 1
    directive.error_code = ""
    directive.last_error = ""
    directive.available_at = timezone.now()
    try:
        with transaction.atomic():
            directive.save(update_fields=["status", "attempts", "error_code", "last_error", "available_at", "updated_at"])
    except IntegrityError as exc:
        # Uma igual entrou na fila entre a conferência e a escrita: a trava do Core vale.
        raise RequeueRefused("Uma tarefa igual acabou de entrar na fila e roda sozinha.") from exc
    return directive, before
