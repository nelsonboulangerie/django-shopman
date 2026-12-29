"""O turno rival contra uma loja de brinquedo: o que o dono decidiu, com IA roteirizada e quedas de verdade."""

from __future__ import annotations

from dataclasses import replace

import pytest

from shopman.shop.conversational.rival.contracts import Answer, Ask, Block, Offer, Receipt, View
from shopman.shop.conversational.rival.turn import Attendant, Entry, fold

SECRET = "Rua Sigilosa 12"
YES = {"value": "", "only": True}


class Diary:
    def __init__(self):
        self.rows, self.owner, self.now, self.pace = [], None, 0.0, 20.0

    def claim(self, conversation):
        if self.owner:
            return None
        self.owner = "t"
        return "t"

    def release(self, conversation, token):
        self.owner = None

    def read(self, conversation):
        return tuple(self.rows)

    def add(self, conversation, kind, data, *, token=""):
        self.now += self.pace
        self.rows.append(Entry(len(self.rows) + 1, kind, dict(data), self.now))
        return self.rows[-1]


class Shop:
    """Itens numa lista, fechamento só com o sim. A pergunta fecha sobre os itens."""

    def __init__(self):
        self.items, self.placed, self.slots, self.asking, self.crash, self.unknown = [], [], {}, False, None, 0

    def look(self, who, ref, args):
        if ref == "detail":
            return View(ref, "vem numa caixa", {"cost": "R$ 7,00"}, (), (), None, "", True)
        summary = Block(f"Resumo: {self.items} para {SECRET}. Confirma?", f"Resumo: {self.items}. Confirma?")
        ask = Ask(f"ask:{self.items}", "consent", summary, (("yes", "Confirmar"),)) if self.asking else None
        offers = (
            Offer("add", "act", "pôr um item", {"name": {"enum": ["a", "b"]}}, True, "", False),
            Offer("place", "act", "fechar", {}, bool(self.items), "não há itens", True),
            Offer("detail", "look", "ver detalhe", {}, True, "", False),
        )
        card = Block("Contém X", "aviso X", sole=True)
        return View("", "abre às 8:00", {"name": "Ana Sigilosa"}, (card,), offers, ask, "Algo mais?", True)

    def act(self, who, change, *, slot):
        if slot not in self.slots:
            self.slots[slot] = self._apply(change)
        if self.crash:
            error, self.crash = self.crash, None
            raise error
        if self.unknown:
            self.unknown -= 1
            return Receipt("unknown", Block("Estamos conferindo.", "sem desfecho"))
        return self.slots[slot]

    def _apply(self, change):
        if isinstance(change, Answer):
            if not self.asking or change.ask != f"ask:{self.items}":
                return Receipt("refused", Block("O resumo mudou.", "mudou"))
            self.placed.append(list(self.items))
            self.items, self.asking = [], False
            return Receipt("applied", Block("Fechado! Pague em https://p.ag", "fechado"))
        for call in change:
            if call.offer == "place":
                self.asking = True
            else:
                self.items.append(call.args["name"])
        return Receipt("applied", Block(f"Itens: {self.items}", f"itens {self.items}"))


class World:
    def __init__(self):
        self.shop, self.diary, self.sent, self.seen = Shop(), Diary(), [], []
        self.steps, self.readings, self.verdicts, self.calls, self.meanwhile = [], [], [], [], []

    def ai(self, instruction, material, shape):
        self.seen.append(material)
        name = "write" if "use" in shape else "read" if "to" in shape else "review"
        self.calls.append(name)
        script = {"write": self.steps, "read": self.readings, "review": self.verdicts}[name]
        got = script.pop(0) if script else {"ok": True} if name == "review" else {}
        got = got() if callable(got) else got
        if isinstance(got, Exception):
            raise got
        return got

    def say(self, *texts, **extra):
        for text in texts:
            self.diary.add("c", "in", {"read": text, **extra})

    def run(self, *texts, **options):
        self.say(*texts)
        house = Attendant(self.shop, self.diary, self.send, self.ai, self.ai, "Voz.", "Já volto.")
        return house.run("c", **options)

    def send(self, conversation, text, options, key):
        self.sent.append(text)
        if self.meanwhile:
            self.say(self.meanwhile.pop())

    def asked(self):
        """Uma conversa em que o cliente acabou de receber o resumo; devolve o número dele."""
        self.steps += [{"use": [{"offer": "add", "args": {"name": "a"}}], "again": True}]
        self.steps += [{"use": [{"offer": "place"}]}]
        self.run("quero a, pode fechar")
        assert self.sent[-1].endswith("Confirma?") and not self.shop.placed
        return fold(self.diary.rows).asked.id

    def last(self):
        return max(e.id for e in self.diary.rows)


@pytest.fixture
def world():
    return World()


def test_yes_to_the_summary_just_read_places_once_with_one_call(world):
    to = world.asked()
    world.calls.clear()
    world.readings = [{"to": to, "by": to + 2, **YES}]
    world.run("sim")
    world.run()
    assert (world.shop.placed, world.calls) == ([["a"]], ["read"])
    assert world.sent[-1].startswith("Fechado! Pague em https://p.ag")


@pytest.mark.parametrize("reading", [{}, {"to": 0, "by": 0}, TimeoutError("fora do ar")])
def test_without_a_clear_yes_nothing_is_placed(world, reading):
    world.asked()
    world.readings, world.steps = [reading], [{"say": "Quer mudar algo?"}]
    world.run("sim, mas troca")
    assert not world.shop.placed and world.sent[-1] == "Quer mudar algo?"


def test_yes_does_not_count_for_a_summary_the_customer_never_read(world):
    to = world.asked()
    world.shop.items.append("b")  # mudou por fora: outra pergunta está de pé
    world.readings, world.steps = [{"to": to, "by": to + 2, **YES}], [{"say": "Confira de novo:"}]
    world.run("sim")
    assert not world.shop.placed and "read" not in world.calls
    assert world.sent[-1].startswith("Confira de novo:") and "['a', 'b']" in world.sent[-1]


def test_yes_to_something_else_is_not_a_yes_to_the_summary(world):
    to = world.asked()
    world.steps = [{"say": "Quer também b?"}, {"say": "Certo."}]
    world.run("o que mais tem?")
    world.readings = [{"to": world.last() - 1, "by": world.last() + 1, **YES}]
    world.run("sim")
    assert to != world.last() and not world.shop.placed


def test_yes_written_before_the_summary_left_does_not_count(world):
    world.meanwhile = ["sim"]
    world.steps = [{"use": [{"offer": "add", "args": {"name": "a"}}], "again": True}, {"use": [{"offer": "place"}]}]
    world.steps += [{"say": "Confere o resumo?"}]
    world.run("quero a, pode fechar")
    assert not world.shop.placed and "read" not in world.calls and world.sent[-1] == "Confere o resumo?"


@pytest.mark.parametrize(("copied", "accepted"), [("12345", True), ("99999", False)])
def test_asked_data_is_only_what_the_customer_wrote(world, copied, accepted):
    to, answers = world.asked(), []
    look, act = world.shop.look, world.shop.act
    world.shop.look = lambda *a: replace(look(*a), ask=replace(look(*a).ask, kind="sealed:code"))
    world.shop.act = lambda who, change, *, slot: answers.append(change.value) or act(who, change, slot=slot)
    world.readings, world.steps = [{"to": to, "by": to + 2, "value": copied}], [{"say": "Certo."}]
    look_after = world.shop.look
    world.shop.look = lambda *a: look(*a) if answers else look_after(*a)
    world.run("é 12345")
    assert answers == (["12345"] if accepted else [])


def test_stale_button_does_not_answer_the_new_question(world):
    world.asked()
    world.steps = [{"say": "Esse resumo já mudou."}]
    world.say("Confirmar", ask="ask:['b']", value="yes")
    world.run()
    assert not world.shop.placed and "read" not in world.calls


def test_a_side_question_does_not_repeat_the_summary_nor_lose_it(world):
    to = world.asked()
    world.steps = [{"say": "Abre às 8."}]
    world.run("que horas abre?")
    assert world.sent[-1] == "Abre às 8."
    world.readings = [{"to": to, "by": world.last() + 1, **YES}]
    world.run("então pode fechar")
    assert world.shop.placed == [["a"]]


@pytest.mark.parametrize("draft", ["Custa 9 reais.", "Veja www.x.com", "Custa {v0.nada}"])
def test_a_draft_without_source_is_rewritten_before_leaving(world, draft):
    world.steps = [{"say": draft}, {"use": [{"offer": "detail"}]}, {"say": "Custa {v1.cost}."}]
    world.run("quanto?")
    assert world.sent == ["Custa R$ 7,00."]
    assert world.calls == ["write", "write", "write", "review"]


def test_rejected_or_dead_ai_never_leaves_silence(world):
    world.steps, world.verdicts = [{"say": "Feito!"}] * 6, [{"ok": False, "why": "não foi feito"}] * 6
    world.run("fecha")
    world.steps = [ConnectionError()]
    world.run("oi?")
    assert world.sent == ["Já volto.", "Já volto."]
    assert [e.kind for e in world.diary.rows].count("stuck") == 2


def test_what_the_shop_keeps_private_never_reaches_the_ai(world):
    world.asked()
    world.steps = [{"say": "Oi, {v0.name}!"}]
    world.run("oi")
    world.run("de novo")
    assert world.sent[1] == "Oi, Ana Sigilosa!"
    assert not [m for m in world.seen if "Sigilosa" in m]


def test_sole_block_leaves_without_a_word_from_the_ai(world):
    world.steps = [{"say": "Pode comer.", "show": ["v0.b0"]}]
    world.run("tem X?")
    assert world.sent == ["Contém X"]


def test_message_in_the_middle_discards_the_draft_and_answers_both_once(world):
    def interrupted():
        world.say("aliás, que horas abre?")
        return {"use": [{"offer": "add", "args": {"name": "a"}}]}

    world.steps = [interrupted, {"say": "Abre às 8."}]
    world.run("quero a")
    assert (world.sent, world.shop.items) == (["Abre às 8."], [])


@pytest.mark.parametrize("where", ["act", "send"])
def test_crash_and_resume_never_doubles_nor_silences(world, where):
    world.steps = [{"use": [{"offer": "add", "args": {"name": "a"}}]}, {"say": "Mais algo?"}]
    if where == "act":
        world.shop.crash = OSError("caiu depois de gravar")
        with pytest.raises(OSError):
            world.run("quero a")
    else:
        world.run("quero a")
        world.diary.rows.pop()  # saiu no canal, mas o "sent" não chegou a ser gravado
        world.sent.clear()
    world.run()
    assert world.shop.items == ["a"]
    assert len(world.sent) == 1 and world.sent[0].startswith("Itens: ['a']")


def test_unknown_outcome_is_told_retried_in_the_same_slot_and_settled(world):
    to = world.asked()
    world.shop.unknown, world.readings = 1, [{"to": to, "by": to + 2, **YES}]
    assert world.run("sim") is False
    assert world.sent[-1].startswith("Estamos conferindo.")
    world.shop.unknown, world.steps = 1, [{"say": "Ainda conferindo."}]
    world.shop.asking, world.shop.items = True, ["a"]  # a pergunta segue de pé na loja: o segundo sim não a responde
    world.readings = [{"to": to, "by": world.last() + 1, **YES}]
    world.run("sim!")
    assert len(world.shop.slots) == 3
    assert world.run() is True
    assert world.shop.placed == [["a"]] and world.sent[-1].startswith("Fechado!")


def test_a_person_takes_over_and_gives_back(world):
    def taken():
        world.diary.add("c", "hold", {})
        return {"say": "Eu respondo."}

    world.steps = [taken]
    world.run("oi")
    assert world.sent == []
    world.diary.add("c", "staff", {"read": "Oi, sou a Bia."})
    world.say("obrigado, e abre às 8?")
    world.diary.add("c", "free", {})
    world.steps = [{"say": "Abre às 8."}]
    world.run()
    assert world.sent == ["Abre às 8."]


def test_last_try_answers_with_the_house_line(world):
    world.shop.look = lambda *a: (_ for _ in ()).throw(OSError("loja fora do ar"))
    with pytest.raises(OSError):
        world.run("oi")
    world.run(last_try=True)
    assert world.sent == ["Já volto."]


def news(world, name="pedido 7: pronto"):
    """O que a própria loja escreve no diário quando algo acontece sem fala do cliente."""
    world.diary.add("c", "did", {"of": name, "state": "applied", "text": "Ficou pronto!", "read": "pronto", "sole": False})


@pytest.mark.parametrize(("pace", "placed"), [(1.0, []), (20.0, [["a"]])])
def test_yes_typed_before_there_was_time_to_read_does_not_count(world, pace, placed):
    to = world.asked()
    world.diary.pace = pace
    world.readings, world.steps = [{"to": to, "by": to + 2, **YES}], [{"say": "Posso fechar?"}]
    world.run("sim")
    assert world.shop.placed == placed


def test_button_needs_no_time_to_read(world):
    world.asked()
    world.diary.pace = 1.0
    world.say("Confirmar", ask="ask:['a']", value="yes")
    world.run()
    assert world.shop.placed == [["a"]] and "read" not in world.calls


def test_while_an_outcome_is_unknown_no_other_change_starts(world):
    add = {"use": [{"offer": "add", "args": {"name": "a"}}]}
    world.shop.unknown, world.steps = 2, [add, add, {"say": "Ainda conferindo."}, add, {"say": "Um instante."}]
    world.run("quero a")
    assert world.run("e aí?") is False
    assert world.shop.items == ["a"] and len(world.shop.slots) == 1
    assert world.run() is True and world.sent[-1] == "Itens: ['a']"


@pytest.mark.parametrize("show", [["ask", "v0.b0"], ["v0.b0", "ask"], ["ask"]])
def test_the_question_always_closes_the_message(world, show):
    world.asked()
    look = world.shop.look
    world.shop.look = lambda *a: replace(look(*a), blocks=(Block("Um cartão.", "cartão"),))
    world.steps = [{"say": "Aqui está.", "show": show}]
    world.run("mostra de novo?")
    assert world.sent[-1].startswith("Aqui está.") and world.sent[-1].endswith("Confirma?")
    assert world.sent[-1].count("Confirma?") == 1


def test_the_question_is_the_one_standing_when_the_message_leaves(world):
    def meanwhile():
        world.shop.items.append("b")
        return {"say": "Segue o resumo.", "show": ["ask"]}

    world.asked()
    world.steps = [meanwhile]
    world.run("mostra de novo?")
    assert world.sent[-1].count("Resumo:") == 1 and "['a', 'b']" in world.sent[-1]


@pytest.mark.parametrize(("asked", "taken"), [("sealed:location", True), ("sealed:document", False), ("consent", False)])
def test_sealed_data_without_the_question_id_answers_only_its_own_kind(world, asked, taken):
    world.asked()
    look, act, answers = world.shop.look, world.shop.act, []

    def looking(*args):
        view = look(*args)
        return replace(view, ask=view.ask and replace(view.ask, kind=asked))

    world.shop.look = looking
    world.shop.act = lambda who, change, *, slot: answers.append(change.value) or act(who, change, slot=slot)
    world.steps = [{"say": "Recebi."}]
    world.say("[localização]", kind="sealed:location", value={"lat": 1.5})
    world.run()
    assert answers == ([{"lat": 1.5}] if taken else []) and not [m for m in world.seen if "1.5" in m]


def test_the_store_opens_a_turn_without_the_customer_and_without_ai(world):
    news(world)
    world.run()
    world.run()
    assert (world.sent, world.calls) == (["Ficou pronto!"], [])


def test_news_that_arrives_while_the_ai_thinks_is_told_too(world):
    world.steps = [lambda: news(world) or {"say": "Abre às 8."}]
    world.run("que horas abre?")
    assert world.sent == ["Abre às 8.", "Ficou pronto!"]


def test_the_question_that_changed_by_itself_goes_along_with_the_news(world):
    world.asked()
    world.shop.items.append("b")
    news(world)
    world.run()
    assert world.sent[-1].startswith("Ficou pronto!") and world.sent[-1].endswith("Confirma?")


ADD = {"offer": "add", "args": {"name": "a"}}


def test_change_and_question_leave_in_one_message_with_two_calls(world):
    world.steps = [{"use": [ADD], "say": "Abre às 8."}]
    world.run("quero a; que horas abre?")
    assert world.sent == ["Itens: ['a']\n\nAbre às 8."]
    assert world.calls == ["write", "review"]


def test_a_rejected_text_is_rewritten_but_the_change_is_not_repeated(world):
    world.steps = [{"use": [ADD], "say": "Pedido fechado!"}, {"use": [ADD], "say": "Abre às 8."}]
    world.verdicts = [{"ok": False, "why": "nada foi fechado"}]
    world.run("quero a; que horas abre?")
    assert world.shop.items == ["a"] and world.sent == ["Itens: ['a']\n\nAbre às 8."]


@pytest.mark.parametrize("args", [{}, None, {"name": "z"}, {"name": "a", "extra": 1}])
def test_an_incomplete_call_never_reaches_the_store_nor_the_customer(world, args):
    world.steps = [{"use": [{"offer": "add", "args": args}]}, {"use": [ADD]}]
    world.run("quero a")
    assert len(world.shop.slots) == 1 and world.sent == ["Itens: ['a']\n\nAlgo mais?"]
    assert "'name': {'enum': ['a', 'b']}" in world.seen[-1].split("NADA FOI FEITO")[1]


def test_a_refused_change_is_for_the_ai_to_explain(world):
    act = world.shop.act
    world.shop.act = lambda *a, **k: act(*a, **k) and Receipt("refused", Block("Isso eu não faço.", "falta o tamanho"))
    world.steps = [{"use": [ADD]}, {"say": "Qual tamanho?"}]
    world.run("quero a")
    assert world.sent == ["Qual tamanho?"] and "falta o tamanho" in world.seen[1]


def test_the_new_summary_tells_the_change_once(world):
    world.asked()
    world.shop.items = []
    world.steps = [{"use": [ADD, {"offer": "add", "args": {"name": "b"}}], "say": "Abre às 8."}]
    world.run("troca por a e b; que horas abre?")
    assert world.sent[-1].startswith("Abre às 8.\n\nResumo: ['a', 'b']")


def on_the_table(world, *blocks):
    look = world.shop.look

    def looking(*args):
        view = look(*args)
        return replace(view, blocks=(*view.blocks, *(b for b, when in blocks if when(world.shop))))

    world.shop.look = looking


def test_what_the_customer_needs_after_the_yes_leaves_without_the_ai(world):
    code = Block("Código: 000201", "[código para pagar]")
    on_the_table(world, (code, lambda shop: shop.placed))
    to = world.asked()
    world.readings = [{"to": to, "by": to + 2, **YES}]
    world.run("sim")
    assert world.sent[-1] == "Fechado! Pague em https://p.ag\n\nCódigo: 000201\n\nAlgo mais?"
    assert not [m for m in world.seen if "000201" in m]


def test_the_code_survives_a_crash_between_the_yes_and_the_message(world):
    on_the_table(world, (Block("Código: 000201", "[código]"), lambda shop: shop.placed))
    world.asked()
    world.shop.crash = OSError("caiu depois de gravar")
    world.say("Confirmar", ask="ask:['a']", value="yes")
    with pytest.raises(OSError):
        world.run()
    world.steps = [{"say": "Certo."}]
    world.run()
    assert "Código: 000201" in world.sent[-1] and world.shop.placed == [["a"]]


def test_a_warning_that_the_change_raised_leaves_by_itself_and_only_once(world):
    warning, cart = Block("Atenção: tem X.", "aviso X", sole=True), Block("Na mesa: a", "mesa a")
    on_the_table(world, (warning, lambda shop: shop.items), (cart, lambda shop: shop.items))
    world.steps = [{"use": [ADD], "say": "Pode comer."}, {"use": [ADD]}]
    world.run("quero a")
    world.run("mais um")
    assert world.sent == ["Itens: ['a']\n\nAtenção: tem X.", "Itens: ['a', 'a']\n\nAlgo mais?"]


def test_last_try_does_not_swallow_the_receipt(world):
    look, act = world.shop.look, world.shop.act

    def down(*args):
        raise OSError("fora do ar")

    def acting(*args, **options):
        world.shop.look = down  # muda, e a loja some antes de a resposta ser escrita
        return act(*args, **options)

    world.shop.act, world.steps = acting, [{"use": [ADD]}]
    world.run("quero a", last_try=True)
    world.shop.look = look
    world.run()
    assert world.sent == ["Já volto.", "Itens: ['a']"]


def test_the_reviewer_sees_what_goes_along(world):
    world.asked()
    world.steps = [{"use": [{"offer": "add", "args": {"name": "b"}}], "say": "Abre às 8."}]
    world.run("mais b; que horas abre?")
    assert "VAI JUNTO: [\"Resumo: ['a', 'b']. Confirma?\"]" in world.seen[-1]


def test_a_question_typed_in_a_rush_before_the_button_is_still_answered(world):
    world.asked()
    world.diary.pace = 1.0
    world.say("que horas abre?")
    world.say("Confirmar", ask="ask:['a']", value="yes")
    world.steps = [{"say": "Abre às 8."}]
    world.run()
    assert world.shop.placed == [["a"]] and world.sent[-1].endswith("Abre às 8.")


def test_blocks_the_ai_asks_for_do_not_ride_along_with_a_change(world):
    on_the_table(world, (Block("Na mesa: a", "mesa a"), lambda shop: True))
    world.steps = [{"use": [ADD], "show": ["v0.b1"]}]
    world.run("quero a")
    assert world.sent == ["Itens: ['a']\n\nAlgo mais?"]


def test_a_refused_yes_is_told_by_the_store(world):
    to = world.asked()
    act = world.shop.act
    world.shop.act = lambda who, change, *, slot: world.shop.items.append("b") or act(who, change, slot=slot)
    world.readings = [{"to": to, "by": to + 2, **YES}]
    world.run("sim")
    assert not world.shop.placed
    assert world.sent[-1].startswith("O resumo mudou.") and world.sent[-1].endswith("['a', 'b'] para Rua Sigilosa 12. Confirma?")


def test_a_question_that_vanished_never_leaves_an_empty_message(world):
    world.asked()
    look = world.shop.look

    def vanish():
        world.shop.asking = False
        world.shop.look = lambda *args: replace(look(*args), missing="")
        return {"show": ["ask"]}

    world.steps = [vanish]
    world.run("mostra de novo?")
    assert world.sent[-1] == "Já volto."
