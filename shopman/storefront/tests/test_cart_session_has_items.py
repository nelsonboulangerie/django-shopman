"""A linha ilegível na sacola não conta como item, e não derruba a leitura (DEV-2026-1216)."""

from types import SimpleNamespace
from unittest.mock import patch

from shopman.storefront.cart import CartService


def test_session_has_items_ignora_linha_malformada_e_encontra_item_valido():
    session = SimpleNamespace(items=[None, {"qty": "abc"}, {"qty": "1"}])
    with patch("shopman.storefront.cart.cart_mutations.get_open_session", return_value=session):
        assert CartService.session_has_items("cart-ref") is True


def test_session_has_items_so_com_linhas_ilegiveis_e_vazia():
    session = SimpleNamespace(items=[None, {"qty": "abc"}])
    with patch("shopman.storefront.cart.cart_mutations.get_open_session", return_value=session):
        assert CartService.session_has_items("cart-ref") is False
