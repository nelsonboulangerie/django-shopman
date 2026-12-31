"""Os testes curtos de quem escreveu o núcleo. A loja de brinquedo empresta livros; não vende nada."""

from __future__ import annotations

import ast
import sys
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from random import Random

import pytest

from shopman.shop.conversational.kernel import contracts
from shopman.shop.conversational.kernel.contracts import (
    Answer,
    Ask,
    Block,
    Call,
    Conversation,
    Inbound,
    Offer,
    Profile,
    Receipt,
    Say,
    View,
)
from shopman.shop.conversational.kernel.turn import turn
from shopman.shop.conversational.kernel.wire import read_step

NOW = datetime(2026, 1, 5, 12, tzinfo=UTC)
PROFILE = Profile(max_steps=4, deadline_s=20, settle_s=3, fallback="Tive um tropeço aqui.")
BARE = {"clock": lambda: NOW, "checks": (), "readers": ()}
YES = (lambda shown, said: (True, False),) * 2
NO = (lambda shown, said: (False, False),) * 2


@dataclass
class Library:
    """Empréstimo: escolher o livro completa o pedido, e a loja pergunta se registra."""

    book: str = ""
    days: int = 0
    topic: str = ""
    refusals: int = 0
    closed: bool = False
    loan: str = ""
    lent: str = ""
    warning: bool = False
    applied: dict = field(default_factory=dict)
    doubts: int = 0
    slots: list = field(default_factory=list)

    @property
    def ask(self) -> Ask | None:
        if not self.book or self.loan or self.warning or self.closed:
            return None
        text = f"Empréstimo de {self.book} para Ana Lima. Posso registrar?"
        return Ask(f"loan:{self.book}{self.refusals or ''}", "consent", Block(text, f"resumo de {self.book}"), (("yes", "Registrar"), ("no", "Agora não")), self.topic)

    def look(self, who, ref, args) -> View:
        if ref == "shelf":
            return View("estante: 2 exemplares", (), (), None, "")
        state = Block(f"Livro: {self.book or 'nenhum'}. Registrado: {self.loan or 'não'}.", "estado")
        warning = (Block("Este livro tem idade mínima.", "aviso", sole=True),) if self.warning else ()
        offers = (
            Offer("shelf", "look", "ver a estante", {}, True, "", False),
            Offer("pick", "act", "escolher", {"book": {"enum": ["Dom", "Iaiá"]}, "days": {"int": [1, 7]}}, True, "", False),
            Offer("renew", "act", "renovar", {}, False, "Só dá para renovar na véspera.", False),
        )
        missing = "Ainda não registrei." if self.ask else "Qual livro você quer?"
        return View("a raiz: 9h às 18h", (state, *warning), offers, self.ask, missing)

    def act(self, who, change, *, slot) -> Receipt:
        self.slots.append(slot)
        if slot not in self.applied:
            if isinstance(change, Answer):
                if not self.ask or change.ask != self.ask.id:
                    return Receipt("refused", Block("Essa pergunta já passou.", "pergunta vencida"))
                if change.value in (True, "yes"):
                    self.loan = "E1"
                    self.applied[slot] = Receipt("applied", Block("Registrado para Ana Lima.", "registrado"))
                else:
                    self.closed, self.refusals = True, self.refusals + 1
                    self.applied[slot] = Receipt("applied", Block("Tudo bem, não registrei.", "recusado"))
            elif change[-1].args["book"] == self.lent:
                return Receipt("refused", Block("Esse saiu.", "emprestado"))
            else:
                self.closed = False
                self.book, self.days = change[-1].args.values()
                separated = Block(f"Separei {self.book}.", f"separado {self.book}")
                self.applied[slot] = Receipt("applied", separated, self.topic)
        if self.doubts:
            self.doubts -= 1
            return Receipt("unknown", Block("Estou conferindo.", "incerto"))
        return self.applied[slot]


class Script:
    def __init__(self, *steps):
        self.steps, self.tables = list(steps), []

    def step(self, table):
        self.tables.append(table)
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


class Desk:
    def __init__(self, *pending, **talk):
        base = Conversation(7, "auto", pending, "", None, "", (), "transported", ())
        self.talk, self.saved, self.refuses = replace(base, **talk), [], 0

    def load(self, key):
        return self.talk

    def save(self, expected_rev, consumed, out, record):
        self.saved.append((expected_rev, consumed, out, record))
        self.refuses -= 1
        return self.refuses < 0


def text(words, at=NOW, id="m1"):
    return Inbound(id, at, "text", words)


def run(store, desk, *steps, **options):
    model = Script(*steps)
    turn("c1", store=store, model=model, shelf=desk, **{**BARE, "profile": PROFILE, **options})
    _rev, _consumed, out, record = desk.saved[-1]
    return out, record, model


def pick(book="Dom", days=3):
    return (Call("pick", {"book": book, "days": days}),)


ARMED = {"armed": "loan:Dom", "armed_at": NOW - timedelta(seconds=10), "shown": "resumo de Dom"}


HERE = Inbound("l1", NOW, "sealed:place", value="Rua A")

@dataclass
class Asks(Library):
    """Pede um lugar até recebê-lo; depois segue como a biblioteca. O recibo de um dado fica na vaga da entrada."""

    place: str = ""

    @property
    def ask(self):
        return Library.ask.fget(self) if self.place else Ask("place", "sealed:place", Block("Onde você está?", "lugar"), ())

    def act(self, who, change, *, slot):
        if slot not in self.applied and isinstance(change, Answer) and change.ask == "place":
            self.place = change.value
            self.applied[slot] = Receipt("applied", Block(f"Anotei {change.value}.", "lugar anotado"))
        return self.applied[slot] if slot in self.applied else super().act(who, change, slot=slot)


ASKED = {"armed": "place", "armed_at": NOW - timedelta(seconds=10)}


def test_speech_goes_out_and_the_store_closes_with_what_is_missing():
    out, record, _ = run(Library(), Desk(text("que horas?")), Say(("Abrimos das 9h às 18h.",)))
    assert out.parts == ("Abrimos das 9h às 18h.", "Qual livro você quer?")
    assert out.ask is None and record.reasons == ()


def test_change_that_completes_and_silence_let_the_store_ask():
    store = Library()
    out, record, _ = run(store, Desk(text("quero o Dom")), pick(), Say(()))
    assert out.parts == ("Separei Dom.", store.ask.block.text)      # quem conta a mudança é o recibo, uma vez
    assert out.ask == store.ask and record.acts == (("m1:1", "applied"),) and record.reasons == ()
    assert "Ana Lima" not in out.read


def test_the_answer_and_the_new_question_go_together_and_it_arms():
    store = Library()
    out, _, _ = run(store, Desk(text("quero o Dom; que horas abre?")), pick(), Say(("Das 9h às 18h.",)))
    assert out.parts == ("Separei Dom.", "Das 9h às 18h.", store.ask.block.text) and out.ask == store.ask


def test_one_message_one_question():
    out, _, _ = run(Library(), Desk(text("quero o Dom")), pick(), Say(("Quer outro também?",)))
    assert out.parts == ("Separei Dom.", "Quer outro também?", "Ainda não registrei.") and out.ask is None


def test_a_question_that_waited_comes_back_beside_speech():
    store = Library(book="Dom")
    out, _, _ = run(store, Desk(text("pode fechar")), Say(("Claro.",)))
    assert out.parts == ("Claro.", store.ask.block.text) and out.ask == store.ask


def test_what_the_check_cuts_goes_back_to_the_model():
    no_digits = (lambda lines, table: {i: "sem número" for i, line in enumerate(lines) if "3" in line},)
    out, record, model = run(Library(), Desk(text("oi")), Say(("Oi.", "Custa 3.")), Say(("Oi.",)), checks=no_digits)
    assert out.parts == ("Oi.", "Qual livro você quer?") and record.reasons == () and record.cut == ("Custa 3.",)
    assert model.tables[1].results[0].endswith("Motivo: sem número. Frase: Custa 3.")
    out, record, model = run(Library(), Desk(text("oi")), *(Say(("Oi.", "Custa 3.")),) * 4, checks=no_digits)
    assert out.parts == ("Oi.", "Qual livro você quer?") and record.reasons == ()      # o que passou sai, uma vez, sem a frase da casa
    assert model.tables[1].views[-1] == "Estas frases já vão na mensagem: Oi. Escreva só o que falta, sem repeti-las."


def _judge(unread=(), refused=()):
    """A conferência que não leu umas frases e recusou outras, pela palavra que está nelas."""
    def check(lines, table):
        return {i: contracts.UNREAD if any(word in line for word in unread) else "não" for i, line in enumerate(lines)
                if any(word in line for word in (*unread, *refused))}
    return (check,)


def _late(steps):
    """O relógio em que o prazo vence depois de ``steps`` idas."""
    return iter((NOW,) * (steps + 1) + (NOW + timedelta(seconds=PROFILE.deadline_s),) * 9).__next__


@pytest.mark.parametrize(("spoken", "parts"), [
    (("Oi.", "Não temos Iaiá."), ("Oi.", PROFILE.fallback, "Qual livro você quer?")),
    (("Não temos Iaiá.", "Gostaria do Dom?"), (PROFILE.fallback, "Qual livro você quer?")),        # sem a primeira, a segunda diria outra coisa
    (("Não temos Iaiá.",), (PROFILE.fallback, "Qual livro você quer?")),
])
def test_what_nobody_read_ends_the_turn_and_the_house_says_something_is_missing(spoken, parts):
    """31/12: a conferência repete a leitura; se nem assim leu, escrever tudo de novo é a mesma sorte, e mais espera."""
    out, record, model = run(Library(), Desk(text("tem Iaiá?")), Say(spoken), checks=_judge(unread=["Iaiá"]))
    assert out.parts == parts and record.reasons == ("unread",) and len(model.tables) == 1 and "Não temos Iaiá." in record.cut


MIXED = Say(("Oi.", "Não temos Iaiá.", "Custa 3."))        # uma não lida e uma recusada: volta a quem escreve


@pytest.mark.parametrize(("steps", "clock"), [
    ((MIXED,), _late(1)),                                                            # a hora acabou
    ((MIXED,) * PROFILE.max_steps, lambda: NOW),                                     # as idas acabaram
    ((MIXED, *(Say(("Custa 3.",)),) * (PROFILE.max_steps - 1)), lambda: NOW),        # não lida numa ida, e as outras não a disseram
    ((MIXED, Say(())), lambda: NOW),                                                 # quem escreve se calou sobre ela
])
def test_a_line_nobody_read_never_vanishes_when_the_turn_ends(steps, clock):
    out, record, _ = run(Library(), Desk(text("tem Iaiá?")), *steps, checks=_judge(["Iaiá"], ["3"]), clock=clock)
    assert out.parts == ("Oi.", PROFILE.fallback, "Qual livro você quer?") and record.reasons == ("unread",)


def test_the_line_said_again_and_read_is_not_missing():
    out, record, model = run(Library(), Desk(text("tem Iaiá?")), MIXED, Say(("Iaiá saiu.",)), checks=_judge(["Não temos"], ["3"]))
    assert out.parts == ("Oi.", "Iaiá saiu.", "Qual livro você quer?") and record.reasons == () and len(model.tables) == 2


class Whole(Library):
    """A loja que só deixa sair a fala inteira."""

    def look(self, who, ref, args):
        return replace(super().look(who, ref, args), whole=True)


REFUSED = Say(("Oi.", "Custa 3."))


@pytest.mark.parametrize(("steps", "late"), [((REFUSED,), True), ((REFUSED,) * PROFILE.max_steps, False)])
def test_a_refusal_never_mended_stops_the_speech_only_where_the_store_wants_it_whole(steps, late):
    """A recusada pode ser a que fala do ingrediente. O recibo é da casa, e sai sempre."""
    for store, parts, reasons in ((Library(), ("Oi.", "Qual livro você quer?"), ()),
                                  (Whole(), (PROFILE.fallback, "Qual livro você quer?"), ("silent",))):
        out, record, model = run(store, Desk(text("oi")), *steps, checks=_judge(refused=["3"]), clock=_late(1) if late else lambda: NOW)
        assert out.parts == parts and record.reasons == reasons and len(model.tables) == len(steps)
    store = Whole()
    out, _, _ = run(store, Desk(text("quero o Dom")), pick(), REFUSED, checks=_judge(refused=["3"]), clock=_late(2))
    assert out.parts == ("Separei Dom.", PROFILE.fallback, store.ask.block.text)


def test_while_there_is_time_a_refusal_goes_back_even_where_the_store_wants_it_whole():
    out, record, model = run(Whole(), Desk(text("oi")), REFUSED, Say(("Custa pouco.",)), checks=_judge(refused=["3"]))
    assert out.parts == ("Oi.", "Custa pouco.", "Qual livro você quer?") and record.reasons == ()
    assert "Motivo: não. Frase: Custa 3." in model.tables[1].results[0]


@pytest.mark.parametrize(("steps", "clock"), [((Say(("Oi.", "Não temos Iaiá.")),), lambda: NOW), ((MIXED,), _late(1))])
def test_the_store_that_wants_the_whole_speech_gets_only_the_house(steps, clock):
    out, record, _ = run(Whole(), Desk(text("tem Iaiá?")), *steps, checks=_judge(["Iaiá"], ["3"]), clock=clock)
    assert out.parts == (PROFILE.fallback, "Qual livro você quer?") and record.reasons == ("unread",)
    out, record, _ = run(Whole(), Desk(text("oi")), Say(("Oi.", "Dom está aqui.")))
    assert out.parts == ("Oi.", "Dom está aqui.", "Qual livro você quer?") and record.reasons == ()


def test_a_refusal_is_a_refusal_even_if_another_check_did_not_read():
    checks = (*_judge(refused=["3"]), *_judge(unread=["3"]))
    for order in (checks, checks[::-1]):
        out, record, model = run(Library(), Desk(text("oi")), Say(("Custa 3.",)), Say(("Oi.",)), checks=order)
        assert out.parts == ("Oi.", "Qual livro você quer?") and record.reasons == () and "Motivo: não. Frase: Custa 3." in model.tables[1].results[0]


def test_what_comes_after_a_refused_sentence_is_not_kept():
    """Treino r14 e r15, c17 e k17: recusada a lista ("Temos três croques: …"), "Qual deles gostaria?" iria antes dela, ou sem ela."""
    cut = (lambda lines, table: {i: "não" for i, line in enumerate(lines) if "três" in line},)
    out, _, model = run(Library(), Desk(text("um dom")), Say(("Temos três.", "Qual deles?")), Say(("Temos dois: Dom e Iaiá.", "Qual deles?")), checks=cut)
    assert out.parts == ("Temos dois: Dom e Iaiá.", "Qual deles?") and "já vão na mensagem" not in "".join(model.tables[1].views)


def test_what_was_kept_is_not_judged_again_and_counts_as_said():
    seen = []

    def check(lines, table):
        seen.append((lines, "já vão na mensagem: Quer ver?" in "".join(table.views)))
        return {i: "não" for i, line in enumerate(lines) if "3" in line}

    out, _, _ = run(Library(), Desk(text("oi")), Say(("Quer ver?", "Custa 3.")), Say(("Quer ver?", "Abrimos às 9h.")), checks=(check,))
    assert seen == [(("Quer ver?", "Custa 3."), False), (("Abrimos às 9h.",), True)] and out.parts == ("Quer ver?", "Abrimos às 9h.")


def test_the_same_question_comes_back_when_the_model_has_nothing_to_say():
    store = Library(book="Dom")
    out, _, _ = run(store, Desk(text("hein"), **ARMED), Say(()))
    assert out.parts == (store.ask.block.text,) and out.ask == store.ask


def test_a_sealed_question_does_not_wait_for_the_model():
    class Place(Library):
        ask = Ask("place", "sealed:place", Block("Onde você está?", "pede o lugar"), ())

    out, _, _ = run(Place(), Desk(text("oi")), Say(("Qual livro?",)))
    assert out.parts == ("Qual livro?", "Onde você está?") and out.ask == Place.ask


def test_a_warning_that_appears_during_the_check_still_silences_the_model():
    store = Library(book="Dom")
    warns = (lambda lines, table: setattr(store, "warning", True) or {},)
    out, _, _ = run(store, Desk(text("tudo bem?")), *(Say(("Fique tranquila.",)),) * 2, checks=warns)
    assert out.parts == ("Este livro tem idade mínima.", "Qual livro você quer?")


def test_what_was_said_before_a_later_request_does_not_go_out():
    cut = (lambda lines, table: {1: "não"},)
    steps = (Say(("Não mudei nada.", "Custa 3.")), pick(), RuntimeError())
    out, _, _ = run(Library(), Desk(text("quero o Dom")), *steps, checks=cut)
    assert out.parts[:2] == ("Separei Dom.", PROFILE.fallback)


def test_an_answered_question_shows_the_state_even_if_it_was_not_the_last_message():
    out, _, _ = run(Library(book="Dom"), Desk(Inbound("b1", NOW, "choice", ask="loan:Dom", value="yes")))
    assert out.parts[:2] == ("Registrado para Ana Lima.", "Livro: Dom. Registrado: E1.")


def test_after_an_answer_the_same_question_comes_back_with_only_its_last_line():
    class Long(Library):
        @property
        def ask(self):
            ask = super().ask
            return ask and replace(ask, block=Block(f"Livro: {self.book}.\nPrazo: {self.days} dias. Posso registrar?", "o livro\no prazo; a casa pergunta se registra"))

    store = Long(book="Dom", days=3, topic="loan")
    out, _, _ = run(store, Desk(text("que horas abre?"), **ARMED), Say(("Das 9h às 18h.",)))
    assert out.parts == ("Das 9h às 18h.", "Prazo: 3 dias. Posso registrar?") and out.ask == store.ask
    assert out.read.endswith("\no prazo; a casa pergunta se registra") and "Livro" not in "".join(out.parts)

    out, _, _ = run(store, Desk(text("e aí?"), **ARMED), Say(("Gostaria de outro?",)))      # a IA perguntou: a da casa espera
    assert out.parts == ("Gostaria de outro?", "Ainda não registrei.") and out.ask is None
    out, _, _ = run(store, Desk(text("e aí?"), **{**ARMED, "armed": "loan:Iaiá"}), Say(("Das 9h às 18h.",)))      # mudou por fora: inteira
    assert out.parts[-1] == store.ask.block.text and out.ask == store.ask
    out, _, _ = run(store, Desk(text("quero o Dom por 3 dias"), **ARMED), pick(), Say(("Claro.",)))      # a curta não conta o que o recibo conta
    assert out.parts == ("Separei Dom.", "Claro.", "Prazo: 3 dias. Posso registrar?")


@pytest.mark.parametrize(("late", "readers", "registers"), [(0, 2, True), (8, 2, False), (0, 1, False)])
def test_written_yes(late, readers, registers):
    store, armed_at = Library(book="Dom"), ARMED["armed_at"] + timedelta(seconds=late)
    run(store, Desk(text("sim"), **{**ARMED, "armed_at": armed_at}), Say(("Certo.",)), readers=YES[:readers])
    assert bool(store.loan) is registers


@pytest.mark.parametrize("other", [NO[0], lambda shown, said: None])
def test_every_reader_must_agree(other):
    store = Library(book="Dom")
    run(store, Desk(text("sim"), **ARMED), Say(("Certo.",)), readers=(*YES, other))
    assert not store.loan


def test_a_yes_with_something_else_registers_and_the_model_answers_the_rest():
    store = Library(book="Dom")
    readers = (*YES, lambda shown, said: (True, True))
    out, _, model = run(store, Desk(text("sim; que horas abre?"), **ARMED), Say(("Das 9h às 18h.",)), readers=readers)
    assert store.loan and model.tables[0].results == ("registrado",)
    assert (out.parts[0], out.parts[2]) == ("Registrado para Ana Lima.", "Das 9h às 18h.")      # o retrato vai com o recibo


def test_button_alone_executes_and_with_speech_goes_to_the_model():
    press = Inbound("b1", NOW, "choice", ask="loan:Dom", value="yes")
    store = Library(book="Dom")
    out, _, model = run(store, Desk(press, **ARMED))
    assert store.loan and not model.tables and out.parts[0] == "Registrado para Ana Lima."

    store = Library(book="Dom")
    _, _, model = run(store, Desk(press, text("espera, troca", id="m2"), **ARMED), Say(("Troco por qual?",)))
    assert not store.loan and model.tables[0].said == ("Registrar", "espera, troca")


def test_resuming_is_the_same_as_not_having_fallen():
    store, desk = Library(lent="Iaiá"), Desk(text("quero o Iaiá; se não der, o Dom"))
    desk.refuses = 1
    run(store, desk, pick("Iaiá"), pick("Dom"), Say(()))
    assert store.slots == ["m1:1", "m1:1"]                  # a recusa não ocupa a vaga
    desk.talk = replace(desk.talk, done=tuple(store.applied.items()))
    out, _, model = run(store, desk, Say(()))
    assert model.tables[0].results == ("separado Dom",) and out.parts[0] == "Separei Dom."
    run(store, desk, pick("Dom", days=2), Say(()))
    assert store.slots[-1] == "m1:2"                         # a mudança seguinte é outra, em qualquer ordem


def test_refused_step_changes_nothing_and_tells_why():
    store = Library()
    out, _, model = run(store, Desk(text("renova")), (*pick(), Call("renew", {})), Say(("Não consigo hoje.",)))
    assert not store.book and "renew" in model.tables[1].results[0]
    assert out.parts == ("Só dá para renovar na véspera.", "Não consigo hoje.", "Qual livro você quer?")


def test_event_does_not_let_the_model_act():
    store = Library()
    out, _, model = run(store, Desk(Inbound("e1", NOW, "event")), pick(), Say(("Novidade.",)))
    assert not store.book and [offer.ref for offer in model.tables[0].offers] == ["shelf"]
    assert out.parts == ("Livro: nenhum. Registrado: não.", "Novidade.", "Qual livro você quer?")


def test_store_warning_silences_the_model():
    boom = (lambda lines, table: 1 / 0,)       # nem se confere o que não vai sair
    store = Library(book="Dom", warning=True)
    out, record, _ = run(store, Desk(text("tudo bem?")), Say(("Fique tranquila.",)), checks=boom)
    assert out.parts == ("Este livro tem idade mínima.", "Qual livro você quer?") and record.reasons == ()


@pytest.mark.parametrize(("steps", "options", "reason"), [
    ((RuntimeError(),), {}, "silent"),
    (((Call("shelf", {}),),) * 4, {}, "silent"),
    ((), {"clock": iter((NOW, NOW + timedelta(seconds=20))).__next__}, "silent"),
    ((Say(("Custa 3.",)),) * 4, {"checks": (lambda lines, table: {0: "não"},)}, "silent"),
])
def test_never_silent(steps, options, reason):
    out, record, _ = run(Library(), Desk(text("oi")), *steps, **options)
    assert out.parts == (PROFILE.fallback, "Qual livro você quer?") and record.reasons == (reason,)


def test_unknown_is_repeated_once_in_the_same_slot():
    store = Library(doubts=1)
    _, record, _ = run(store, Desk(text("quero o Dom")), pick(), Say(()))
    assert record.acts == (("m1:1", "applied"),) and record.reasons == ()
    _, record, _ = run(Library(doubts=2), Desk(text("quero o Dom")), pick(), Say(("Já vejo.",)))
    assert record.acts == (("m1:1", "unknown"),) and record.reasons == ("unknown",)


def test_person_in_charge_and_loose_answer():
    desk = Desk(text("oi"), owner="person")
    out, _, model = run(Library(), desk)
    assert out is None and not model.tables and desk.saved[0][:2] == (7, ("m1",))
    out, record, _ = run(Library(), Desk(Inbound("l1", NOW, "sealed:place", value={"lat": 1})))
    assert PROFILE.fallback in out.parts and record.reasons == ("unheard",)


def test_what_had_no_destination_does_not_erase_the_answer_to_the_rest():
    out, record, _ = run(Library(), Desk(HERE, text("que horas abre?", id="m2")), Say(("Das 9h às 18h.",)))
    assert out.parts == ("Das 9h às 18h.", PROFILE.fallback, "Qual livro você quer?") and record.reasons == ("unheard",)


def test_button_applied_before_an_interruption_keeps_its_receipt_when_speech_arrives():
    store, desk = Library(book="Dom"), Desk(Inbound("b1", NOW, "choice", ask="loan:Dom", value="yes"), **ARMED)
    desk.refuses = 1
    run(store, desk)
    pending = (*desk.talk.pending, text("obrigada", id="m2"))
    desk.talk = replace(desk.talk, pending=pending, done=tuple(store.applied.items()))
    out, record, _ = run(store, desk, Say(("Boa leitura!",)))
    assert (out.parts[0], out.parts[2]) == ("Registrado para Ana Lima.", "Boa leitura!") and record.reasons == ()


def test_a_secret_without_id_answers_the_armed_question_once():
    for done in ((), (("l1", Receipt("applied", Block("Anotei Rua A.", "lugar anotado"))),)):
        store = Asks(applied=dict(done), place="Rua A" if done else "")
        out, record, _ = run(store, Desk(HERE, **ASKED, done=done))
        assert record.reasons == () and out.parts[0] == "Anotei Rua A." and out.parts.count("Anotei Rua A.") == 1
        store = Asks(applied=dict(done), place="Rua A" if done else "")
        _, _, model = run(store, Desk(HERE, text("cheguei", id="m2"), **ASKED, done=done), Say(("Oi.",)))
        assert model.tables[0].results == ("lugar anotado",)
    _, record, _ = run(Asks(), Desk(HERE, armed="place", armed_at=NOW))      # veio antes de dar tempo de ler
    assert not record.acts and record.reasons == ("unheard",)
    _, record, _ = run(Library(book="Dom"), Desk(HERE, **ARMED))             # outra pergunta não recebe o lugar
    assert not record.acts and record.reasons == ("unheard",)


def test_a_request_that_came_with_speech_is_the_request():
    calls = [{"offer": "x", "args": {"n": 1}}]
    for lines in (["Já vi."], [], ["Um.", "Dois."]):
        assert read_step({"calls": calls, "lines": lines}) == read_step({"lines": lines, "calls": calls}) == (Call("x", {"n": 1}),)
    for answer in ({"calls": calls, "lines": None}, {"calls": calls, "lines": "Oi."}, {"calls": calls, "lines": [], "why": ""},
                   {"calls": calls, "why": ""}, {"calls": [], "lines": []}, {"calls": [{"offer": "x"}], "lines": ["Oi."]},
                   {"calls": [{**calls[0], "why": ""}]}):
        with pytest.raises(ValueError):
            read_step(answer)


def test_speech_that_came_with_no_request_is_the_speech():
    assert read_step({"calls": [], "lines": ["Oi."]}) == read_step({"lines": ["Oi."], "calls": []}) == Say(("Oi.",))
    for answer in ({"calls": []}, {"calls": [], "lines": []}, {"calls": [], "lines": [" "]}, {"calls": None, "lines": ["Oi."]},
                   {"calls": [], "lines": ["Oi."], "why": ""}):
        with pytest.raises(ValueError):
            read_step(answer)


def test_wire_reads_two_shapes_and_nothing_else():
    assert read_step({"lines": ["Oi."]}) == Say(("Oi.",)) and read_step({"lines": []}) == Say(())
    assert read_step({"calls": [{"offer": "x", "args": {"n": 1}}]}) == (Call("x", {"n": 1}),)
    for answer in ({"lines": None}, {"lines": [" "]}, {"calls": []}, [], "oi",
                   {"calls": [{"offer": "x"}]}, {"calls": [{"offer": 1, "args": {}}]}):
        with pytest.raises(ValueError):
            read_step(answer)


def test_kernel_is_small_and_pure():
    folder = Path(contracts.__file__).parent
    for path in folder.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            names = [alias.name for alias in node.names] if isinstance(node, ast.Import) else []
            names += [node.module or ""] if isinstance(node, ast.ImportFrom) and not node.level else []
            assert all(name.split(".")[0] in sys.stdlib_module_names and name != "re" for name in names), path
    assert len((folder / "turn.py").read_text().splitlines()) <= 500
    assert len((folder / "instruction.md").read_text().splitlines()) <= 60


EVENT = Inbound("e1", NOW, "event")
PRESS = Inbound("b1", NOW, "choice", ask="loan:Dom", value="yes")


@pytest.mark.parametrize("answer", [PRESS, text("sim")])
@pytest.mark.parametrize("first", [True, False])
def test_a_store_event_does_not_swallow_the_answer(answer, first):
    store = Library(book="Dom")
    lot = (EVENT, answer) if first else (answer, EVENT)
    out, _, model = run(store, Desk(*lot, **ARMED), Say(()), readers=YES)
    assert store.loan and model.tables[0].said == () and out.parts[0] == "Registrado para Ana Lima."


def test_an_event_alone_is_never_a_yes():
    store = Library(book="Dom")
    out, _, _ = run(store, Desk(EVENT, **ARMED), Say(()), readers=YES)
    assert not store.loan and out.ask == store.ask


def test_an_uncertain_result_ends_the_changes_of_the_turn():
    store = Library(doubts=2)
    out, record, model = run(store, Desk(text("quero o Dom")), pick(), pick("Iaiá"), Say(("Já vejo.",)))
    assert store.book == "Dom" and record.acts == (("m1:1", "unknown"),)
    assert [offer.ref for offer in model.tables[1].offers] == ["shelf"] and out.parts[:3] == ("Estou conferindo.", "Já vejo.", PROFILE.fallback)


class Priced(Library):
    price = "R$ 10"

    def look(self, who, ref, args):
        return replace(super().look(who, ref, args), read=f"custa {self.price}", missing=f"Custa {self.price}.")


def test_what_was_checked_against_a_table_that_changed_does_not_go_out():
    store = Priced()
    rises = (lambda lines, table: setattr(store, "price", "R$ 20") or {},)
    steps = ((Call("shelf", {}),), Say(("São R$ 10.",)), Say(("São R$ 20.",)))
    out, record, model = run(store, Desk(text("quanto?")), *steps, checks=rises)
    assert out.parts == ("São R$ 20.", "Custa R$ 20.") and record.reasons == () and "mudou" in model.tables[2].results[0]
    assert model.tables[2].views == ("custa R$ 20", *model.tables[2].views[1:])


def test_a_table_that_never_rests_ends_in_the_house_line_and_the_price_of_now():
    store = Priced()
    rises = (lambda lines, table: setattr(store, "price", store.price + "0") or {},)
    out, record, _ = run(store, Desk(text("quanto?")), *(Say(("São R$ 10.",)),) * 4, checks=rises)
    assert out.parts == (PROFILE.fallback, "Custa R$ 100000.") and record.reasons == ("silent",)


def test_when_the_model_falls_the_message_comes_from_the_table_of_now():
    store = Priced()

    class Falls:
        def step(self, table):
            store.price = "R$ 20"
            raise RuntimeError

    desk = Desk(text("quanto?"))
    turn("c1", store=store, model=Falls(), shelf=desk, profile=PROFILE, **BARE)
    assert desk.saved[0][2].parts == (PROFILE.fallback, "Custa R$ 20.")


def test_a_change_states_the_result_so_asking_again_after_a_fall_changes_nothing():
    store, desk = Library(), Desk(text("quero o Dom por 3 dias"))
    desk.refuses = 1
    run(store, desk, pick(), Say(()))
    desk.talk = replace(desk.talk, done=tuple(store.applied.items()))
    run(store, desk, pick(), Say(()))                        # a IA leu o recibo e pediu de novo assim mesmo
    assert store.slots == ["m1:1", "m1:2"] and (store.book, store.days) == ("Dom", 3)


@pytest.mark.parametrize("answer", [text("não, deixa"), Inbound("m1", NOW, "choice", ask="loan:Dom", value="no")])
def test_a_refusal_goes_to_the_store_by_the_same_path_and_the_question_stays_down(answer):
    store = Library(book="Dom")
    out, record, model = run(store, Desk(answer, **ARMED), readers=NO)
    assert record.acts == (("loan:Dom", "applied"),) and not model.tables and not store.loan
    assert out.parts == ("Tudo bem, não registrei.", "Livro: Dom. Registrado: não.", "Qual livro você quer?") and not out.ask
    out, _, _ = run(store, Desk(text("obrigada")), Say(()))
    assert out.parts == ("Qual livro você quer?",) and out.ask is None
    out, _, _ = run(store, Desk(text("pensei melhor: o Dom")), pick(), Say(()))     # quem pede de novo é perguntado de novo
    run(store, Desk(text("sim"), **{**ARMED, "armed": out.ask.id}), readers=YES)
    assert out.ask.id != "loan:Dom" and store.loan


def test_a_refusal_with_something_else_is_a_refusal_and_the_model_answers_the_rest():
    store = Library(book="Dom")
    readers = (NO[0], lambda shown, said: (False, True))
    out, _, model = run(store, Desk(text("não, obrigada. que horas abre?"), **ARMED), Say(("Das 9h às 18h.",)), readers=readers)
    assert not store.loan and model.tables[0].results == ("recusado",) and model.tables[0].ask == ""
    assert (out.parts[0], out.parts[2]) == ("Tudo bem, não registrei.", "Das 9h às 18h.") and out.ask is None


def test_the_question_that_tells_the_change_replaces_its_receipt():
    store = Library(topic="loan")
    out, _, model = run(store, Desk(text("quero o Dom")), pick(), Say(()))
    assert out.parts == (store.ask.block.text,) and model.tables[1].results == ("separado Dom",)
    out, _, _ = run(Library(topic="loan"), Desk(text("quero o Dom")), pick(), Say(("Mais algum?",)))
    assert out.parts == ("Separei Dom.", "Mais algum?", "Ainda não registrei.")      # sem a pergunta, o recibo conta
    store = Library(topic="loan", lent="Iaiá")
    out, _, _ = run(store, Desk(text("quero o Dom e o Iaiá")), pick(), pick("Iaiá"), Say(()))
    assert out.parts == ("Esse saiu.", store.ask.block.text)


def test_two_answers_in_one_lot_are_speech():
    store = Library(book="Dom")
    _, _, model = run(store, Desk(PRESS, replace(PRESS, id="b2"), **ARMED), Say(()))
    assert not store.loan and model.tables[0].said == ("Registrar", "Registrar")


def test_who_assembles_the_turn_must_say_who_checks():
    with pytest.raises(TypeError):
        turn("c1", store=Library(), model=Script(), shelf=Desk(text("oi")), profile=PROFILE, clock=lambda: NOW)


def test_a_question_that_wants_to_be_alone_silences_the_model():
    class Alone(Library):
        ask = Ask("place", "sealed:place", Block("Onde você está?", "pede o lugar", sole=True), ())

    out, _, _ = run(Alone(), Desk(text("oi")), Say(("Qual livro?",)))
    assert out.parts == ("Onde você está?",)


def test_the_same_consultation_is_on_the_table_once():
    shelf = (Call("shelf", {}),)
    _, _, model = run(Library(), Desk(text("o que tem?")), shelf, shelf, Say(("Dois livros.",)))
    assert model.tables[2].views.count("estante: 2 exemplares") == 1


def test_the_slot_of_a_change_counts_only_changes():
    store, desk = Asks(), Desk(HERE, text("quero o Dom", id="m2"), **ASKED)
    run(store, desk, pick(), pick("Iaiá"), Say(()))
    assert store.book == "Iaiá" and [slot for slot, _state in desk.saved[0][3].acts] == ["l1", "l1:1", "l1:2"]


@pytest.mark.parametrize("answered", ["loan:Dom", "place"])
def test_a_loose_answer_does_not_go_to_a_question_answered_in_another_lot(answered):
    store = Library(book="Dom", loan="E1", applied={answered: Receipt("applied", Block("Registrado para Ana Lima.", "registrado"))})
    out, record, _ = run(store, Desk(HERE, armed=answered, armed_at=NOW - timedelta(seconds=10)))
    assert not record.acts and record.reasons == ("unheard",) and "Registrado para Ana Lima." not in out.parts


def test_a_secret_that_arrives_while_the_yes_runs_is_not_an_answer_to_it():
    store, desk = Library(book="Dom"), Desk(text("sim"), **ARMED)
    desk.refuses = 1
    run(store, desk, readers=YES)
    desk.talk = replace(desk.talk, pending=(*desk.talk.pending, HERE), done=tuple(store.applied.items()))
    out, record, _ = run(store, desk, Say(()), readers=YES)
    assert store.loan and not record.acts and record.reasons == ("unheard",)
    assert (out.parts[0], out.parts[2]) == ("Registrado para Ana Lima.", PROFILE.fallback)


@pytest.mark.parametrize("ask", ["", "place"])
def test_two_secrets_never_share_a_receipt_with_or_without_a_fall(ask):
    store, desk = Asks(), Desk(replace(HERE, ask=ask), **ASKED)
    desk.refuses = 1
    run(store, desk)
    second = replace(HERE, id="l2", ask=ask, value="Rua B")
    desk.talk = replace(desk.talk, pending=(*desk.talk.pending, second), done=tuple(store.applied.items()))
    for resumed in (desk, Desk(*desk.talk.pending, **ASKED)):
        store = store if resumed is desk else Asks()
        out, record, _ = run(store, resumed)
        assert store.place == "Rua A" and record.reasons == ("unheard",)
        assert (out.parts[0], out.parts[2]) == ("Anotei Rua A.", PROFILE.fallback) and out.parts.count("Anotei Rua A.") == 1


def test_a_fall_does_not_hide_the_state_after_an_answered_question():
    store, desk = Asks(), Desk(replace(HERE, ask="place"))
    desk.refuses = 1
    first, _, _ = run(store, desk)
    desk.talk = replace(desk.talk, done=tuple(store.applied.items()))
    again, _, _ = run(store, desk)
    assert again == first and "Livro: nenhum. Registrado: não." in again.parts


def test_a_secret_with_the_id_of_a_question_of_another_kind_is_not_its_answer():
    store = Library(book="Dom")
    _, record, _ = run(store, Desk(replace(HERE, ask="loan:Dom"), **ARMED))
    assert not record.acts and not store.closed and record.reasons == ("unheard",)


def test_a_written_yes_to_a_question_that_changed_is_not_an_answer():
    store = Library(book="Dom")
    _, record, model = run(store, Desk(text("sim"), **{**ARMED, "armed": "loan:Iaiá"}), Say(()), readers=YES)
    assert not record.acts and not store.loan and model.tables[0].said == ("sim",)


def test_a_click_redone_after_a_fall_is_read_once():
    store, desk = Library(book="Dom"), Desk(PRESS, EVENT, **ARMED)
    desk.refuses = 1
    run(store, desk, Say(()))
    desk.talk = replace(desk.talk, done=tuple(store.applied.items()))
    _, _, model = run(store, desk, Say(()))
    assert model.tables[0].results == ("registrado",)


class Lent(Library):
    """O que falta é o mesmo que o recibo acabou de dizer."""

    def look(self, who, ref, args):
        return replace(super().look(who, ref, args), missing="Esse saiu.")


@pytest.mark.parametrize("steps, parts", [
    ((Say(()),), ("Esse saiu.",)), ((Say(("Esse saiu.", "Uma pena.")),), ("Uma pena.", "Esse saiu.")), ((KeyError(),) * 3, (PROFILE.fallback, "Esse saiu."))])
def test_the_same_phrase_goes_out_once_and_what_the_shop_asks_closes(steps, parts):
    out, _, _ = run(Lent(lent="Dom"), Desk(text("quero o Dom")), pick(), *steps)
    assert out.parts == parts


class Lacks(Library):
    """A loja sem pergunta de pé: o que falta é só o que ela diz para seguir."""

    ask = None
    due = "Para quando seria?"

    def look(self, who, ref, args):
        return replace(super().look(who, ref, args), missing=self.due)


PASSED = {"shown": f"Separei Dom.\n{Lacks.due}"}
OWN = {"shown": "Separei Dom.\nQue dia fica melhor?"}


@pytest.mark.parametrize("talk, steps, parts", [
    ({}, (pick(), Say(("Anotado.",))), ("Separei Dom.", "Anotado.", Lacks.due)),        # ninguém perguntou: a loja pergunta
    ({}, (pick(), Say(("Quer outro?",))), ("Separei Dom.", "Quer outro?")),
    ({}, (pick(), Say(())), ("Separei Dom.", Lacks.due)),
    (PASSED, (pick(), Say(())), ("Separei Dom.",)), (PASSED, (pick(), Say(("Anotado.",))), ("Separei Dom.", "Anotado.")),
    ({"shown": "Quer mais algum?"}, (pick(), Say(())), ("Separei Dom.", Lacks.due)),        # perguntaram, mas de outra coisa
    (OWN, (Say(("Custa R$ 25,00.",)),), ("Custa R$ 25,00.", Lacks.due)), (PASSED, (Say(("Obrigada!",)),), ("Obrigada!", Lacks.due)),        # nada mudou
    (PASSED, (Say(("Hoje ou sábado?",)),), ("Hoje ou sábado?",)), (PASSED, (Say(()),), (Lacks.due,)),
], ids=["só afirmou", "a IA perguntou", "calou", "deixou passar e calou", "deixou passar e afirmou", "outra pergunta", "preço", "só isso, obrigada",
        "nada mudou e a IA perguntou", "nada a dizer"])
def test_the_shop_closes_with_what_is_due_when_nobody_asked(talk, steps, parts):
    """Treino de 30/12: "Anotei a retirada para hoje." e nenhuma pergunta (f14, f03, f12). "Só isso, obrigada", com a sacola aberta, acabou em
    "Ficamos à disposição", e a pessoa saiu achando que pediu (c19). A que ela acabou de ler não volta ao lado de uma mudança."""
    out, record, _ = run(Lacks(), Desk(text("quero o Dom"), **talk), *steps)
    assert out.parts == parts and out.ask is None and record.reasons == ()


@pytest.mark.parametrize("ask, waits", [(None, ()), (Library(book="Dom").ask, (Lacks.due,))])
def test_the_question_of_a_receipt_is_the_question_of_the_message(ask, waits):
    class Which(Lacks):
        def act(self, who, change, *, slot):
            return Receipt("refused", Block("Há dois Doms. Qual deles?", "há mais de um"))

    Which.ask = ask
    out, _, _ = run(Which(), Desk(text("quero o Dom")), pick(), Say(("Um momento.",)))
    assert out.parts == ("Há dois Doms. Qual deles?", "Um momento.", *waits) and out.ask is None


def test_what_was_already_so_is_not_a_change_and_the_shop_asks_again():
    """Treino, k04: "centro", com o bairro já lá, podia acabar em "nada mudou.", sem o próximo passo."""
    class Settled(Lacks):
        def act(self, who, change, *, slot):
            return Receipt("applied", Block("Já estava assim: nada mudou.", "nada mudou"), moved=False)

    out, _, _ = run(Settled(), Desk(text("o Dom"), **PASSED), pick(), Say(()))
    assert out.parts == ("Já estava assim: nada mudou.", Lacks.due)


def test_the_reason_that_already_asks_what_is_due_stays_on_top():
    """O recibo que faz a pergunta não desce para o fim: ele pode ser o aviso de uma alergia."""
    class Closed(Lacks):
        def look(self, who, ref, args):
            return replace(super().look(who, ref, args), offers=(Offer("close", "act", "fechar", {}, False, self.due, True),))

    out, _, _ = run(Closed(), Desk(text("fecha")), (Call("close", {}),), Say(("Quase lá.",)))
    assert out.parts == (Lacks.due, "Quase lá.")


def test_the_answer_comes_before_what_the_house_sends_with_a_consultation():
    """Treino, k18: "ele leva leite?" abria com o aviso inteiro da cozinha, e o "leva, sim" vinha embaixo dele."""
    class Posted(Lacks):
        def look(self, who, ref, args):
            view = super().look(who, ref, args)
            return replace(view, blocks=(Block("O regulamento inteiro.", "regulamento"),)) if ref == "shelf" else view

    out, _, _ = run(Posted(), Desk(text("quero o Dom; tem multa?")), pick(), (Call("shelf", {}),), Say(("Tem multa, sim.",)))
    assert out.parts == ("Separei Dom.", "Tem multa, sim.", "O regulamento inteiro.", Lacks.due)


class Quiet(Library):
    """Não falta nada a esta loja: o que a consulta mostra, só a IA leu."""

    def look(self, who, ref, args):
        return replace(super().look(who, ref, args), missing="")


def test_silence_that_would_leave_the_person_without_an_answer_goes_back_to_the_model():
    steps = ((Call("shelf", {}),), Say(()), Say(("Restam 2 exemplares.",)))
    out, record, model = run(Quiet(), Desk(text("tem?")), *steps)
    assert out.parts == ("Restam 2 exemplares.",) and record.reasons == () and "sem resposta" in model.tables[2].results[0]
    out, record, _ = run(Quiet(), Desk(text("tem?")), *(Say(()),) * 4)
    assert out.parts == (PROFILE.fallback,) and record.reasons[0] == "silent"
    out, record, model = run(Quiet(), Desk(text("quero o Dom")), pick(), Say(()))      # a casa falou: calar vale
    assert record.reasons == () and len(model.tables) == 2 and out.ask


def test_a_check_that_points_outside_the_speech_cuts_nothing_else():
    out, record, _ = run(Library(), Desk(text("oi")), Say(("Oi.",)), checks=(lambda lines, table: {7: "não"},))
    assert out.parts == ("Oi.", "Qual livro você quer?") and record.cut == ()


def test_an_answer_out_of_form_goes_back_to_the_model():
    out, record, model = run(Library(), Desk(text("que horas?")), ValueError(), Say(("Das 9h às 18h.",)))
    assert out.parts == ("Das 9h às 18h.", "Qual livro você quer?") and record.reasons == () and record.failures == ("ValueError",)
    assert "formatos" in model.tables[1].results[0]


def test_a_model_that_is_down_is_asked_only_while_there_are_steps_and_time():
    down = [ConnectionError()] * 9
    out, record, model = run(Library(), Desk(text("oi")), *down)
    assert len(model.tables) == PROFILE.max_steps and out.parts == (PROFILE.fallback, "Qual livro você quer?")
    clock = iter((NOW, NOW, NOW + timedelta(seconds=PROFILE.deadline_s))).__next__
    _, record, model = run(Library(), Desk(text("oi")), *down, clock=clock)
    assert len(model.tables) == 1 and record.reasons == ("silent",)


def test_a_repeated_consultation_is_told_and_does_not_hold_what_came_with_it():
    shelf, store = Call("shelf", {}), Library()
    out, _, model = run(store, Desk(text("tem?")), (shelf,), (shelf,), Say(("Restam 2 exemplares.",)))
    assert model.tables[1].results == () and "já está em `views`" in model.tables[2].results[0]
    out, record, model = run(store, Desk(text("quero o Dom")), (shelf,), (shelf, *pick()), Say(()))
    assert store.book == "Dom" and record.acts == (("m1:1", "applied"),)
    assert model.tables[2].results == ("separado Dom",) and out.parts[0] == "Separei Dom."


def test_a_repeated_consultation_beside_a_new_one_opens_the_new_one():
    class Two(Library):
        def look(self, who, ref, args):
            view = super().look(who, "" if ref == "hours" else ref, args)
            return replace(view, read=ref, offers=(*view.offers, Offer("hours", "look", "a hora", {}, True, "", False)))

    shelf, hours = Call("shelf", {}), Call("hours", {})
    _, _, model = run(Two(), Desk(text("tem?")), (shelf,), (shelf, hours), Say(("Tem.",)))
    assert [view for view in model.tables[2].views if view in ("shelf", "hours")] == ["shelf", "hours"]


# ── a última palavra sobre cada coisa ────────────────────────────────────────


@dataclass
class Cart:
    """Uma sacola: o dia muda quanto cabe, e o que a pessoa evita se anota mesmo quando o resto se recusa."""

    has: dict = field(default_factory=dict)
    day: str = "hoje"
    avoids: set = field(default_factory=set)
    log: list = field(default_factory=list)

    def look(self, who, ref, args) -> View:
        number = {"int": [0, 99]}
        offers = (
            Offer("put", "act", "quanto fica", {"sku": {"enum": ["A", "B"]}, "total": number}, True, "", False, sets=("total",)),
            Offer("day", "act", "o dia", {"day": {"enum": ["hoje", "sábado"]}}, True, "", False, sets=("day",)),
            Offer("avoid", "act", "o que evita", {"about": {"enum": ["ovo", "leite"]}}, True, "", False),
            Offer("menu", "look", "o cardápio", {}, True, "", False),
            Offer("close", "act", "fechar", {}, bool(self.has), "Falta escolher.", False),
        )
        return View(f"{ref}: {self.has} {self.day}", (), offers, None, "")

    def act(self, who, change, *, slot) -> Receipt:
        asked = [(call.offer, *call.args.values()) for call in change]
        told = [f"Anotei {about[0]}." for ref, *about in asked if ref == "avoid"]
        self.avoids |= {about[0] for ref, *about in asked if ref == "avoid"}
        day = next((value for ref, *value in asked if ref == "day"), [self.day])[0]
        over = [sku for ref, *(sku, total) in (one for one in asked if one[0] == "put") if total > (50 if day == "sábado" else 28)]
        if over:
            text = " ".join([*told, f"De {over[0]}, consigo até 28."])
            self.log.append((change, "refused", text))
            return Receipt("refused", Block(text, f"recusado: {text}"))
        self.day = day
        self.has |= {sku: total for ref, *(sku, total) in (one for one in asked if one[0] == "put")}
        text = " ".join([*told, *(f"{' '.join(map(str, one))} feito." for one in asked if one[0] != "avoid")])
        self.log.append((change, "applied", text))
        return Receipt("applied", Block(text, text))


def put(sku, total):
    return Call("put", {"sku": sku, "total": total})


SATURDAY, EGGS, MENU, CLOSE = Call("day", {"day": "sábado"}), Call("avoid", {"about": "ovo"}), Call("menu", {}), Call("close", {})


def test_what_was_done_in_the_turn_is_not_done_again_with_another_result():
    """"Mais um": a sacola já mostra 3, a fala ainda diz "mais um", e a IA pede 4."""
    store = Cart(has={"A": 2})
    out, record, model = run(store, Desk(text("mais um")), (put("A", 3),), (put("A", 4),), Say(()))
    assert store.has == {"A": 3} and record.acts == (("m1:1", "applied"),) and out.parts == ("put A 3 feito.",)
    assert model.tables[2].results[1].startswith(contracts.NOTE) and "repetido" in model.tables[2].results[1]


def test_what_comes_with_a_repeated_request_waits_for_the_model_to_ask_again():
    """Fazer só a metade nova quebraria uma troca: "A sai, B entra" viraria os dois."""
    store = Cart()
    run(store, Desk(text("A; não, troca por B")), (put("A", 1),), (put("A", 0), put("B", 1)), Say(()))
    assert store.has == {"A": 1}


def test_another_thing_of_the_same_offer_is_another_request():
    store = Cart()
    run(store, Desk(text("A e B, sem ovo nem leite")), (put("A", 1), EGGS), (put("B", 1),), (Call("avoid", {"about": "leite"}),), Say(()))
    assert store.has == {"A": 1, "B": 1} and store.avoids == {"ovo", "leite"}


def test_a_new_turn_may_change_what_the_one_that_fell_had_done():
    """"Dois; não, três": a segunda fala chega depois do efeito, e o turno recomeça com as duas."""
    store, done = Cart(), (("m1:1", Receipt("applied", Block("put A 2 feito.", "put A 2 feito."))),)
    run(store, Desk(text("dois"), text("não, três", id="m2"), done=done), (put("A", 3),), Say(()))
    assert store.has == {"A": 3}


def test_a_refused_request_may_be_made_again():
    store = Cart()
    _, record, _ = run(store, Desk(text("50 A")), (put("A", 50),), (put("A", 50),), Say(("Quer 28?",)))
    assert [state for _slot, state in record.acts] == ["refused", "refused"]


def test_the_refusal_of_what_was_done_after_all_is_only_for_the_model():
    store = Cart()
    out, _, model = run(store, Desk(text("50 A para sábado")), (put("A", 50),), (SATURDAY, put("A", 50)), Say(()))
    assert out.parts == ("day sábado feito. put A 50 feito.",)
    assert model.tables[2].results[0] == f"{contracts.NOTE}recusado: De A, consigo até 28."


def test_the_refusal_that_explains_what_was_done_stays():
    out, _, _ = run(Cart(), Desk(text("50 A")), (put("A", 50),), (put("A", 28),), Say(()))
    assert out.parts == ("De A, consigo até 28.", "put A 28 feito.")


def test_what_was_noted_beside_a_refusal_never_goes_away():
    refused = (EGGS, put("A", 50))
    out, _, _ = run(Cart(), Desk(text("50 A, sem ovo")), refused, (SATURDAY, put("A", 50)), Say(()))
    assert out.parts[0] == "Anotei ovo. De A, consigo até 28."
    out, _, _ = run(Cart(), Desk(text("50 A, sem ovo")), refused, (SATURDAY, *refused), Say(()))
    assert out.parts == ("Anotei ovo. day sábado feito. put A 50 feito.",)


def test_the_reason_of_an_offer_that_was_closed_goes_away_when_it_is_done():
    out, _, _ = run(Cart(), Desk(text("um A, e fecha")), (CLOSE,), (put("A", 1),), (CLOSE,), Say(()))
    assert out.parts == ("put A 1 feito.", "close feito.")


@dataclass
class Counter(Cart):
    """A sacola que pergunta: com item e dia de sábado ela fecha com a pergunta, e ``close`` sai da mesa. Antes, diz o que falta."""

    def look(self, who, ref, args) -> View:
        view, lacks = super().look(who, ref, args), "Qual item?" if not self.has else "Que dia?" if self.day == "hoje" else ""
        offers = [offer for offer in view.offers if offer.ref != "close"]
        if lacks:
            return replace(view, offers=(*offers, Offer("close", "act", "fechar", {}, False, lacks, True)), missing=lacks)
        return replace(view, offers=tuple(offers), ask=Ask("order", "consent", Block("Resumo. Posso registrar?", "resumo"), ()), missing="Ainda não registrei.")


ASKS = "Resumo. Posso registrar?"


def test_the_reason_that_no_longer_holds_asks_nothing_and_the_summary_goes_out():
    """Treino r15, f02 e g01: "Como você prefere pagar?", o Pix anotado, e a pergunta velha tomava o lugar do resumo."""
    out, _, model = run(Counter(has={"A": 1}), Desk(text("sábado, e fecha")), (CLOSE,), (SATURDAY,), Say(()))
    assert out.parts == ("day sábado feito.", ASKS) and out.ask.id == "order"
    assert model.tables[2].results[0] == f"{contracts.NOTE}close recusado, nada mudou: Que dia?"        # para a IA, segue dito


def test_the_reason_that_became_another_is_not_said_beside_it():
    out, _, _ = run(Counter(), Desk(text("fecha; um A")), (CLOSE,), (put("A", 1),), Say(()))
    assert out.parts == ("put A 1 feito.", "Que dia?")


def test_the_reason_that_still_holds_is_said_whatever_else_was_done():
    out, _, _ = run(Counter(has={"A": 1}), Desk(text("fecha; mais um A")), (CLOSE,), (put("A", 2),), Say(()))
    assert out.parts == ("Que dia?", "put A 2 feito.")


def test_what_opens_the_door_and_the_door_are_one_step():
    """"No Pix, pode fechar": fechar ainda não dava, e o passo inteiro caía, com a pergunta que a pessoa acabara de responder."""
    out, record, model = run(Counter(has={"A": 1}), Desk(text("sábado, e fecha")), (SATURDAY, CLOSE), Say(()))
    assert out.parts == ("day sábado feito.", ASKS) and record.acts == (("m1:1", "applied"),) and len(model.tables) == 2


@pytest.mark.parametrize("step", [(put("A", 1), CLOSE), (CLOSE, put("A", 1))])
def test_the_door_that_stays_closed_does_not_undo_the_rest_and_says_what_is_missing_now(step):
    out, _, _ = run(Counter(), Desk(text("um A, e fecha")), step, Say(()))
    assert out.parts == ("put A 1 feito.", "Que dia?")


@pytest.mark.parametrize("step", [(put("A", 60), CLOSE), (put("A", 100), CLOSE), (MENU, CLOSE)])
def test_the_door_does_not_help_what_does_not_fit(step):
    """Recusado pela loja, fora do esquema, ou só uma consulta ao lado: nada muda, como antes."""
    store = Counter()
    run(store, Desk(text("fecha")), step, Say(("Quantos?",)))
    assert store.has == {} and not [change for change, state, _text in store.log if state == "applied"]


@pytest.mark.parametrize("seed", range(300))
def test_any_story_that_repeats_things_keeps_one_word_about_each(seed):
    """Histórias sorteadas, em que quase tudo se repete: o que se fez, se fez uma vez, e nada do que a pessoa precisa saber se perde."""
    chance = Random(seed)
    calls = [put(sku, total) for sku in "AB" for total in (0, 3, 28, 50)] + [
        SATURDAY, Call("day", {"day": "hoje"}), EGGS, Call("avoid", {"about": "leite"}), MENU, CLOSE]
    steps = [tuple({(call.offer, call.args.get("sku"), call.args.get("about")): call for call in chance.choices(calls, k=chance.choice((1, 1, 2, 3)))}.values())
             for _ in range(5)]
    store, profile = Cart(), replace(PROFILE, max_steps=6)
    out, _, model = run(store, Desk(text("quero")), *steps, Say(()), profile=profile)
    done = [call for change, state, _text in store.log if state == "applied" for call in change]
    about = [(call.offer, call.args.get("sku") or call.args.get("about")) for call in done]
    assert len(about) == len(set(about))        # cada coisa se fez uma vez
    for at, (change, state, words) in enumerate(store.log):
        later = [call for other, how, _text in store.log[at:] if how == "applied" for call in other]
        gone = state == "refused" and all(call in later for call in change)
        assert words in out.parts or gone, (words, out.parts)
        assert words not in out.parts or not gone or [other for *_, other in store.log].count(words) > 1, (words, out.parts)
    assert all(f"Anotei {about}." in " ".join(out.parts) for about in store.avoids)
    assert not [read for read in model.tables[-1].results if read.count(contracts.NOTE) > 1]


def test_part_of_a_refused_request_is_another_request():
    store = Library(lent="Iaiá")
    run(store, Desk(text("os dois")), (*pick("Dom"), *pick("Iaiá")), pick("Dom"), Say(()))
    assert store.slots == ["m1:1", "m1:1"] and store.book == "Dom"
