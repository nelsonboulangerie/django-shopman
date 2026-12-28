"""Durable cancellation requests; only iFood CAN closes a live order."""

from __future__ import annotations

from uuid import uuid4

from django.db import transaction
from django.utils import timezone
from shopman.orderman.models import Order

from shopman.shop.directives import IFOOD_STATUS_CALLBACK, create_deduped

KEY = "ifood_cancellation_request"
TERMINAL_STATUSES = {"cancelled", "completed", "returned"}
#: O iFood recusou o cancelamento pedido pela loja. O pedido continua ativo e
#: alguém decide: seguir com ele ou tentar cancelar de novo com outro motivo.
REFUSED_ALERT_TYPE = "ifood_cancellation_refused"
#: O pedido de cancelamento esgotou as tentativas sem chegar ao iFood. O pedido
#: deixa de ficar travado em "pendente" e o operador decide de novo.
NOT_DELIVERED_ALERT_TYPE = "ifood_cancellation_not_delivered"
#: Onde o motivo pode vir no ``metadata`` do evento ``CANCELLATION_REQUEST_FAILED``.
#: A referência de eventos não fixa a chave; lemos as conhecidas e, sem nenhuma,
#: qualquer texto cujo nome fale de motivo. O ``metadata`` cru fica gravado.
_REASON_KEYS = ("reason", "description", "message", "details", "cancellationReason", "CANCEL_REASON")


def requires_remote_decision(order) -> bool:
    from shopman.shop.services.ifood_events import NO_MORE_ANSWERS, known_end

    if order.channel_ref != "ifood" or known_end(order) in NO_MORE_ANSWERS:
        return False
    if (order.data or {}).get(KEY):
        return True
    # Credentials affect delivery of a request, never the authority to cancel
    # a marketplace order. Missing references fail closed in enqueue_locked.
    external_ref = str(order.external_ref or (order.data or {}).get("external_order_code") or "").strip()
    return not external_ref.upper().startswith("IFOOD-SIM-")


def was_requested(order) -> bool:
    """A loja pediu o cancelamento e o iFood ainda não respondeu, mesmo que já não se espere a resposta."""
    request = (order.data or {}).get(KEY) or {}
    return order.status not in TERMINAL_STATUSES and (
        request.get("state") in {"queued", "sent"}
        or (request.get("state") == "error" and request.get("retryable") is True)
    )


def is_pending(order) -> bool:
    """O pedido espera a resposta do iFood ao cancelamento? Cancelado lá, ou passado o dia sem o fim, não espera mais."""
    from shopman.shop.services.ifood_events import NO_MORE_ANSWERS, known_end

    return was_requested(order) and known_end(order) not in NO_MORE_ANSWERS


def enqueue_locked(order, *, reason: str, actor: str, extra_data: dict | None) -> bool:
    """Caller holds the Order row lock and transaction until Directive commit."""
    if is_pending(order):
        return True
    external_ref = str(order.external_ref or (order.data or {}).get("external_order_code") or "").strip()
    if not external_ref:
        raise ValueError("Referência iFood ausente. Confira a integração deste pedido.")
    from shopman.shop.services import ifood_callbacks

    extra = extra_data or {}
    # O código do iFood sai do motivo da casa (``ifood_callbacks.DEFAULT_REASON_CODES``).
    code = str(
        extra.get("ifood_cancellation_code")
        or ifood_callbacks.resolve_cancellation_code(extra.get("cancellation_reason_key", ""))
    ).strip()
    if not code:
        raise ValueError("Escolha um motivo permitido pelo iFood antes de solicitar o cancelamento.")
    request_id = uuid4().hex
    data = dict(order.data or {})
    data[KEY] = {
        "id": request_id, "state": "queued", "requested_at": timezone.now().isoformat(),
        "actor": actor, "reason": reason, "code": code, "context": dict(extra_data or {}),
    }
    order.data = data
    order.save(update_fields=["data", "updated_at"])
    create_deduped(
        IFOOD_STATUS_CALLBACK,
        payload={
            "order_ref": order.ref, "ifood_order_id": external_ref, "status": "cancelled",
            "cancellation_reason": reason, "cancellation_code": code,
            "cancellation_request_id": request_id,
        },
        dedupe_key=f"{IFOOD_STATUS_CALLBACK}:{order.ref}:cancellation:{request_id}",
    )
    return True


def should_send(payload) -> bool:
    order = Order.objects.filter(ref=payload.get("order_ref"), channel_ref="ifood").first()
    if order is None or order.status in TERMINAL_STATUSES or (order.data or {}).get("ifood_cancelled"):
        return False
    request = (order.data or {}).get(KEY) or {}
    return request.get("id") == payload.get("cancellation_request_id") and (
        request.get("state") == "queued" or (request.get("state") == "error" and request.get("retryable"))
    )


def refusal_reason(metadata) -> str:
    """O motivo da recusa, em texto, como o iFood mandou (ou vazio)."""
    if not isinstance(metadata, dict):
        return ""
    for key in _REASON_KEYS:
        value = metadata.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:300]
    for key, value in metadata.items():
        if "reason" in str(key).lower() and isinstance(value, str) and value.strip():
            return value.strip()[:300]
    return ""


def refuse_locked(order, *, reason: str, event_id: str = "", metadata: dict | None = None) -> bool:
    """O iFood recusou o cancelamento: destrava o pedido e avisa quem decide.

    O pedido nunca mudou de estado enquanto esperava (o pedido de cancelamento
    só TRAVA as transições, ``is_pending``). Destravar é tirar o pedido do
    "cancelamento pendente": o estado ``refused`` não é pendente, então o
    operador volta a poder aceitar, avançar ou pedir o cancelamento de novo
    (um pedido novo substitui este). Sem isto, o pedido ficava travado para
    sempre: ninguém aceitava, ninguém avançava, e o iFood seguia contando o prazo.

    O chamador segura o lock da linha. Devolve ``True`` quando havia pedido de
    cancelamento pendente e ele foi recusado agora.
    """
    data = dict(order.data or {})
    if order.status in TERMINAL_STATUSES or data.get("ifood_cancelled") or not was_requested(order):
        return False
    request = dict(data.get(KEY) or {})
    request.update(
        state="refused", retryable=False, refused_at=timezone.now().isoformat(),
        refusal_reason=reason, refusal_event_id=event_id,
        last_error="O iFood recusou o cancelamento. O pedido continua ativo.",
    )
    if metadata:
        request["refusal_metadata"] = dict(metadata)
    data[KEY] = request
    order.data = data
    order.save(update_fields=["data", "updated_at"])
    # O evento só ganha ACK com o aviso no banco: sem ele, levanta e a transação do evento
    # desfaz a recusa junto (o iFood reentrega). #5673
    alert_refused(order, reason=reason, required=True)
    return True


def alert_refused(order, *, reason: str, required: bool = False) -> None:
    """Aviso acionável: o motivo do iFood e as duas saídas possíveis.

    ``required``: o aviso tem de estar no banco, ou levanta ``AlertNotRecorded`` (a recusa
    que chega por evento). A recusa no envio (:func:`record_result`) só avisa.
    """
    from shopman.shop.services.observability import create_operator_alert, ensure_operator_alert

    request = (order.data or {}).get(KEY) or {}
    display = str(((order.data or {}).get("ifood") or {}).get("display_id") or "").strip()
    name = f"{order.ref} (iFood #{display})" if display else order.ref
    because = f"Motivo do iFood: {reason.rstrip('.')}." if reason else "O iFood não informou o motivo."
    record = ensure_operator_alert if required else create_operator_alert
    record(
        type=REFUSED_ALERT_TYPE,
        severity="error",
        message=(
            f"O iFood recusou o cancelamento do pedido {name}. {because} "
            "O pedido continua ativo: siga com ele ou tente cancelar de novo com outro motivo."
        ),
        order_ref=order.ref,
        dedupe_key=f"{REFUSED_ALERT_TYPE}:{order.ref}:{request.get('id') or ''}",
        debounce_minutes=24 * 60,
    )


@transaction.atomic
def record_result(payload, *, state: str, retryable: bool = False) -> None:
    order = Order.objects.select_for_update().filter(ref=payload.get("order_ref"), channel_ref="ifood").first()
    if order is None or order.status in TERMINAL_STATUSES or (order.data or {}).get("ifood_cancelled"):
        return
    data = dict(order.data or {})
    request = dict(data.get(KEY) or {})
    if request.get("id") != payload.get("cancellation_request_id") or request.get("state") == "confirmed":
        return
    request.update(state=state, retryable=retryable, updated_at=timezone.now().isoformat())
    request["last_error"] = (
        "Falha temporária no envio ao iFood. A confirmação continua pendente." if retryable else
        "O iFood não aceitou a solicitação. Consulte os motivos e tente novamente."
    ) if state == "error" else ""
    data[KEY] = request
    order.data = data
    order.save(update_fields=["data", "updated_at"])
    if state == "error" and not retryable:
        # Recusa na hora do envio (4xx do iFood): o pedido já não está pendente,
        # mas ninguém sabia. Mesmo aviso da recusa que chega por evento.
        alert_refused(order, reason="")


@transaction.atomic
def record_not_delivered(payload, *, error: str = "") -> bool:
    """A solicitação de cancelamento não chegou ao iFood em nenhuma tentativa.

    Antes, o pedido ficava ``error``/``retryable`` para sempre: ``is_pending``
    seguia verdadeiro, ninguém avançava nem pedia de novo, e nenhum aviso saía.
    Agora o pedido destrava (``retryable=False``) e o Gestor recebe o aviso.
    """
    order = Order.objects.select_for_update().filter(ref=payload.get("order_ref"), channel_ref="ifood").first()
    if order is None or order.status in TERMINAL_STATUSES or (order.data or {}).get("ifood_cancelled"):
        return False
    data = dict(order.data or {})
    request = dict(data.get(KEY) or {})
    if request.get("id") != payload.get("cancellation_request_id") or request.get("state") in {"confirmed", "refused"}:
        return False
    request.update(
        state="error", retryable=False, updated_at=timezone.now().isoformat(),
        last_error="O pedido de cancelamento não chegou ao iFood. O pedido continua ativo lá.",
    )
    data[KEY] = request
    order.data = data
    order.save(update_fields=["data", "updated_at"])

    from shopman.shop.services.observability import create_operator_alert

    display = str(((order.data or {}).get("ifood") or {}).get("display_id") or "").strip()
    name = f"{order.ref} (iFood #{display})" if display else order.ref
    create_operator_alert(
        type=NOT_DELIVERED_ALERT_TYPE,
        severity="error",
        message=(
            f"O cancelamento do pedido {name} não chegou ao iFood: o envio falhou em todas as tentativas. "
            "Lá o pedido continua ativo. Tente cancelar de novo ou cancele pelo Portal do iFood."
        ),
        order_ref=order.ref,
        dedupe_key=f"{NOT_DELIVERED_ALERT_TYPE}:{order.ref}:{request.get('id') or ''}",
        debounce_minutes=24 * 60,
        http_error=str(error)[:200],
    )
    return True
