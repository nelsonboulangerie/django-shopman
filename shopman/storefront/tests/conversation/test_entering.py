"""O que a pessoa manda e não é fala: documento, cartão, arquivo e localização. Nada disso chega à IA nem fica legível."""

from __future__ import annotations

import hashlib
import json
import logging
from contextlib import nullcontext

import pytest
from django.apps import apps
from sentry_sdk.utils import event_from_exception
from shopman.orderman.models import Session

from shopman.shop.conversational.kernel.contracts import Block, Receipt
from shopman.shop.models import Conversation, ConversationMessage
from shopman.shop.services.delivery_fiscal_identity import TAX_ID_INVALID_MESSAGE
from shopman.shop.telemetry_redaction import scrub_sentry_event
from shopman.storefront.concierge import inbound_sweep
from shopman.storefront.conversation import acting, closing, shell
from shopman.storefront.conversation.card import CARD_TYPED
from shopman.storefront.tests.conversation._phone import CARD, CPF, WRONG, ask, say

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("service_hours_clock")]

def everywhere(phone) -> str:
    """Tudo o que ficou, em qualquer tabela, e tudo o que a IA leu. O documento só pode morar na sacola, onde o site o guarda."""
    kept = [list(model.objects.values()) for model in apps.get_models() if model._meta.managed and hasattr(model, "objects")]
    for row in (row for rows in kept for row in rows if "session_key" in row and "data" in row):
        row["data"] = {**row["data"], "fiscal": None}
    return json.dumps([kept, phone.mind.read], default=str, ensure_ascii=False)


def on_the_note(phone) -> str | None:
    """O documento que a loja guardou para a nota desta sacola."""
    cart = Session.objects.filter(session_key=phone.talk.session_key).first()
    return cart and (cart.data.get("fiscal") or {}).get("tax_id")


def traces(*secrets) -> list[str]:
    """Cada segredo como a pessoa escreveu, só os dígitos, e o resumo de cada um (o de onze dígitos se descobre)."""
    ways = {way for one in secrets for way in (one, one.translate(str.maketrans("", "", " .-")))}
    return [*ways, *(hashlib.sha256(way.encode()).hexdigest() for way in ways)]


@pytest.mark.parametrize("said", [f"meu cpf é {CPF}", "põe o cpf 39053344705 na nota"])
def test_the_document_goes_straight_to_the_shop(phone, said):
    heard = phone.says(said, say("Combinado!"))
    assert on_the_note(phone) == "39053344705"
    assert "CPF na nota: final 05." in heard and "[CPF informado]" in phone.mind.read[0]
    assert "39053344705" not in everywhere(phone) and CPF not in everywhere(phone)


def test_the_shop_that_refuses_the_document_is_heard(phone):
    assert TAX_ID_INVALID_MESSAGE in phone.says(f"cpf {WRONG}", say("Pode conferir?")) and on_the_note(phone) is None
    assert WRONG not in everywhere(phone)


def test_the_loose_number_is_the_answer_when_the_shop_had_asked_for_it(phone):
    assert closing.WHICH_DOCUMENT in phone.says("quero CPF na nota", ask("document"), say())
    assert "CPF na nota: final 05." in phone.says("39053344705", say("Obrigada!"))
    assert on_the_note(phone) == "39053344705" and "39053344705" not in everywhere(phone)


def test_a_message_that_arrives_meanwhile_does_not_lose_the_document(phone, monkeypatch):
    look, falls = Conversation.objects.values_list, []

    def and_another_arrives(*fields, **options):
        if fields == ("turn_fence",) and not falls:
            falls.append(look(*fields, **options).get(pk=phone.talk.pk))
            Conversation.objects.filter(pk=phone.talk.pk).update(turn_fence=falls[0] + 1)
            return type("Old", (), {"get": lambda _self, pk: falls[0]})()
        return look(*fields, **options)
    monkeypatch.setattr(type(Conversation.objects), "values_list", lambda _self, *fields, **options: and_another_arrives(*fields, **options))
    phone.writes(f"cpf {CPF}")
    assert falls and on_the_note(phone) == "39053344705"


def test_the_card_is_refused_with_the_phrase_of_the_house(phone):
    heard = phone.says(f"passa no {CARD} 12/28 123", say("Combinado."))
    assert CARD_TYPED in heard and shell.CARD_HIDDEN in phone.mind.read[0]
    assert not [part for part in (CARD, CARD.replace(" ", ""), "12/28") if part in everywhere(phone)]


def test_with_the_team_the_document_is_hidden_and_not_used(phone):
    Conversation.objects.filter(pk=phone.talk.pk).update(state="handoff")
    phone.writes(f"cpf {CPF}")
    assert on_the_note(phone) is None and CPF not in everywhere(phone)


@pytest.mark.parametrize("sent, asked", [(f"cpf {CPF}", ""), ("12345678901", "sealed:tax_id"), (f"é {CARD}", ""), ("43991234567", "")])
def test_the_sweep_does_not_bring_back_what_was_hidden(phone, monkeypatch, sent, asked):
    phone.says("oi", say("Oi!"))
    last = phone.replies[-1]
    ConversationMessage.objects.filter(pk=last.pk).update(envelope={**last.envelope, "ask_kind": asked})
    phone.says(sent, say("Certo."))
    monkeypatch.setattr(inbound_sweep, "_subscriber_info", lambda _subject: {"whatsapp_phone": "55", "last_input_text": sent})
    assert [inbound_sweep.sweep()["reingested"] for _ in range(3)] == [0, 0, 0]
    assert sent == "43991234567" or sent not in everywhere(phone)


def test_a_document_the_webhook_lost_still_reaches_the_shop_by_the_sweep(phone, monkeypatch):
    phone.says("oi", say("Oi!"))
    monkeypatch.setattr(inbound_sweep, "_subscriber_info", lambda _subject: {"whatsapp_phone": "55", "last_input_text": f"cpf {CPF}"})
    assert [inbound_sweep.sweep()["reingested"] for _ in range(3)] == [0, 1, 0]
    assert on_the_note(phone) == "39053344705" and CPF not in everywhere(phone)


@pytest.mark.parametrize("said, secret", [(f"meu cpf é {CPF}", CPF), (CPF, CPF), (f"passa no {CARD}", CARD)])
def test_what_is_secret_is_in_no_table_no_log_and_nothing_the_mind_read(phone, monkeypatch, caplog, said, secret):
    monkeypatch.setattr(logging.getLogger("shopman"), "propagate", True)
    caplog.set_level(logging.DEBUG)
    phone.says(said, say("Combinado!"))
    monkeypatch.setattr(inbound_sweep, "_subscriber_info", lambda _subject: {"whatsapp_phone": "55", "last_input_text": said})
    for _ in range(3):
        inbound_sweep.sweep()
    assert phone.mind.read and not [one for one in traces(secret) if one in everywhere(phone) + caplog.text]


@pytest.mark.parametrize("where", [(shell, "veil"), (shell, "replace"), (closing, "is_valid_tax_id")], ids=["entrando", "a caminho da loja", "na loja"])
def test_an_error_with_the_document_in_hand_takes_it_to_no_one(phone, monkeypatch, caplog, where):
    monkeypatch.setattr(logging.getLogger("shopman"), "propagate", True)
    monkeypatch.setattr(*where, lambda *args, **options: 1 / 0)
    with nullcontext() if where[0] is closing else pytest.raises(AssertionError, match="Erro interno"):        # a loja diz que não sabe
        phone.writes(f"meu cpf é {CPF}")
    failed = next(entry.exc_info for entry in caplog.records if entry.exc_info)
    event, _hint = event_from_exception(failed)
    assert [one for one in traces(CPF) if one in json.dumps(event, default=str)]        # sem o filtro, ele iria
    assert not [one for one in traces(CPF) if one in json.dumps(scrub_sentry_event(event), default=str) + caplog.text + everywhere(phone)]


@pytest.mark.parametrize("sent, read", [("https://arquivo.com/a/voz.ogg?t=1", "[enviou um áudio]"), ("https://arquivo.com/b.JPG", "[enviou uma imagem]"),
                                        ("https://site.com/receita", "https://site.com/receita")])
def test_the_file_the_sweep_brings_is_a_file_and_never_its_address(phone, monkeypatch, sent, read):
    phone.says("oi", say("Oi!"))
    monkeypatch.setattr(inbound_sweep, "_subscriber_info", lambda _subject: {"whatsapp_phone": "55", "last_input_text": sent})
    for _ in range(3):
        inbound_sweep.sweep()
    phone.says("viu?", say("Vi."))
    assert f'"said": ["{read}", "viu?"]' in phone.mind.read[-2]


def test_media_with_words_is_read_as_what_it_is(phone):
    phone.writes("https://arquivo/segredo.ogg", message_type="audio")
    phone.says("é isso", say("Não consigo ouvir. Pode escrever?"))
    assert '["[enviou um áudio]", "é isso"]' in phone.mind.read[0] and "segredo.ogg" not in "".join(phone.mind.read)


def test_the_location_answers_the_question_of_the_address(phone, monkeypatch):
    got = []
    monkeypatch.setattr(acting.ShopStore, "act", lambda self, who, change, *, slot: got.append(change) or Receipt(
        "applied", Block("Entrega na Rua Goiás.", "entrega decidida")))
    phone.says("oi", say("Oi!"))        # a sacola do mundo é de entrega e sem endereço: a casa pergunta onde é
    assert phone.replies[-1].envelope["ask_kind"] == "sealed:location"
    heard = phone.says("", message_type="location", latitude="-23.31", longitude="-51.16")
    assert got[0].value == {"latitude": -23.31, "longitude": -51.16} and heard.startswith("Entrega na Rua Goiás.")


def test_the_location_nobody_asked_for_is_something_said(phone):
    Conversation.objects.update(session_key="")
    phone.says("", say("É para entrega?"), message_type="location", latitude="-23.31", longitude="-51.16")
    assert "[localização enviada pelo WhatsApp]" in phone.mind.read[0] and "51.16" not in "".join(phone.mind.read)
    assert phone.heard == ["É para entrega?"]
