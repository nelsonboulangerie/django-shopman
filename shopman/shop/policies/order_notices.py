"""A chave "Avisos do meu pedido", separada de "Novidades" (dono, 29/12/2026).

"Novidades" é o consentimento por canal (``CommunicationConsent``). Esta mora em
``CustomerPreference``, uma linha por canal. Quem nunca mexeu nela segue como estava
quando a chave era uma só: canal recusado continua recusado.
"""

from __future__ import annotations

from shopman.shop.projections import customer_context

#: Categoria da preferência: chave = canal, valor = ligado ou desligado.
ORDER_NOTICES_CATEGORY = "order_notices"


def blocked_order_notice_channels(customer_ref: str, channels: tuple[str, ...]) -> frozenset[str]:
    """Os canais em que a pessoa não quer os avisos do próprio pedido."""
    from shopman.guestman import PreferenceService

    chosen = {pref.key: pref.value for pref in PreferenceService.get_preferences(customer_ref, ORDER_NOTICES_CATEGORY)}
    revoked = customer_context.revoked_notification_channels(customer_ref, channels)
    return frozenset(
        channel for channel in channels if (chosen[channel] is not True if channel in chosen else channel in revoked)
    )


def product_notice_blocked(*, customer_ref: str, phone: str) -> bool:
    """O aviso que a pessoa pediu num produto só para com o WhatsApp desligado nas duas chaves.

    "Novidades" desligada não o cala: a Privacidade promete assim, porque o pedido foi dela.
    Falha de leitura levanta: dizer "você desligou" sem saber seria inventar.
    """
    if not customer_ref:
        from shopman.guestman.services import customer as customers

        owner = customers.get_by_phone(phone)
        customer_ref = owner.ref if owner else ""
    if not customer_ref:
        return False
    whatsapp = ("whatsapp",)
    return bool(
        customer_context.revoked_notification_channels(customer_ref, whatsapp)
        and blocked_order_notice_channels(customer_ref, whatsapp)
    )


def set_order_notices(customer_ref: str, channel: str, *, enabled: bool, source: str = "storefront_settings") -> None:
    """Liga ou desliga os avisos do pedido num canal. Não mexe em "Novidades"."""
    from shopman.guestman import PreferenceService

    PreferenceService.set_preference(customer_ref, ORDER_NOTICES_CATEGORY, channel, value=enabled, source=source)


def keep_order_notices(customer_ref: str, channels: tuple[str, ...]) -> None:
    """Antes de "Novidades" mudar, grava como estão os avisos do pedido: uma chave não mexe na outra."""
    blocked = blocked_order_notice_channels(customer_ref, channels)
    chosen = customer_context.active_preference_keys(customer_ref, ORDER_NOTICES_CATEGORY)
    for channel in channels:
        if channel not in chosen:
            set_order_notices(customer_ref, channel, enabled=channel not in blocked, source="kept_as_it_was")
