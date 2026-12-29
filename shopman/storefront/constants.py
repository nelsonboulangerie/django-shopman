from __future__ import annotations

import logging

from django.conf import settings
from shopman.stockman.services.availability import availability_for_sku  # noqa: F401

logger = logging.getLogger(__name__)

_DEFAULT_DDD_FALLBACK = "43"


def get_default_ddd() -> str:
    """Get default DDD from Shop, with fallback."""
    try:
        from shopman.shop.models import Shop

        shop = Shop.load()
        return shop.default_ddd if shop else _DEFAULT_DDD_FALLBACK
    except Exception:
        # Telefone sem DDD ganha o DDD padrão do código, não o da loja.
        logger.warning("storefront.default_ddd_failed", exc_info=True)
        return _DEFAULT_DDD_FALLBACK


# Check if auth is available for inline auth
try:
    from django.apps import apps as _apps

    _apps.get_app_config("doorman")
    HAS_AUTH = True
except LookupError:
    HAS_AUTH = False


HAS_STOCKMAN = True

# Trava de digitação, não regra de venda: quanto cabe em cada dia é o plano, o lote ou o
# limite do item (``shop.services.stock``), e a recusa vem de lá com o número certo.
MAX_CART_LINE_QTY = 999


# Override via SHOPMAN_STOREFRONT_CHANNEL_REF in your Django settings.
STOREFRONT_CHANNEL_REF: str = settings.SHOPMAN_STOREFRONT_CHANNEL_REF

# Override via SHOPMAN_POS_CHANNEL_REF in your Django settings.
POS_CHANNEL_REF: str = settings.SHOPMAN_POS_CHANNEL_REF
