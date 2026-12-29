"""O "sim" ao "Quer que eu chame alguém da equipe?" chama a equipe também depois do motivo da recusa (#3481).

A recusa com motivo ("O Pix deste pedido já foi gerado... Quer que eu chame alguém da equipe?") não
deixava a pergunta no ar: o "sim" recebia "Combinado" e ninguém era chamado.
"""

from __future__ import annotations

import json

import pytest
from django.test import override_settings

from shopman.shop.models import Conversation, Shop
from shopman.storefront.concierge import service
from shopman.storefront.tests.test_concierge_cancellation import placed  # noqa: F401 (fixture)
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 (fixtures)
    CHANNEL,
    CONCIERGE_SETTINGS,
    SKU,
    _binding,
    _receive,
    conversation,
    ctx,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_concierge_mudanca_no_pedido import _turn, order_class_on  # noqa: F401 (fixture)
from shopman.storefront.tests.test_concierge_troca_no_turno import order_on_air  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db(transaction=True)

OFFER = "Quer que eu chame alguém da equipe?"


@pytest.fixture
def refused(placed, conversation, outbox, order_class_on, monkeypatch):  # noqa: F811
    """Ela pediu para acrescentar, e o Pix aberto do pedido trava a mudança: a Nice diz o motivo e oferece."""
    from shopman.shop.conversational.commerce_read import OrderRefusal
    from shopman.storefront.concierge.order_changes import NiceOrderChanges

    shop = Shop.load()
    shop.conversational_live_handoff = True
    shop.save()
    monkeypatch.setattr(NiceOrderChanges, "find", lambda *args: OrderRefusal(reason="O Pix já foi gerado."))
    _turn(conversation, order_class_on, "cancel_order", "cancela meu pedido", "eq-1")
    assert outbox.sent[-1] == f"O Pix já foi gerado. {OFFER}", outbox.sent
    return order_class_on


def _state(conversation):  # noqa: F811
    return Conversation.objects.get(pk=conversation.pk).state


def test_yes_calls_the_team(refused, conversation, outbox):  # noqa: F811
    _turn(conversation, refused, "affirm", "sim", "eq-2")
    assert _state(conversation) == Conversation.State.HANDOFF, outbox.sent


def test_no_calls_no_one(refused, conversation, outbox):  # noqa: F811
    _turn(conversation, refused, "deny", "não", "eq-2")
    assert _state(conversation) == Conversation.State.ACTIVE, outbox.sent


def test_the_offer_lasts_one_turn(refused, conversation, outbox):  # noqa: F811
    _turn(conversation, refused, "thank", "obrigada", "eq-2")
    _turn(conversation, refused, "affirm", "sim", "eq-3")
    assert _state(conversation) == Conversation.State.ACTIVE, outbox.sent


def _interpret(text, template, *, ai=True, gated="", pending=None):
    from conversational_commerce.ports.model import ReadingContext, RecentTurn

    from shopman.storefront.concierge.model_reader import NiceReader
    from shopman.storefront.tests.test_concierge_model_reader import CTX, FakeAI, _request

    said = {"act": "affirm", "span": text, "product": "", "qty": 0, "change": "", "day": "", "mode": "",
            "time": "", "payment": ""}
    fake = FakeAI(raw=json.dumps({"acts": [said]})) if ai else None
    recent = (RecentTurn(role="customer", content_ref=None),
              RecentTurn(role="agent", content_ref=None, template_ids=template))
    reader = NiceReader(client=fake, model="m", gate=lambda text: gated)
    found, _ = reader.interpret(CTX, _request(text, ("affirm", "deny", "request_human"),
                                              ReadingContext(pending=pending, recent=recent)))
    return [act.act for act in found.acts]


REFUSED = ("inform_limitation.change_refused",)


@pytest.mark.parametrize("ai", [True, False], ids=["ia", "sem ia"])
@pytest.mark.parametrize("text", [
    "sim", "Sim!", "Sim,", "sim?", "s", "pode sim", "sim, por favor", "quero", "claro", "sim, claro", "pode chamar"])
def test_a_plain_yes_asks_for_the_team_with_and_without_the_model(conversation, monkeypatch, text, ai):  # noqa: F811
    from shopman.storefront.concierge import model_reader

    monkeypatch.setattr(model_reader, "build_client", lambda: (None, ""))
    assert _interpret(text, REFUSED, ai=ai) == ["request_human"]


@pytest.mark.parametrize("gated", ["affirm", ""], ids=["portao", "ia"])
def test_a_yes_in_other_words_asks_for_the_team(conversation, gated):  # noqa: F811
    assert _interpret("isso mesmo, chama sim", REFUSED, gated=gated) == ["request_human"]


@pytest.mark.parametrize("template", [
    ("acknowledge.thanks",), (*REFUSED, "present_terms.confirm"), (),
], ids=["outra resposta", "outra pergunta depois", "nenhum molde"])
def test_the_yes_to_anything_else_stays_a_yes(conversation, template):  # noqa: F811
    assert _interpret("sim", template) == ["affirm"]


def test_an_older_question_on_air_does_not_take_the_yes(conversation):  # noqa: F811
    """O "Posso registrar?" de antes segue no ar, mas a última pergunta foi a da equipe."""
    from conversational_commerce.ports.model import PendingQuestion, ReadingContext, RecentTurn

    from shopman.storefront.concierge.model_reader import PENDING_TEXT, conversation_note

    terms = PendingQuestion(kind="terms_offer", code="terms")
    assert _interpret("sim", REFUSED, pending=terms) == ["request_human"]
    note = conversation_note(ReadingContext(
        pending=terms, recent=(RecentTurn(role="agent", content_ref=None, template_ids=REFUSED),)))
    assert PENDING_TEXT["team_offer"] in note and PENDING_TEXT["terms"] not in note


@pytest.mark.parametrize(("answer", "act", "state"), [("sim", "affirm", "handoff"), ("não", "deny", "active")])
def test_the_last_question_wins_with_the_summary_on_air(placed, order_on_air, outbox, monkeypatch, answer, act, state):  # noqa: F811, E501
    from shopman.orderman.models import Order, Session

    from shopman.shop.conversational.commerce_read import OrderRefusal
    from shopman.storefront.concierge import model_reader
    from shopman.storefront.concierge.order_changes import NiceOrderChanges
    from shopman.storefront.tests.test_concierge_troca_no_turno import _ScriptedAI, _wednesday

    Shop.objects.update(conversational_live_inform=True, conversational_live_handoff=True)
    monkeypatch.setattr(NiceOrderChanges, "find", lambda *args: OrderRefusal(reason="O Pix já foi gerado."))
    script = {"pode fechar": [{"act": "place_order"}], answer: [{"act": act}],
              "acrescenta mais 1 pão": [{"act": "add_to_order", "product": "pão", "qty": 1}]}
    real = type(model_reader.NiceReader())
    monkeypatch.setattr(model_reader, "NiceReader",
                        lambda: real(client=_ScriptedAI(script), model="m", gate=lambda text: ""))
    Session.objects.create(session_key="sess-eq", channel_ref=CHANNEL, items=[
        {"sku": SKU, "qty": 1, "unit_price_q": 90, "line_total_q": 90}], data={
        "fulfillment_type": "pickup", "delivery_date": _wednesday().isoformat(), "delivery_time_slot": "slot-15",
        "payment": {"method": "pix"}})
    Conversation.objects.filter(pk=order_on_air.pk).update(session_key="sess-eq")
    with override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS):
        for index, text in enumerate(("pode fechar", "acrescenta mais 1 pão", answer)):
            _receive(order_on_air, text, f"eq-{index}")
            service.run_turn(order_on_air.pk, _binding(order_on_air).pk)
            if text != answer:
                before = list(outbox.sent)
    assert before[-1] == f"O Pix já foi gerado. {OFFER}", before
    assert _state(order_on_air) == state, outbox.sent
    assert Order.objects.count() == 1, "o pedido da sacola não se registra com a resposta à outra pergunta"
