"""O "sim" ao "Quer que eu chame alguém da equipe?" chama a equipe também depois do motivo da recusa (#3481).

A recusa com motivo ("O Pix deste pedido já foi gerado... Quer que eu chame alguém da equipe?") não
deixava a pergunta no ar: o "sim" recebia "Combinado" e ninguém era chamado.
"""

from __future__ import annotations

import json

import pytest

from shopman.shop.models import Conversation, Shop
from shopman.storefront.tests.test_concierge_cancellation import placed  # noqa: F401 (fixture)
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 (fixtures)
    SKU,
    conversation,
    ctx,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_concierge_mudanca_no_pedido import _turn, order_class_on  # noqa: F401 (fixture)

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


@pytest.mark.parametrize("gated", ["affirm", ""], ids=["portao", "ia"])
@pytest.mark.parametrize(("template", "act"), [
    ("inform_limitation.change_refused", "request_human"), ("acknowledge.thanks", "affirm"),
])
def test_either_reader_reads_the_yes_as_asking_for_the_team(conversation, gated, template, act):  # noqa: F811
    from conversational_commerce.ports.model import ReadingContext, RecentTurn

    from shopman.storefront.tests.test_concierge_model_reader import FakeAI, _read

    said = {"act": "affirm", "span": "sim", "product": "", "qty": 0, "change": "", "day": "", "mode": "",
            "time": "", "payment": ""}
    recent = (RecentTurn(role="customer", content_ref=None),
              RecentTurn(role="agent", content_ref=None, template_ids=(template,)))
    understanding, _ = _read("sim", FakeAI(raw=json.dumps({"acts": [said]})), gate=lambda text: gated,
                             allowed=("affirm", "deny", "request_human"), context=ReadingContext(recent=recent))
    assert [found.act for found in understanding.acts] == [act]
