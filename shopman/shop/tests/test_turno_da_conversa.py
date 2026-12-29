"""O turno (DEV-2026-1810) numa floricultura de brinquedo, com a IA de mentira: ele não sabe que há padaria ou canal."""
import json
from dataclasses import replace
from importlib import import_module
from importlib.util import find_spec

import pytest

from shopman.shop.tests.florist_support import Florist


@pytest.fixture
def t():
    return find_spec("shopman.shop.conversational.turn.turn") and import_module("shopman.shop.conversational.turn")


@pytest.fixture
def talk(t):
    class Talk:
        shop, lines, memory, asked = Florist(), [], {}, []

        def say(self, said, *answers, reader="aceita"):
            """``answers``: o que a IA que age responde. ``reader``: o que diz quem lê se ele aceitou."""
            assert t, "o turno ainda não mora no repositório"
            box = [a if isinstance(a, (str, Exception)) else json.dumps(a) for a in answers]
            self.lines.append(t.Line("customer", said))

            def mind(request):
                self.asked.append(request)
                answer = reader if request.purpose == "accept" else box.pop(0)
                if isinstance(answer, Exception):
                    raise answer
                return answer

            reply = t.turn(self.lines, self.shop, mind, self.memory)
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
    talk.say("que cor é?", {"say": "São brancos."})
    assert talk.say("sim", CLOSE).blocks[0].text == "Pedido registrado."  # outro assunto no meio não derruba o resumo
    assert talk.shop.orders == 1


@pytest.mark.parametrize(("reader", "orders", "shows"), [
    ("aceita", 1, False), ("Recusa.", 0, False), ("duvida", 0, True), (TimeoutError(), 0, True), ('{"actions": []}', 0, True)])
def test_quem_le_o_aceite_nao_e_quem_age(talk, reader, orders, shows):
    talk.say("2 lírios, fecha", {"actions": [PUT, {"do": "review"}], "enough": True})
    more = [{"say": "Tudo bem, fica para depois."}] if reader == "Recusa." else []
    reply = talk.say("vou ver com meu marido", CLOSE, *more, reader=reader)
    assert talk.shop.orders == orders and any(b.kind == "review" for b in reply.blocks) is shows
    [read] = [request for request in talk.asked if request.purpose == "accept"]
    assert "Seu pedido" in read.user and "marido" in read.user and "Catálogo" not in read.system + read.user
    talk.say("agora pode registrar", *([] if orders else [CLOSE]) or [{"say": "Já está."}])
    assert talk.shop.orders == 1  # o "não" de antes não derruba o resumo


def test_a_ia_que_cai_depois_de_agir_nao_cala_o_que_foi_feito_e_sem_nada_feito_quem_hospeda_sabe(talk):
    fell = talk.say("2 lírios", {"actions": [PUT]}, TimeoutError())
    assert fell.blocks[0].text == "Sacola: {'LIRIO': 2}" and fell.unfinished and fell.trace["failure"] == "TimeoutError"
    with pytest.raises(TimeoutError):  # consulta não é efeito
        talk.say("como guarda?", {"actions": [{"do": "look"}]}, TimeoutError())


def test_a_resposta_reprovada_tres_vezes_nao_deixa_resto(talk):
    reply = talk.say("tem lírios?", *[{"say": "Há 9 lírios. Fico no aguardo.", "enough": True}] * 3)
    assert reply.parts == [] and reply.handoff and reply.house == ["Chamei uma pessoa."]


def test_a_acao_que_passa_do_limite_volta_a_ia_e_no_fim_ele_sabe_que_faltou(talk):
    many = [*({**PUT, "quantity": n % 5 + 1} for n in range(8)), {**PUT, "item": "ROSA"}]
    talk.say("tudo isso", {"actions": many, "enough": True}, {"actions": many[8:], "enough": True})
    assert talk.shop.bag["ROSA"] == 2 and "faltando uma parte" in talk.say("tudo isso", *[{"actions": many}] * 3).parts[0]


def test_o_que_mexe_na_sacola_depois_do_resumo_refaz_o_resumo(talk):
    first = {"actions": [PUT, {"do": "review"}], "enough": True, "say": "Há 9 lírios."}  # reprovada: a IA responde de novo
    reply = talk.say("2 lírios e fecha", first, {"actions": [{**PUT, "item": "ROSA"}], "enough": True})
    assert [b.text for b in reply.blocks if b.asks] == ["Seu pedido: {'LIRIO': 2, 'ROSA': 2}. Posso registrar?"]


def test_o_erro_nosso_depois_de_agir_guarda_o_caminho(talk):
    talk.shop.still_open = lambda awaiting: 1 / 0
    reply = talk.say("2 lírios", {"actions": [PUT], "enough": True, "say": "Pronto."})
    assert reply.unfinished and reply.trace["calls"] and [a["call"]["do"] for a in reply.trace["actions"]] == ["set_item"]


def test_o_sim_leva_a_prova_da_previa_refeita_e_a_ia_nunca_a_le(talk):
    ran, run = [], talk.shop.run

    def proven(name, args):
        made = (ran.append((name, args)), run(name, args))[1]
        return replace(made, offer=made.offer and {**made.offer, "proof": f"prova {len(ran)}"})
    talk.shop.run = proven
    talk.say("2 lírios, fecha", {"actions": [PUT, {"do": "review"}], "enough": True})
    reply = talk.say("sim", CLOSE)
    assert talk.shop.orders == 1 and ran[-1] == ("place_order", {"proof": f"prova {len(ran) - 1}"})
    assert "prova" not in "".join(asked.user for asked in talk.asked) + str(reply.trace)
