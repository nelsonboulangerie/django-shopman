"""A nova tentativa de achar o contato no ManyChat (``manychat.contact_retry``).

A regra e o limite moram em :mod:`shopman.shop.services.manychat_retry`.
"""

from __future__ import annotations

from shopman.orderman.models import Directive

from shopman.shop.directives import MANYCHAT_CONTACT_RETRY


class ManychatContactRetryHandler:
    """Topic: ``manychat.contact_retry``."""

    topic = MANYCHAT_CONTACT_RETRY

    def handle(self, *, message: Directive, ctx: dict) -> None:
        from shopman.shop.services import manychat_retry

        manychat_retry.retry(str(message.payload.get("customer_ref") or ""))
