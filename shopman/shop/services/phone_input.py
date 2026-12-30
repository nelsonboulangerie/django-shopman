"""O telefone que a pessoa digitou, com o DDD da loja quando ela não o escreve."""
from __future__ import annotations

import logging

from shopman.utils.phone import normalize_user_phone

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
        logger.warning("phone_input.default_ddd_failed", exc_info=True)
        return _DEFAULT_DDD_FALLBACK


def normalize_phone_input(
    phone_raw: str,
    *,
    international: bool = False,
) -> str:
    """Normalize phone to E.164, with default DDD fallback for 8–9 digit inputs."""
    if not phone_raw:
        return ""
    try:
        phone = normalize_user_phone(phone_raw)
        if not phone and not international:
            digits = "".join(c for c in phone_raw if c.isdigit())
            if 8 <= len(digits) <= 9:
                phone = normalize_user_phone(f"{get_default_ddd()}{digits}")
        return phone or ""
    except (ValueError, TypeError):
        logger.exception("phone_normalization_failed")
        return ""
