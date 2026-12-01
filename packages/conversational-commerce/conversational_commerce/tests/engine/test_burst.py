"""A rajada é um evento: as bolhas que chegam juntas entram como UMA fala no passo RECEBER (O3).

O caso do replay de 30/11/2026: "Boa tarde / Tudo bem? / Ainda tem pão champagne e folhado de maçã?" em três
bolhas. Cada bolha continua gravada e deduplicada pela identidade dela (K01, K02); o turno lê a fala inteira
uma vez, decide uma vez e responde uma vez.
"""

from __future__ import annotations

import dataclasses

import pytest

from conversational_commerce.contracts.errors import ContractError
from conversational_commerce.testing.fakes import FakeWorld
from conversational_commerce.testing.journeys.runner import ScriptedModel
from conversational_commerce.workflow import burst_ref, utterance
from conversational_commerce.workflow.burst import parts, read

from .helpers import CTX, engine, message

BUBBLES = ("Good afternoon", "How are you?", "Do you still have a and b?")
SAID = "text:" + "\n".join(BUBBLES)


def _rajada(*ids: str, texts=BUBBLES):
    return [message(mid, text) for mid, text in zip(ids, texts, strict=True)]


def _engine(world, script):
    turn_engine, _ = engine(world=world, model=ScriptedModel(world.clock, script))
    return turn_engine


def _asks_both():
    return {SAID: {"acts": [{"act": "greet"}, {"act": "ask_item", "fields": {"item": "ITEM-A"}},
                            {"act": "ask_item", "fields": {"item": "ITEM-B"}}]}}


def test_three_bubbles_are_one_utterance_read_once_and_answered_once():
    world = FakeWorld()
    world.state.items["ITEM-B"] = dataclasses.replace(world.state.items["ITEM-B"], on_hand="0", expected="0")
    model = ScriptedModel(world.clock, _asks_both())
    turn_engine, _ = engine(world=world, model=model)

    result = turn_engine.turn(CTX, _rajada("m1", "m2", "m3"))

    assert result.outcome == "answered"
    assert len(model.requests) == 1  # a fala inteira vai ao leitor uma vez
    assert read(model.requests[0].content_ref, lambda ref: ref[len("text:"):]) == "\n".join(BUBBLES)
    assert result.text.endswith("Item A is available today: XTS 4.50.\n\nItem B (XTS 12.00) is unavailable today.")
    assert len(world.channel.outbox) == 1  # uma resposta para a rajada, nunca uma por bolha
    # Cada bolha é uma entrada gravada uma vez, pela identidade dela.
    assert {key[2] for key in world.store.events} == {"m1", "m2", "m3"}


def test_a_bubble_delivered_again_stays_out_of_the_next_utterance():
    world = FakeWorld()
    script = {"text:Good afternoon\nHow are you?": {"acts": [{"act": "greet"}]},
              "text:Do you still have a and b?": _asks_both()[SAID]}
    turn_engine = _engine(world, script)
    turn_engine.turn(CTX, _rajada("m1", "m2", texts=BUBBLES[:2]))

    result = turn_engine.turn(CTX, _rajada("m2", "m3", texts=BUBBLES[1:]))

    assert result.event.content_ref == "text:Do you still have a and b?"  # a m2 já foi lida no turno anterior
    assert result.outcome == "answered"


def test_a_burst_of_bubbles_already_received_is_a_duplicate_and_nothing_happens():
    world = FakeWorld()
    turn_engine = _engine(world, _asks_both())
    turn_engine.turn(CTX, _rajada("m1", "m2", "m3"))
    sent = dict(world.channel.outbox)

    again = turn_engine.turn(CTX, _rajada("m1", "m2", "m3"))

    assert again.outcome == "duplicate"
    assert world.channel.outbox == sent


def test_one_bubble_in_a_list_is_the_same_turn_as_the_bubble():
    world = FakeWorld()
    script = {"text:Do you still have a and b?": _asks_both()[SAID]}
    alone = _engine(world, script).turn(CTX, [message("m1", BUBBLES[2])])
    assert alone.event.event_identity.id == "m1"
    assert alone.event.content_ref == "text:Do you still have a and b?"


def test_the_utterance_is_as_assured_as_its_weakest_bubble():
    world = FakeWorld()
    channel = world.channel
    events = [channel.normalize(CTX, message("m1", "a"), "2026-11-30T15:00:00.000000Z"),
              channel.normalize(CTX, {**message("", "b"), "id": None}, "2026-11-30T15:00:01.000000Z")]

    said = utterance(events)

    assert said.event_identity.assurance == "none" and said.event_identity.id is None
    assert said.occurred_at == events[-1].occurred_at  # a hora é a da última bolha
    assert parts(said.content_ref) == ("text:a", "text:b")


def test_the_utterance_identity_is_stable_for_the_same_bubbles():
    world = FakeWorld()
    events = [world.channel.normalize(CTX, message(mid, mid), "2026-11-30T15:00:00.000000Z") for mid in ("m1", "m2")]
    assert utterance(events).event_identity == utterance(events).event_identity
    assert utterance(events).event_identity.assurance == "provider_claimed"


def test_bubbles_of_two_conversations_are_not_a_burst():
    world = FakeWorld()
    events = [world.channel.normalize(CTX, message("m1", "a"), "2026-11-30T15:00:00.000000Z"),
              world.channel.normalize(CTX, {**message("m2", "b"), "conversation": "conv-2"},
                                      "2026-11-30T15:00:00.000000Z")]
    with pytest.raises(ContractError):
        utterance(events)


def test_the_burst_reference_keeps_one_bubble_as_itself_and_skips_bubbles_without_content():
    assert burst_ref(["text:a"]) == "text:a"
    assert burst_ref([None, "text:a", None]) == "text:a"
    assert burst_ref([None]) is None
    assert parts(burst_ref(["text:a", "text:b, c"])) == ("text:a", "text:b, c")
