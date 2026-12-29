# ruff: noqa: F811 - as fixtures vêm de outro arquivo
"""A casa fecha a mensagem (DEV-2026-1975): sacola completa mostra o resumo sozinha, uma pergunta por vez, e nada se repete."""
import pytest

from shopman.shop.tests.test_turno_da_conversa import CLOSE, PUT, t, talk  # noqa: F401 - fixtures

ASKS = "Posso registrar?"


@pytest.fixture
def house(talk):
    """A floricultura que fecha sozinha: nada falta assim que há algo na sacola."""
    shop = talk.shop
    closes = hasattr(shop, "due")
    shop.due = lambda: {"do": "review"} if shop.bag else None
    shop.still_open = lambda name: "" if not shop.bag else ASKS if name else "Ainda não foi registrado."

    def told(said, *answers, **how):
        assert closes, "a loja ainda não diz quando o resumo falta"
        reply = talk.say(said, *answers, **how)
        return " ".join([*reply.house, *(b.text for b in reply.blocks if not b.asks), *reply.parts, *(b.text for b in reply.blocks if b.asks)])

    told.shop, told.talk = shop, talk
    return told


def test_nada_falta_e_o_resumo_sai_sozinho_uma_vez(house):
    first = house("2 lírios", {"actions": [PUT], "enough": True, "say": "Combinado. Gostaria que eu mostrasse o resumo?"}, {"say": "Combinado."})
    assert first.count("Seu pedido") == 1 and first.endswith(ASKS) and "Combinado." in first and "Gostaria" not in first
    again = house("que horas abre?", {"say": "Abre cedo."})
    assert again == f"Abre cedo. {ASKS}"
    changed = house("muda pra 3", {"actions": [{**PUT, "quantity": 3}], "enough": True, "say": "Certo."})
    assert "'LIRIO': 3" in changed and changed.endswith(ASKS)  # mudou: mostra de novo


def test_depois_do_nao_a_casa_diz_como_ficou_e_nao_insiste(house):
    house("2 lírios", {"actions": [PUT], "enough": True})
    assert house("não", {"say": "Fico no aguardo."}) == "Fico no aguardo. Ainda não foi registrado."


def test_o_sim_so_vale_para_a_pergunta_que_fechou_a_ultima_mensagem(house):
    house("2 lírios", {"actions": [PUT], "enough": True})
    assert ASKS not in house("que horas abre?", {"say": "Abre às nove. Gostaria de umas rosas?"})  # uma pergunta por mensagem
    shown = house("sim", CLOSE)
    assert shown.endswith(ASKS) and house.shop.orders == 0  # era sim às rosas: mostra de novo
    assert not [request for request in house.talk.asked if request.purpose == "accept"]  # sim puro não gasta leitura
    assert "Pedido registrado." in house("sim", CLOSE) and house.shop.orders == 1


@pytest.mark.parametrize(("says", "offer", "orders"), [
    ("Consegui um arredondamento para você.", None, 1), ("Lírio pode fazer mal a gatos. Gostaria de falar com uma pessoa?", {"do": "call_person", "reason": "gatos"}, 0)])
def test_o_sim_vale_com_texto_da_casa_junto_e_fica_em_duvida_com_duas_propostas(house, says, offer, orders):
    from shopman.shop.conversational.turn import Action, Outcome
    actions, run = house.shop.actions(), house.shop.run
    house.shop.actions = lambda: (*actions, Action("ask_house", "a resposta é da casa"))
    house.shop.run = lambda name, args: Outcome(True, verbatim=says, offer=offer) if name == "ask_house" else run(name, args)
    house("2 lírios", {"actions": [PUT], "enough": True})
    both = house("e aí?", {"actions": [{"do": "ask_house"}, {"do": "review"}], "enough": True})
    assert says in both and both.endswith(ASKS)
    house("sim", CLOSE)
    assert house.shop.orders == orders


def test_o_recibo_da_casa_nao_sai_duas_vezes(house):
    house("2 lírios", {"actions": [PUT], "enough": True})
    assert house("sim", {**CLOSE, "say": "Pedido registrado, obrigada! Até logo."}) == "Pedido registrado. Até logo."


def test_o_que_a_loja_ouviu_e_ninguem_tratou_volta_uma_vez(house):
    house.shop.unheard = lambda asked: "ele citou gergelim"
    assert house("o gergelim é ótimo", {"say": "Que bom!"}, {"say": "Que bom mesmo!"}) == "Que bom mesmo!"


def test_o_h_da_hora_nao_se_repete():
    from shopman.shop.conversational.turn import check

    assert check.message(["Fica {cart.slot}h."], {"cart": {"slot": "9h"}}, {}, {}, "", "")[0] == ["Fica 9h."]


def test_o_trecho_que_a_loja_nao_sabe_qual_e_ela_pergunta_e_a_ia_nao_tenta_de_novo(talk):
    from shopman.shop.conversational.turn import Block, Outcome

    talk.shop.unclear = lambda name, args: Outcome(False, says="A casa perguntou.", internal=True, blocks=(Block("asks", "Qual rua vale?", asks=True),))
    again = {"do": "call_person", "reason": "a [rua omitida]"}
    reply = talk.say("e tem rosa? entrega no primeiro mesmo", {"actions": [again], "enough": True, "say": "Há 9 rosas."}, {"actions": [again], "say": "Há {ROSA.quantity} rosas."}, {"say": "Há {ROSA.quantity} rosas."})
    assert reply.parts == ["Há 3 rosas."] and [b.text for b in reply.blocks] == ["Qual rua vale?"] and not reply.handoff
