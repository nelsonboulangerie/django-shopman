"""Aceite: a recusa de operador tem nome (O1)."""

import importlib.util


def test_operator_refusal_existe():
    assert importlib.util.find_spec("shopman.shop.services.refusals") is not None
