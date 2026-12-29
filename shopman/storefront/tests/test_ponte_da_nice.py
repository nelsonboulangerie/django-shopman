"""As palavras com que o cliente pede o site ou a sacola dele de volta (``channel_reading``, OC-18, #3518).

A passagem inteira, com o link e a sacola, é do turno novo (``test_turno_loja``, ``test_turno_garantias``).
"""

from __future__ import annotations

import pytest

from shopman.storefront.concierge import channel_reading


@pytest.mark.parametrize(
    "text",
    [
        "quero ver as fotos no site",
        "Manda o link do site",
        "prefiro terminar pelo site",
        "me passa o link do cardápio",
        "qual o site de vocês?",
        "Posso finalizar pelo site?",
    ],
)
def test_the_customer_asks_for_the_site(text):
    assert channel_reading.asks_for_site(text)


@pytest.mark.parametrize(
    "text",
    [
        "não quero o site, prefiro pedir por aqui",
        "o site não abre",
        "deu erro no site",
        "cadê meu pedido do site?",
        "quero 2 pães",
        "Olá! Quero continuar por aqui a sacola que montei no site (ref. NB-ABC123)",
        "quero entrar no site",
        "bom dia",
    ],
)
def test_c09_what_is_not_a_request_for_the_site(text):
    assert not channel_reading.asks_for_site(text)


@pytest.mark.parametrize(
    "text", ["traz a sacola pra cá", "pode trazer a sacola", "prefiro pedir por aqui", "quero terminar pelo whatsapp"]
)
def test_the_customer_asks_to_bring_the_cart_here(text):
    assert channel_reading.asks_to_bring_here(text)


@pytest.mark.parametrize(
    "text", ["não traz a sacola", "não quero pedir por aqui", "quero 2 pães", "manda o link do site", "oi"]
)
def test_what_is_not_a_request_to_bring_the_cart(text):
    assert not channel_reading.asks_to_bring_here(text)


@pytest.mark.parametrize(
    ("text", "alone"),
    [
        ("não quero o site, prefiro pedir por aqui", True),
        ("prefiro pedir por aqui mesmo", True),
        ("não quero o site", True),
        ("quero 2 pães, prefiro pedir por aqui", False),
        ("prefiro pedir por aqui um croissant", False),
        ("manda o link do site", False),
    ],
)
def test_c09_a_message_only_about_the_channel(text, alone):
    assert channel_reading.only_about_the_channel(text) is alone


# ── Ida e volta pelo harness (C01 pela conversa, #3518) ──────────────


def test_bring_with_a_product_is_an_order_not_the_cart():
    assert channel_reading.channel_acts("traz 2 pães pra cá") == []
    assert channel_reading.channel_acts("traz a sacola pra cá") == [{"act": "ask_this_channel", "fields": {"cart": True}}]
    assert channel_reading.channel_acts("não quero o site") == [{"act": "decline_other_channel", "fields": {}}]


# ── Com a ponte desligada, nada muda ─────────────────────────────────


# ── C09: quem não quer trocar de canal nunca é empurrado ─────────────


# ── A entrada de hoje do ManyChat (sem identificador de mensagem, ADR-050) ──
