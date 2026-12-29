"""
Notification dispatch — registry + send.

Adapters are function-style modules in shopman.adapters.notification_*.
Each adapter exposes:
    send(recipient, template, context, **config) -> bool | dict | NotificationResult
    is_available(recipient, **config) -> bool

The registry maps backend names to adapter modules. Registration happens in
setup.py at startup. Callers use notify() to dispatch.
"""

from __future__ import annotations

import logging
from types import ModuleType
from typing import Any

from django.conf import settings

logger = logging.getLogger(__name__)

from shopman.shop.protocols import NotificationResult

# Registry: backend name → adapter module (with a `send` function)
_adapters: dict[str, ModuleType] = {}


def register_backend(name: str, adapter: ModuleType) -> None:
    """Register a notification adapter module under `name`."""
    _adapters[name] = adapter
    logger.debug("Notification backend registered: %s", name)


def get_backend(name: str | None = None) -> ModuleType | None:
    """Resolve o adapter pelo nome.

    Sem nome, só o dev local (``DEBUG``) cai no console. Fora dele não existe
    "backend padrão": o console devolve sucesso para tudo, e um chamador que
    esqueceu de nomear o canal transformava cada aviso em sucesso falso (ou, sem
    o console registrado, num ``warning`` que ninguém lia). Agora é ``None`` com
    ``logger.error``: o envio falha, e falha alto (fallbacks perigosos, item 14).
    """
    if name is None:
        if getattr(settings, "DEBUG", False):
            return _adapters.get("console")
        logger.error(
            "notifications.get_backend: envio sem backend nomeado fora de DEBUG; nada será entregue",
            stack_info=True,
        )
        return None
    return _adapters.get(name)


def notify(
    *,
    event: str,
    recipient: str,
    context: dict[str, Any],
    backend: str | None = None,
) -> NotificationResult:
    """Dispatch a notification through the named adapter.

    Args:
        event: Template/event name (e.g. "order_accepted").
        recipient: Recipient identifier (phone, email, subscriber_id).
        context: Template variables passed to the adapter.
        backend: Backend name ("console", "email", "manychat", "sms").

    Returns:
        NotificationResult with success/error fields.
    """
    adapter = get_backend(backend)

    if not adapter:
        if backend is None:
            return NotificationResult(success=False, error="Backend not named")
        backend_name = backend
        logger.warning("Notification backend not found: %s", backend_name)
        return NotificationResult(success=False, error=f"Backend not found: {backend_name}")

    try:
        raw_result = adapter.send(recipient=recipient, template=event, context=context)
        result = _normalize_result(raw_result, backend=backend or "default")
        if result.success:
            # Nunca logar o destinatário nem fabricar um message_id a partir dele.
            # Bool confirma apenas aceite; prova do provider só existe quando o
            # próprio adapter devolve um identificador.
            logger.info("Notification accepted: event=%s backend=%s", event, backend or "default")
        else:
            logger.warning("Notification not accepted: event=%s backend=%s unknown=%s", event, backend, result.outcome_unknown)
        return result
    except Exception as exc:
        # Tipo + fronteira dão diagnóstico sem serializar a exceção: mensagens
        # de SDKs podem conter recipient, contexto, token ou payload.
        logger.warning(
            "Notification acceptance unknown: event=%s backend=%s exception_type=%s",
            event,
            backend,
            type(exc).__name__,
        )
        error = (
            "acceptance_unconfirmed"
            if str(exc) == "acceptance_unconfirmed"
            else "notification_adapter_error"
        )
        return NotificationResult(success=False, error=error, outcome_unknown=True)



def _normalize_result(raw_result: Any, *, backend: str) -> NotificationResult:
    """Normalize legacy bool and richer provider results without inventing proof."""
    if isinstance(raw_result, NotificationResult):
        return raw_result
    if isinstance(raw_result, bool):
        if raw_result:
            return NotificationResult(success=True)
        return NotificationResult(success=False, error=f"Adapter {backend} returned False")
    if isinstance(raw_result, dict):
        success = raw_result.get("success") is True
        message_id = str(raw_result.get("message_id") or "").strip() or None
        error = str(raw_result.get("error") or "").strip() or None
        if success:
            return NotificationResult(success=True, message_id=message_id, sent=raw_result.get("sent"))
        retry_after = raw_result.get("retry_after_seconds")
        return NotificationResult(
            success=False,
            error=error or f"Adapter {backend} returned an unsuccessful result",
            outcome_unknown=raw_result.get("outcome_unknown") is True,
            retry_after_seconds=(
                retry_after if isinstance(retry_after, int) and not isinstance(retry_after, bool) and retry_after > 0 else None
            ),
        )
    return NotificationResult(
        success=False,
        error=f"Adapter {backend} returned an invalid result",
    )
