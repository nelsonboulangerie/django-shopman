"""A casa só grava do endereço o que entendeu por inteiro; o que sobra vira pergunta (DEV-2026-2016)."""

from __future__ import annotations

import random

import pytest

from shopman.shop.models import Channel, Conversation
from shopman.storefront.concierge.effect_site import address_parts
from shopman.storefront.tests import test_concierge_motor_entrega as motor

pytestmark = pytest.mark.django_db
FULL = motor.FULL
DONE = {**FULL, "complement": "apto 3"}  # o complemento já respondido


@pytest.mark.parametrize("said", [
    "71", "apto 12", "apto. 12", "ap12 bl 2", "bloco b", "apto 12, bloco b", "bloco B apto 12", "2º andar, sala 5", "segundo andar", "casa", "fundos",
    "casa 2 dos fundos", "quarto 502", "casa, sem apartamento"])
@pytest.mark.parametrize("at", [FULL, DONE])
def test_what_is_entirely_a_complement_is_written_as_said(said, at):
    assert address_parts(said, at) == {"complement": said}


@pytest.mark.parametrize("said", ["sem complemento", "não tem", "não, sem complemento"])
def test_no_complement_is_an_answer(said):
    assert address_parts(said, FULL) == address_parts(said, DONE) == {"complement": "sem complemento"}


@pytest.mark.parametrize(("said", "expected"), [("620", {"street_number": "620"}), ("S/N", {"street_number": "S/N"}), ("620, apto 8", {})])
def test_with_the_house_number_missing_a_bare_number_is_never_the_complement(said, expected):
    assert address_parts(said, {key: value for key, value in FULL.items() if key != "street_number"}) == expected


@pytest.mark.parametrize("said", ["rua piaui 88, apto 3", "na verdade é Rua Y, 50", "é outro: 86020-120", "cep 86020120, 55"])
def test_a_street_or_a_postal_code_is_a_whole_new_address(said):
    assert address_parts(said, FULL) == address_parts(said, DONE) == {"address": said}


@pytest.mark.parametrize("said", [
    # As sete do revisor e as quatro medidas em 29/12.
    "vou tá na madre leônia 620 hoje, apto 8", "apto 14 (43) 99999-9999", "apto 14, chego em 10 minutos", "apto 14, meu telefone é 33334444",
    "como assim complemento?", "apto 14 vou aguardar", "vou tá na madre leônia, 620", "ai desculpa, vou tá na madre leônia, 620, apto 8, bela suíça. muda",
    "não é 3 não, é apto 5", "apto 3, meu telefone é 43 99876-1234", "apto 3 cpf 529.982.247-25",
    # O trecho que não parece endereço também é sobra: a rua podia estar nele.
    "quero na madre leônia 620, apto 8", "manda na rua piauí 88, apto 3", "apto 12, e põe mais um croissant", "apto 12, 15h", "beleza", "não", "33334444"])
def test_what_is_left_over_writes_nothing(said):
    assert address_parts(said, FULL) == address_parts(said, DONE) == {}


def test_drawn_talk_is_written_whole_or_not_at_all():
    """Complemento, rua sem tipo, telefone, CPF, hora e conversa, em qualquer ordem e com qualquer emenda."""
    units = ["apto 12", "Bloco B", "71", "fundos", "casa 2", "sala 5", "3º andar", "torre 1"]
    others = ["madre leônia 620", "na madre leônia", "jk 500", "43 99876-1234", "(43) 3333-4444", "33334444", "529.982.247-25", "52998224725", "15h", "às 15:30",
              "9h30", "chego em 10 minutos", "vou aguardar", "obrigada", "como assim", "não é", "quero", "hoje", "meu telefone é", "muda"]
    draw, written = random.Random(2016), 0
    for _ in range(6000):
        pieces = [draw.choice(units if draw.random() < 0.6 else others) for _ in range(draw.randint(1, 4))]
        said = "".join(piece + draw.choice([", ", ", ", " ", " e ", ". "]) for piece in pieces[:-1]) + pieces[-1]
        for at in (FULL, DONE):
            got = address_parts(said, at)
            assert got == {} or (got == {"complement": said} and not set(pieces) & set(others)), said
        written += bool(got)
    assert written > 1000  # e o que é complemento segue sendo gravado


@pytest.mark.parametrize(("said", "sent"), [
    ("rua piauí, 88", {"address": "rua piauí, 88"}), ("apto 12", {"complement": "apto 12"}), ("vou tá na madre leônia, 620", None),
    ("quero na madre leônia 620, apto 8", None)])
def test_what_was_not_understood_never_reaches_the_order(monkeypatch, said, sent):
    from shopman.storefront.concierge import tools

    Channel.objects.create(ref=motor.CHANNEL, name="WhatsApp", config={"payment": {"method": ["pix"]}})
    conversation = Conversation.objects.create(pk=1, session_key="sess-1", channel_ref=motor.CHANNEL)
    motor._session(fulfillment_type="delivery", delivery_address=FULL["formatted_address"], delivery_address_structured=FULL)
    calls = []
    monkeypatch.setattr(tools, "set_fulfillment", lambda ctx, **kw: calls.append(kw) or {"ok": True})
    done = motor._site(conversation).apply(motor.CTX, motor._command(f"message:{motor._message(conversation, said).pk}"))
    common = {"fulfillment_type": "delivery", "delivery_date": "", "slot_ref": ""}
    assert (calls, done.applied) == (([{**common, **sent}], True) if sent else ([], False))
