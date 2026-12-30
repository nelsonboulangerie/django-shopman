"""Checkout: o troco para dinheiro na entrega, lido do que o cliente digitou.

Função pura chamada pelo checkout da loja (``parse_change_for``, em
``storefront/api/views.py``). A data de encomenda com lead time mora no
orquestrador (``shop/policies/preorder_date.preorder_date_errors``).
"""

from __future__ import annotations

# ── Payment helpers ───────────────────────────────────────────────────────────


CHANGE_FOR_UNREADABLE = "Não entendi o valor do troco. Informe em reais, como 100."
#: O que um pedido guarda em dinheiro (``BigIntegerField``): acima disso não é valor.
_MAX_Q = 2**63 - 1


def parse_change_for(raw: str) -> int | None:
    """'50'/'50,00'/'50.00' (Reais) → centavos. Vazio/inválido → 0; número que não é valor → ``None``."""
    text = (raw or "").strip().replace("R$", "").replace(" ", "").replace(",", ".")
    if not text:
        return 0
    try:
        value = float(text)
    except ValueError:  # silêncio-deliberado: troco ilegível vale como sem troco, como a docstring promete
        return 0
    if not abs(value * 100) < _MAX_Q:  # infinito, NaN ou absurdo
        return None
    return max(int(round(value * 100)), 0)
