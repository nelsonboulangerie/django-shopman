"""Operator-only FOOD disputes. Contract: official FOOD handshake-platform guide.

HSS records a negotiation outcome; only CAN changes order cancellation state.
Ambiguous delivery never retries a financial decision automatically.

O ``CAN`` encerra aqui toda negociação que ainda não tem o resultado do iFood
(``close_for_cancelled_order``): não há o que responder nem o que conferir sobre
um pedido que não existe mais. A resposta do operador que não chegou ao iFood (envio sem
confirmação, ou prazo vencido antes do envio) vira aviso no Gestor, como os
outros callbacks do iFood que não chegam (DEV-2026-1171).
"""
import logging
from copy import deepcopy
from urllib.parse import quote, urlparse
from uuid import uuid4

import requests
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from shopman.orderman.models import Order

from shopman.shop.directives import IFOOD_HANDSHAKE_RESPONSE, create_deduped
from shopman.shop.services import ifood_auth

logger = logging.getLogger(__name__)

REJECT_REASONS = (
    "HIGH_STORE_DEMAND", "UNKNOWN_ISSUE", "CUSTOMER_SATISFACTION", "INVENTORY_CHECK",
    "SYSTEM_ISSUE", "WRONG_ORDER", "PRODUCT_QUALITY", "LATE_DELIVERY", "CUSTOMER_REQUEST",
)
SCENARIOS = {
    ("AFTER_DELIVERY", "CANCELLATION"), ("PREPARATION_TIME", "CANCELLATION"),
    ("DELAY", "CANCELLATION"), ("AFTER_DELIVERY_PARTIALLY", "PARTIAL_CANCELLATION"),
}


class HandshakeValidationError(ValueError):
    """Recusa da resposta do operador; ``field`` aponta a entrada (dialeto de erro)."""

    def __init__(self, message, *, field=""):
        super().__init__(message)
        self.field = field


# Contraproposta (Plataforma de Negociação): o iFood oferece as alternativas no
# HANDSHAKE_DISPUTE (``alternatives: [{id, type, metadata}]``) e a loja responde uma
# delas em ``disputes/{id}/alternatives/{alternativeId}``. Só estes três tipos têm
# corpo conhecido; tipo novo é recusado, nunca adivinhado.
MONEY_ALTERNATIVES = ("REFUND", "BENEFIT")
TIME_ALTERNATIVE = "ADDITIONAL_TIME"
ALTERNATIVE_TYPES = (*MONEY_ALTERNATIVES, TIME_ALTERNATIVE)


def _records(order):
    return (order.data or {}).get("ifood", {}).get("handshakes", {})


def _save(order, records):
    data = deepcopy(order.data or {})
    data.setdefault("ifood", {})["handshakes"] = records
    data["ifood"]["handshake_pending"] = any(r.get("state") not in _FINISHED_STATES for r in records.values())
    order.data = data
    order.save(update_fields=["data", "updated_at"])
    # Toda mudança de estado passa por aqui; o aviso do Gestor acompanha depois do
    # commit (chegou, o operador respondeu, o iFood decidiu, venceu).
    order_ref = order.ref
    transaction.on_commit(lambda: sync_alert(order_ref), robust=True)


ALERT_TYPE = "ifood_negotiation_open"
#: A resposta do operador pode não ter chegado ao iFood (``unknown``) ou não saiu a
#: tempo (``expired``): o aviso da negociação já fechou com a resposta dele.
RESPONSE_UNCONFIRMED_ALERT = "ifood_negotiation_response_unconfirmed"
_UNCONFIRMED_STATES = {"unknown", "expired"}
#: O iFood cancelou o pedido (``CAN``) antes de dizer o resultado da negociação.
ORDER_CANCELLED_STATE = "order_cancelled"
#: Nada mais a esperar do iFood nem da loja nesta negociação.
_FINISHED_STATES = {"settled", ORDER_CANCELLED_STATE}
_TIMEOUT_LABELS = {
    "ACCEPT_CANCELLATION": "o iFood cancela",
    "REJECT_CANCELLATION": "o pedido segue",
}


def _alert_text(order, raw, expires):
    # O detalhe da janela (dono, 08/10/2026): a origem ("iFood") e o assunto
    # ("Cliente pediu cancelamento") vêm de ``alert_specs``; o prazo e o horário, da
    # linha que conta ao vivo. Aqui só o pedido, o que muda (parcial) e a consequência.
    from shopman.shop.services.operator_orders import short_ref

    outcome = _TIMEOUT_LABELS.get(raw.get("timeoutAction"), "o iFood decide sozinho")
    partial = " · cancelamento parcial" if raw.get("action") == "PARTIAL_CANCELLATION" else ""
    return f"Pedido {short_ref(order.ref)}{partial} · sem resposta, {outcome}."


def sync_alert(order_ref):
    """Um aviso com prazo por negociação aberta; nenhum quando não há o que responder.

    O aviso é a interrupção do Gestor: sem Visto, a tela abre o modal; depois do
    Visto, lembra até a causa acabar. A causa acaba quando ninguém mais pode
    responder (o operador respondeu, o iFood decidiu, o prazo venceu)."""
    from shopman.shop.services import order_acceptance_alerts

    # Roda depois do commit, e duas mudanças do mesmo pedido (o web respondendo uma
    # negociação, o poll gravando outra) rodam ao mesmo tempo: sem a trava, quem leu
    # o pedido antes fecharia o aviso que o outro acabou de abrir.
    with transaction.atomic():
        order = Order.objects.select_for_update().filter(ref=order_ref, channel_ref="ifood").first()
        if order is None:
            return
        _sync_negotiation_alert(order)
        _sync_unconfirmed_alert(order)
        # A tela é do Gestor; o celular de quem atende recebe pela mesma via do pedido
        # novo (DEV-2026-1164, #5099).
        order_acceptance_alerts.sync_negotiation(order)


def _sync_negotiation_alert(order, *, required=False):
    from shopman.shop.adapters import alert as alert_adapter
    from shopman.shop.services.observability import create_operator_alert, ensure_operator_alert

    record_alert = ensure_operator_alert if required else create_operator_alert

    open_records = [(dispute_id, record) for dispute_id, record in _records(order).items() if _open(record)]
    if not open_records:
        alert_adapter.resolve(ALERT_TYPE, order_ref=order.ref, actor="ifood_handshake")
    else:
        for _dispute_id, record in open_records:
            raw = record.get("raw") or {}
            expires = _expiry(raw)
            record_alert(
                type=ALERT_TYPE,
                severity="error",
                message=_alert_text(order, raw, expires),
                order_ref=order.ref,
                respond_by=expires,
            )


def _sync_unconfirmed_alert(order, *, required=False):
    """A resposta que não chegou ao iFood avisa até o iFood dizer o resultado (HSS)
    ou cancelar o pedido (CAN): os dois tiram o registro de ``unknown``/``expired``."""
    from shopman.utils.formatting import format_clock

    from shopman.shop.adapters import alert as alert_adapter
    from shopman.shop.services.observability import create_operator_alert, ensure_operator_alert

    record_alert = ensure_operator_alert if required else create_operator_alert

    display = str(((order.data or {}).get("ifood") or {}).get("display_id") or "").strip()
    name = f"{order.ref} (iFood #{display})" if display else order.ref
    for dispute_id, record in _records(order).items():
        # Um aviso por negociação: o resultado de uma não fecha o aviso da outra. O
        # ":" do fim impede que "dispute-1" case com "dispute-10".
        marker = f"{RESPONSE_UNCONFIRMED_ALERT}:{order.ref}:{dispute_id}:"
        if record.get("state") not in _UNCONFIRMED_STATES:
            alert_adapter.resolve_matching(
                RESPONSE_UNCONFIRMED_ALERT, message_contains=marker, actor="ifood_handshake", order_ref=order.ref,
            )
            continue
        if record.get("state") == "expired":
            message = (
                f"A resposta à negociação do pedido {name} não foi enviada: o prazo do iFood venceu "
                "antes do envio. O iFood decidiu sozinho. Confira a negociação no Portal do iFood."
            )
        else:
            expires = _expiry(record.get("raw") or {})
            until = (f" até {format_clock(expires)}"
                     if expires and timezone.is_aware(expires) and expires > timezone.now() else "")
            message = (
                f"A resposta à negociação do pedido {name} pode não ter chegado ao iFood: o envio ficou "
                f"sem confirmação. Não responda de novo por aqui. Confira a negociação no Portal do iFood{until}."
            )
        record_alert(
            type=RESPONSE_UNCONFIRMED_ALERT,
            severity="error",
            message=message,
            order_ref=order.ref,
            dedupe_key=marker,
            debounce_minutes=24 * 60,
        )


def _extra(raw, key, default=None):
    nested = raw.get("metadata")
    return raw.get(key, nested.get(key, default) if isinstance(nested, dict) else default)


def _expiry(raw):
    try:
        return parse_datetime(str(raw.get("expiresAt") or ""))
    except (ValueError, TypeError):
        # O prazo da negociação que o iFood mandou não se lê: ela fica sem prazo na tela.
        logger.warning("ifood_handshake.expiry_unreadable raw=%r", raw.get("expiresAt"))
        return None


def _open(record):
    raw = record.get("raw") or {}
    expires = _expiry(raw)
    return bool(record.get("state") == "open" and expires and timezone.is_aware(expires)
                and expires > timezone.now() and (raw.get("handshakeType"), raw.get("action")) in SCENARIOS)


def _items(raw):
    items = _extra(raw, "items", _extra(raw, "item", [])) or []
    if isinstance(items, dict):
        items = [items]
    if not isinstance(items, list):
        items = []
    garnish = _extra(raw, "garnishItems", []) or []
    rows = []
    for item in items + (garnish if isinstance(garnish, list) else []):
        if not isinstance(item, dict):
            continue
        label = f"{item.get('quantity', '')} × {item.get('name') or item.get('externalCode') or item.get('id', '')}"
        amount = item.get("amount")
        if isinstance(amount, dict):
            value = str(amount.get("value", ""))
            if value.isascii() and value.isdigit() and len(value) < 15:
                major, minor = divmod(int(value), 100)
                label += f", {amount.get('currency', '')} {major}.{minor:02d}"
        if item.get("reason"):
            label += f" ({item['reason']})"
        rows.append(label)
    return rows


def _evidence_urls(raw):
    urls = []
    for evidence in (_extra(raw, "evidences", []) or []):
        value = evidence.get("url") if isinstance(evidence, dict) else None
        if isinstance(value, str):
            try:
                parsed = urlparse(value)
                if parsed.scheme == "https" and parsed.hostname and not parsed.username and not parsed.password:
                    urls.append(value)
            except ValueError:  # silêncio-deliberado: URL malformada é excluída do filtro, sem expor seu conteúdo
                pass
    return urls


def _cents(value):
    """``"500"`` ou ``500`` em centavos; ``None`` para o resto (bool, decimal, vazio)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    text = str(value if value is not None else "")
    return int(text) if text.isascii() and text.isdigit() and len(text) < 15 else None


def alternatives(raw):
    """As contrapropostas que o Gestor sabe enviar, normalizadas.

    ``[{id, type, max_amount_q?, minutes?, reasons?}]``. Entrada malformada (sem id,
    teto que não é inteiro positivo, lista de minutos vazia) e tipo desconhecido
    ficam de fora: a tela não oferece o que o envio recusaria."""
    rows = []
    for entry in (raw or {}).get("alternatives") or []:
        if not isinstance(entry, dict) or not entry.get("id") or entry.get("type") not in ALTERNATIVE_TYPES:
            continue
        metadata = entry.get("metadata") if isinstance(entry.get("metadata"), dict) else {}
        row = {"id": str(entry["id"]), "type": entry["type"]}
        if entry["type"] in MONEY_ALTERNATIVES:
            ceiling = metadata.get("maxAmount")
            max_q = _cents(ceiling.get("value")) if isinstance(ceiling, dict) else None
            if not max_q or max_q <= 0:
                continue
            row["max_amount_q"] = max_q
        else:
            minutes = [m for m in metadata.get("allowedsAdditionalTimeInMinutes") or []
                       if isinstance(m, int) and not isinstance(m, bool) and m > 0]
            reasons = [r for r in metadata.get("allowedsAdditionalTimeReasons") or [] if isinstance(r, str) and r]
            if not minutes or not reasons:
                continue
            row.update(minutes=minutes, reasons=reasons)
        rows.append(row)
    return rows


def alternative_summary(kind, metadata):
    """``"reembolso de R$ 5,00"`` / ``"mais 15 minutos"``; ``""`` quando não dá para dizer."""
    from shopman.utils.monetary import format_money

    metadata = metadata if isinstance(metadata, dict) else {}
    if kind in MONEY_ALTERNATIVES:
        amount = metadata.get("amount")
        value = _cents(amount.get("value")) if isinstance(amount, dict) else None
        if value is None:
            return ""
        noun = "reembolso" if kind == "REFUND" else "benefício"
        return f"{noun} de R$ {format_money(value)}"
    if kind == TIME_ALTERNATIVE:
        minutes = metadata.get("additionalTimeInMinutes")
        if isinstance(minutes, int) and not isinstance(minutes, bool) and minutes > 0:
            return f"mais {minutes} minutos"
    return ""


def _selected_alternative(settlements):
    for item in reversed(list(settlements)):
        selected = item.get("selectedDisputeAlternative")
        if isinstance(selected, dict):
            summary = alternative_summary(selected.get("type"), selected.get("metadata"))
            if summary:
                return summary
    return ""


def _sent_alternative(record):
    response = record.get("response") or {}
    if response.get("decision") != "alternative":
        return ""
    body = response.get("body") or {}
    return alternative_summary(body.get("type"), body.get("metadata"))


def _notice(record):
    if record.get("state") == "settled":
        labels = {"ACCEPTED": "Solicitação aceita pelo iFood.", "REJECTED": "Solicitação recusada pelo iFood.", "EXPIRED": "Negociação encerrada por prazo no iFood."}
        outcomes = [item.get("status") for item in record.get("settlements", {}).values() if item.get("status") in labels]
        if outcomes:
            selected = _selected_alternative(record.get("settlements", {}).values())
            if selected and outcomes[-1] == "ACCEPTED":
                return f"O cliente aceitou a contraproposta: {selected}. O estado do pedido é atualizado pelos eventos oficiais do pedido."
            return labels[outcomes[-1]] + " O estado do pedido é atualizado pelos eventos oficiais do pedido."
    if _open(record):
        return ""
    sent = _sent_alternative(record)
    if sent and record.get("state") in {"sent", "awaiting_customer"}:
        return f"Contraproposta enviada ({sent}); aguardando a decisão do cliente no iFood."
    return {
        "queued": "Resposta do operador aguardando envio ao iFood.",
        "sending": "Envio iniciado; aguarde a confirmação do iFood. Não repita a decisão.",
        "sent": "Resposta enviada; aguardando o resultado da negociação no iFood.",
        "awaiting_customer": "Contraproposta registrada; aguardando a decisão final no iFood.",
        "unknown": "Envio sem confirmação. Consulte a negociação no iFood antes de qualquer nova decisão.",
        "settled": "Resultado registrado pelo iFood. O cancelamento do pedido depende do evento de cancelamento.",
        "expired": "Prazo encerrado antes do envio; aguarde o resultado do iFood.",
        ORDER_CANCELLED_STATE: "O iFood cancelou o pedido. Não há mais o que responder.",
    }.get(record.get("state"), "Negociação vencida ou cenário não suportado; consulte o iFood.")


def open_deadline(order):
    """A negociação aberta de prazo mais curto: ``(recebida, prazo)`` ou ``None``.

    É o que a Fila do Gestor ordena: o pedido espera uma resposta ao iFood."""
    windows = []
    for record in _records(order).values():
        if not _open(record):
            continue
        expires = _expiry(record.get("raw") or {})
        received = parse_datetime(str(record.get("received_at") or "")) or expires
        windows.append((received, expires))
    return min(windows, key=lambda window: window[1]) if windows else None


def open_negotiation(order):
    """A negociação aberta de prazo mais curto: ``(id, raw, prazo)`` ou ``None``.

    O id da disputa é a identidade da condição: quando o iFood abre outra
    negociação (ou a anterior fecha e outra assume), o aviso pessoal é refeito
    com o prazo certo em ``order_acceptance_alerts``."""
    windows = [
        (dispute_id, record.get("raw") or {}, _expiry(record.get("raw") or {}))
        for dispute_id, record in _records(order).items()
        if _open(record)
    ]
    if not windows:
        return None
    return min(windows, key=lambda window: window[2])


def negotiation_outcome(order, dispute_id=""):
    """Por que a negociação deixou de estar aberta, para o fato que fecha o aviso.

    Olha a negociação que o aviso acompanhava (``dispute_id``); sem ela, a mais
    recente que a loja recebeu. Um registro antigo vencido não reescreve a
    decisão do iFood sobre a negociação nova."""
    records = _records(order)
    record = records.get(str(dispute_id or ""))
    if record is None:
        record = max(records.values(), key=lambda row: str(row.get("received_at") or ""), default=None)
    if record is None:
        return "negotiation_closed"
    state = record.get("state")
    if state == "open":
        return "negotiation_open" if _open(record) else "negotiation_expired"
    if state == "expired":
        return "negotiation_expired"
    if state == "settled":
        return "ifood_decided"
    if state == ORDER_CANCELLED_STATE:
        return "order_cancelled"
    if state in {"queued", "sending", "sent", "unknown", "awaiting_customer"}:
        return "operator_answered"
    return "negotiation_closed"


def projection(order):
    rows = []
    for dispute_id, record in _records(order).items():
        raw = record.get("raw") or {}
        rows.append({
            "id": dispute_id, "type": raw.get("handshakeType", ""), "action": raw.get("action", ""),
            "message": raw.get("message", ""), "expires_at": raw.get("expiresAt", ""),
            "timeout_action": raw.get("timeoutAction", ""), "state": record.get("state"),
            "items": _items(raw),
            "evidence_urls": _evidence_urls(raw),
            "accept_reasons": _extra(raw, "acceptCancellationReasons", []) or [],
            "reject_reasons": list(REJECT_REASONS), "alternatives": alternatives(raw),
            "alternatives_available": bool(raw.get("alternatives")),
            "can_respond": _open(record),
            "response_notice": _notice(record),
        })
    return rows


def persist_event(order, event, *, settlement):
    """Caller owns the row lock and commits this with the event replay receipt."""
    raw = event.get("metadata")
    if not isinstance(raw, dict):
        raise HandshakeValidationError("Evento sem metadata.")
    identifier = str(raw.get("id") or (event.get("id") if settlement else "") or "")
    dispute_id = str(raw.get("disputeId") or "") if settlement else identifier
    if not identifier or not dispute_id:
        raise HandshakeValidationError("Evento sem identificação da negociação.")
    records = deepcopy(_records(order))
    record = records.setdefault(dispute_id, {"state": "open", "settlements": {}})
    if settlement:
        if raw.get("status") not in {"ACCEPTED", "REJECTED", "EXPIRED", "ALTERNATIVE_REPLIED"}:
            raise HandshakeValidationError("Resultado de negociação inválido.")
        if identifier in record["settlements"]:
            return False
        record["settlements"][identifier] = deepcopy(raw)
        if raw["status"] != "ALTERNATIVE_REPLIED":
            record["state"] = "settled"
        elif record.get("state") not in _FINISHED_STATES:
            record["state"] = "awaiting_customer"
    else:
        reasons = _extra(raw, "acceptCancellationReasons", [])
        if not isinstance(reasons, list) or any(not isinstance(reason, str) or not reason for reason in reasons):
            raise HandshakeValidationError("Opções de motivo inválidas.")
        if record.get("raw"):
            if record["raw"] != raw:
                raise HandshakeValidationError("Disputa repetida com conteúdo divergente.")
            return False
        record["raw"] = deepcopy(raw)
        # Quando a loja ficou sabendo: o relógio da Fila conta daqui até o prazo.
        record["received_at"] = timezone.now().isoformat()
        # O iFood às vezes manda a negociação depois de já ter cancelado o pedido
        # (``CAN``): ela é gravada, e nasce encerrada, sem pedir resposta.
        cancelled = ((order.data or {}).get("ifood") or {}).get("remote_cancelled") or {}
        if cancelled and record.get("state") not in _FINISHED_STATES:
            _close_as_cancelled(record, event_id=cancelled.get("event_id"))
    record["last_event_id"] = str(event["id"])
    _save(order, records)
    # O evento só ganha ACK com o aviso do Gestor no banco (#5673): ele nasce aqui, na
    # transação do evento, e se não grava levanta ``AlertNotRecorded`` e o evento todo se
    # desfaz (o iFood reentrega). O ``sync_alert`` do commit segue como a rede de todo
    # ``_save`` e leva o aviso ao celular; o daqui ele encontra e não repete.
    _sync_negotiation_alert(order, required=True)
    _sync_unconfirmed_alert(order, required=True)
    return True


def _close_as_cancelled(record, *, event_id):
    """Encerra o registro pelo ``CAN``; o estado em que ele estava fica no fato."""
    record["closed"] = {"reason": "order_cancelled", "event_id": str(event_id or ""),
                        "at": timezone.now().isoformat(), "state_before": record.get("state")}
    record["state"] = ORDER_CANCELLED_STATE


def close_for_cancelled_order(order, *, event_id=""):
    """O iFood cancelou o pedido (``CAN``): a negociação sem resultado acaba com ele.

    O ``HSS`` nem sempre vem junto. Sem isto o aviso seguia pedindo resposta, até o
    prazo, para um pedido que não existe mais; e o da resposta sem confirmação
    (``unknown``, ``expired``) seguia para sempre pedindo conferência. Encerra todo
    registro que ainda não tem o resultado do iFood: aberto, com a resposta na fila
    ou a caminho, enviada, sem confirmação, vencida ou com a contraproposta à
    espera do cliente. O que o iFood já decidiu (``settled``) não muda. O fato fica
    no registro (``closed``) e os avisos fecham pela via de sempre (``_save`` →
    ``sync_alert``). A resposta que estava na fila não sai mais
    (``deliver_response`` só envia o que está ``queued``).
    Devolve quantas negociações fechou; ``order`` sai com o ``data`` gravado.
    Falha aqui não segura o cancelamento: o aviso vence no prazo dele."""
    try:
        with transaction.atomic():
            locked = Order.objects.select_for_update().get(pk=order.pk)
            records = deepcopy(_records(locked))
            closed = 0
            for record in records.values():
                if record.get("state") in _FINISHED_STATES:
                    continue
                _close_as_cancelled(record, event_id=event_id)
                closed += 1
            if closed:
                _save(locked, records)
                order.data = locked.data
                order.updated_at = locked.updated_at
            return closed
    except Exception:
        logger.exception("ifood_handshake: negociação não encerrada no cancelamento do pedido %s", order.ref)
        return 0


def _alternative_body(raw, *, alternative_id, amount_q, minutes, reason):
    """O corpo da contraproposta, validado contra as alternativas gravadas do iFood."""
    from shopman.utils.monetary import format_money

    offered = [entry for entry in (raw.get("alternatives") or [])
               if isinstance(entry, dict) and str(entry.get("id") or "") == alternative_id and alternative_id]
    if not offered:
        raise HandshakeValidationError("Escolha uma contraproposta oferecida pelo iFood nesta negociação.", field="alternative_id")
    kind = offered[0].get("type")
    if kind not in ALTERNATIVE_TYPES:
        raise HandshakeValidationError(
            f"O Gestor não sabe enviar a contraproposta do tipo {kind or 'sem tipo'}. Responda esta no portal do iFood.",
            field="alternative_id",
        )
    normalized = next((row for row in alternatives(raw) if row["id"] == alternative_id), None)
    if normalized is None:
        raise HandshakeValidationError("A contraproposta veio incompleta do iFood. Responda esta no portal do iFood.", field="alternative_id")
    if kind in MONEY_ALTERNATIVES:
        if minutes is not None or reason:
            raise HandshakeValidationError("Contraproposta de valor não leva tempo nem motivo.", field="minutes")
        ceiling = normalized["max_amount_q"]
        if not isinstance(amount_q, int) or isinstance(amount_q, bool) or not 0 < amount_q <= ceiling:
            raise HandshakeValidationError(f"Informe um valor de R$ 0,01 até R$ {format_money(ceiling)}.", field="amount_q")
        return {"type": kind, "metadata": {"amount": {"value": str(amount_q), "currency": "BRL"}}}
    if amount_q is not None:
        raise HandshakeValidationError("Contraproposta de tempo não leva valor.", field="amount_q")
    if minutes not in normalized["minutes"] or isinstance(minutes, bool):
        raise HandshakeValidationError("Escolha um dos tempos oferecidos pelo iFood.", field="minutes")
    if reason not in normalized["reasons"]:
        raise HandshakeValidationError("Escolha um dos motivos oferecidos pelo iFood.", field="reason")
    return {"type": kind, "metadata": {"additionalTimeInMinutes": minutes, "additionalTimeReason": reason}}


@transaction.atomic
def enqueue_response(order, *, dispute_id, decision, reason="", detail_reason="", alternative_id="",
                     amount_q=None, minutes=None, actor, expected_revision=None):
    from shopman.shop.services.operator_orders import operational_revision

    locked = Order.objects.select_for_update().get(pk=order.pk)
    if locked.channel_ref != "ifood" or not actor:
        raise HandshakeValidationError("Operador e pedido iFood são obrigatórios.")
    if expected_revision is not None and operational_revision(locked) != expected_revision:
        raise HandshakeValidationError("Pedido atualizado. Recarregue antes de responder.")
    records = deepcopy(_records(locked))
    record = records.get(dispute_id)
    if not record or not _open(record):
        raise HandshakeValidationError("Negociação encerrada, vencida, não suportada ou já respondida.")
    if decision not in {"accept", "reject", "alternative"}:
        raise HandshakeValidationError("Escolha aceitar, recusar ou fazer uma contraproposta.", field="decision")
    if not isinstance(reason, str) or not isinstance(detail_reason, str) or len(detail_reason) > 250:
        raise HandshakeValidationError("Motivo inválido; detalhe limitado a 250 caracteres.", field="reason")
    if decision == "alternative":
        if detail_reason:
            raise HandshakeValidationError("Detalhamento disponível somente no aceite.", field="detail_reason")
        body = _alternative_body(record["raw"], alternative_id=str(alternative_id or ""), amount_q=amount_q,
                                 minutes=minutes, reason=reason)
        path = f"alternatives/{quote(str(alternative_id), safe='')}"
    else:
        if alternative_id or amount_q is not None or minutes is not None:
            raise HandshakeValidationError("Valor e tempo só valem numa contraproposta.", field="alternative_id")
        allowed = (_extra(record["raw"], "acceptCancellationReasons", []) or []) if decision == "accept" else REJECT_REASONS
        if (allowed and reason not in allowed) or (not allowed and reason):
            raise HandshakeValidationError("Escolha um motivo permitido pelo iFood.", field="reason")
        if decision == "reject" and detail_reason:
            raise HandshakeValidationError("Detalhamento disponível somente no aceite.", field="detail_reason")
        body = {"reason": reason} if reason else {}
        if detail_reason:
            body["detailReason"] = detail_reason
        path = decision
    request_id = uuid4().hex
    record.update(state="queued", response={"id": request_id, "decision": decision, "path": path, "body": body,
                                          "actor": str(actor), "requested_at": timezone.now().isoformat()})
    _save(locked, records)
    create_deduped(IFOOD_HANDSHAKE_RESPONSE, payload={"order_ref": locked.ref, "dispute_id": dispute_id,
                   "request_id": request_id}, dedupe_key=f"{IFOOD_HANDSHAKE_RESPONSE}:{request_id}")
    order.data = locked.data
    order.updated_at = locked.updated_at
    return deepcopy(record)


def deliver_response(payload):
    """Worker boundary. Persist sending before HTTP; retries cannot resend it."""
    with transaction.atomic():
        order = Order.objects.select_for_update().get(ref=payload["order_ref"], channel_ref="ifood")
        records = deepcopy(_records(order))
        record = records.get(payload["dispute_id"], {})
        response = record.get("response", {})
        if record.get("state") != "queued" or response.get("id") != payload["request_id"]:
            return
        raw = record.get("raw", {})
        expiry = _expiry(raw)
        if not expiry or not timezone.is_aware(expiry) or expiry <= timezone.now():
            record["state"] = "expired"
            _save(order, records)
            return
        record["state"] = "sending"
        _save(order, records)
    state = "unknown"
    result = None
    try:
        cfg = getattr(settings, "SHOPMAN_IFOOD", {}) or {}
        base = str(cfg.get("api_base") or "https://merchant-api.ifood.com.br").rstrip("/")
        # ``path`` foi montado e validado sob o lock do enqueue: ``accept``,
        # ``reject`` ou ``alternatives/<id>`` (contraproposta).
        url = f"{base}/order/v1.0/disputes/{quote(payload['dispute_id'], safe='')}/{response['path']}"
        http, auth_reason = ifood_auth.send_renewing(
            lambda headers: requests.post(
                url, headers=headers, json=response["body"], timeout=int(cfg.get("timeout") or 30),
            ),
        )
        if http is not None:
            if http.status_code == 201:
                state = "sent"
                try:
                    result = http.json()
                except ValueError:
                    logger.error("ifood_handshake: HTTP 201 com JSON inválido; aguardando HSS para disputa %s", payload["dispute_id"])
            else:
                logger.error("ifood_handshake: HTTP %s na disputa %s; resultado incerto, sem reenvio automático", http.status_code, payload["dispute_id"])
        else:
            # A razão importa: falta de credencial se resolve no ambiente, recusa
            # do edge se resolve com retry, e as duas devolviam a mesma linha.
            logger.error(
                "ifood_handshake: %s — disputa %s, resposta não enviada",
                ifood_auth.failure_message(auth_reason),
                payload["dispute_id"],
            )
    except requests.RequestException:
        logger.error("ifood_handshake: falha de transporte na disputa %s; resultado incerto, sem reenvio automático", payload["dispute_id"])
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order.pk)
        records = deepcopy(_records(order))
        record = records[payload["dispute_id"]]
        # An HSS may arrive while the POST is in flight; never reopen it.
        if record.get("state") == "sending" and record.get("response", {}).get("id") == payload["request_id"]:
            record["state"] = state
            record["response"].update(result=result, sent_at=timezone.now().isoformat())
            _save(order, records)
