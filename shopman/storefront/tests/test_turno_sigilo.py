"""O sigilo do turno (DEV-2026-1811): o que é pessoal vira referência para a IA e volta inteiro para a loja."""
from importlib.util import find_spec

import pytest

MODULE = "shopman.storefront.concierge.turn_veil"


@pytest.fixture
def veil():
    def build(*args, **kwargs):
        assert find_spec(MODULE), "o sigilo do turno ainda não mora no repositório"
        from shopman.storefront.concierge.turn_veil import Veil

        return Veil(*args, **kwargs)

    return build


@pytest.mark.parametrize(("said", "read"), [
    ("é Av. Madre Leônia Milito, 620, bairro Bela Suíça", "é [endereço 1], bairro [bairro 1]"),
    ("entrega na Rua Belo Horizonte 900 sala 4, Centro, 86020-060, amanhã às 10h?",
     "entrega na [endereço 1] [complemento 1], Centro, [cep 1], amanhã às 10h?"),
    ("rua piauí 120 amanhã às 10h com 3 croissants", "[endereço 1] amanhã às 10h com 3 croissants"),
    ("meu cpf é 123.456.789-09 e o fone (43) 99812-3456", "meu cpf é [documento 1] e o fone [telefone 1]"),
    ("chave pix: 43998123456", "chave pix: [documento 1]"),
    ("aqui é a Maria Souza, manda no maria@x.com", "aqui é a [nome 1], manda no [e-mail 1]"),
    ("sou alérgica a castanha, o croissant tem?", "sou [saúde 1], o croissant tem?"),
    ("cancela o pedido WHA-281226-M50", "cancela o pedido [pedido 1]"),
])
def test_o_dado_pessoal_vira_referencia_e_volta(veil, said, read):
    one = veil()
    assert one.hide(said) == read
    assert one.restore(read) == said


@pytest.mark.parametrize("said", [
    "da pra pagar metade no pix agora e metade em dinheiro quando eu for buscar?", "quero cancelar meu pedido agora",
    "quero 620", "tá bom. e no cartão, parcela?"])
def test_o_que_nao_e_pessoal_segue_a_vista(veil, said):
    assert veil().hide(said) == said


@pytest.mark.parametrize(("said", "secret"), [
    ("4111 1111 1111 1111", "4111"), ("minha senha é abc123, qual a senha do wifi?", "abc123"), ("token=" + "a1b2" * 12, "a1b2a1b2")])
def test_o_segredo_some_sem_volta(veil, said, secret):
    one = veil()
    read = one.hide(said)
    assert secret not in read and "[dado omitido]" in read
    assert secret not in one.restore(read) and not any(secret in kept for kept in one.known.values())


def test_o_numero_so_e_endereco_quando_a_casa_espera_por_ele(veil):
    one = veil()
    assert one.hide("620") == "620"
    assert one.hide("620", awaiting_address=True) == "[número 1]"
    assert one.known == {"número 1": "620"}


def test_a_mesma_referencia_atravessa_as_mensagens_e_a_desconhecida_fica_como_esta(veil):
    first = veil()
    first.hide("Rua Santos, 350")
    then = veil(first.known, ["WHA-281226-M50"])
    assert then.hide("manda na rua santos, 350") == "manda na [endereço 1]"
    assert then.hide("e o pedido WHA-281226-M50?") == "e o pedido WHA-281226-M50?"  # o dele, que a tela já mostra
    assert then.restore("[endereço 9]") == "[endereço 9]"


def test_a_equipe_le_a_pergunta_sem_segredo_nem_contato(veil):
    from shopman.storefront.concierge.turn_veil import for_team

    assert for_team("dá pra pagar metade no pix e metade em dinheiro?") == "dá pra pagar metade no pix e metade em dinheiro?"
    assert for_team("me liga no (43) 99812-3456") == "me liga no [telefone]"


def test_as_mensagens_saem_na_ordem_e_a_ia_rele_sem_o_codigo(veil):
    from shopman.shop.conversational.turn import Block, Choices, Option, Reply
    from shopman.storefront.concierge.turn_text import messages

    reply = Reply(parts=["Tem complemento?"], house=["Aviso."], blocks=[
        Block("order", "Pedido registrado."), Block("payment_code", "000201ABC", alone=True, read="(código)"),
        Block("review", "Posso registrar?", asks=True)], choices=Choices("days", "Que dia?", (Option("a", "hoje"), Option("b", "amanhã"))))
    assert messages(reply) == [
        "Pedido registrado.\n\nAviso.\n\nTem complemento?\n\nPosso registrar?\n\n1. hoje\n2. amanhã", "000201ABC"]
    assert messages(reply, veil().hide)[1] == "(código)"
    assert messages(Reply(choices=reply.choices)) == ["Que dia?\n1. hoje\n2. amanhã"]
    assert messages(Reply()) == []
