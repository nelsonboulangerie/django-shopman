"""Refaz a releitura do pedido que o cliente alterou no iFood (``ifood.order_reread``)."""

from __future__ import annotations

from shopman.orderman.exceptions import DirectiveTransientError

from shopman.shop.directives import IFOOD_ORDER_REREAD
from shopman.shop.services import ifood_events, ifood_orders


class IFoodOrderRereadHandler:
    topic = IFOOD_ORDER_REREAD
    # Pouco mais de 18 minutos: cobre a queda curta do iFood enquanto o pedido ainda está na casa.
    retry_delays_seconds = (30, 60, 120, 300, 600)

    def handle(self, *, message, ctx) -> None:
        try:
            settled = ifood_events.reread_patched(message.payload["order_ref"])
        except ifood_orders.IFoodOrderFetchError as exc:
            raise DirectiveTransientError(str(exc)) from exc
        if not settled:
            raise DirectiveTransientError("O pedido mudou de novo durante a releitura.")

    def on_terminal_failure(self, *, message) -> None:
        ifood_events.reread_exhausted(message.payload["order_ref"], message.payload["event_id"])


__all__ = ["IFoodOrderRereadHandler"]
