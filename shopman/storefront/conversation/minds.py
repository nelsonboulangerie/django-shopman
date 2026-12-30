"""As IAs da conversa, sobre a conexão que a loja escolheu no Admin (``shop/ai.py``)."""

from __future__ import annotations

from shopman.shop.conversational.kernel.wire import Think


class NotReady(Exception):
    """Falta o que a conversa exige para atender: ela não atende pela metade."""


def think(purpose: str, meter) -> Think:
    raise NotReady(f"sem IA ligada para {purpose}")
