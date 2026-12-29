"""Rua nova na fala troca o endereço inteiro; o complemento só recebe o que tem forma de complemento (DEV-2026-2016)."""

from __future__ import annotations

import pytest

from shopman.shop.models import Channel, Conversation
from shopman.storefront.concierge.effect_site import address_of, address_parts
from shopman.storefront.tests.test_concierge_motor_entrega import (
    CHANNEL,
    CTX,
    FULL,
    _command,
    _message,
    _session,
    _site,
)

pytestmark = pytest.mark.django_db
DONE = {**FULL, "complement": "apto 3"}  # o complemento já respondido


@pytest.mark.parametrize(("said", "at", "expected"), [
    # Os quatro casos medidos em 29/12: a rua dita sem "rua", a correção, o telefone e o CPF na mesma fala.
    ("ai desculpa, vou tá na madre leônia, 620, apto 8, bela suíça. muda", FULL, "address"),
    ("não é 3 não, é apto 5", FULL, {"complement": "apto 5"}),
    ("apto 3, meu telefone é 43 99876-1234", FULL, {"complement": "apto 3"}),
    ("apto 3 cpf 529.982.247-25", FULL, {"complement": "apto 3"}),
    # A rua nova, com o complemento ainda por responder e com ele já respondido.
    ("vou tá na madre leônia, 620", FULL, "address"),
    ("madre leonia 620 apto 8", FULL, "address"),
    ("madre leônia nº 620", DONE, "address"),
    ("rua piaui 88, apto 3", DONE, "address"),
    # A correção do complemento já respondido não vira endereço novo.
    ("apto 14", DONE, {"complement": "apto 14"}),
    # O que as pessoas respondem quando a casa pergunta o complemento.
    *((said, FULL, {"complement": said}) for said in (
        "71", "segundo andar", "quarto 502", "casa", "fundos", "apto 12", "ap12 bl 2", "apto 12, bloco b", "2º andar, sala 5", "casa 2 dos fundos",
        "edifício solar 32, apto 5", "portão azul", "perto do mercado", "interfone 32", "casa, sem complemento", "casa, sem apartamento", "não tem")),
    ("sala 2, jk 500", FULL, "address"),
    ("apto 12, depois das 15h", FULL, {"complement": "apto 12"}),
    # Nem rua nem complemento: nada se grava, e a casa pergunta de novo.
    ("beleza", FULL, {}),
    ("é na pernambuco", FULL, {}),
])
def test_what_is_a_new_street_and_what_is_a_complement(said, at, expected):
    text = said if said == "não tem" else address_of(said)
    assert address_parts(text, at) == ({"address": text} if expected == "address" else expected)


@pytest.mark.parametrize(("said", "sent"), [
    ("vou tá na madre leônia, 620", {"address": "vou tá na madre leônia, 620"}), ("beleza", None)])
def test_the_new_street_never_reaches_the_order_as_a_complement(monkeypatch, said, sent):
    from shopman.storefront.concierge import tools

    Channel.objects.create(ref=CHANNEL, name="WhatsApp", config={"payment": {"method": ["pix"]}})
    conversation = Conversation.objects.create(pk=1, session_key="sess-1", channel_ref=CHANNEL)
    _session(fulfillment_type="delivery", delivery_address=FULL["formatted_address"], delivery_address_structured=FULL)
    calls = []
    monkeypatch.setattr(tools, "set_fulfillment", lambda ctx, **kw: calls.append(kw) or {"ok": True})
    done = _site(conversation).apply(CTX, _command(f"message:{_message(conversation, said).pk}"))
    common = {"fulfillment_type": "delivery", "delivery_date": "", "slot_ref": ""}
    assert (calls, done.applied) == (([{**common, **sent}], True) if sent else ([], False))
