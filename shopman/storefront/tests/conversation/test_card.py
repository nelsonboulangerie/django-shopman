"""O cartão digitado se reconhece pela forma, e telefone, documento, CEP e data não se confundem com ele."""

from __future__ import annotations

import pytest

from shopman.storefront.conversation.card import CARD_TYPED, typed_card


@pytest.mark.parametrize("text", [
    "4111 1111 1111 1111", "meu cartão é 4111-1111-1111-1111, pode passar?", "4111111111111111 12/28 123",
    "3782 822463 10005", "4111.1111.1111.1111 123",
])
def test_a_card_number_is_recognized(text):
    assert typed_card(text)


@pytest.mark.parametrize("text", [
    "", "4111 1111 1111 1112", "43 99999-8888", "+55 43 99999-8888", "43 99999-8888 ou 43 98888-7777",
    "86050-270 43 99999-8888", "CPF 390.533.447-05", "CNPJ 12.345.678/0001-95", "2 pães para 31/12/2026 às 15h",
    "banana123",        # limite, dito no módulo: senha não tem forma
])
def test_what_is_not_a_card_goes_on(text):
    assert not typed_card(text)


def test_the_house_phrase_has_no_dash():
    assert "—" not in CARD_TYPED and "–" not in CARD_TYPED
