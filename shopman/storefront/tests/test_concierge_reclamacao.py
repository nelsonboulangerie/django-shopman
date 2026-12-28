# ruff: noqa: F401, F811
"""Reclamação chama a equipe na hora, sem o cliente ter de pedir (regra R4 da casa; DEV-2026-1787).

"O pão veio queimado" ouvia "Isso eu não consigo fazer por aqui. Quer que eu chame alguém da equipe?".
"""

from __future__ import annotations

import pytest
from shopman.orderman.models import Session

from shopman.shop.models import Conversation
from shopman.storefront.tests.test_concierge_volta_e_vende import (
    BUY,
    _act,
    conversation,
    customer,
    order_on_air,
    outbox,
    surface,
    talk,
)

pytestmark = pytest.mark.django_db(transaction=True)

HANDOFF = Conversation.State.HANDOFF


@pytest.mark.parametrize(("said", "read"), [
    ("o pão veio queimado", _act("complain")),
    ("o doce estava com um gosto esquisito", _act("complain")),
    ("quero reclamar do atendimento", _act("unknown")),
    ("meu pedido chegou errado", _act("ask_order")),
], ids=["lida pela IA", "sem palavra conhecida", "a IA não entendeu", "a IA leu outra coisa"])
def test_a_complaint_calls_the_team_at_once(talk, order_on_air, said, read):
    answer = talk(said, read)
    assert order_on_air.state == HANDOFF and "não consigo" not in answer and "equipe" in answer
    assert order_on_air.flags["triage"]["intent"] == "complaint" and order_on_air.flags["triage"]["urgency"] == "now"


def test_the_cart_stays_when_the_customer_complains(talk, order_on_air):
    talk("quero 2 pão francês", BUY)
    talk("o pão de ontem veio queimado", _act("complain"))
    assert order_on_air.state == HANDOFF
    assert [line["qty"] for line in Session.objects.latest("pk").items] == [2]


def test_who_asks_to_pay_again_is_not_a_complaint_for_the_team(talk, order_on_air):
    """O pagamento resolve a queixa do Pix: ele segue o caminho de pagar de novo."""
    talk("o pix não funcionou, manda outro", _act("pay_again", payment="pix"))
    assert (order_on_air.flags.get("triage") or {}).get("intent") != "complaint"


def test_a_question_is_not_a_complaint(talk, order_on_air):
    talk("vocês têm pão francês?", _act("ask_item", product="pão francês"))
    assert order_on_air.state != HANDOFF
