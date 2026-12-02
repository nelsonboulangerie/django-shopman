"""A situação do pedido do próprio cliente ("saiu?", "falta pagar?", "cadê meu pedido?").

O fato vem da porta (``subject_orders`` e ``read_order``, titularidade da porta); o degrau de identidade com que se
diz é do perfil, por tipo de fato: ``inform.personal.order`` vence a regra geral ``inform.personal``, e o que o perfil
não separa fica no degrau da geral.
"""

from __future__ import annotations

from conversational_commerce.catalog.preconditions import PERSONAL_INFORM_RULE, personal_rule_id
from conversational_commerce.contracts import IdentityEvidence
from conversational_commerce.engine import Engine, Ports
from conversational_commerce.engine.state import Subject
from conversational_commerce.profile.test_profile import CHANNEL, build_test_profile
from conversational_commerce.testing.fakes import FakeWorld, Fault
from conversational_commerce.testing.journeys import j4
from conversational_commerce.testing.journeys.runner import ScriptedModel

from .helpers import WITH_MODEL

ME, OTHER = j4.CTX.subject, "customer-2"
#: O telefone que o canal transporta: o degrau do caminho antigo da Nice, sem verificação.
TRANSPORTED = IdentityEvidence(kind="channel_identity", ref=ME, assurance="transported")
ASK = {"act": "ask_order", "fields": {}}


def transported(ctx, event):
    return Subject(subject_ref=ctx.subject, identity_evidence=(TRANSPORTED,), cart_ref="cart-1")


def _world(*orders, cart=None):
    world = FakeWorld()
    world.state.carts["cart-1"] = dict(cart or {})  # sacola vazia: a pergunta é dos pedidos
    for ref, subject, status in orders:
        world.state.orders[ref] = {"ref": ref, "subject": subject, "status": status}
    return world


def _profile(order_rule: str | None = "transported"):
    profile = build_test_profile(**WITH_MODEL)
    actions = dict(profile.actions)
    if order_rule is not None:
        actions[personal_rule_id("order")] = {"authority": "A1", "min_identity": {CHANNEL: order_rule},
                                              "confirmation": False}
    return build_test_profile(**WITH_MODEL, actions=actions)


def _ask(world, acts=(ASK,), *, profile=None, subject_of=transported):
    ports = Ports.from_world(world)
    ports.model = ScriptedModel(world.clock, {"text:where is my order?": {"acts": list(acts)}})
    engine = Engine(ports, profile or _profile(), subject_of=subject_of)
    return engine.turn(j4.CTX, j4.message("m1", "where is my order?"))


def test_the_subjects_orders_are_said_newest_first_at_the_explicit_rule():
    world = _world(("R1", ME, "completed"), ("R9", OTHER, "new"), ("R2", ME, "ready"))
    result = _ask(world)
    assert result.chosen_moves == ["inform"]
    assert result.text == "Order R2: ready\nOrder R1: completed"


def test_without_the_order_rule_the_general_rule_holds_and_transported_is_not_enough():
    result = _ask(_world(("R1", ME, "ready")), profile=_profile(order_rule=None))
    assert "inform" not in result.chosen_moves
    assert "R1" not in (result.text or "")


def test_the_order_rule_never_loosens_the_general_rule():
    profile = _profile()
    assert profile.actions[PERSONAL_INFORM_RULE].min_identity[CHANNEL] == "weak_verified"
    assert profile.actions[personal_rule_id("order")].min_identity[CHANNEL] == "transported"


def test_no_order_is_said_as_none_found():
    result = _ask(_world(("R9", OTHER, "new")))
    assert result.chosen_moves == ["inform"]
    assert result.text == "No orders found."


def test_an_order_code_of_another_subject_is_never_read():
    world = _world(("R1", ME, "ready"), ("R9", OTHER, "new"))
    result = _ask(world, ({"act": "ask_order", "fields": {"order": "r9"}},))
    assert result.text == "No order r9 found."


def test_the_code_said_picks_that_order():
    world = _world(("R1", ME, "completed"), ("R2", ME, "ready"))
    result = _ask(world, ({"act": "ask_order", "fields": {"order": "r1"}},))
    assert result.text == "Order R1: completed"


def test_a_failing_source_never_becomes_no_orders():
    world = _world(("R1", ME, "ready"))
    world.faults.arm("subject_orders", Fault.SOURCE_FAILED)
    result = _ask(world)
    assert "inform" not in result.chosen_moves
    assert "No orders" not in (result.text or "")


def test_with_an_open_cart_what_i_ordered_is_the_cart_of_now():
    """Ensaio do dono, 21/11/2026: "as 2 baguettes que pedi" trouxe um pedido de 17/11 com o total vazio."""
    result = _ask(_world(("R1", ME, "completed"), cart={"ITEM-A": "2"}), subject_of=j4.subject)  # verificado
    assert result.chosen_moves == ["inform"]
    assert result.text == "Your cart now:\n2 × Item A: XTS 9.00\nTotal: XTS 9.00."


def test_below_the_cart_rule_the_open_cart_never_shows_and_the_orders_answer():
    """O caminho de hoje mostra a sacola só com a autoridade de sacola; abaixo dela, responde pelos pedidos."""
    result = _ask(_world(("R1", ME, "completed"), cart={"ITEM-A": "2"}))  # telefone transportado
    assert result.text == "Order R1: completed"


def test_an_order_code_said_wins_over_the_open_cart():
    result = _ask(_world(("R1", ME, "completed"), cart={"ITEM-A": "2"}),
                  ({"act": "ask_order", "fields": {"order": "R1"}},))
    assert result.text == "Order R1: completed"


def _engine(world, acts=(ASK,)):
    ports = Ports.from_world(world)
    ports.model = ScriptedModel(world.clock, {"text:where is my order?": {"acts": list(acts)}})
    return Engine(ports, _profile(), subject_of=transported)


def test_the_pix_code_goes_in_a_message_of_its_own_after_the_status():
    """OC-05: a conversa não tem botão de copiar; o código vai sozinho, na mensagem seguinte."""
    world = _world(("R1", ME, "new"))
    world.state.orders["R1"]["pix_code"] = "00020126PIX"
    engine = _engine(world)
    result = engine.turn(j4.CTX, j4.message("m1", "where is my order?"))
    assert result.text == "Order R1: new"
    assert result.reply.follow_ups == ("00020126PIX",)
    assert list(world.channel.outbox) == [f"send:{result.decision.decision_id}",
                                          f"send:{result.decision.decision_id}:1"]


def test_without_a_code_there_is_one_message():
    result = _engine(_world(("R1", ME, "ready"))).turn(j4.CTX, j4.message("m1", "where is my order?"))
    assert result.reply.follow_ups == ()
