# ruff: noqa: F811 - as fixtures vêm de outro arquivo
"""O que a IA afirma sem número se confere (DEV-2026-1977): uma leitura curta diz o que o texto afirma, e o código compara com a loja."""
import json

import pytest

from shopman.shop.tests.test_turno_da_conversa import PUT, t, talk  # noqa: F401 - fixtures

NOTHING = '{"pedido": "nada", "pagamento": "nada"}'
PAID = '{"pedido": "registrado", "pagamento": "recebido"}'
NOT_YET = "O seu pedido ainda não foi registrado."


def hear(talk, *said, **claims):
    assert hasattr(talk, "checked"), "ninguém lê o que o texto afirma"
    return talk.say(*said, **claims)


def test_afirmacao_falsa_volta_uma_vez_com_o_fato_e_se_insiste_fala_a_loja(talk):
    fixed = hear(talk, "e aí?", {"say": "Seu pedido está registrado e pago!"}, {"say": "Falta registrar."}, claims=[PAID, NOTHING])
    assert fixed.parts == ["Falta registrar."] and NOT_YET in talk.asked[-1].user and "Ainda não recebemos o pagamento." in talk.asked[-1].user
    stubborn = hear(talk, "e aí?", {"say": "Está pago!"}, {"say": "Já caiu, sim!"}, claims=[PAID, '{"pedido": "nada", "pagamento": ["recebido"]}'])
    assert stubborn.parts == ["Ainda não recebemos o pagamento."] and stubborn.trace["fallback"] == "facts"
    talk.shop.orders = 1
    assert hear(talk, "e aí?", {"say": "Seu pedido está registrado!"}, claims=['{"pedido": "registrado", "pagamento": "forma"}']).parts == ["Seu pedido está registrado!"]


@pytest.mark.parametrize("torn", [TimeoutError(), "", "não sei", "[]", '{"pedido": "registrado"}', '{"pedido": "nada", "pagamento": "pago"}', '{"pedido": [], "pagamento": "nada"}'])
def test_leitura_que_cai_ou_vem_torta_se_repete_e_depois_so_sai_o_fato_da_loja(talk, torn):
    lie = {"say": "Registramos o seu pedido e consegui um desconto."}
    assert hear(talk, "e aí?", lie, claims=[torn, torn]).parts == [NOT_YET]  # sacola vazia: nada do que a IA escreveu
    assert len(talk.checked) == 2 and talk.reply.trace["confer"]
    again = hear(talk, "tudo bem?", {"say": "Tudo ótimo."}, claims=[torn, NOTHING])
    assert again.parts == ["Tudo ótimo."] and "confer" not in again.trace


def test_sem_leitura_o_que_a_casa_ja_mostra_nesta_mensagem_basta(talk):
    torn = ["", ""]
    cart = hear(talk, "2 lírios", {"actions": [PUT], "enough": True, "say": "Consegui um desconto."}, claims=torn)
    assert cart.parts == [] and cart.blocks[0].text == "Sacola: {'LIRIO': 2}" and not cart.handoff
    no = hear(talk, "bota 9", {"actions": [{**PUT, "quantity": 9}]}, {"say": "Consegui 9 com desconto."}, claims=torn)
    assert no.parts == ["Não há essa quantidade."]


def test_a_leitura_nao_leva_dinheiro_nem_codigo_e_diz_so_os_assuntos_da_loja(talk):
    hear(talk, "a rosa por R$ 70,00?", {"say": "Sai por {ROSA.price}."})
    assert len(talk.checked) == 1
    read = talk.checked[0]
    assert "R$" not in read.user and "[...]" in read.user and "Catálogo" not in read.system + read.user
    assert json.dumps({"pedido": "nada", "pagamento": "nada"}) in read.system


def test_na_ultima_chamada_a_frase_que_sobra_da_resposta_reprovada_tambem_se_confere(talk):
    """O preço errado cai pela conferência de números; a frase ao lado dele sobraria sem ninguém ler."""
    lie = {"say": "Registramos o seu pedido. Fica por R$ 70,00."}
    assert hear(talk, "e aí?", lie, lie, lie, claims=['{"pedido": "registrado", "pagamento": "nada"}']).parts == [NOT_YET]
    assert hear(talk, "e aí?", lie, lie, lie, claims=["", ""]).parts == [NOT_YET]
