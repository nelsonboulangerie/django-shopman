"""iFood Order Module event polling loop (WP-2).

Verified live (2026-06-30):

- Poll: ``GET /order/v1.0/events:polling`` → ``200`` with an events array, or
  ``204`` when there is nothing to process.
- Acknowledge: ``POST /order/v1.0/events/acknowledgment`` with body
  ``[{"id": "<eventId>"}, ...]`` → ``202``. An empty body is rejected ``400``.

Each event is lightweight (``id``, ``code`` / ``fullCode``, ``orderId``). This
service turns a ``PLACED`` event into a real ``Order`` by fetching the full
order (:mod:`shopman.shop.services.ifood_orders`) and handing the canonical
payload to :func:`shopman.shop.services.ifood_ingest.ingest`.

Robustness contract
-------------------

- Dedupe is durable, via :mod:`shopman.shop.services.webhook_idempotency`
  (scope ``webhook:ifood``, one claim per event id) — the same event never
  ingests twice, even across worker restarts.
- An event is **acknowledged only after it is handled** (ingested, deduped, or
  an ignorable code). A processing failure leaves the event un-acked so iFood
  re-delivers it — the same at-least-once guarantee the webhook path has.

O que "ignorable" quer dizer, desde 19/09/2026
----------------------------------------------

Até aqui, TODO código sem processador era ``ignored`` e entrava no lote de
acknowledge: dizíamos ao iFood "tratamos" para qualquer coisa que não
soubéssemos tratar. O ``ORDER_PATCHED`` — cliente altera itens depois do
``CONFIRMED`` — caía nesse ramo, e o pedido local seguia com os itens
originais, divergindo o que a cozinha prepara, o estoque, a cobrança e a nota.

Agora há três destinos, e nenhum deles é silêncio:

- **tratado** — tem processador (``PLC``, ``CFM``, ``DSP``, ``CAN``, ``CON``,
  handshake, ``ORDER_PATCHED``, ``CANCELLATION_REQUEST_FAILED``, endereço e telefone)
  ou vira fato no pedido (logística e ``RECOMMENDED_PREPARATION_START``);
- **inerte** (``_INERT_CODES``) — ACK calado, mas por DECISÃO escrita e com
  motivo ao lado de cada código;
- **qualquer outro** — ACK (não ackar faria o iFood reentregar em laço) + log de
  ``warning`` + alerta ``ifood_event_unhandled`` ao operador. Um código novo do
  marketplace aparece antes de virar prejuízo, em vez de depois.
"""

from __future__ import annotations

import logging
import re
import threading
from copy import deepcopy
from datetime import timedelta

from django.conf import settings

from shopman.shop.directives import IFOOD_ORDER_REREAD, create_deduped
from shopman.shop.policies.ifood_concluded import conclusion_fact, remote_answer
from shopman.shop.services import fiscal as fiscal_service
from shopman.shop.services import ifood_accept_sync, ifood_http, ifood_ingest, ifood_orders, webhook_idempotency

logger = logging.getLogger(__name__)

_IDEMPOTENCY_SCOPE = "webhook:ifood"
# Event codes that create a new order. iFood sends both a short ``code`` (PLC)
# and a ``fullCode`` (PLACED); we accept either.
_PLACED_CODES = {"PLC", "PLACED"}
# Cancelamento originado no iFood (cliente desistiu no app / iFood cancelou):
# refletir no Order local para o Gestor nao tratar pedido ja cancelado pelo iFood.
_CANCELLATION_CODES = {"CAN", "CANCELLED"}
_CONCLUSION_CODES = {"CON", "CONCLUDED"}
_CONFIRMATION_CODES = {"CFM", "CONFIRMED"}
_DISPATCH_CODES = {"DSP", "DISPATCHED"}
_HANDSHAKE_CODES = {"HSD", "HANDSHAKE_DISPUTE", "HSS", "HANDSHAKE_SETTLEMENT"}
# Cliente alterou o pedido DEPOIS do CONFIRMED. Só `ORDER_PATCHED`, e é
# deliberado: na referência oficial de eventos este é um dos poucos códigos cujo
# `code` e `fullCode` são a MESMA string — a tabela "Referência rápida" lista
# `ORDER_PATCHED` e os três exemplos trazem `"code": "ORDER_PATCHED"`. Não há
# sigla de três letras documentada, e inventar uma ("PTC") seria adivinhar. Se
# uma sigla aparecer no vivo, ela cai no ramo de código não tratado logo abaixo,
# que grita — em vez de ser engolida como era até 19/09/2026.
_PATCH_CODES = {"ORDER_PATCHED"}
# O iFood RECUSOU o cancelamento que a loja pediu (``requestCancellation`` já
# tinha voltado 202). Só o ``fullCode``, pela mesma disciplina do PATCHED: o
# laço lê ``fullCode`` antes de ``code``, e uma sigla que apareça sozinha cai
# no ramo não tratado, que grita. Sem tratamento, o pedido ficava "cancelamento
# pendente" para sempre: nem aceitava, nem avançava.
_CANCELLATION_REFUSED_CODES = {"CANCELLATION_REQUEST_FAILED"}
# Mudança de endereço/telefone que o cliente fez no iFood. DAR é a sigla do
# DELIVERY_ADDRESS_CHANGE_REQUESTED; o nome sem _REQUESTED é o legado que ainda
# aparece em fixtures e em pedidos antigos. Os três entram no mesmo processador.
_DELIVERY_ADDRESS_CODES = {"DELIVERY_ADDRESS_CHANGE", "DELIVERY_ADDRESS_CHANGE_REQUESTED", "DAR"}
_DELIVERY_PHONE_CODES = {"DELIVERY_PHONE_CHANGE"}
# Códigos documentados que esta casa decidiu não tratar, COM motivo. Não é
# silêncio: é decisão escrita, e o ACK calado é a resposta certa para eles.
_INERT_CODES = {
    # Eco das nossas próprias chamadas. A tabela oficial diz "Ação necessária:
    # Nenhuma" para os quatro.
    "SEPARATION_STARTED", "PREPARATION_STARTED", "SEPARATION_ENDED",
    "PREPARATION_ENDED", "READY_TO_PICKUP",
    # Agrupamento de entregas do iFood: não muda nada no balcão.
    "DELIVERY_GROUP_ASSIGNED",
    # Pedido de cancelamento em trânsito: quem fecha é o CAN, que é tratado.
    "CANCELLATION_REQUESTED",
    # Tempo de preparo mudado do lado do iFood (portal ou plataforma). Muda só a
    # previsão que o iFood mostra ao cliente e ao entregador; o preparo daqui
    # segue o KDS e o ``preparationStartDateTime`` do pedido. Chegou no vivo em
    # 19/11/2026 (#3090) e não consta da referência pública de eventos: se um
    # dia trouxer efeito para a casa, sai daqui e ganha processador.
    "CHANGE_PREPARATION_TIME",
}
# Andamento do entregador do iFood. Não é trabalho da loja, mas é o que o balcão
# precisa ver para não abrir o portal deles (dono, 12/11/2026): cada código vira
# um fato em ``order.data["ifood"]["logistics"]`` e o Gestor mostra o mais recente
# como selo (``backstage/projections/ifood.logistics_label``). Antes eram inertes,
# e os de código de coleta/entrega viravam alerta mandando conferir o portal.
_LOGISTICS_CODES = {
    "ASSIGN_DRIVER", "ADR", "GOING_TO_ORIGIN", "GTO", "ARRIVED_AT_ORIGIN", "AAO",
    "COLLECTED", "CLT", "ARRIVED_AT_DESTINATION", "AAD",
    "DELIVERY_PICKUP_CODE_REQUESTED", "DELIVERY_DROP_CODE_REQUESTED",
    "DELIVERY_DROP_CODE_VALIDATION_SUCCESS",
}
# Sugestão de início do preparo do "Preparo Inteligente" do iFood. Vira fato em
# ``order.data["ifood"]["recommended_preparation_start"]`` (#2343), mas não muda
# a regra: o preparo daqui abre pelo ``preparationStartDateTime`` do pedido, que
# a documentação do iFood manda respeitar quando for mais restritivo.
_RECOMMENDED_PREPARATION_CODES = {"RECOMMENDED_PREPARATION_START"}
_LOGISTICS_ALIASES = {"ADR": "ASSIGN_DRIVER", "GTO": "GOING_TO_ORIGIN", "AAO": "ARRIVED_AT_ORIGIN",
                      "CLT": "COLLECTED", "AAD": "ARRIVED_AT_DESTINATION"}
_ACK_BATCH = 100  # iFood acknowledges in batches.


def _cfg() -> dict:
    return getattr(settings, "SHOPMAN_IFOOD", {}) or {}


def polling_configured() -> bool:
    """Integração direta configurada (credencial OAuth): o polling deve estar vivo."""
    cfg = _cfg()
    return bool(str(cfg.get("client_id") or "").strip()) and bool(str(cfg.get("client_secret") or "").strip())


def poll() -> list[dict]:
    """Poll the iFood event stream. Returns the events list (``[]`` on 204/idle).

    Every answer from iFood (204, or 200 with a JSON list) records the poll's
    sign of life (``ifood_poll_health``); a missing answer never does.
    """
    merchant_id = str(_cfg().get("merchant_id") or "").strip()
    extra = {"x-polling-merchants": merchant_id} if merchant_id else None

    resp = ifood_http.request(
        "GET", "/order/v1.0/events:polling", label="poll", extra_headers=extra, idempotent=True
    )
    if resp is None:
        # Sem credencial, transporte caído ou recusa de edge que sobreviveu às
        # retentativas — `ifood_http` já registrou a forense.
        return []

    # Never broaden merchant scope on a rejected filter: the same app may
    # authorize other stores, including production stores during testing.
    if resp.status_code == 400 and merchant_id:
        logger.warning(
            "ifood_events.poll: iFood rejeitou x-polling-merchants (400) — "
            "IFOOD_MERCHANT_ID provavelmente errado. Filtro preservado; "
            "confira o Merchant ID no portal iFood."
        )
        return []

    if resp.status_code == 204:
        _record_poll_success()
        return []
    if resp.status_code != 200:
        return []
    try:
        events = resp.json()
    except ValueError:
        logger.warning("ifood_events.poll: response was not JSON")
        return []
    if not isinstance(events, list):
        return []
    _record_poll_success()
    return events


def _record_poll_success() -> None:
    # O sinal de vida nunca derruba o poll: cache fora é outro alarme.
    try:
        from shopman.shop.services import ifood_poll_health

        ifood_poll_health.record_success()
    except Exception:
        logger.exception("ifood_events.poll: sinal de vida não gravado")


def acknowledge(event_ids: list[str]) -> bool:
    """Acknowledge processed events so iFood stops re-delivering them."""
    event_ids = [e for e in event_ids if e]
    if not event_ids:
        return True
    ok = True
    for start in range(0, len(event_ids), _ACK_BATCH):
        batch = [{"id": eid} for eid in event_ids[start:start + _ACK_BATCH]]
        # Idempotente por id de evento: reconhecer o mesmo id duas vezes é
        # inócuo, então vale retentar também `5xx` e transporte. O risco aqui é
        # o inverso — um ACK que não sai faz o iFood reentregar o evento, e a
        # reentrega já é tratada pelo dedupe durável.
        resp = ifood_http.request(
            "POST",
            "/order/v1.0/events/acknowledgment",
            label="acknowledge",
            extra_headers={"Content-Type": "application/json"},
            json=batch,
            idempotent=True,
        )
        if resp is None or resp.status_code not in (200, 202):
            ok = False
    return ok


def process_events(events: list[dict]) -> dict:
    """Handle a batch of events; acknowledge the ones that were handled.

    Returns a small summary dict: ``{polled, ingested, deduped, ignored, failed, acked}``.

    O evento cujo processamento quebra fica sem ACK (o iFood reentrega) e avisa
    o operador na hora (:func:`_alert_event_failed`); o aviso fecha quando o
    evento entra ou quando o pedido chega aonde ele levaria (:func:`failed_event_end`).
    Antes só o log sabia: o CON de três pedidos entregues (05 e 11/12/2026) se
    perdeu assim, e o primeiro sinal foi o ``ifood_order_behind``, quase 3 h depois.
    """
    tally = {"ingested": 0, "deduped": 0, "ignored": 0, "failed": 0}
    handled_ids: list[str] = []
    merchant_id = str(_cfg().get("merchant_id") or "").strip()

    # A API entrega fora de ordem; a doc manda ordenar por ``createdAt``. Sem isso
    # um CON pode ser processado antes do DSP que o precede.
    for event in sorted(events, key=lambda e: str(e.get("createdAt") or "")):
        event_id = str(event.get("id") or "").strip()
        code = str(event.get("fullCode") or event.get("code") or "").upper()
        order_id = str(event.get("orderId") or "").strip()

        # Check before handling even ignorable codes: acknowledging an event
        # from another merchant would consume it for that store's integration.
        # Legacy event fixtures/providers can omit merchantId; retain support
        # for those while rejecting explicit mismatches.
        event_merchant_id = str(event.get("merchantId") or "").strip()
        if merchant_id and event_merchant_id and event_merchant_id != merchant_id:
            logger.warning("ifood_events: event %s belongs to another merchant; leaving unacknowledged", event_id)
            tally["failed"] += 1
            continue

        if not event_id:
            logger.warning("ifood_events: event without id, skipping: %s", event)
            tally["failed"] += 1
            continue

        # Um evento que quebra não derruba o lote: os outros seguem e recebem ACK.
        try:
            outcome = _handle_event(event, code, event_id, order_id)
            _close_alerts_of_the_ended(order_id)
        except Exception:
            logger.exception("ifood_events: evento %s (%s) do pedido %s quebrou", event_id, code, order_id)
            outcome = "error"
        if outcome == "error":
            _alert_event_failed(code, event_id, order_id)
            outcome = "failed"
        elif outcome != "failed":
            _resolve_event_failed(code, event_id)
        tally[outcome] += 1
        if outcome != "failed":  # failed: sem ACK, o iFood reentrega
            handled_ids.append(event_id)

    acked = acknowledge(handled_ids) if handled_ids else True
    summary = {"polled": len(events), **tally, "acked": acked}
    logger.info("ifood_events.process_events: %s", summary)
    return summary


def _close_alerts_of_the_ended(order_id: str) -> None:
    """O iFood deu o fim: os avisos do que faltava dizer a ele fecham aqui, e só aqui.

    Vale a resposta gravada no pedido (``remote_answer``), não o evento que acabou de
    chegar: serve para qualquer evento, e com o pedido em qualquer estado. O evento já
    foi aplicado: uma falha aqui não o desfaz, nem segura o ACK dele.
    """
    from shopman.orderman.models import Order

    from shopman.shop.handlers.alert_resolution import IFOOD_ENDED_TYPES, resolve

    try:
        order = Order.objects.filter(channel_ref=ifood_ingest.IFOOD_CHANNEL_REF, external_ref=order_id).first() if order_id else None
        if order is not None and remote_answer(order).ended:
            resolve(order.ref, IFOOD_ENDED_TYPES, actor="ifood_ended")
    except Exception:
        logger.exception("ifood_events: fechar os avisos do pedido %s, que o iFood encerrou, falhou", order_id)


def _handle_event(event: dict, code: str, event_id: str, order_id: str) -> str:
    """O destino de um evento: ``ingested``, ``deduped``, ``ignored``, ``failed``
    (sem ACK, o iFood reentrega) ou ``error`` (idem, e o processamento quebrou)."""
    # Remote state changes reconcile only after the order exists.
    if code in _PATCH_CODES:
        return _process_patch(event, event_id, order_id)
    if code in _CANCELLATION_REFUSED_CODES:
        return _process_cancellation_refused(event, event_id, order_id)
    if code in _HANDSHAKE_CODES:
        return _process_handshake(event, settlement=code in {"HSS", "HANDSHAKE_SETTLEMENT"})
    if code in _CANCELLATION_CODES:
        return _process_cancellation(event_id, order_id, event.get("metadata"))
    if code in _CONCLUSION_CODES:
        return _process_conclusion(event_id, order_id)
    if code in _CONFIRMATION_CODES | _DISPATCH_CODES:
        return _process_remote_progress(event_id, order_id, dispatch=code in _DISPATCH_CODES)

    if code in _DELIVERY_ADDRESS_CODES | _DELIVERY_PHONE_CODES:
        return _process_delivery_change(event, event_id, order_id, phone=code in _DELIVERY_PHONE_CODES)

    if code in _LOGISTICS_CODES | _RECOMMENDED_PREPARATION_CODES:
        if code in _LOGISTICS_CODES:
            outcome = _record_logistics(code, event_id, order_id, event.get("metadata"))
        else:
            outcome = _record_preparation_recommendation(event, event_id, order_id)
        # failed: o pedido ainda não existe aqui, e o iFood reentrega.
        return "failed" if outcome == "failed" else "ignored"

    # Código sem processador. Continua sendo ackado — não ackar faria o
    # iFood reentregar para sempre, e a reentrega infinita esconde tanto
    # quanto o silêncio. O que muda é que ele deixa de ser INVISÍVEL: só os
    # códigos de `_INERT_CODES` passam calados, porque para eles existe
    # decisão escrita. Qualquer outro vira aviso ao operador.
    if code not in _PLACED_CODES:
        if code not in _INERT_CODES:
            _alert_unhandled_event(code, order_id)
        return "ignored"

    return _process_placed(event_id, order_id, placed_at=str(event.get("createdAt") or ""))


#: Depois destes estados a entrega já saiu da loja: o endereço/telefone é
#: registrado como fato, mas não é trocado por baixo de quem está na rua.
_DELIVERY_FROZEN_STATUSES = {"dispatched", "delivered", "completed", "cancelled", "returned"}


def _compose_delivery_address(address: dict) -> str:
    parts = (
        address.get("streetName", ""),
        address.get("streetNumber", ""),
        address.get("neighborhood", ""),
        address.get("city", ""),
        address.get("state", ""),
    )
    return ", ".join(str(part).strip() for part in parts if str(part or "").strip())


def _delivery_change_reason(kind: str, applied: bool) -> str:
    if kind == "address":
        return "Endereço atualizado" if applied else "Endereço não trocado: pedido já saiu"
    return "Telefone atualizado" if applied else "Telefone não trocado: pedido já saiu"


def _delivery_change_note(previous: str, current: str) -> str:
    if not current:
        return ""
    return f"De {previous or '(vazio)'} para {current}"


def _delivery_change_applied(event) -> bool:
    """O ``OrderEvent`` gravado diz que o dado foi trocado (e não só registrado)?"""
    payload = getattr(event, "payload", None)
    reason = str((payload if isinstance(payload, dict) else {}).get("reason") or "")
    return reason in {"Endereço atualizado", "Telefone atualizado"}


def _apply_address_change(order, data: dict, event: dict) -> tuple[str, str, bool, bool]:
    metadata = event.get("metadata") if isinstance(event.get("metadata"), dict) else {}
    address = metadata.get("address") if isinstance(metadata.get("address"), dict) else {}
    required = ("streetName", "streetNumber", "neighborhood", "city", "state")
    if not address or any(not str(address.get(key) or "").strip() for key in required):
        return "", "", False, False
    previous = str(data.get("delivery_address") or "")
    current = _compose_delivery_address(address)
    if not current:
        return previous, "", False, False
    if str(order.status) in _DELIVERY_FROZEN_STATUSES:
        return previous, current, False, True
    data["delivery_address"] = current
    fields = {
        "complement": address.get("complement", ""),
        "delivery_instructions": address.get("reference", ""),
        "postal_code": address.get("postalCode", ""),
        "route": address.get("streetName", ""),
        "street_number": address.get("streetNumber", ""),
        "neighborhood": address.get("neighborhood", ""),
        "city": address.get("city", ""),
        "state_code": address.get("state", ""),
    }
    structured = dict(data.get("delivery_address_structured") or {})
    for key, value in fields.items():
        structured[key] = str(value).strip()
    # As oito chaves canônicas são as do evento (vazias saem); chaves que o
    # iFood não manda, como as de um endereço editado no balcão, ficam.
    data["delivery_address_structured"] = {
        key: value for key, value in structured.items() if key not in fields or value
    }
    return previous, current, True, True


def _apply_phone_change(order, data: dict, event: dict, fresh: dict | None) -> tuple[str, str, bool, bool]:
    metadata = event.get("metadata") if isinstance(event.get("metadata"), dict) else {}
    customer = dict(data.get("customer") or {})
    previous = str(customer.get("phone") or "")
    old_phone = _first_text(event, ("oldPhone",)) or _first_text(metadata, ("oldPhone",))
    new_phone = _first_text(event, ("newPhone",)) or _first_text(metadata, ("newPhone",))
    localizer = _first_text(event, ("phoneLocalizer", "localizer")) or _first_text(
        metadata, ("phoneLocalizer", "localizer"),
    )
    expiration = _first_text(event, ("phoneLocalizerExpiration", "localizerExpiration")) or _first_text(
        metadata, ("phoneLocalizerExpiration", "localizerExpiration"),
    )
    if not new_phone:
        candidate = _first_text(event, ("phone",)) or _first_text(metadata, ("phone",))
        if candidate and candidate != old_phone:
            new_phone = candidate
    from_fetch = False
    if not new_phone and fresh is not None:
        fresh_customer = fresh.get("customer") if isinstance(fresh.get("customer"), dict) else {}
        new_phone = str(fresh_customer.get("phone") or "")
        localizer = str(fresh_customer.get("phone_localizer") or "")
        expiration = str(fresh_customer.get("phone_localizer_expiration") or "")
        from_fetch = True
    if not new_phone:
        frozen = str(order.status) in _DELIVERY_FROZEN_STATUSES
        return previous, "", False, frozen
    if from_fetch and new_phone == previous:
        # A releitura ainda devolve o telefone velho: não há mudança legível.
        # Sem ACK, o iFood reentrega e a troca real não se perde.
        return previous, "", False, False
    if str(order.status) in _DELIVERY_FROZEN_STATUSES:
        return previous, new_phone, False, True
    customer["phone"] = new_phone
    customer["phone_localizer"] = localizer
    customer["phone_localizer_expiration"] = expiration
    data["customer"] = customer
    return previous, new_phone, True, True


def _alert_delivery_change(order, *, kind: str, applied: bool, event_id: str) -> None:
    from shopman.shop.services.observability import ensure_operator_alert

    if kind == "address":
        alert_type = "ifood_delivery_address_changed"
        message = (
            f"O cliente alterou o endereço do pedido {order.ref} no iFood. "
            + (
                "O endereço novo já está no pedido; avise o entregador."
                if applied
                else "O endereço do pedido não mudou; confira a rota no portal do iFood."
            )
        )
    else:
        alert_type = "ifood_delivery_phone_changed"
        message = (
            f"O cliente alterou o telefone do pedido {order.ref} no iFood. "
            + (
                "O contato novo já está no pedido; use o contato atualizado."
                if applied
                else "Confira o contato no portal do iFood."
            )
        )
    ensure_operator_alert(
        type=alert_type,
        severity="warning",
        message=message,
        order_ref=order.ref,
        dedupe_key=f"{alert_type}:{order.ref}:{event_id}",
    )


def _process_delivery_change(event: dict, event_id: str, order_id: str, *, phone: bool) -> str:
    """Aplica a mudança de endereço/telefone que o cliente fez no iFood.

    O evento de telefone só traz ``oldPhone``; o número novo vem do próprio
    evento quando existe ou da releitura do pedido. Sem nada legível, ou com o
    pedido ainda não ingerido, o evento fica sem ACK para o iFood reentregar.
    """
    from django.db import transaction
    from shopman.orderman.models import Order

    from shopman.shop.services import ifood_orders

    if not order_id:
        return "failed"
    kind = "phone" if phone else "address"
    actor = f"system:ifood:{event_id}"
    order = Order.objects.filter(
        channel_ref=ifood_ingest.IFOOD_CHANNEL_REF, external_ref=order_id,
    ).first()
    if order is None:
        return "failed"
    existing = order.events.filter(type="ifood_delivery_change", actor=actor).first()
    if existing is not None:
        # O alerta sai depois do commit; se ele falhou, a reentrega o tenta de
        # novo aqui, antes do ACK. O dedupe do alerta impede aviso repetido.
        _alert_delivery_change(order, kind=kind, applied=_delivery_change_applied(existing), event_id=event_id)
        return "deduped"

    metadata = event.get("metadata") if isinstance(event.get("metadata"), dict) else {}
    old_phone = _first_text(event, ("oldPhone",)) or _first_text(metadata, ("oldPhone",))
    direct_phone = _first_text(event, ("newPhone",)) or _first_text(metadata, ("newPhone",))
    if not direct_phone:
        candidate = _first_text(event, ("phone",)) or _first_text(metadata, ("phone",))
        if candidate and candidate != old_phone:
            direct_phone = candidate

    fresh = None
    if phone and not direct_phone:
        try:
            fresh = ifood_orders.map_order(ifood_orders.fetch_order(order_id))
        except Exception:
            logger.exception(
                "ifood_events: não deu para reler o pedido %s para o telefone novo", order_id,
            )
            return "error"

    deduped = None
    with transaction.atomic():
        locked = Order.objects.select_for_update().filter(pk=order.pk).first()
        if locked is None:
            return "failed"
        existing = locked.events.filter(type="ifood_delivery_change", actor=actor).first()
        if existing is not None:
            deduped = existing
        else:
            data = dict(locked.data or {})
            if phone:
                previous, current, applied, ok = _apply_phone_change(locked, data, event, fresh)
            else:
                previous, current, applied, ok = _apply_address_change(locked, data, event)
            if not ok:
                return "failed"
            locked.data = data
            locked.save(update_fields=["data", "updated_at"])
            locked.emit_event(
                event_type="ifood_delivery_change",
                actor=actor,
                payload={
                    "reason": _delivery_change_reason(kind, applied),
                    "note": _delivery_change_note(previous, current),
                },
            )

    if deduped is not None:
        _alert_delivery_change(locked, kind=kind, applied=_delivery_change_applied(deduped), event_id=event_id)
        return "deduped"
    _alert_delivery_change(locked, kind=kind, applied=applied, event_id=event_id)
    return "ingested"


def _record_logistics(code: str, event_id: str, order_id: str, metadata=None) -> str:
    """Grava o andamento do entregador do iFood no pedido (o primeiro de cada código).

    O ``metadata`` do evento vai junto, sem telefone: no ``ASSIGN_DRIVER`` é onde o
    iFood põe quem é o entregador, e o balcão o reconhece pelo nome.
    """
    from django.db import transaction
    from django.utils import timezone
    from shopman.orderman.models import Order

    if not order_id:
        return "failed"
    step = _LOGISTICS_ALIASES.get(code, code)
    with transaction.atomic():
        order = Order.objects.select_for_update().filter(
            channel_ref=ifood_ingest.IFOOD_CHANNEL_REF, external_ref=order_id,
        ).first()
        if order is None:
            return "failed"
        data = dict(order.data or {})
        facts = dict(data.get("ifood") or {})
        logistics = dict(facts.get("logistics") or {})
        if step in logistics:
            return "deduped"
        record = {"event_id": event_id, "observed_at": timezone.now().isoformat()}
        if isinstance(metadata, dict):
            record["metadata"] = {k: v for k, v in metadata.items() if "phone" not in str(k).lower()}
        logistics[step] = record
        facts["logistics"] = logistics
        data["ifood"] = facts
        order.data = data
        order.save(update_fields=["data", "updated_at"])
    return "ingested"


def _record_preparation_recommendation(event: dict, event_id: str, order_id: str) -> str:
    """Grava no pedido a sugestão de início do preparo que o iFood mandou.

    Vale a mais recente pelo ``createdAt`` do evento: uma sugestão mais velha que
    chega depois não passa por cima, e a reentrega do mesmo evento não regrava.
    O ``metadata`` vai como veio, sem telefone (``{}`` quando não veio).
    """
    from django.db import transaction
    from django.utils import timezone
    from django.utils.dateparse import parse_datetime
    from shopman.orderman.models import Order

    def _instant(value):
        # ``createdAt`` vem em ISO 8601, com ou sem fração e com ``Z`` ou fuso:
        # compara-se o instante, nunca o texto.
        try:
            parsed = parse_datetime(str(value or ""))
        except (TypeError, ValueError):  # silêncio-deliberado: ilegível conta como "não sei" na comparação
            return None
        return parsed if parsed is not None and timezone.is_aware(parsed) else None

    if not order_id:
        return "failed"
    created_at = str(event.get("createdAt") or "")
    with transaction.atomic():
        order = Order.objects.select_for_update().filter(
            channel_ref=ifood_ingest.IFOOD_CHANNEL_REF, external_ref=order_id,
        ).first()
        if order is None:
            return "failed"
        data = dict(order.data or {})
        facts = dict(data.get("ifood") or {})
        current = facts.get("recommended_preparation_start")
        if isinstance(current, dict):
            if current.get("event_id") == event_id:
                return "deduped"
            stored, incoming = _instant(current.get("created_at")), _instant(created_at)
            # Com data legível guardada, só a substitui uma sugestão que prove ser mais nova.
            if stored is not None and (incoming is None or stored > incoming):
                return "deduped"
        metadata = event.get("metadata")
        record = {
            "event_id": event_id, "observed_at": timezone.now().isoformat(), "created_at": created_at,
            "metadata": {k: v for k, v in metadata.items() if "phone" not in str(k).lower()}
            if isinstance(metadata, dict) else {},
        }
        facts["recommended_preparation_start"] = record
        data["ifood"] = facts
        order.data = data
        order.save(update_fields=["data", "updated_at"])
    return "ingested"


#: Quanto vale a reserva de um evento em andamento. O padrão dos webhooks (15 min) passa
#: dos 8 min do aceite: a instância que morria no meio, ou o banco que caía antes de soltar
#: a reserva, segurava a reentrega até o iFood cancelar o pedido.
CLAIM_TTL = timedelta(minutes=3)
#: Reserva alheia mais velha que isto não é outra instância trabalhando: avisa.
CLAIM_STUCK_AFTER = timedelta(minutes=1)


def _claim(event_id: str):
    """Reserva o evento por ``CLAIM_TTL``; vencida, a reentrega do iFood o processa.

    Duas instâncias no mesmo evento não duplicam o pedido: o Core guarda um pedido por
    ``(channel_ref, external_ref)``, e nos demais o estado dele barra a segunda aplicação.
    """
    return webhook_idempotency.claim(
        _IDEMPOTENCY_SCOPE,
        f"event:{webhook_idempotency.stable_webhook_key(event_id)}",
        in_progress_ttl=CLAIM_TTL,
    )


def _claim_is_stuck(claim) -> bool:
    """A reserva que barrou este evento está parada há mais de ``CLAIM_STUCK_AFTER``?"""
    from django.utils import timezone

    expires_at = getattr(claim.record, "expires_at", None)
    return expires_at is not None and timezone.now() - (expires_at - CLAIM_TTL) >= CLAIM_STUCK_AFTER


def _process_placed(event_id: str, order_id: str, *, placed_at: str = "") -> str:
    """Ingest one PLACED event. Returns 'ingested' | 'deduped' | 'failed'.

    A falha (o GET do pedido, o mapeamento ou o banco) deixa o evento sem ACK e
    com a marca ``failed`` da idempotência, e o próximo poll tenta de novo. O
    operador sabe na hora (:func:`_alert_not_ingested`), porque o iFood cancela o
    pedido que ninguém aceitar; quando ele entra, o aviso se resolve sozinho.
    """
    if not order_id:
        logger.warning("ifood_events: PLACED event %s without orderId", event_id)
        return "failed"

    claim = _claim(event_id)
    if claim.replayed:
        # Já ingerido antes (done): seguro ackar. O aviso de "não entrou" que a
        # resolução daquela vez não fechou (falha transitória) fecha aqui.
        _resolve_not_ingested(order_id)
        return "deduped"
    if claim.in_progress:
        # Outra instância (ex.: rolling deploy) está processando ESTE evento agora.
        # NÃO ackar: se ela concluir, o próximo poll vê replayed e acka; se ela
        # morrer, a reserva vence (``CLAIM_TTL``) e a reentrega entra. Ackar aqui
        # perderia o pedido caso a outra instância falhasse no meio.
        if _claim_is_stuck(claim):
            _tell_not_ingested(order_id, placed_at=placed_at, error=TimeoutError("reserva do evento parada"))
        return "failed"

    # Order already ingested via another event/webhook for the same orderId.
    from shopman.orderman.models import Order

    if Order.objects.filter(
        channel_ref=ifood_ingest.IFOOD_CHANNEL_REF, external_ref=order_id
    ).exists():
        webhook_idempotency.mark_done(claim, response_body={"status": "already_processed"})
        _resolve_not_ingested(order_id)
        return "deduped"

    order: dict = {}
    try:
        order = ifood_orders.fetch_order(order_id)
        payload = ifood_orders.map_order(order)
        created = ifood_ingest.ingest(payload)
    except Exception as exc:
        logger.exception("ifood_events: failed to ingest order %s (event %s)", order_id, event_id)
        try:
            webhook_idempotency.mark_failed(claim)
        except Exception:
            # O banco caiu com a reserva na mão: o aviso sai igual, e ela vence sozinha.
            logger.exception("ifood_events: soltar a reserva do evento %s falhou", event_id)
        _tell_not_ingested(
            order_id,
            display_id=str((order or {}).get("displayId") or "") if isinstance(order, dict) else "",
            placed_at=placed_at,
            error=exc,
        )
        return "failed"

    webhook_idempotency.mark_done(claim, response_body={"status": "accepted", "order_ref": created.ref})
    _resolve_not_ingested(order_id)
    return "ingested"


#: O PLACED que não virou pedido aqui (``OperatorAlert.TYPE_CHOICES``).
NOT_INGESTED_ALERT = "ifood_order_not_ingested"


def _not_ingested_key(order_id: str) -> str:
    """A identidade da causa na mensagem do aviso, fechada dos dois lados.

    O dedupe e a resolução casam por trecho da mensagem: sem o fecho, o id
    ``pedido-123`` casaria o aviso do ``pedido-1234`` (achado do revisor).
    """
    return f"{NOT_INGESTED_ALERT}[{order_id}]"


def _tell_not_ingested(order_id: str, *, placed_at: str, error: Exception, display_id: str = "") -> None:
    """O aviso nunca derruba o poll: o lote segue e o evento volta no próximo."""
    try:
        _alert_not_ingested(order_id, display_id=display_id, placed_at=placed_at, error=error)
    except Exception:
        logger.exception("ifood_events: aviso de pedido que não entrou falhou (pedido %s)", order_id)


def _alert_not_ingested(order_id: str, *, display_id: str, placed_at: str, error: Exception) -> None:
    """Avisa o operador que um pedido do iFood não entrou, e o que fazer.

    Um aviso por pedido (o poll tenta de novo a cada ciclo e o aviso não se
    repete). O prazo é o do iFood: o ``createdAt`` do evento mais o tempo de
    aceite do canal (``confirmation.external_sla_minutes``). Data ilegível só
    tira o prazo do aviso; o aviso sai assim mesmo.
    """
    from django.utils import timezone
    from django.utils.dateparse import parse_datetime

    from shopman.shop.config import ChannelConfig
    from shopman.shop.services.observability import create_operator_alert

    minutes = int(ChannelConfig.for_channel(ifood_ingest.IFOOD_CHANNEL_REF).confirmation.external_sla_minutes or 0)
    try:
        placed = parse_datetime(placed_at) if placed_at else None
    except ValueError:  # silêncio-deliberado: data ilegível fica sem prazo; o aviso sai igual
        placed = None
    respond_by = (
        placed + timedelta(minutes=minutes)
        if minutes > 0 and placed is not None and timezone.is_aware(placed)
        else None
    )
    which = f"O pedido {display_id} do iFood" if display_id else "Um pedido novo do iFood"
    deadline = (
        f"o iFood cancela em {minutes} minutos o pedido que ninguém aceitar"
        if minutes > 0
        else "senão o iFood o cancela"
    )
    create_operator_alert(
        type=NOT_INGESTED_ALERT,
        severity="error",
        message=(
            f"{which} não entrou no sistema. Aceite pelo Portal do Parceiro ou pelo app do iFood: "
            f"{deadline}. O sistema segue tentando trazê-lo, e este aviso fecha quando ele entrar."
        ),
        dedupe_key=_not_ingested_key(order_id),
        debounce_minutes=24 * 60,
        respond_by=respond_by,
        technical_detail=f"orderId={order_id} {type(error).__name__}: {error}"[:2000],
    )


def _resolve_not_ingested(order_id: str) -> None:
    """O pedido entrou: o aviso de que ele não tinha entrado se resolve."""
    from shopman.shop.adapters import alert as alert_adapter

    try:
        alert_adapter.resolve_matching(
            NOT_INGESTED_ALERT, message_contains=_not_ingested_key(order_id), actor="ifood_events"
        )
    except Exception:
        logger.exception("ifood_events: resolver o aviso do pedido %s falhou", order_id)


#: O evento de um pedido que já existe aqui e quebrou ao ser aplicado (``OperatorAlert.TYPE_CHOICES``).
EVENT_FAILED_ALERT = "ifood_event_failed"
#: Os eventos que levam o pedido a um estado: o aviso também fecha quando o pedido chega lá.
_SETTLING_CODES = _CONFIRMATION_CODES | _DISPATCH_CODES | _CONCLUSION_CODES | _CANCELLATION_CODES
_EVENT_FAILED_MARKER = re.compile(rf"{EVENT_FAILED_ALERT}\[(?P<code>[^:\]]+):")


def _event_failed_key(code: str, event_id: str) -> str:
    """A identidade do evento na mensagem do aviso, fechada dos dois lados (como a do PLACED)."""
    return f"{EVENT_FAILED_ALERT}[{code}:{event_id}]"


def _event_failed_copy(code: str, name: str) -> tuple[str, str]:
    """O que o iFood disse e o gesto que faz o mesmo aqui."""
    if code in _CONFIRMATION_CODES:
        return f"O iFood confirmou o pedido {name}", "Aceite o pedido aqui."
    if code in _DISPATCH_CODES:
        return f"O iFood despachou o pedido {name}", "Avance o pedido aqui até a saída para entrega."
    if code in _CONCLUSION_CODES:
        return f"O iFood concluiu o pedido {name}", "Encerre o pedido aqui."
    if code in _CANCELLATION_CODES:
        return f"O iFood cancelou o pedido {name}", "Não entregue: confira no Portal do iFood e cancele o pedido aqui."
    if code in _PATCH_CODES:
        return f"O cliente alterou os itens do pedido {name} no iFood", "Confira os itens no Portal do iFood antes de preparar."
    if code in _CANCELLATION_REFUSED_CODES:
        return f"O iFood recusou o cancelamento do pedido {name}", "Confira no Portal do iFood se o pedido segue."
    if code in _DELIVERY_ADDRESS_CODES:
        return f"O cliente mudou o endereço do pedido {name} no iFood", "Confira o endereço no Portal do iFood antes de entregar."
    if code in _DELIVERY_PHONE_CODES:
        return f"O cliente mudou o telefone do pedido {name} no iFood", "Confira o telefone no Portal do iFood antes de entregar."
    return f"O iFood mandou uma mudança no pedido {name}", "Confira o pedido no Portal do iFood."


def _alert_event_failed(code: str, event_id: str, order_id: str) -> None:
    """O evento quebrou: o operador sabe na hora o que o iFood disse e o que fazer aqui.

    Um aviso por evento: a reentrega que quebra de novo não o repete. Sem o pedido
    aqui não há o que aplicar; quem avisa é o PLACED (``ifood_order_not_ingested``).
    O aviso nunca derruba o lote.
    """
    from shopman.orderman.models import Order

    from shopman.shop.services.observability import create_operator_alert

    try:
        order = Order.objects.filter(channel_ref=ifood_ingest.IFOOD_CHANNEL_REF, external_ref=order_id).first()
        if order is None:
            return
        display = str(((order.data or {}).get("ifood") or {}).get("display_id") or "").strip()
        fact, action = _event_failed_copy(code, f"{order.ref} (iFood #{display})" if display else order.ref)
        until = "o pedido chegar lá" if code in _SETTLING_CODES else "der certo"
        create_operator_alert(
            type=EVENT_FAILED_ALERT,
            severity="critical" if code in _CANCELLATION_CODES else "error",
            message=(
                f"{fact}, mas o sistema não conseguiu aplicar isso aqui: o pedido segue "
                f"{order.get_status_display().lower()}. {action} Enquanto o iFood reenviar, "
                f"o sistema tenta de novo; este aviso fecha quando {until}."
            ),
            order_ref=order.ref,
            dedupe_key=_event_failed_key(code, event_id),
            debounce_minutes=24 * 60,
            technical_detail=f"orderId={order_id} evento={event_id} código={code}",
        )
    except Exception:
        logger.exception("ifood_events: aviso do evento %s que quebrou não saiu (pedido %s)", event_id, order_id)


def _resolve_event_failed(code: str, event_id: str) -> None:
    """O evento entrou (na reentrega ou já tinha entrado): o aviso de que ele quebrou fecha."""
    from shopman.shop.adapters import alert as alert_adapter

    try:
        alert_adapter.resolve_matching(
            EVENT_FAILED_ALERT, message_contains=_event_failed_key(code, event_id), actor="sistema: evento do iFood aplicado"
        )
    except Exception:
        logger.exception("ifood_events: resolver o aviso do evento %s falhou", event_id)


def failed_event_end(message: str, order) -> str:
    """O pedido já está aonde o evento que quebrou o levaria: o fato que fecha o aviso, ou ``""``."""
    from shopman.orderman.models import Order

    found = _EVENT_FAILED_MARKER.search(message or "")
    if not found:
        return ""
    code, status = found.group("code"), order.status
    if status == Order.Status.CANCELLED:  # cancelado aqui só é o destino do cancelamento; o resto é divergência (K2)
        return f"pedido já {order.get_status_display().lower()}" if code in _CANCELLATION_CODES else ""
    done = status in (Order.Status.COMPLETED, Order.Status.RETURNED)
    reached = (
        (code in _CONFIRMATION_CODES and status != Order.Status.NEW)
        or (code in _DISPATCH_CODES and (done or status in (Order.Status.DISPATCHED, Order.Status.DELIVERED)))
        or (code in _CONCLUSION_CODES and done)
        or (code in _CANCELLATION_CODES and status == Order.Status.RETURNED)
    )
    return f"pedido já {order.get_status_display().lower()}" if reached else ""


def is_known_code(code: str) -> bool:
    """O código tem destino escrito: processador, fato de logística ou inerte com motivo."""

    code = str(code or "").upper()
    return code in (
        _PLACED_CODES | _CANCELLATION_CODES | _CONCLUSION_CODES | _CONFIRMATION_CODES | _DISPATCH_CODES
        | _HANDSHAKE_CODES | _PATCH_CODES | _CANCELLATION_REFUSED_CODES | _DELIVERY_ADDRESS_CODES
        | _DELIVERY_PHONE_CODES | _LOGISTICS_CODES | _RECOMMENDED_PREPARATION_CODES | _INERT_CODES
    )


def _alert_unhandled_event(code: str, order_id: str) -> None:
    """Um código do iFood chegou sem processador: o ACK sai, mas só com o aviso gravado."""
    from shopman.shop.services.observability import ensure_operator_alert

    logger.warning(
        "ifood_events: código %s sem tratamento (pedido %s); reconhecido para não "
        "reentregar em laço, mas NADA foi aplicado ao pedido local",
        code or "(vazio)", order_id or "(sem orderId)",
    )
    ensure_operator_alert(
        type="ifood_event_unhandled",
        severity="warning",
        message=(
            f"O iFood enviou o evento {code or '(sem código)'} e esta loja não sabe tratá-lo. "
            "O pedido local não mudou. Confira o pedido no portal do iFood antes de continuar."
        ),
        order_ref="",
        dedupe_key=f"ifood_event_unhandled:{code}",
        debounce_minutes=60,
    )


#: Como a documentação nomeia cada alteração, em português de tela. A chave é o
#: ``metadata.changeType``; os três valores são os documentados na referência de
#: eventos (exemplos "Item removido", "Item adicionado" e "Quantidade
#: modificada"). Valor fora desta tabela não vira "desconhecido" calado: cai no
#: texto genérico e o changeType cru vai junto, porque o operador precisa saber
#: o que o iFood disse, não o que nós conseguimos classificar.
_CHANGE_TYPE_LABEL = {
    "DELETE_ITEMS": "itens removidos",
    "ADD_ITEMS": "itens adicionados",
    "UPDATE_ITEMS": "quantidade de itens alterada",
}


def _money_q(value) -> int | None:
    """Reais do iFood → centavos. ``None`` quando o campo não veio.

    Distinguir ausente de zero importa: um total ausente não pode virar
    "R$ 0,00" no aviso que o operador lê.
    """
    if value is None or not str(value).strip():
        return None
    try:
        return int(round(float(value) * 100))
    except (TypeError, ValueError):
        # O valor que o iFood mandou não se lê: o aviso ao operador sai sem ele.
        logger.warning("ifood_events.money_unreadable raw=%r", value)
        return None


def _describe_patch(metadata: dict) -> str:
    """Uma frase inequívoca sobre o que o cliente mexeu, para o operador."""
    change_type = str(metadata.get("changeType") or "").upper()
    label = _CHANGE_TYPE_LABEL.get(change_type)
    items = metadata.get("items") if isinstance(metadata.get("items"), list) else []
    named = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("id") or "").strip()
        # UPDATE_ITEMS traz oldQuantity/newQuantity; os outros trazem quantity.
        if item.get("newQuantity") is not None or item.get("oldQuantity") is not None:
            named.append(f"{name} (de {item.get('oldQuantity')} para {item.get('newQuantity')})")
        elif item.get("quantity") is not None:
            named.append(f"{name} ({item['quantity']}x)")
        elif name:
            named.append(name)
    detail = "; ".join(n for n in named if n)
    if label is None:
        head = f"alteração do tipo {change_type or '(sem tipo)'}"
    else:
        head = label
    return f"{head}: {detail}" if detail else head


def _brl(value_q: int | None) -> str:
    if value_q is None:
        return "(não informado)"
    return f"R$ {value_q / 100:.2f}".replace(".", ",")


def _patch_block_reason(order, *, fiscal_authorized: bool) -> str:
    """Por que este pedido NÃO pode ser reconciliado; ``""`` quando pode.

    Três portas fechadas, cada uma por um motivo diferente:

    - ``test_order`` — pedido de homologação do marketplace. A supressão da #887
      é sobre não fazer a padaria trabalhar por um pedido que não existe, e
      reconciliar é trabalho: mexeria em reserva, em ticket e no que o Gestor
      mostra. O fato continua sendo gravado e logado.
    - ``fiscal_authorized`` — a NFC-e já saiu. Corrigir a nota é decisão fiscal
      (devolução, cancelamento e reemissão, ou outra coisa) e a pergunta está com
      o contador. Reconciliar os itens aqui faria o pedido e a nota divergirem em
      silêncio, que é pior do que a divergência que o operador já foi avisado de
      ter. Mantém-se o comportamento da Etapa 1: marca, avisa e para.
    - ``terminal`` — cancelado, devolvido ou concluído. Não há pedido a ajustar:
      as reservas já foram soltas ou o caixa já fechou em cima do que houve.
    """
    from shopman.orderman.models import Order

    from shopman.shop.services.order_helpers import is_test_order

    if is_test_order(order):
        return "test_order"
    if fiscal_authorized:
        return "fiscal_authorized"
    if order.status in Order.TERMINAL_STATUSES:
        return "terminal"
    return ""


#: ``reconciliation`` da alteração cuja releitura falhou e ainda vai ser refeita.
REREAD_PENDING = "blocked:fetch_failed"


def _patches(order) -> list[dict]:
    recorded = ((order.data or {}).get("ifood") or {}).get("patches") or []
    return [deepcopy(p) for p in recorded if isinstance(p, dict)]


def _pending_rereads(patches: list[dict]) -> list[dict]:
    return [p for p in patches if p.get("reconciliation") == REREAD_PENDING]


def _enqueue_reread(order, event_id: str) -> None:
    from django.utils import timezone

    create_deduped(
        IFOOD_ORDER_REREAD,
        payload={"order_ref": order.ref, "event_id": event_id},
        dedupe_key=f"{IFOOD_ORDER_REREAD}:{order.ref}:{event_id}",
        available_at=timezone.now() + timedelta(seconds=30),
    )


def _patched_key(order, event_id: str) -> str:
    return f"ifood_order_patched:{order.ref}:{event_id}"


def _close_patched_alert(order, event_id: str) -> None:
    from shopman.shop.adapters import alert as alert_adapter

    alert_adapter.resolve_matching(
        "ifood_order_patched", message_contains=_patched_key(order, event_id),
        actor="sistema: releitura do pedido no iFood", order_ref=order.ref,
    )


def _settle_rereads(order, patches: list[dict], *, outcome: dict | None, block: str = "") -> None:
    """O pedido relido é o estado final: resolve, no registro e no aviso, as alterações que o esperavam."""
    for record in _pending_rereads(patches):
        record["reconciled"] = outcome is not None
        record["reconciliation"] = outcome if outcome is not None else f"blocked:{block}"
        _close_patched_alert(order, record["event_id"])


def reread_patched(order_ref: str) -> bool:
    """Refaz a releitura que falhou no ``ORDER_PATCHED`` e aplica a alteração.

    ``False`` pede outra tentativa: chegou alteração nova durante o ``GET``, e aplicar o que
    foi lido antes dela desfaria a mais nova. Sem alteração à espera, nada a fazer.
    """
    from django.db import transaction
    from shopman.orderman.models import Order

    orders = Order.objects.filter(channel_ref=ifood_ingest.IFOOD_CHANNEL_REF, ref=order_ref)
    order = orders.first()
    seen = _patches(order) if order is not None else []
    if not _pending_rereads(seen):
        return True
    payload = ifood_orders.map_order(ifood_orders.fetch_order(order.external_ref))
    with transaction.atomic():
        order = orders.select_for_update().get()
        patches = _patches(order)
        if patches != seen:
            return False
        fiscal_authorized = fiscal_service.note_valid(order)
        block = _patch_block_reason(order, fiscal_authorized=fiscal_authorized)
        last = _pending_rereads(patches)[-1]
        outcome = None if block else _apply_patch(order, payload, last["event_id"])
        data = dict(order.data or {})
        if outcome is not None:
            last["previous_financials"] = _refresh_financials(data, payload, outcome)
        _settle_rereads(order, patches, outcome=outcome, block=block)
        data["ifood"] = {**(data.get("ifood") or {}), "patches": patches}
        order.data = data
        order.save(update_fields=["data", "updated_at"])
        _alert_patched(
            order, last, outcome, fiscal_authorized=fiscal_authorized, block=block, suppressed=False,
        )
    return True


def reread_exhausted(order_ref: str, event_id: str) -> None:
    """As tentativas acabaram: o aviso deixa de prometer outra e diz como seguir."""
    from django.db import transaction
    from shopman.orderman.models import Order

    with transaction.atomic():
        order = Order.objects.select_for_update().filter(
            channel_ref=ifood_ingest.IFOOD_CHANNEL_REF, ref=order_ref,
        ).first()
        pending = _pending_rereads(_patches(order)) if order is not None else []
        record = next((p for p in pending if p["event_id"] == event_id), None)
        if record is None:
            return
        fiscal_authorized = fiscal_service.note_valid(order)
        block = _patch_block_reason(order, fiscal_authorized=fiscal_authorized) or "reread_exhausted"
        _close_patched_alert(order, event_id)
        _alert_patched(
            order, record, None, fiscal_authorized=fiscal_authorized, block=block, suppressed=False,
        )


def _process_patch(event: dict, event_id: str, order_id: str) -> str:
    """Reconciliar o pedido que o cliente alterou — e gritar o que mudou.

    O iFood emite ``ORDER_PATCHED`` quando o cliente adiciona, remove ou muda a
    quantidade de itens depois do ``CONFIRMED``. A Etapa 1 (#897) parou de
    mentir: o evento ganhou processador, o fato passou a ser gravado em
    ``order.data["ifood"]["patches"]`` com ``reconciled: False`` e o operador
    passou a ser avisado. Esta é a Etapa 2 — o pedido local passa a refletir a
    alteração.

    **Relê o pedido inteiro, não aplica o delta.** O ``metadata`` do evento traz
    só os itens afetados mais ``oldTotal``/``newTotal``. Delta é frágil contra
    reentrega e evento fora de ordem, que é exatamente o que este módulo já trata
    com cuidado em ``_process_remote_progress`` e ``_process_conclusion``. A
    reconciliação chama ``ifood_orders.fetch_order`` e usa o estado FINAL; assim
    uma reentrega é no-op natural, e duas alterações fora de ordem convergem para
    o mesmo lugar.

    **O ajuste vive ao lado, nunca por cima.** ``Order.total_q`` e
    ``Order.snapshot`` são ``SEALED_FIELDS`` do Core: qualquer ``save()`` que os
    altere levanta ``ImmutabilityError``. O estado novo é gravado em
    ``order.data["adjustment"]``, e quem lê item ou total de pedido lê a
    composição das duas coisas por ``services.order_composition`` — uma leitura
    só, para cozinha, separação, Gestor, vias e B.I. não somarem cada um por
    conta própria e divergirem.

    **Nada de cancelar e recriar.** No iFood, cancelar localmente PEDE ao iFood
    que cancele o pedido do cliente (``STATUS_ACTION`` mapeia
    ``"cancelled" → "requestCancellation"``) — o oposto do que o cliente quis ao
    alterar, e irreversível do lado de lá.

    A releitura acontece FORA da transação: segurar o lock do pedido durante um
    ``GET`` no iFood é convite a prender a linha por segundos. Quando ela falha,
    o caminho não some — cai de volta no comportamento da Etapa 1 (grava o fato,
    avisa alto, dá ACK) em vez de deixar o evento em reentrega infinita, e quem a
    refaz é a Directive ``ifood.order_reread`` (:func:`reread_patched`).
    """
    if not order_id:
        logger.warning("ifood_events: ORDER_PATCHED %s sem orderId", event_id)
        return "failed"

    claim = _claim(event_id)
    if claim.replayed:
        return "deduped"
    if claim.in_progress:
        return "failed"

    from django.db import transaction
    from django.utils import timezone
    from shopman.orderman.models import Order

    from shopman.shop.services.order_helpers import is_test_order

    order = Order.objects.filter(
        channel_ref=ifood_ingest.IFOOD_CHANNEL_REF, external_ref=order_id,
    ).first()
    if order is None:
        # Pode chegar antes do PLACED, inclusive no mesmo lote. Sem ACK: a
        # reentrega aplica o registro depois de o pedido existir.
        logger.warning(
            "ifood_events: ORDER_PATCHED para pedido %s ainda inexistente; "
            "deixando sem ACK para reentrega", order_id,
        )
        webhook_idempotency.mark_failed(claim)
        return "failed"

    metadata = event.get("metadata") if isinstance(event.get("metadata"), dict) else {}
    fiscal_authorized = fiscal_service.note_valid(order)
    block = _patch_block_reason(order, fiscal_authorized=fiscal_authorized)

    payload = None
    if not block:
        try:
            payload = ifood_orders.map_order(ifood_orders.fetch_order(order_id))
        except Exception:
            logger.exception(
                "ifood_events: releitura do pedido %s falhou; ORDER_PATCHED %s fica "
                "registrado sem reconciliação", order_id, event_id,
            )
            block = "fetch_failed"

    try:
        with transaction.atomic():
            order = Order.objects.select_for_update().filter(
                channel_ref=ifood_ingest.IFOOD_CHANNEL_REF, external_ref=order_id,
            ).first()
            if order is None:
                webhook_idempotency.mark_failed(claim)
                return "failed"

            patches = list(((order.data or {}).get("ifood") or {}).get("patches") or [])
            if any(str(p.get("event_id")) == event_id for p in patches if isinstance(p, dict)):
                webhook_idempotency.mark_done(claim, response_body={"status": "already_recorded"})
                return "deduped"

            # A decisão de reconciliar foi tomada com o pedido SEM lock, porque
            # a releitura no iFood não pode segurar a linha. Entre as duas
            # leituras o pedido pode ter sido cancelado, ou a nota pode ter
            # saído — refazer a pergunta com o lock na mão é o que impede
            # reconciliar um pedido que deixou de aceitar reconciliação.
            fiscal_authorized = fiscal_service.note_valid(order)
            late_block = _patch_block_reason(order, fiscal_authorized=fiscal_authorized)
            if late_block:
                payload, block = None, late_block

            record = {
                "event_id": event_id,
                "change_type": str(metadata.get("changeType") or ""),
                "items": metadata.get("items") if isinstance(metadata.get("items"), list) else [],
                "old_total_q": _money_q(metadata.get("oldTotal")),
                "new_total_q": _money_q(metadata.get("newTotal")),
                "observed_at": timezone.now().isoformat(),
                "order_status": order.status,
                "local_total_q": order.total_q,
                "fiscal_authorized": fiscal_authorized,
            }
            outcome = None
            if payload is None:
                # Porta fechada (ou releitura falhada): o comportamento da Etapa 1
                # continua sendo a resposta certa — gravar, avisar e parar.
                record["reconciled"] = False
                record["reconciliation"] = f"blocked:{block}"
            else:
                outcome = _apply_patch(order, payload, event_id)
                record["reconciled"] = True
                record["reconciliation"] = outcome

            # Relido DEPOIS de ``_apply_patch``, que gravou o ajuste no mesmo
            # ``data`` — copiar antes apagaria o ajuste ao salvar aqui.
            data = dict(order.data or {})
            if payload is not None:
                record["previous_financials"] = _refresh_financials(data, payload, outcome)
                _settle_rereads(order, patches, outcome=outcome)
            patches.append(record)
            data["ifood"] = {**(data.get("ifood") or {}), "patches": patches}
            order.data = data
            order.save(update_fields=["data", "updated_at"])

            _alert_patched(
                order, record, outcome,
                fiscal_authorized=fiscal_authorized,
                block=block,
                suppressed=is_test_order(order),
            )
            if record["reconciliation"] == REREAD_PENDING:
                _enqueue_reread(order, event_id)
            webhook_idempotency.mark_done(
                claim,
                response_body={
                    "status": "reconciled" if outcome else "recorded",
                    "order_ref": order.ref,
                },
            )
    except Exception:
        logger.exception(
            "ifood_events: falha ao tratar ORDER_PATCHED do pedido %s (evento %s)", order_id, event_id,
        )
        webhook_idempotency.mark_failed(claim)
        return "error"
    return "ingested"


def _apply_patch(order, payload: dict, event_id: str) -> dict:
    """Grava o ajuste e traz estoque e cozinha para a lista nova.

    Chamada com o pedido travado, dentro da transação do chamador: se o estoque
    recusar no meio, nada fica meio feito e o evento segue sem ACK para o iFood
    reentregar. O caminho (ajuste + estoque + cozinha) é o MESMO da edição pelo
    balcão — ``order_edit.apply_final_items`` —, e aqui só mora o que é do iFood:
    a lista e o total vêm do pedido relido na plataforma.
    """
    from shopman.shop.services import order_edit

    items = ifood_ingest.normalize_items(
        payload["items"], channel_ref=order.channel_ref, merchant_id=payload.get("merchant_id", "")
    )
    subtotal_q = sum(int(item["line_total_q"]) for item in items)
    # Mesma régua da ingestão: o total que vale é o ``orderAmount`` do iFood
    # (subtotal + entrega + taxas − benefícios), porque é o que a plataforma
    # paga. Sem ele (simulação de dev), o subtotal das linhas.
    total_q = int((payload.get("totals") or {}).get("order_amount_q") or 0) or subtotal_q
    return order_edit.apply_final_items(
        order,
        items=items,
        total_q=total_q,
        source="ifood:ORDER_PATCHED",
        event_id=event_id,
        stock_reference=f"ifood_patch:{order.ref}",
    )


def _refresh_financials(data: dict, payload: dict, outcome: dict | None) -> dict:
    """Traz o dinheiro do pedido para o pedido RELIDO, e devolve o que havia.

    ``_apply_patch`` ajusta itens e total efetivo; os fatos financeiros do
    iFood gravados na ingestão (``ifood.totals``, ``ifood.payments``,
    ``ifood.benefits``) e o ``payment`` derivado deles ficavam com os valores
    de antes. É deles que a nota tira a base da casa
    (``fiscal_intermediary.seller_amounts``: subtotal, taxas, cupom de quem) e
    que o Gestor diz quanto falta receber (``payment.balance_due_q``): a nota
    saía com a base velha sobre os itens novos. Regrava os três com o estado
    final, pela mesma leitura da ingestão.

    O ``payment`` só é refeito enquanto nada foi recebido: com um tender já
    liquidado (o dinheiro da porta entrou), a cobrança é fato e não se reescreve.
    O que havia volta para o registro da alteração (``previous_financials``).
    """
    facts = dict(data.get("ifood") or {})
    previous = {
        "totals": facts.get("totals") or {},
        "payments": facts.get("payments") or {},
        "benefits": facts.get("benefits") or [],
        "payment_status": str((data.get("payment") or {}).get("status") or ""),
    }
    facts["totals"] = payload.get("totals") or {}
    facts["payments"] = payload.get("payments") or {}
    facts["benefits"] = payload.get("benefits") or []
    data["ifood"] = facts

    payment = dict(data.get("payment") or {})
    tenders = payment.get("tenders") or []
    settled = any(
        isinstance(t, dict) and str(t.get("status") or "pending").lower() != "pending" for t in tenders
    )
    if not settled:
        total_q = int((outcome or {}).get("total_q") or 0) or int(facts["totals"].get("order_amount_q") or 0)
        for key in ("collection", "tenders", "change_for_q"):
            payment.pop(key, None)
        payment["status"] = ifood_ingest.payment_status_from_payload(facts["payments"], total_q)
        payment.update(ifood_ingest._collection_on_delivery(
            payload, payload.get("delivery") or {}, str(data.get("fulfillment_type") or ""),
        ))
        data["payment"] = payment
    return previous


def _fiscal_authorized_explanation(order) -> str:
    """Qual dos dois caminhos vale para a nota já autorizada deste pedido.

    Até aqui esta frase dizia "fale com o contador", que é verdade e não ajuda:
    o operador do iFood tem minutos, não um telefonema. Os dois caminhos são de
    lei, e qual deles vale é uma conta de relógio que o sistema sabe fazer.

    ⚠️ Nenhum dos dois é executado sozinho. Cancelar e reemitir mexe em
    documento fiscal autorizado, e quem decide é gente — o que muda é que agora
    ela decide sabendo se ainda dá tempo.
    """
    decision = fiscal_service.cancellation_path(order)
    minutos = fiscal_service.cancellation_window_minutes()
    abertura = (
        "A NFC-e deste pedido já foi autorizada, então a loja NÃO acompanhou a alteração: "
        "corrigir a nota é decisão fiscal e o sistema não faz isso sozinho. "
    )
    if decision["path"] == fiscal_service.CANCEL_AND_REISSUE:
        # Arredonda, não trunca: cinco minutos depois da autorização restam
        # 24,99, e dizer "24" faz o operador achar que perdeu um minuto.
        restam = max(1, round(decision["minutes_left"]))
        sobra = "resta cerca de 1 minuto" if restam == 1 else f"restam cerca de {restam} minutos"
        return abertura + (
            f"AINDA DÁ TEMPO DE CANCELAR: o prazo é de {minutos} minutos depois da autorização "
            f"e {sobra}. Cancele a nota e emita de novo com os itens corretos."
        )
    if decision["path"] == fiscal_service.RETURN_NOTE:
        # Cancelar exige as DUAS condições do art. 35 — dentro do prazo e sem
        # saída da mercadoria. Dizer "o prazo passou" para um pedido que saiu
        # com a nota recém-autorizada mandaria o operador conferir o relógio
        # errado.
        porta = (
            "A MERCADORIA JÁ SAIU, e nota de venda entregue não se cancela"
            if decision["reason"] == "goods_dispatched"
            else f"O PRAZO DE CANCELAMENTO JÁ PASSOU (são {minutos} minutos depois da autorização)"
        )
        return abertura + (
            f"{porta}. O caminho agora é nota de DEVOLUÇÃO/estorno, ainda dentro deste "
            "mês. Fale com o contador."
        )
    return abertura + (
        "Não foi possível saber a que horas esta nota foi autorizada, então o prazo de "
        f"cancelamento ({minutos} minutos) não pôde ser medido. Confira a hora da autorização "
        "na nota: dentro do prazo, cancele e reemita; fora dele, é nota de devolução/estorno."
    )


_BLOCK_EXPLANATION = {
    "terminal": (
        "O pedido já está encerrado nesta loja, então a alteração NÃO foi aplicada: "
        "confira no portal do iFood o que ficou diferente."
    ),
    "fetch_failed": (
        "Não conseguimos reler o pedido no iFood para aplicar a alteração, então a loja segue "
        "com os itens originais. O sistema tenta de novo sozinho e avisa aqui. Até lá, "
        "prepare pelo que está no portal do iFood."
    ),
    "reread_exhausted": (
        "O sistema tentou de novo e não conseguiu reler o pedido no iFood: a loja segue com os "
        "itens originais. Prepare pelo que está no portal do iFood."
    ),
}


def _alert_patched(order, record: dict, outcome: dict | None, *, fiscal_authorized: bool,
                   block: str, suppressed: bool) -> None:
    """Diz ao operador o que mudou — e se a loja acompanhou ou não.

    O log sai SEMPRE, inclusive para pedido de teste: quem depura precisa ver o
    evento. O alerta na tela do operador é que é suprimido no pedido de teste —
    a supressão da #887 é sobre não fazer a padaria trabalhar por homologação, e
    um alerta vermelho no Gestor é trabalho.

    Duas mensagens diferentes, porque são dois fatos diferentes. Reconciliado, o
    aviso é ``warning`` e diz o que a loja JÁ fez (a cozinha recebeu, o estoque
    acompanhou) — o operador precisa conferir, não consertar. Bloqueado, é
    ``error`` e diz por que a loja não acompanhou, que é a Etapa 1 continuando a
    valer onde ela ainda é a resposta certa.
    """
    from shopman.shop.services import order_composition
    from shopman.shop.services.observability import ensure_operator_alert

    description = _describe_patch({
        "changeType": record["change_type"], "items": record["items"],
    })
    if outcome is not None and not order_composition.is_empty(outcome["diff"]):
        description = order_composition.describe(outcome["diff"])

    logger.warning(
        "ifood_events: pedido %s ALTERADO pelo cliente no iFood (%s). Total do iFood: %s → %s; "
        "total local: %s. NFC-e autorizada: %s. Reconciliado: %s%s",
        order.ref, description,
        _brl(record["old_total_q"]), _brl(record["new_total_q"]),
        _brl(record["local_total_q"]), "sim" if fiscal_authorized else "não",
        "sim" if outcome else "NÃO", f" ({block})" if block else "",
    )
    if suppressed:
        return

    if outcome is None:
        message = (
            f"O cliente alterou o pedido {order.ref} no iFood depois de confirmado: {description}. "
            f"O total no iFood foi de {_brl(record['old_total_q'])} para {_brl(record['new_total_q'])}; "
            f"o pedido nesta loja continua em {_brl(record['local_total_q'])} e com os itens originais. "
            + (
                _fiscal_authorized_explanation(order) if block == "fiscal_authorized"
                else _BLOCK_EXPLANATION.get(block, "Confira o pedido no portal do iFood antes de continuar.")
            )
        )
        ensure_operator_alert(
            type="ifood_order_patched",
            severity="error",
            message=message,
            order_ref=order.ref,
            dedupe_key=_patched_key(order, record["event_id"]),
        )
        return

    applied = []
    stock_outcome = outcome.get("stock") or {}
    kds_outcome = outcome.get("kds") or {}
    if stock_outcome.get("skipped") == "goods_left":
        applied.append(
            "o pedido já saiu, então o estoque NÃO foi ajustado: confira o que foi na sacola"
        )
    elif any(stock_outcome.get(key) for key in ("released", "returned", "held", "fulfilled")):
        applied.append("o estoque acompanhou")
    if kds_outcome.get("unfired") or kds_outcome.get("refired"):
        applied.append("a cozinha recebeu a comanda atualizada")
    if record.get("previous_financials") is not None:
        applied.append("o pagamento e os cupons foram relidos no iFood, e a nota sai pelos valores novos")
    if stock_outcome.get("gaps"):
        applied.append(
            "FALTOU estoque para o que foi acrescentado: veja o alerta de reserva ao lado"
        )
    tail = f" A loja acompanhou: {'; '.join(applied)}." if applied else ""

    ensure_operator_alert(
        type="ifood_order_patched",
        severity="warning",
        message=(
            f"O cliente alterou o pedido {order.ref} no iFood depois de confirmado: {description}. "
            f"O pedido nesta loja foi atualizado: de {_brl(outcome['previous_total_q'])} "
            f"para {_brl(outcome['total_q'])}." + tail
        ),
        order_ref=order.ref,
        dedupe_key=_patched_key(order, record["event_id"]),
    )


def _process_remote_progress(event_id: str, order_id: str, *, dispatch: bool) -> str:
    """Apply CFM/DSP only along a legal canonical transition.

    CFM authorizes acceptance; DSP records a handoff only after local readiness.
    Neither event manufactures intermediate preparation stages. Persist remote
    evidence before the transition so its callback cannot echo the same fact.
    """
    if not order_id:
        return "failed"
    claim = _claim(event_id)
    if claim.replayed:
        return "deduped"
    if claim.in_progress:
        return "failed"

    from django.db import transaction
    from shopman.orderman.models import Order

    from shopman.shop.services.order_helpers import get_fulfillment_type

    code = "DSP" if dispatch else "CFM"
    target = Order.Status.DISPATCHED if dispatch else Order.Status.ACCEPTED
    marker = "remote_dispatched" if dispatch else "remote_confirmed"
    try:
        with transaction.atomic():
            order = Order.objects.select_for_update().filter(
                channel_ref=ifood_ingest.IFOOD_CHANNEL_REF, external_ref=order_id,
            ).first()
            if order is None:
                webhook_idempotency.mark_failed(claim)
                return "failed"
            if dispatch and get_fulfillment_type(order) != "delivery":
                # Fato sem transição possível: pedido de retirada não "sai". Gravar
                # e dar ACK — deixar sem ACK só faz o iFood reentregar para sempre.
                logger.warning("ifood_events: DSP for non-delivery order %s; recorded, nothing to apply", order_id)
                _record_remote(order, marker, event_id)
                webhook_idempotency.mark_done(claim, response_body={"status": "recorded", "order_ref": order.ref})
                return "deduped"

            terminal = order.status in Order.TERMINAL_STATUSES
            already_applied = terminal or order.status in (
                {Order.Status.DISPATCHED, Order.Status.DELIVERED}
                if dispatch else {Order.Status.ACCEPTED, Order.Status.PREPARING, Order.Status.READY,
                                  Order.Status.DISPATCHED, Order.Status.DELIVERED}
            )
            expected = Order.Status.READY if dispatch else Order.Status.NEW
            # O fato é gravado ANTES de qualquer transição, para o aviso dela não
            # ecoar ao iFood o que veio dele.
            _record_remote(order, marker, event_id)
            # O iFood tem o aceite: o aviso de "não recebeu o aceite" perde o objeto.
            ifood_accept_sync.on_remote_confirmed(order)
            ready_here = order.status == expected or (dispatch and _collected_by_ifood_courier(order))
            if not already_applied and not ready_here:
                # ACK é "armazenei", não "apliquei" (doc do polling). O fato fica no
                # pedido e a reconciliação o aplica quando o estado local chegar lá
                # — antes, o evento ficava sem ACK e o iFood usava a fila de
                # reentrega como fila de espera nossa, o que o Firefly pune.
                logger.info(
                    "ifood_events: %s recorded for order %s (status %s); applies when the local order catches up",
                    code, order_id, order.status,
                )
                webhook_idempotency.mark_done(
                    claim, response_body={"status": "recorded_pending", "order_ref": order.ref},
                )
                return "ingested"
            if not already_applied:
                _reconcile_locked(order)
                order.refresh_from_db()
                if order.status != target:
                    raise ValueError(f"iFood {code} did not reach its local target status")
            webhook_idempotency.mark_done(
                claim, response_body={"status": "already_processed" if already_applied else target, "order_ref": order.ref},
            )
    except Exception:
        logger.exception("ifood_events: failed to reconcile %s for order %s (event %s)", code, order_id, event_id)
        webhook_idempotency.mark_failed(claim)
        return "error"
    return "deduped" if already_applied else "ingested"


#: Onde o motivo e a origem do cancelamento vêm no ``metadata`` do CAN. A
#: referência de eventos não fixa a chave; lemos as conhecidas e guardamos o
#: ``metadata`` cru (sem dado pessoal: é código, origem e texto do iFood).
_CAN_REASON_KEYS = ("CANCEL_REASON", "reason", "description", "cancellationReason", "message")
_CAN_ORIGIN_KEYS = ("CANCEL_ORIGIN", "origin", "cancellationOrigin", "CANCEL_USER")
_CAN_CODE_KEYS = ("CANCEL_CODE", "cancellationCode", "code")
_CAN_ORIGIN_COPY = {
    "CONSUMER": "o cliente",
    "CUSTOMER": "o cliente",
    "IFOOD": "o iFood",
    "RESTAURANT": "a loja",
    "MERCHANT": "a loja",
    "LOGISTIC": "a logística do iFood",
    "LOGISTICS": "a logística do iFood",
}
#: O iFood cancelou um pedido que aqui já está pronto ou saiu: a transição não
#: existe no fluxo local, então o pedido segue ativo no Gestor. Sem aviso, a
#: equipe entregaria um pedido cancelado.
CANCELLED_NOT_APPLIED_ALERT = "ifood_cancelled_not_applied"


def _first_text(metadata: dict, keys: tuple[str, ...]) -> str:
    for key in keys:
        value = metadata.get(key)
        if isinstance(value, (str, int)) and str(value).strip():
            return str(value).strip()[:300]
    return ""


def cancellation_facts(metadata) -> dict:
    """``{origin, code, reason, metadata}`` do CAN, como o iFood mandou."""
    metadata = metadata if isinstance(metadata, dict) else {}
    return {
        "origin": _first_text(metadata, _CAN_ORIGIN_KEYS).upper(),
        "code": _first_text(metadata, _CAN_CODE_KEYS),
        "reason": _first_text(metadata, _CAN_REASON_KEYS),
        "metadata": dict(metadata),
    }


def cancellation_reason_copy(facts: dict) -> str:
    """A frase do motivo, para o card e para o histórico do pedido."""
    who = _CAN_ORIGIN_COPY.get(facts.get("origin") or "", "")
    reason = str(facts.get("reason") or "").rstrip(".")
    if who and reason:
        return f"Cancelado no iFood por {who}: {reason}"
    if who:
        return f"Cancelado no iFood por {who}"
    if reason:
        return f"Cancelado pelo iFood: {reason}"
    return "Cancelamento confirmado pelo iFood"


def _alert_cancelled_not_applied(order, facts: dict) -> None:
    from shopman.shop.services.observability import create_operator_alert

    display = str(((order.data or {}).get("ifood") or {}).get("display_id") or "").strip()
    name = f"{order.ref} (iFood #{display})" if display else order.ref
    create_operator_alert(
        type=CANCELLED_NOT_APPLIED_ALERT,
        severity="critical",
        message=(
            f"O iFood cancelou o pedido {name}, mas aqui ele já está "
            f"{order.get_status_display().lower()} e não pôde ser cancelado sozinho. "
            f"{cancellation_reason_copy(facts)}. Não entregue: confira no Portal do iFood e encerre o pedido aqui."
        ),
        order_ref=order.ref,
        dedupe_key=f"{CANCELLED_NOT_APPLIED_ALERT}:{order.ref}",
        debounce_minutes=24 * 60,
    )


def _notify_cancelled(order, facts: dict, *, applied: bool) -> None:
    """Aviso pessoal crítico de que o iFood cancelou (DEV-2026-1154, #5100).

    Falha do aviso não desfaz nem segura o cancelamento: o evento segue tratado e
    a falha fica no log, como a dos avisos de aceite no ``lifecycle``.
    """
    try:
        from shopman.shop.services import order_acceptance_alerts

        order_acceptance_alerts.notify_marketplace_cancellation(
            order, reason=str(facts.get("reason") or ""), applied=applied,
        )
    except Exception:
        logger.exception("ifood_events: aviso de cancelamento não criado para o pedido %s", order.ref)


def _record_cancellation_facts(order, facts: dict, event_id: str) -> None:
    from django.db import transaction
    from django.utils import timezone

    # Relê sob a trava: o pedido foi lido antes, e gravar o JSON daquela leitura
    # apagaria o que entrou depois (uma negociação que o HSD acabou de gravar).
    with transaction.atomic():
        locked = type(order).objects.select_for_update().get(pk=order.pk)
        data = dict(locked.data or {})
        remote = dict(data.get("ifood") or {})
        if not remote.get("remote_cancelled"):
            remote["remote_cancelled"] = {
                "event_id": event_id, "observed_at": timezone.now().isoformat(),
                "origin": facts.get("origin", ""), "code": facts.get("code", ""), "reason": facts.get("reason", ""),
                "metadata": facts.get("metadata") or {},
            }
            data["ifood"] = remote
            locked.data = data
            locked.save(update_fields=["data", "updated_at"])
        order.data = locked.data
        order.updated_at = locked.updated_at


def _process_cancellation(event_id: str, order_id: str, metadata=None) -> str:
    """Reflect an iFood-originated cancellation into our Order.

    Mesma disciplina do PLACED: claim por event id (idempotente), ack só
    quando tratado, sem ack em falha (o iFood reentrega). Usa o serviço
    canônico de cancelamento (grava cancellation_reason/cancelled_by antes
    da transição) com a marca ifood_cancelled para o ifood_status não
    responder requestCancellation de volta para quem já cancelou.
    """
    if not order_id:
        logger.warning("ifood_events: CAN event %s without orderId", event_id)
        return "failed"

    claim = _claim(event_id)
    if claim.replayed:
        return "deduped"
    if claim.in_progress:
        return "failed"

    from shopman.orderman.models import Order

    order = Order.objects.filter(
        channel_ref=ifood_ingest.IFOOD_CHANNEL_REF,
        external_ref=order_id,
    ).first()
    if order is None:
        # CAN can arrive before PLACED, including earlier in the same batch.
        # Release the claim and leave CAN unacknowledged so redelivery applies
        # the cancellation after the order has been materialized.
        webhook_idempotency.mark_failed(claim)
        return "failed"
    facts = cancellation_facts(metadata)
    # O pedido cancelado não tem mais o que negociar, e o iFood nem sempre manda o
    # HSS junto do CAN: a negociação aberta fecha aqui (DEV-2026-1171).
    from shopman.shop.services import ifood_handshake

    if order.status == "cancelled":
        _record_cancellation_facts(order, facts, event_id)
        ifood_handshake.close_for_cancelled_order(order, event_id=event_id)
        # Legacy versions cancelled locally before sending requestCancellation.
        # CAN still confirms remote ownership, so queued legacy callbacks must
        # be suppressed even when no further local transition is needed.
        if not (order.data or {}).get("ifood_cancelled"):
            order.data = {**(order.data or {}), "ifood_cancelled": True}
            order.save(update_fields=["data", "updated_at"])
        webhook_idempotency.mark_done(claim, response_body={"status": "already_cancelled"})
        return "deduped"

    try:
        from shopman.shop.services import cancellation, ifood_cancellation

        # Quem pediu o cancelamento por aqui já sabe: o aviso é para o que vem de fora.
        requested_here = ifood_cancellation.is_pending(order)
        _record_cancellation_facts(order, facts, event_id)
        ifood_handshake.close_for_cancelled_order(order, event_id=event_id)
        cancelled = cancellation.cancel(
            order,
            reason=cancellation_reason_copy(facts),
            actor="system:ifood",
            extra_data={"ifood_cancelled": True},
        )
        if not cancelled and order.status not in Order.TERMINAL_STATUSES:
            logger.warning(
                "ifood_events: CAN cannot reconcile active order %s (status %s); "
                "leaving unacknowledged for operational review", order_id, order.status,
            )
            _alert_cancelled_not_applied(order, facts)
            _notify_cancelled(order, facts, applied=False)
            webhook_idempotency.mark_failed(claim)
            return "failed"
        if cancelled and not requested_here:
            _notify_cancelled(order, facts, applied=True)
        elif not cancelled and not requested_here:
            # Já encerrado aqui (concluído, devolvido): nada a cancelar, mas o fato avisa.
            _notify_cancelled(order, facts, applied=False)
        outcome = "ingested" if cancelled else "deduped"
    except Exception:
        logger.exception("ifood_events: failed to cancel order %s (event %s)", order_id, event_id)
        webhook_idempotency.mark_failed(claim)
        return "error"

    webhook_idempotency.mark_done(claim, response_body={"status": "cancelled", "order_ref": order.ref})
    return outcome


def _process_cancellation_refused(event: dict, event_id: str, order_id: str) -> str:
    """O iFood recusou o cancelamento pedido pela loja: destrava e avisa.

    O pedido volta a ser operável no estado em que estava (ele não mudou
    enquanto esperava), o motivo do iFood fica gravado no pedido e vai no aviso
    ao operador, com as duas saídas: seguir com o pedido ou tentar cancelar de
    novo. Fatos do iFood que esperavam a decisão (um CFM, por exemplo) são
    aplicados em seguida pela reconciliação de sempre.

    Sem pedido de cancelamento pendente (já resolvido, ou o CAN chegou antes),
    o evento é só registrado: nada a destravar.
    """
    if not order_id:
        logger.warning("ifood_events: CANCELLATION_REQUEST_FAILED %s without orderId", event_id)
        return "failed"
    claim = _claim(event_id)
    if claim.replayed:
        return "deduped"
    if claim.in_progress:
        return "failed"

    from django.db import transaction
    from shopman.orderman.models import Order

    from shopman.shop.services import ifood_cancellation

    metadata = event.get("metadata") if isinstance(event.get("metadata"), dict) else {}
    reason = ifood_cancellation.refusal_reason(metadata)
    try:
        with transaction.atomic():
            order = Order.objects.select_for_update().filter(
                channel_ref=ifood_ingest.IFOOD_CHANNEL_REF, external_ref=order_id,
            ).first()
            if order is None:
                webhook_idempotency.mark_failed(claim)
                return "failed"
            refused = ifood_cancellation.refuse_locked(
                order, reason=reason, event_id=event_id, metadata=metadata,
            )
            webhook_idempotency.mark_done(
                claim, response_body={"status": "refused" if refused else "nothing_pending", "order_ref": order.ref},
            )
    except Exception:
        logger.exception("ifood_events: failed to record cancellation refusal for order %s (event %s)", order_id, event_id)
        webhook_idempotency.mark_failed(claim)
        return "error"
    if not refused:
        logger.info("ifood_events: CANCELLATION_REQUEST_FAILED for order %s with nothing pending", order_id)
        return "deduped"
    reconcile_remote(order)
    return "ingested"


def _process_conclusion(event_id: str, order_id: str) -> str:
    """Close an order through its canonical handoff flow, without inventing work.

    CON can precede PLACED or the operator's dispatch. Keep it retryable until
    the local order can conclude legally; never manufacture preparation or
    dispatch transitions (and their outbound iFood callbacks).
    """
    if not order_id:
        return "failed"

    claim = _claim(event_id)
    if claim.replayed:
        return "deduped"
    if claim.in_progress:
        return "failed"

    from django.db import transaction
    from shopman.orderman.models import Order

    from shopman.shop.services import operator_orders

    try:
        with transaction.atomic():
            order = Order.objects.select_for_update().filter(
                channel_ref=ifood_ingest.IFOOD_CHANNEL_REF, external_ref=order_id,
            ).first()
            if order is None:
                webhook_idempotency.mark_failed(claim)
                return "failed"
            _record_remote(order, "remote_concluded", event_id)
            if order.status in Order.TERMINAL_STATUSES:
                # A later CON must not reopen a cancellation or a return.
                webhook_idempotency.mark_done(claim, response_body={"status": "already_terminal"})
                return "deduped"

            if not conclusion_allowed(order) and not concluded_there_closes_here(order):
                # O iFood já encerrou, mas aqui o pedido ainda não chegou à entrega
                # (entrega própria parada em preparo, retirada ainda não pronta).
                # A regra de NÃO pular a custódia do entregador continua de pé; o
                # que muda é o ACK: o fato fica gravado, o card avisa que o iFood
                # concluiu, e a reconciliação fecha quando o pedido chegar lá.
                logger.info(
                    "ifood_events: CON recorded for order %s (status %s); concludes when the local handoff happens",
                    order_id, order.status,
                )
                webhook_idempotency.mark_done(
                    claim, response_body={"status": "recorded_pending", "order_ref": order.ref},
                )
                return "ingested"
            _reconcile_locked(order)
            order.refresh_from_db()
            if operator_orders.waits_for_courier(order):
                # Entregue, com troco ou maquininha da casa por voltar: o fato fica
                # gravado e "Entregador voltou" conclui.
                webhook_idempotency.mark_done(claim, response_body={"status": "recorded_pending", "order_ref": order.ref})
                return "ingested"
            if order.status != Order.Status.COMPLETED:
                raise ValueError("iFood conclusion did not complete the local order")
            webhook_idempotency.mark_done(claim, response_body={"status": "concluded", "order_ref": order.ref})
    except Exception:
        logger.exception("ifood_events: failed to conclude order %s (event %s)", order_id, event_id)
        webhook_idempotency.mark_failed(claim)
        return "error"
    return "ingested"


# ── Fatos do iFood × estado local ──────────────────────────────────────────────
# Um evento de status do iFood (CFM, DSP, CON) é FATO sobre o pedido lá. Ele é
# gravado em ``order.data["ifood"]`` e recebe ACK na mesma transação — a doc do
# polling pede ACK "após armazenar", não após aplicar. A aplicação local segue as
# regras de sempre (nunca inventa preparo nem saída, nunca pula a custódia do
# entregador) e acontece em dois momentos: quando o fato chega, se o pedido já
# está no ponto certo, e depois de cada transição local, pelo ``order_changed``.
_RECONCILING = threading.local()


def _record_remote(order, marker: str, event_id: str) -> None:
    """Grava o fato do iFood no pedido, uma vez só (o primeiro evento é a prova)."""
    from django.utils import timezone

    data = dict(order.data or {})
    facts = dict(data.get("ifood") or {})
    if facts.get(marker):
        return
    facts[marker] = {"event_id": event_id, "observed_at": timezone.now().isoformat()}
    data["ifood"] = facts
    order.data = data
    order.save(update_fields=["data", "updated_at"])


def _collected_by_ifood_courier(order) -> bool:
    """A coleta do entregador do iFood (DSP) prova que a sacola saiu da casa.

    Decisão do dono (12/11/2026, pedido 3417): com entregador do iFood, quem
    determina o andamento depois do aceite é o iFood. O entregador coletou às
    17:52 e o pedido seguiu "Em preparo" aqui, pedindo um "Pronto" que não
    mudava mais nada. Com o pedido EM PREPARO (a cozinha já trabalhava nele), o
    DSP leva a Pronto e a Saiu pelo sistema, e os tickets abertos do KDS fecham
    junto. Antes do preparo (novo, aceito) nada é inventado: o fato espera.
    """
    from shopman.orderman.models import Order

    from shopman.shop.services.order_helpers import get_fulfillment_type

    facts = (order.data or {}).get("ifood") or {}
    return (
        order.status == Order.Status.PREPARING
        and get_fulfillment_type(order) == "delivery"
        and str(facts.get("delivered_by") or "").upper() == "IFOOD"
    )


def conclusion_allowed(order) -> bool:
    """Onde o CON pode fechar o pedido: depois da entrega, ou na retirada pronta."""
    from shopman.orderman.models import Order

    from shopman.shop.services.order_helpers import get_fulfillment_type

    fulfillment_type = get_fulfillment_type(order)
    if fulfillment_type == "delivery":
        return order.status in (Order.Status.DISPATCHED, Order.Status.DELIVERED)
    return fulfillment_type == "pickup" and order.status == Order.Status.READY


def concluded_there_closes_here(order) -> bool:
    """Com o CON gravado, o pedido pode andar até concluir mesmo sem a entrega local?

    Sim quando o andamento depois do aceite é do iFood: pedido de TESTE (inerte,
    ninguém daqui vai entregá-lo; medido em 19/11/2026, oito pedidos de teste de
    07 e 09/11 seguiam "Aceito" doze dias depois de concluídos lá) e entrega com
    entregador do iFood (decisão do dono, 12/11/2026, pedido 3417). Com
    entregador da casa ou retirada no balcão, não: a custódia da sacola é daqui,
    e o CON espera a entrega ou a retirada acontecerem.
    """
    from shopman.orderman.models import Order

    from shopman.shop.services.order_helpers import get_fulfillment_type, is_test_order

    if order.status not in (Order.Status.ACCEPTED, Order.Status.PREPARING, Order.Status.READY):
        return False
    if is_test_order(order):
        return True
    facts = (order.data or {}).get("ifood") or {}
    return get_fulfillment_type(order) == "delivery" and str(facts.get("delivered_by") or "").upper() == "IFOOD"


def _reconcile_locked(order) -> None:
    """Aplica, pelo caminho legal, o que os fatos do iFood já autorizam.

    Chamada com o pedido travado (``select_for_update``). Cada passo é uma das
    transições que o processamento dos eventos sempre fez; o laço só encadeia
    quando um fato destrava o seguinte (DSP leva a "saiu", e aí o CON conclui).

    Toda entrada passa pela trava de reentrada, não só a do ``order_changed``.
    O CON e o CFM/DSP chamam aqui direto: sem a trava, a transição de um passo
    disparava outra reconciliação, que levava o pedido até Concluído por baixo
    do passo em curso, e o passo voltava a gravar "em preparo" num pedido já
    concluído. A transação inteira caía, o CON ficava sem ACK e se perdia: os
    pedidos reais 2013 e 6358 (05/12/2026) e 4067 (11/12/2026), aceitos com
    ticket na Cozinha, seguiram "Aceito" aqui depois de entregues pelo iFood.
    """
    previous = getattr(_RECONCILING, "active", False)
    _RECONCILING.active = True
    try:
        _walk_locked(order)
    finally:
        _RECONCILING.active = previous


def _walk_locked(order) -> None:
    from django.utils import timezone
    from shopman.orderman.models import Order

    from shopman.shop.services import ifood_cancellation, operator_orders
    from shopman.shop.services.order_helpers import get_fulfillment_type

    for _ in range(6):
        if order.status in Order.TERMINAL_STATUSES:
            return
        facts = (order.data or {}).get("ifood") or {}
        concluded = conclusion_fact(facts)
        if concluded and conclusion_allowed(order):
            if ifood_cancellation.is_pending(order):
                # CON confirma a entrega, não o cancelamento. Guarda o pedido
                # original para auditoria e aposenta a trava operacional dele na
                # mesma transação da conclusão.
                data = dict(order.data or {})
                request = dict(data[ifood_cancellation.KEY])
                request.update(
                    state="superseded", resolution="order_concluded",
                    resolved_at=timezone.now().isoformat(), retryable=False,
                )
                data[ifood_cancellation.KEY] = request
                order.data = data
                order.save(update_fields=["data", "updated_at"])
            if get_fulfillment_type(order) == "delivery" and order.status == Order.Status.DISPATCHED:
                operator_orders.confirm_received(order, actor=f"system:ifood:{concluded}")
                order.refresh_from_db()
            if order.status != Order.Status.COMPLETED and not operator_orders.waits_for_courier(order):
                operator_orders.advance_order(order, actor=f"system:ifood:{concluded}")
                order.refresh_from_db()
            return
        if concluded and concluded_there_closes_here(order):
            # O iFood encerrou e quem manda no andamento é ele: o pedido anda
            # pelos passos de sempre até onde o CON conclui (acima). A saída é
            # fato de fora (``partner_collects``): não lança troco nem reserva
            # maquininha, e nenhum aviso ecoa ao iFood (``remote_status_observed``).
            operator_orders.advance_order(order, actor=f"system:ifood:{concluded}", partner_collects=True)
            order.refresh_from_db()
            continue
        if facts.get("remote_dispatched") and _collected_by_ifood_courier(order):
            # Pronto pelo sistema: ``advance_order`` fecha os tickets abertos do
            # KDS, e o aviso ao iFood não ecoa (``remote_status_observed``).
            operator_orders.advance_order(order, actor="system:ifood:DSP")
            order.refresh_from_db()
            continue
        if (facts.get("remote_dispatched") and order.status == Order.Status.READY
                and get_fulfillment_type(order) == "delivery"):
            operator_orders.advance_order(order, actor="system:ifood:DSP")
            order.refresh_from_db()
            continue
        if facts.get("remote_confirmed") and order.status == Order.Status.NEW:
            operator_orders.confirm_order(order, actor="system:ifood:CFM")
            order.refresh_from_db()
            continue
        return


def reconcile_remote(order) -> None:
    """Depois de uma transição local, aplica o que o iFood já tinha dito.

    Ex.: o entregador do iFood retirou antes de a cozinha marcar "Pronto" (DSP
    gravado com o pedido em preparo); quando a cozinha marca, o pedido sai e, se
    o CON também já chegou, conclui — sem nenhum aviso ecoar ao iFood.
    """
    if getattr(order, "channel_ref", "") != ifood_ingest.IFOOD_CHANNEL_REF:
        return
    facts = (order.data or {}).get("ifood") or {}
    if not (any(facts.get(m) for m in ("remote_confirmed", "remote_dispatched")) or conclusion_fact(facts)):
        return
    if getattr(_RECONCILING, "active", False):
        return  # as transições da própria reconciliação disparam order_changed

    from django.db import transaction
    from shopman.orderman.models import Order

    try:
        with transaction.atomic():
            locked = Order.objects.select_for_update().filter(pk=order.pk).first()
            if locked is not None:
                _reconcile_locked(locked)
    except Exception:
        # A transição do operador já aconteceu e não pode ser desfeita por isto;
        # o fato continua gravado e a próxima transição tenta de novo.
        logger.exception("ifood_events: reconcile failed for order %s", getattr(order, "ref", "?"))


def run_once() -> dict:
    """Poll once and process. Used by the management command / cron tick."""
    return process_events(poll())


__all__ = ["acknowledge", "concluded_there_closes_here", "conclusion_allowed", "poll", "polling_configured", "process_events", "run_once"]


def _process_handshake(event: dict, *, settlement: bool) -> str:
    from django.db import transaction
    from shopman.orderman.models import Order

    from shopman.shop.services import ifood_handshake

    if not event.get("orderId"):
        return "failed"
    claim = _claim(event["id"])
    if claim.replayed:
        return "deduped"
    if claim.in_progress:
        return "failed"
    try:
        with transaction.atomic():
            order = Order.objects.select_for_update().get(channel_ref="ifood", external_ref=event["orderId"])
            changed = ifood_handshake.persist_event(order, event, settlement=settlement)
            webhook_idempotency.mark_done(claim, response_body={"status": "persisted", "order_ref": order.ref})
        return "ingested" if changed else "deduped"
    except Exception:
        logger.exception("ifood_events: handshake persistence failed for event %s", event["id"])
        webhook_idempotency.mark_failed(claim)
        return "error"
