"""As peças de IA do núcleo, com IA roteirizada: o que ela recebe, o que vale do que ela devolve e quantas idas custa."""

from __future__ import annotations

import json
import logging
from dataclasses import replace
from datetime import timedelta
from itertools import chain, repeat

import pytest

from shopman.shop.conversational.kernel.contracts import NOTE, Block, Offer, Receipt, Table
from shopman.shop.conversational.kernel.ears import CONSENT, REVIEW, VERDICTS, consent_reader, reviewer
from shopman.shop.conversational.kernel.model import INSTRUCTION, Attendant
from shopman.shop.conversational.kernel.turn import turn
from shopman.shop.conversational.kernel.wire import as_text

from .test_kernel_author import ARMED, NOW, PROFILE, Desk, Library, text

TABLE = Table(("quero 2",), (), ("abre às 9h; site loja.com/a; preço: R$ 12,50",), ("separado",), (), "")
PASS = {"lines": [{"line": 0, "approved": True, "why": ""}]}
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
                         PASS)
    assert store.loan and mind.roles == ["yes", "yes", "step", "review"] and "Das 9h às 18h." in out.parts[1:]


def test_a_change_costs_two_calls_and_three_if_the_model_speaks():
    out, mind = converse(Library(), Desk(text("quero o Dom")), PICK, {"lines": []})
    assert mind.roles == ["step", "step"] and out.ask
    out, mind = converse(Library(), Desk(text("quero o Dom")), PICK, {"lines": ["Boa escolha."]}, PASS)
    assert mind.roles == ["step", "step", "review"] and out.parts[1] == "Boa escolha."


def test_a_question_costs_two_calls():
    out, mind = converse(Library(), Desk(text("que horas?")), {"lines": ["Das 9h às 18h."]}, PASS)
    assert mind.roles == ["step", "review"] and out.parts == ("Das 9h às 18h.", "Qual livro você quer?")


def test_the_model_gets_the_table_the_voice_and_only_legal_requests():
    _, mind = converse(Library(), Desk(text("oi")), {"lines": ["Oi."]}, PASS)
    instruction, table, shape = mind.seen[0]
    assert instruction.endswith("Fale manso.") and table["said"] == ["oi"] and table["offers"][1]["ref"] == "pick"
    pick = shape["anyOf"][0]["properties"]["calls"]["items"]["anyOf"][1]["properties"]
    assert pick["offer"]["enum"] == ["pick"]
    assert pick["args"]["properties"] == {"book": {"enum": ["Dom", "Iaiá"]}, "days": {"type": "integer"}}


def test_giving_up_is_asked_for_and_wanting_nothing_more_is_not_giving_up():
    """Treino, c09: "ah deixa, não vou querer mais nada não" virou uma pergunta. "Não quero mais nada, só isso" é outra coisa."""
    (rule,) = [part for part in INSTRUCTION.split("\n- ") if part.startswith("Peça mudança só do que a pessoa quis")]
    rule = " ".join(rule.split())
    assert "Desistir do que já tinha pedido também é mudança: peça-a na hora, sem perguntar antes" in rule
    assert "não querer acrescentar nada não é desistir" in rule


def test_a_question_that_proposes_something_is_judged_by_the_table():
    """Treino, c03: "Gostaria de deixar as 2 ciabattas para sábado?", sem sábado na mesa, passava numa vez, caía em outra ou estourava o teto."""
    rule = " ".join(REVIEW.split())
    assert ("Aprove também cortesia, a frase que admite não saber e a pergunta à pessoa, mas a que propõe um item, um dia ou uma quantidade "
            "afirma que a casa os tem: só passa se a mesa mostra aquele item, naquele dia.") in rule and "cortesia, pergunta à pessoa" not in rule


def test_who_writes_knows_the_same_rule():
    """Propor sem consultar era barrado depois; medido, quem escreve passou de 9 para 0 em 30."""
    assert "- Não prometa nem ofereça o que ninguém pediu. Propor item, dia ou quantidade é afirmar que a casa tem: consulte antes." in INSTRUCTION


def test_who_is_barred_can_still_look_and_then_answer():
    """O que voltou não obriga a reescrever: ela consulta o que faltava, e a segunda revisão já julga com aquilo na mesa."""
    no = {"lines": [{"line": 0, "approved": False, "why": "a mesa não mostra a estante"}]}
    out, mind = converse(Library(), Desk(text("tem o Dom?")), {"lines": ["Gostaria de levar 2?"]}, no,
                         {"calls": [{"offer": "shelf", "args": {}}]}, {"lines": ["Temos 2 exemplares. Gostaria de levar?"]}, PASS)
    assert mind.roles == ["step", "review", "step", "step", "review"] and out.parts == ("Temos 2 exemplares. Gostaria de levar?",)
    assert "a mesa não mostra a estante" in mind.seen[2][1]["results"][0]["happened"]
    assert ["estante: 2 exemplares" in mind.seen[turn][1]["table"]["views"] for turn in (1, 4)] == [False, True]


@pytest.mark.parametrize(("line", "stays"), [
    ("Abre às 9h.", True), ("Abre às 8h.", False), ("Custa R$12,50.", True),
    ("Custa 12.", False), ("Custa 12,5} hoje", False), ("Separei 2.", True), ("Veja em loja.com/a.", True),
    ("Veja em outra.com/a.", False), ("Veja https://loja.com/a", False), ("Claro... já vejo.", True),
])
def test_number_and_link_need_a_source_even_if_the_model_approves(line, stays):
    why = reviewer(Mind(PASS))((line,), TABLE)
    assert why == {} if stays else why[0].startswith("a mesa não mostra ")


@pytest.mark.parametrize("answer", [
    {"lines": []}, {"lines": [{"line": 0, "approved": "true", "why": ""}]}, {"lines": [{"line": 7, "approved": True, "why": ""}]},
    {"lines": [{"line": 0, "approved": False, "why": "é de outro dia"}, *PASS["lines"]]}, {}, None, TimeoutError(),
])
def test_a_line_nobody_approved_does_not_go_out(answer):
    out, _ = converse(Library(), Desk(text("oi")), {"lines": ["Oi."]}, answer)
    assert out.parts == (PROFILE.fallback, "Qual livro você quer?")


def test_only_the_two_yes_verdicts_authorize():
    said = {verdict: consent_reader(Mind({"verdict": verdict}))("resumo", ("depois eu vejo",)) for verdict in VERDICTS}
    assert {verdict for verdict, reading in said.items() if reading and reading[0]} == {"yes", "yes_and_more"}
    assert said["no"] == (False, False) and said["other"] is None


def test_the_reason_reaches_who_writes_and_proves_nothing():
    """O recado leva o motivo e a frase; nem o número dela nem o recado contam como fato na volta."""
    no = {"lines": [{"line": 0, "approved": False, "why": "a mesa diz 9h, não 8h"}]}
    out, mind = converse(Library(), Desk(text("que horas?")), {"lines": ["Abre às 8h."]}, no, {"lines": ["Abre às 9h."]}, PASS)
    assert out.parts == ("Abre às 9h.", "Qual livro você quer?")
    assert "a mesa diz 9h, não 8h" in mind.seen[2][1]["results"][0]["happened"] and mind.seen[3][1]["table"]["results"] == []
    out, _ = converse(Library(), Desk(text("quanto?")), *({"lines": ["Custa 77."]}, PASS) * PROFILE.max_steps)
    assert out.parts == (PROFILE.fallback, "Qual livro você quer?")


@pytest.mark.parametrize(("desk", "answers", "who"), [
    ({}, (KeyError("x"), {"lines": []}), "step"),
    ({}, ({"lines": ["Oi."]}, KeyError("x"), PASS), "review"),
    (ARMED, (KeyError("x"), {"lines": []}), "reads"),
])
def test_who_fails_is_on_the_record_and_in_the_log(desk, answers, who, caplog, monkeypatch):
    monkeypatch.setattr(logging.getLogger("shopman"), "propagate", True)       # o projeto desliga, e o caplog ouve na raiz
    _, mind = converse(Library(book="Dom"), record := Desk(text("pode sim"), **desk), *answers)
    assert record.saved[-1][3].failures == ("KeyError",)
    heard = [entry for entry in caplog.records if entry.name.endswith("kernel.turn")]       # quantas cópias, depende de quem mais ouve o log
    assert heard and who in caplog.text and all("c1" in entry.getMessage() and entry.exc_info[0] is KeyError for entry in heard)


def test_speech_that_came_with_a_request_is_dropped_and_the_model_speaks_after_the_result():
    store = Library()
    out, mind = converse(store, Desk(text("quero o Dom")), PICK | {"lines": ["Dom custa 99."]}, {"lines": ["Boa escolha."]}, PASS)
    assert store.book == "Dom" and mind.roles == ["step", "step", "review"]
    assert out.parts[1] == "Boa escolha."
    assert "99" not in str(out.parts) and "99" not in str(mind.seen[1][1])


def test_what_the_shop_says_to_the_kernel_is_not_shown_to_the_mind():
    assert "sets" not in as_text(Offer("put", "act", "quanto fica", {"total": {"int": [0, 9]}}, True, "", False, sets=("total",)))


def test_who_writes_sees_each_request_beside_what_happened_and_the_reviewer_only_what_happened():
    """Treino r17, c04 e k21: a IA não via o que já tinha pedido, e pedia de novo. O pedido não é prova: a revisora não o lê."""
    out, mind = converse(Library(), Desk(text("quero o Dom")), PICK, {"lines": ["Boa escolha."]}, PASS)
    assert [seen[1]["results"] for seen in mind.seen[:2]] == [[], [{"requests": PICK["calls"], "happened": "separado Dom"}]]
    review = mind.seen[2][1]["table"]
    assert mind.roles[2] == "review" and review["results"] == ["separado Dom"] and "days" not in str({**review, "offers": []})
    assert out.parts[1] == "Boa escolha."


def test_a_number_only_the_request_has_proves_nothing():
    """"3 dias" está no pedido e em nenhum recibo: a frase não sai, mesmo com a IA aprovando."""
    out, mind = converse(Library(), Desk(text("quero o Dom")), PICK, {"lines": ["Fica com você por 3 dias."]}, PASS, {"lines": []})
    assert mind.seen[1][1]["results"][0]["requests"][0]["args"]["days"] == 3
    assert "3 dias" not in " ".join(out.parts) and "a mesa não mostra 3" in mind.seen[3][1]["results"][-1]["happened"]


def test_a_refused_request_is_shown_as_refused():
    """A da loja, a do núcleo e a da oferta fechada: cada recusa fica ao lado do seu pedido, e o recado sem pedido, sozinho."""
    renew, wrong = ({"calls": [{"offer": offer, "args": {}}]} for offer in ("renew", "pick"))
    _, mind = converse(Library(lent="Dom"), Desk(text("quero o Dom")), PICK, renew, {}, {"lines": []})
    assert [(one["requests"], one["happened"]) for one in mind.seen[3][1]["results"]] == [
        (PICK["calls"], "emprestado"), (renew["calls"], "renew recusado, nada mudou: Só dá para renovar na véspera."),
        ([], f"{NOTE}a sua resposta não chegou em um dos dois formatos: responda de novo.")]
    _, mind = converse(Library(), Desk(text("quero o Dom")), wrong, PICK, PICK, {"lines": []})
    assert [one["requests"] for one in mind.seen[3][1]["results"]] == [wrong["calls"], PICK["calls"], PICK["calls"]]
    assert ["Nada mudou" in one["happened"] for one in mind.seen[3][1]["results"]] == [True, False, True]


def test_the_requests_of_a_turn_do_not_come_back_in_the_next():
    """Nem no turno seguinte, nem quando o turno caiu e recomeça: do que já se fez, volta só o recibo."""
    store = Library()
    converse(store, Desk(text("quero o Dom")), PICK, {"lines": []})
    _, mind = converse(store, Desk(text("que horas?", id="m2")), {"lines": ["Das 9h às 18h."]}, PASS)
    assert mind.seen[0][1]["results"] == []
    done = (("m1:1", Receipt("applied", Block("Separei Dom.", "separado Dom"))),)
    _, mind = converse(store, Desk(text("quero o Dom"), done=done), {"lines": []})
    assert mind.seen[0][1]["results"] == [{"requests": [], "happened": "separado Dom"}]


def test_the_answer_of_the_person_is_not_a_request_of_who_writes():
    more = {"meant": "aceita", "besides": "a hora", "verdict": "yes_and_more"}
    _, mind = converse(Library(book="Dom"), Desk(text("pode; que horas abre?"), **ARMED), more, more, {"lines": ["Das 9h às 18h."]}, PASS)
    assert mind.seen[2][1]["results"] == [{"requests": [], "happened": "registrado"}]


def test_who_writes_is_told_that_a_request_is_not_a_fact():
    told = " ".join(INSTRUCTION.split())
    assert ("- `results`: os pedidos que você já fez neste turno (`requests`) e o que houve com eles (`happened`), na ordem. Pedido não prova nada: "
            "o fato é o que está em `happened`. O que você consultou está em `views`.") in told and "nesta ordem: cada `happened`, nas palavras" in told


HALF = replace(TABLE, said=("umas 10 e meia, dá?",))


@pytest.mark.parametrize(("line", "why"), [
    ("Às 10h30 ainda não está pronta.", ""),
    ("Às 11h30 fica pronta.", "a mesa não mostra 11h30"), ("Às 10h45 fica pronta.", "a mesa não mostra 10h45"),
    ("Custa R$ 30.", "a mesa não mostra 30"), ("Custa R$ 10,30.", "a mesa não mostra 10,30"), ("Temos 30.", "a mesa não mostra 30"),
])
def test_the_half_hour_the_person_said_is_that_hour_and_nothing_else(line, why):
    """31/12: "umas 10 e meia" barrava "às 10h30", que é verdade. O 30 sozinho e o preço continuam sem fonte."""
    assert reviewer(Mind(PASS))((line,), HALF).get(0, "") == why


def test_the_note_quotes_the_whole_word_the_table_lacks():
    """"A mesa não mostra 30" não dizia o que trocar, e a mesma frase voltava até acabar o prazo."""
    assert reviewer(Mind(PASS))(("Das 10h30 às 11h45, por R$12,50 ou R$13,50.",), TABLE) == {0: "a mesa não mostra 10h30, 11h45, R$13,50"}


CUT, NO = TimeoutError(), {"lines": [{"line": 0, "approved": False, "why": "é de outro dia"}]}


@pytest.mark.parametrize(("answers", "roles", "said"), [
    ((CUT, PASS), ["step", "review", "review"], True),                                                     # cortada, e depois aprovada: sai
    ((CUT, CUT, {"lines": []}), ["step", "review", "review", "step"], False),                              # duas vezes: volta a quem escreve
    ((CUT, NO, {"lines": []}), ["step", "review", "review", "step"], False),
    ((NO, {"lines": []}), ["step", "review", "step"], False),                                              # o não nunca se repete
])
def test_a_line_nobody_read_is_read_once_more_before_it_goes_back(answers, roles, said):
    out, mind = converse(Library(), Desk(text("que horas?")), {"lines": ["Das 9h às 18h."]}, *answers)
    assert mind.roles == roles and ("Das 9h às 18h." in out.parts) is said
    assert mind.seen[1][1] == mind.seen[2][1] or roles[2] == "step"        # a mesma fala, com a mesma mesa
    if not said:
        assert ("não deu para conferir" if answers[1] is CUT else "é de outro dia") in mind.seen[-1][1]["results"][0]["happened"]


def test_past_the_deadline_nobody_reads_it_again():
    mind, desk = Mind({"lines": ["Das 9h às 18h."]}, CUT), Desk(text("que horas?"))
    clock = chain([NOW, NOW], repeat(NOW + timedelta(seconds=PROFILE.deadline_s))).__next__        # o prazo acaba durante a conferência
    turn("c1", store=Library(), model=Attendant(mind, ""), shelf=desk, profile=PROFILE, clock=clock, checks=(reviewer(mind),), readers=())
    assert mind.roles == ["step", "review"] and desk.saved[-1][2].parts[0] == PROFILE.fallback
