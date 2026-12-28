"""O turno (DEV-2026-1810) numa floricultura de brinquedo, com a IA de mentira: ele não sabe que há padaria ou canal."""
import json
from importlib import import_module
from importlib.util import find_spec

import pytest


class Turn:
    """O pacote do turno, aberto no primeiro uso: sem ele no repositório, é o teste que falha, não a preparação."""

    def __getattr__(self, name):
        assert find_spec("shopman.shop.conversational.turn"), "o turno ainda não mora no repositório"
        return getattr(import_module("shopman.shop.conversational.turn"), name)


@pytest.fixture
def t():
    return Turn()


class Florist:
    prices = {"ROSA": ("Rosas", "R$ 80,00", 3), "LIRIO": ("Lírios", "R$ 60,00", 5)}

    def __init__(self, t):
        self.t, self.bag, self.orders = t, {}, 0

    voice = lambda self: "Você atende a Flor do Vale, uma floricultura."  # noqa: E731
    shelf = lambda self: "# Catálogo\n" + "\n".join(f"{r} | {n} | {p}" for r, (n, p, _) in self.prices.items())  # noqa: E731
    always = lambda self: ()  # noqa: E731
    as_read = as_written = lambda self, text: text  # noqa: E731

    def scene(self):
        facts = {r: {"name": n, "price": p, "quantity": str(q)} for r, (n, p, q) in self.prices.items()}
        days = self.t.Choices("days", "Que dia?", (self.t.Option("sab", "sábado"),))
        return self.t.Scene(f"Sacola: {self.bag or 'vazia'}", facts, {"days": days})

    def actions(self):
        Action, Arg = self.t.Action, self.t.Arg
        return (Action("set_item", "põe na sacola", {"item": Arg("item"), "quantity": Arg("quantity")}),
                Action("review", "mostra o resumo", after=("set_item",)),
                Action("place_order", "registra", confirm=True, preview="review", after=("set_item",)),
                Action("call_person", "chama alguém", {"reason": Arg("text")}))

    def refuses(self, name, args, scene):
        return "não há tudo isso" if name == "set_item" and args["quantity"] > self.prices[args["item"]][2] else ""

    def run(self, name, args):
        Outcome, Block = self.t.Outcome, self.t.Block
        if name == "set_item":
            if self.refuses(name, args, None):
                return Outcome(False, {"quantity": str(self.prices[args["item"]][2])}, says="Não há essa quantidade.")
            self.bag[args["item"]] = args["quantity"]
            return Outcome(True, says="Na sacola.", blocks=(Block("cart", f"Sacola: {self.bag}"),))
        if name == "review":
            text = f"Seu pedido: {self.bag}. Posso registrar?"
            return Outcome(True, blocks=(Block("review", text, asks=True),), offer={"do": "place_order"})
        if name == "place_order":
            self.orders, self.bag = self.orders + 1, {}
            return Outcome(True, blocks=(Block("order", "Pedido registrado."),))
        return Outcome(True, verbatim="Chamei uma pessoa.", handoff=args["reason"])


@pytest.fixture
def talk(t):
    class Talk:
        shop, lines, memory, asked = Florist(t), [], {}, []

        def say(self, said, *answers):
            box = [a if isinstance(a, str) else json.dumps(a) for a in answers]
            self.lines.append(t.Line("customer", said))
            reply = t.turn(self.lines, self.shop, lambda request: (self.asked.append(request), box.pop(0))[1], self.memory)
            assert not box, "a IA foi chamada menos vezes do que o roteiro previa"
            self.memory = reply.memory
            self.lines.append(t.Line("house", " ".join([*reply.house, *reply.parts, *(b.text for b in reply.blocks)])))
            return reply

    return Talk()


PUT = {"do": "set_item", "item": "LIRIO", "quantity": 2}
CLOSE = {"actions": [{"do": "place_order"}], "enough": True}


def test_so_registra_o_que_o_cliente_viu(talk):
    first = talk.say("registra 2 lírios", {"actions": [PUT, {"do": "place_order"}], "enough": True})
    assert talk.shop.orders == 0 and first.blocks[-1].kind == "review"  # nunca viu: mostra
    talk.say("muda pra 1 e registra", {"actions": [{"do": "place_order"}, {**PUT, "quantity": 1}], "enough": True})
    assert talk.shop.orders == 0  # mudou: mostra de novo
    talk.say("que cor é?", {"say": [{"text": "São brancos.", "from": ["LIRIO"]}]})
    assert talk.say("sim", CLOSE).blocks[0].text == "Pedido registrado."  # outro assunto no meio não derruba o resumo
    assert talk.shop.orders == 1


def test_mudanca_recusada_derruba_o_resumo(talk):
    talk.say("2 lírios, fecha", {"actions": [PUT, {"do": "review"}], "enough": True})
    no = talk.say("bota 9", {"actions": [{**PUT, "quantity": 9}], "enough": True},
                  {"say": [{"text": "São {LIRIO.quantity}.", "from": ["LIRIO"]}]})
    assert no.parts == ["São 5."] and talk.shop.bag == {"LIRIO": 2}
    talk.say("então registra", CLOSE)
    assert talk.shop.orders == 0  # ele queria outra coisa: o código mostra de novo antes de registrar


def test_sim_sem_nada_na_mesa_nao_registra(talk, t):
    talk.shop.actions = lambda: (t.Action("cancel", "cancela", confirm=True),)
    reply = talk.say("sim", {"actions": [{"do": "cancel"}], "enough": True}, {"say": [{"text": "O que cancelo?", "from": ["ask"]}]})
    assert reply.trace["actions"][0]["ok"] is False and reply.parts == ["O que cancelo?"]


def test_numero_errado_volta_e_so_a_parte_errada_se_corrige(talk):
    reply = talk.say("quanto é a rosa?",
                     {"say": [{"text": "Olá!", "from": ["courtesy"]}, {"text": "Fica por R$ 70,00.", "from": ["ROSA"]}]},
                     {"say": [{"text": "Sai por {ROSA.price}.", "from": ["ROSA"]}]})
    assert reply.parts == ["Olá!", "Sai por R$ 80,00."]
    assert "número sem fato: 70,00" in talk.asked[1].user


def test_proposta_impossivel_nao_sai_e_a_possivel_fica_de_pe(talk):
    ask = [{"text": "Levo para você?", "from": ["ask"]}]
    reply = talk.say("tem rosa?", {"say": ask, "offer": {"do": "set_item", "item": "ROSA", "quantity": 9}},
                     {"say": ask, "offer": {"do": "set_item", "item": "ROSA", "quantity": 3}})
    assert reply.trace["problems"] == [["proposta que não vale: não há tudo isso"]]
    assert talk.memory["offer"] == {"do": "set_item", "item": "ROSA", "quantity": 3}
    talk.say("sim", {"actions": [talk.memory["offer"]], "enough": True})
    assert "Proposta no ar" in talk.asked[-1].user and talk.shop.bag == {"ROSA": 3}


def test_sem_resposta_que_sirva_vai_para_uma_pessoa_e_com_acao_feita_diz_o_fato(talk):
    nothing = talk.say("oi", "isto não é json", "nem isto", "{}")
    assert nothing.house == ["Chamei uma pessoa."] and nothing.handoff and nothing.memory == {}
    done = talk.say("2 lírios", {"actions": [PUT]}, "", "")
    assert done.blocks[0].text == "Sacola: {'LIRIO': 2}" and not done.handoff


def test_o_texto_fixo_vem_antes_e_e_o_mesmo_em_toda_chamada(talk, t):
    talk.say("2 lírios", {"actions": [PUT]}, {})
    talk.say("fecha", {"actions": [{"do": "review"}], "enough": True})
    assert len({request.system for request in talk.asked}) == 1
    system = import_module(t.turn.__module__).system_text(Florist(t))
    assert system == talk.asked[0].system and system.startswith("# Quem você é") and "Sacola:" not in system
