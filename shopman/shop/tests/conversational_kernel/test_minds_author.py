"""As peças de IA do núcleo, com IA roteirizada: o que ela recebe, o que vale do que ela devolve e quantas idas custa."""

from __future__ import annotations

import json

import pytest

from shopman.shop.conversational.kernel.contracts import Table
from shopman.shop.conversational.kernel.ears import CONSENT, REVIEW, VERDICTS, consent_reader, reviewer
from shopman.shop.conversational.kernel.model import Attendant
from shopman.shop.conversational.kernel.turn import turn

from .test_kernel_author import ARMED, NOW, PROFILE, Desk, Library, text

TABLE = Table(("quero 2",), (), ("abre às 9h; site loja.com/a; preço: R$ 12,50",), ("separado",), (), "")
PICK = {"calls": [{"offer": "pick", "args": {"book": "Dom", "days": 3}}]}


class Mind:
    """Responde o roteiro, na ordem, e guarda o que recebeu."""

    def __init__(self, *answers):
        self.answers, self.seen = list(answers), []

    def __call__(self, instruction, material, shape):
        self.seen.append((instruction, json.loads(material), shape))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    @property
    def roles(self):
        return ["yes" if seen[0] == CONSENT else "review" if seen[0] == REVIEW else "step" for seen in self.seen]


def converse(store, desk, *answers):
    mind = Mind(*answers)
    turn("c1", store=store, model=Attendant(mind, "Fale manso."), shelf=desk, profile=PROFILE, clock=lambda: NOW,
         checks=(reviewer(mind),), readers=(consent_reader(mind), consent_reader(mind)))
    assert not mind.answers
    return desk.saved[-1][2], mind


def test_a_written_yes_costs_two_calls():
    store = Library(book="Dom")
    _, mind = converse(store, Desk(text("pode sim"), **ARMED), *({"meant": "aceita", "besides": "", "verdict": "yes"},) * 2)
    assert store.loan and mind.roles == ["yes", "yes"]
    assert mind.seen[0][1] == {"shown": "resumo de Dom", "said": ["pode sim"]}


@pytest.mark.parametrize("answer", [{"verdict": "other"}, {"verdict": True}, {"verdict": "sim"}, {}, None, TimeoutError()])
def test_anything_but_a_known_answer_is_not_an_answer(answer):
    store = Library(book="Dom")
    out, _ = converse(store, Desk(text("pode ser"), **ARMED), answer, {"lines": []})
    assert not store.loan and out.ask == store.ask


def test_a_written_no_costs_two_calls():
    store = Library(book="Dom")
    out, mind = converse(store, Desk(text("não, deixa"), **ARMED), *({"meant": "recusa", "besides": "", "verdict": "no"},) * 2)
    assert mind.roles == ["yes", "yes"] and out.parts[0] == "Tudo bem, não registrei." and not store.loan


def test_a_yes_and_a_no_are_no_answer():
    store = Library(book="Dom")
    out, _ = converse(store, Desk(text("sei"), **ARMED), {"verdict": "yes"}, {"verdict": "no"}, {"lines": []})
    assert not store.loan and out.ask == store.ask


def test_a_yes_and_a_question_cost_four_calls():
    more = {"meant": "aceita", "besides": "a hora", "verdict": "yes_and_more"}
    store = Library(book="Dom")
    out, mind = converse(store, Desk(text("pode; que horas abre?"), **ARMED), more, more, {"lines": ["Das 9h às 18h."]},
                         {"approved": [0]})
    assert store.loan and mind.roles == ["yes", "yes", "step", "review"] and out.parts[0] == "Das 9h às 18h."


def test_a_change_costs_two_calls_and_three_if_the_model_speaks():
    out, mind = converse(Library(), Desk(text("quero o Dom")), PICK, {"lines": []})
    assert mind.roles == ["step", "step"] and out.ask
    out, mind = converse(Library(), Desk(text("quero o Dom")), PICK, {"lines": ["Boa escolha."]}, {"approved": [0]})
    assert mind.roles == ["step", "step", "review"] and out.parts[0] == "Boa escolha."


def test_a_question_costs_two_calls():
    out, mind = converse(Library(), Desk(text("que horas?")), {"lines": ["Das 9h às 18h."]}, {"approved": [0]})
    assert mind.roles == ["step", "review"] and out.parts == ("Das 9h às 18h.",)


def test_the_model_gets_the_table_the_voice_and_only_legal_requests():
    _, mind = converse(Library(), Desk(text("oi")), {"lines": ["Oi."]}, {"approved": [0]})
    instruction, table, shape = mind.seen[0]
    assert instruction.endswith("Fale manso.") and table["said"] == ["oi"] and table["offers"][1]["ref"] == "pick"
    pick = shape["anyOf"][0]["properties"]["calls"]["items"]["anyOf"][1]["properties"]
    assert pick["offer"]["enum"] == ["pick"]
    assert pick["args"]["properties"] == {"book": {"enum": ["Dom", "Iaiá"]}, "days": {"type": "integer"}}


@pytest.mark.parametrize(("line", "stays"), [
    ("Abre às 9h.", True), ("Abre às 8h.", False), ("Custa R$12,50.", True),
    ("Custa 12.", False), ("Custa 12,5} hoje", False), ("Separei 2.", True), ("Veja em loja.com/a.", True),
    ("Veja em outra.com/a.", False), ("Veja https://loja.com/a", False), ("Claro... já vejo.", True),
])
def test_number_and_link_need_a_source_even_if_the_model_approves(line, stays):
    assert reviewer(Mind({"approved": [0]}))((line,), TABLE) == (frozenset() if stays else {0})


@pytest.mark.parametrize("answer", [{"approved": []}, {"approved": ["0"]}, {"approved": [7]}, {}, None, TimeoutError()])
def test_a_line_nobody_approved_does_not_go_out(answer):
    out, _ = converse(Library(), Desk(text("oi")), {"lines": ["Oi."]}, answer)
    assert out.parts == (PROFILE.fallback, "Qual livro você quer?")


def test_only_the_two_yes_verdicts_authorize():
    said = {verdict: consent_reader(Mind({"verdict": verdict}))("resumo", ("depois eu vejo",)) for verdict in VERDICTS}
    assert {verdict for verdict, reading in said.items() if reading and reading[0]} == {"yes", "yes_and_more"}
    assert said["no"] == (False, False) and said["other"] is None
