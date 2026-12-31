"""A borda da IA: o que se pede a ela, de onde vêm modelo e modo, e o que fica de fora quando ela falha."""

from __future__ import annotations

import json
import threading
import time
import traceback
from concurrent.futures import Future
from dataclasses import replace
from types import SimpleNamespace

import pytest

from shopman.shop.conversational.kernel.contracts import Table
from shopman.shop.conversational.kernel.ears import REVIEW, reviewer
from shopman.shop.conversational.kernel.model import INSTRUCTION
from shopman.shop.models import AIConnection, AiInvocation, AiSpendDay
from shopman.storefront.concierge.metrics import TurnMeter
from shopman.storefront.conversation import minds, shell
from shopman.storefront.tests.conversation._phone import VOICE, ask, say

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("service_hours_clock")]
CUT = '{"lines": []}'
REAL = minds.think        # o ``phone`` põe o roteiro no lugar


class Inline:
    """As frases uma por vez, na linha de execução de quem pede."""

    def __init__(self, *_args):
        pass

    def submit(self, call, *args):
        done = Future()
        try:
            done.set_result(call(*args))
        except Exception as error:
            done.set_exception(error)
        return done

    def shutdown(self, **_how):
        pass


@pytest.fixture
def provider(phone, world, monkeypatch):
    """O provedor falso, no lugar do SDK; a conexão e as rotas são as da loja."""
    monkeypatch.setattr(minds, "think", REAL)
    monkeypatch.setattr(minds, "ThreadPoolExecutor", Inline)        # o banco do teste é de uma linha só; com várias, está em _race_postgres
    connection = AIConnection(ref="deepseek", name="DeepSeek", base_url="https://api.deepseek.com/anthropic", model="deepseek-flash",
                              customer_text_approved=True)
    connection.set_api_key("chave-de-mentira")
    connection.save()
    world.shop.ai_routes = {"conversation": {"connection": "deepseek", "thinking": {"type": "disabled"}, "voice": VOICE}, "conversation_review": {"connection": "deepseek"},
                            "conversation_second": {"connection": "deepseek", "model": "deepseek-v4-pro", "thinking": {"type": "disabled"}}}
    world.shop.save()
    seen, answers = [], []

    class Sdk:
        def __init__(self, **options):
            self.options, self.messages = options, self

        def create(self, **request):
            seen.append({**request, "options": self.options})
            said = answers.pop(0)
            if isinstance(said, Exception):
                raise said
            return SimpleNamespace(content=[SimpleNamespace(type="thinking", thinking="hum"), SimpleNamespace(type="text", text=said)],
                                   stop_reason="max_tokens" if said == CUT else "end_turn",
                                   usage=SimpleNamespace(input_tokens=1000, output_tokens=10))
    monkeypatch.setattr("anthropic.Anthropic", Sdk)
    return SimpleNamespace(seen=seen, answers=answers, connection=connection)


def test_each_role_asks_as_it_was_measured(phone, provider):
    provider.answers += [f"```json\n{json.dumps({'lines': ['Oi!']})}\n```", json.dumps({"lines": [{"line": 0, "approved": True, "why": ""}]})]
    assert phone.says("oi").startswith("Oi!")
    step, review = provider.seen
    system, form = step["system"].split(f"\n\n{minds.FORM}\n")
    assert system == f"{INSTRUCTION}\n## VOZ\n\n{VOICE}" and "anyOf" in json.loads(form)        # a voz da loja, e nada além dela
    assert json.loads(step["messages"][0]["content"])["said"] == ["oi"] and "output_config" not in step
    assert (step["model"], step["thinking"], step["max_tokens"]) == ("deepseek-flash", {"type": "disabled"}, 6000)
    assert ("thinking" not in review, review["max_tokens"]) == (True, 2000) and review["system"].startswith(REVIEW)
    assert step["options"]["timeout"] == minds.CALL_S and step["options"]["max_retries"] == 0
    assert [(one["stage"], one["calls"]) for one in phone.replies[-1].usage["calls"]] == [("conversation", 1), ("conversation_review", 1)]


def test_the_second_reader_is_another_model(phone, provider):
    provider.answers += ["{}"]
    assert minds.think("conversation_second", None)("leia", "sim", {"type": "object"}) == {}
    assert (provider.seen[0]["model"], provider.seen[0]["thinking"]["type"]) == ("deepseek-v4-pro", "disabled")


def test_the_two_who_read_the_yes_are_never_the_same_model(phone, provider):
    phone.world.shop.ai_routes = {"default": {"connection": "deepseek"}, "conversation": {"voice": VOICE}}
    phone.world.shop.save()
    phone.says("oi")
    assert phone.talk.state == "handoff" and not provider.seen
    with pytest.raises(minds.NotReady, match="mesmo modelo"):
        minds.think(minds.SECOND, None)


@pytest.mark.parametrize("answer", ["isto não é json: 43 99999-8888", CUT, RuntimeError("corpo com 43 99999-8888")])
def test_a_failure_says_only_the_kind_of_error(phone, provider, answer):
    provider.answers.append(answer)
    with pytest.raises(minds.Failed) as caught:
        minds.think("conversation", None)("instrução", "material", {"type": "object"})
    assert "99999" not in "".join(traceback.format_exception(caught.value)) and caught.value.__context__ is None


def test_an_http_error_keeps_its_code(phone, provider):
    error = RuntimeError("corpo")
    error.status_code = 429
    provider.answers.append(error)
    with pytest.raises(minds.Failed, match="RuntimeError 429"):
        minds.think("conversation", None)("instrução", "material", {"type": "object"})


def test_without_ai_the_team_has_the_talk(phone, provider):
    AIConnection.objects.update(is_active=False)
    phone.says("oi")
    assert phone.talk.state == "handoff" and not provider.seen
    AIConnection.objects.update(is_active=True, customer_text_approved=False)
    with pytest.raises(minds.NotReady, match="não está liberada"):
        minds.think("conversation", None)


def test_every_line_is_a_call_of_the_record_and_of_the_limit_of_the_day(phone, provider):
    yes = [json.dumps({"lines": [{"line": at, "approved": True, "why": ""}]}) for at in range(3)]
    provider.answers += [json.dumps({"lines": ["Oi!", "Tudo bem?", "Que bom."]}), yes[0], CUT, yes[2], yes[1]]
    heard = phone.says("oi")
    assert all(line in heard for line in ("Oi!", "Tudo bem?", "Que bom."))
    assert list(AiInvocation.objects.order_by("pk").values_list("purpose", flat=True)) == ["conversation", *["conversation_review"] * 4]
    assert AiSpendDay.objects.get(scope="conversation_review").calls == 4
    assert [one["calls"] for one in phone.replies[0].usage["calls"] if one["stage"] == "conversation_review"] == [4]


# ── a revisão, uma frase por vez ─────────────────────────────────────────────

TABLE = Table(("umas 10 e meia, dá?",), ("oi",), ("abre às 9h",), ("anotado",), (), "")
LINES = ("Oi.", "Às 9h dá.", "Temos bolo.", "É de fubá.", "Gostaria de um?")
EARLIER = "Estas frases vêm antes, na mesma mensagem, e servem só para entender a de `lines`. Não as julgue, e elas não provam nada: "
SEEN = '"table": {"said": ["umas 10 e meia, dá?"], "before": ["oi"], "views": ["abre às 9h"], "results": ["anotado"], "offers": [], "ask": ""}}'


class Judge:
    """Responde por frase: o que se roteirizou para ela, na ordem, e sim no fim."""

    def __init__(self, **says):
        self.says, self.seen, self.lock = {int(at[1:]): list(said) for at, said in says.items()}, [], threading.Lock()

    def __call__(self, _instruction, material, _shape):
        (at, _line), = json.loads(material)["lines"].items()
        with self.lock:
            self.seen.append(material)
            left = self.says.get(int(at)) or []
            said = left.pop(0) if left else ""
        said = said() if callable(said) else said
        if isinstance(said, Exception):
            raise said
        return said if isinstance(said, dict) else {"lines": [{"line": int(at), "approved": not said, "why": said}]}

    def reads(self, lines=LINES, left=lambda: 30):
        return reviewer(minds.by_line(self, left))(lines, TABLE)


CUT_OFF, NOT_READ = minds.Failed("cortada"), "não deu para conferir"


@pytest.mark.parametrize("many", [1, 2, 5])
def test_the_request_of_each_line_is_the_one_that_was_measured(many):
    """31/12: com este pedido a resposta chegou em 123 de 124 idas, contra 115. Mudou uma letra, mede-se de novo."""
    judge = Judge()
    assert judge.reads(LINES[:many]) == {}
    asked = {next(iter(json.loads(one)["lines"])): one for one in judge.seen}
    assert asked["0"] == '{"lines": {"0": "Oi."}, ' + SEEN        # a primeira é o pedido de sempre, sem "earlier"
    if many > 1:
        assert asked["1"] == '{"lines": {"1": "Às 9h dá."}, "earlier": "' + EARLIER + 'Oi.", ' + SEEN
    if many > 4:
        assert asked["4"] == '{"lines": {"4": "Gostaria de um?"}, "earlier": "' + EARLIER + 'Oi. Às 9h dá. Temos bolo. É de fubá.", ' + SEEN
    assert len(judge.seen) == many


def test_the_lines_are_asked_together_and_the_order_of_the_answers_does_not_matter():
    both = threading.Barrier(5)

    def slow(at, why=""):
        def answers():
            both.wait(timeout=5)
            time.sleep((5 - at) / 50)        # a última responde primeiro
            return why
        return answers
    assert Judge(**{f"l{at}": [slow(at, "é de outro dia" if at == 2 else "")] for at in range(5)}).reads() == {2: "é de outro dia"}


@pytest.mark.parametrize(("says", "why", "asked"), [
    ({"l2": [CUT_OFF]}, {}, 6),                                                      # a do meio, cortada: repete só ela
    ({"l2": [CUT_OFF, CUT_OFF]}, {2: NOT_READ}, 6),
    ({"l2": [CUT_OFF, "não há bolo"]}, {2: "não há bolo"}, 6),
    ({"l0": ["é de outro dia"]}, {0: "é de outro dia"}, 5),                          # o não nunca se repete
    ({"l1": [{"lines": []}]}, {}, 6), ({"l1": [{"lines": [{"line": 0, "approved": True, "why": ""}]}] * 2}, {1: NOT_READ}, 6),        # falou de outra
    ({"l1": [{"lines": [{"line": 1, "approved": True, "why": ""}, {"line": 1, "approved": False, "why": "não"}]}]}, {1: "não"}, 5),
])
def test_what_was_not_read_is_read_once_more_and_only_it(says, why, asked):
    judge = Judge(**says)
    assert judge.reads() == why and len(judge.seen) == asked


def test_when_no_line_is_read_the_turn_hears_the_failure():
    judge = Judge(**{f"l{at}": [CUT_OFF] * 2 for at in range(5)})
    with pytest.raises(minds.Failed, match="cortada"):
        judge.reads()
    assert len(judge.seen) == 10


@pytest.mark.parametrize(("left", "asked"), [(11, 6), (4, 6), (0.1, 6), (0, 5), (-3, 5)])
def test_a_cut_line_is_read_again_while_the_turn_would_still_write_again(left, asked):
    """31/12, na página: com 4 s de prazo a frase cortada não se releu, e o turno reescreveu e reviu a fala inteira, em 20 s."""
    judge = Judge(l1=[CUT_OFF])
    assert judge.reads(left=lambda: left) == ({} if asked == 6 else {1: NOT_READ})
    assert len(judge.seen) == asked


@pytest.mark.parametrize(("call_s", "ends", "says"), [
    (0.3, 60, ["never"]),                    # a que não volta: o tempo de uma chamada
    (0.3, 0.1, [CUT_OFF, "never"]),          # a repetida: outra chamada inteira, mesmo que o turno já não abra outra ida
])
def test_a_line_that_does_not_come_back_does_not_hold_the_others(monkeypatch, call_s, ends, says):
    monkeypatch.setattr(minds, "CALL_S", call_s)
    free, began = threading.Event(), time.monotonic()
    try:
        judge = Judge(l1=[(lambda: free.wait(9) and "") if said == "never" else said for said in says])
        assert judge.reads(left=lambda: began + ends - time.monotonic()) == {1: NOT_READ}
        assert not free.is_set() and time.monotonic() - began < 3
    finally:
        free.set()


def test_the_line_read_again_has_the_time_of_a_whole_call_and_not_what_is_left_of_the_turn():
    began = time.monotonic()
    judge = Judge(l1=[CUT_OFF, lambda: time.sleep(0.5) or ""])
    assert judge.reads(left=lambda: began + 0.2 - time.monotonic()) == {} and len(judge.seen) == 6


def test_ten_lines_are_read_five_at_a_time():
    now, most, lock = [0], [0], threading.Lock()

    def answers():
        with lock:
            now[0] += 1
            most[0] = max(most[0], now[0])
        time.sleep(0.02)
        with lock:
            now[0] -= 1
        return ""
    judge = Judge(**{f"l{at}": [answers] for at in range(10)})
    assert judge.reads(tuple(f"Frase {name}." for name in "abcdefghij")) == {} and len(judge.seen) == 10 and most[0] == minds.AT_ONCE == 5


def test_the_approved_beginning_goes_out_and_the_writer_hears_which_line_and_why(phone):
    phone.mind.cuts, phone.mind.bars = {"Tudo bem?": 1}, {"Temos bolo.": "a mesa não mostra bolo"}
    heard = phone.says("oi", say("Oi!", "Tudo bem?", "Temos bolo."), say("Que bom te ver."))
    assert "Oi!" in heard and "Tudo bem?" in heard and "Que bom te ver." in heard and "Temos bolo." not in heard
    assert any("Motivo: a mesa não mostra bolo. Frase: Temos bolo." in table for table in phone.mind.read)


ENDS = "Qual é o endereço da entrega? Pode enviar a localização pelo WhatsApp ou escrever rua, número, bairro e CEP."


@pytest.mark.parametrize(("lines", "cut", "told"), [
    (("Oi!", "Não temos bolo."), "Não temos bolo.", ("Oi!", shell.FAILED, ENDS)),
    (("Não temos bolo.", "Gostaria de croissant?"), "Não temos bolo.", (shell.FAILED, ENDS)),
    (("Oi!",), "Oi!", (shell.FAILED, ENDS)),
])
def test_the_person_hears_that_something_is_missing_when_a_line_is_not_read(phone, lines, cut, told):
    """A não lida pode ser o "não temos": não some calada, e a fala não se escreve de novo. Duas leituras por frase, e só."""
    phone.mind.cuts = {cut: 9}
    assert phone.says("tem bolo?", say(*lines)) == "\n\n".join(told) and phone.mind.cuts == {cut: 7}


def test_with_an_allergy_told_the_speech_goes_out_whole_or_not_at_all(phone):
    phone.says("sou alérgico a ovos", ask("allergy", about="ovos", whose="", words="sou alérgico a ovos"), say())
    phone.mind.cuts = {"O bolo leva ovos.": 9}
    heard = phone.says("e o bolo?", say("Temos bolo de fubá.", "O bolo leva ovos."))
    assert heard.startswith(shell.FAILED) and "fubá" not in heard, heard


@pytest.mark.parametrize("warned", [True, False])
def test_a_line_refused_at_the_end_holds_the_speech_only_with_an_allergy_told(phone, monkeypatch, warned):
    if warned:
        phone.says("sou alérgico a ovos", ask("allergy", about="ovos", whose="", words="sou alérgico a ovos"), say())
    monkeypatch.setattr(shell, "PROFILE", replace(shell.PROFILE, max_steps=1))
    phone.mind.bars = {"O bolo não leva ovos.": "a mesa diz que leva"}
    heard = phone.says("e o bolo?", say("Temos bolo de fubá.", "O bolo não leva ovos."))
    assert (shell.FAILED in heard, "fubá" in heard) == (warned, not warned) and "não leva" not in heard, heard


def test_the_time_left_is_the_one_of_the_turn(phone, monkeypatch):
    asked, real = [], minds.by_line
    monkeypatch.setattr(minds, "by_line", lambda think, left: asked.append(left) or real(think, left))
    phone.says("oi", say("Oi!"))
    now, before = time.monotonic(), asked[-1]()
    monkeypatch.setattr(shell.time, "monotonic", lambda: now + 20)
    assert before <= shell.PROFILE.deadline_s and asked[-1]() == pytest.approx(before - 20, abs=1)


# ── o medidor ────────────────────────────────────────────────────────────────


def test_calls_at_the_same_time_count_the_clock_once_and_every_token():
    meter = TurnMeter()
    for start, end in ((0, 4), (1, 5), (2, 3), (7, 8), (0, 6)):
        meter.add_span("conversation_review", start, end)
    assert meter.stages_ms["conversation_review"] == pytest.approx(7000)        # de 0 a 6, e de 7 a 8
    gate = threading.Barrier(8)

    def calls():
        gate.wait(5)
        for _ in range(500):
            meter.add_call("conversation_review", "deepseek-flash", {"input_tokens": 3, "output_tokens": 1})
    many = [threading.Thread(target=calls) for _ in range(8)]
    for work in (threading.Thread.start, threading.Thread.join):
        for one in many:
            work(one)
    row, = meter.as_usage()["calls"]
    assert (row["calls"], row["input_tokens"], row["output_tokens"]) == (4000, 12000, 4000)
