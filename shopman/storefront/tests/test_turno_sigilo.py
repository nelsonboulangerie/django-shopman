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
    ("entrega na rua belo horizonte seiscentos e vinte apartamento trinta e um", "entrega na [endereço 1] [complemento 1]"),
    ("moro na higienópolis 1340", "moro na [endereço 1]"),
    ("cpf um dois três quatro cinco seis sete oito nove zero nove", "cpf [documento 1]"),
    ("quarenta e três nove nove um dois três quatro cinco seis sete", "[telefone 1]"),
    ("meu email é ana ponto souza arroba gmail ponto com", "meu email é [e-mail 1]"),
    ("pode deixar com a dona Marta do 302", "pode deixar com a [nome 1]"),
    ("302 da dona Marta", "[nome 1]"),
    ("moro no bairro bela suíça", "moro no bairro [bairro 1]"),
    ("o bairro é jardim higienópolis, apto 5", "o bairro é [bairro 1], [complemento 1]"),
])
def test_o_dado_pessoal_vira_referencia_e_volta(veil, said, read):
    one = veil()
    assert one.hide(said) == read
    assert one.restore(read) == said


@pytest.mark.parametrize("said", [
    "da pra pagar metade no pix agora e metade em dinheiro quando eu for buscar?", "quero cancelar meu pedido agora",
    "quero 620", "tá bom. e no cartão, parcela?", "coloca na sacola 100 pães de queijo", "duas ciabattas, três croissants e meia dúzia de pão",
    "é para Sábado, na entrega", "qual bairro vocês atendem?", "esqueci a senha do site, quero 2 croissants", "no cartão, 4 croissants",
    "passa no cartão 3 croissants"])
def test_o_que_nao_e_pessoal_segue_a_vista(veil, said):
    assert veil().hide(said) == said


@pytest.mark.parametrize(("said", "secret"), [
    ("4111 1111 1111 1111", "4111"), ("minha senha é abc123, qual a senha do wifi?", "abc123"), ("token=" + "a1b2" * 12, "a1b2a1b2"),
    ("cvv 123", "123"), ("minha senha 1234", "1234"), ("a senha do site é abc123", "abc123"), ("meu cartão 5502 0911", "5502"),
    ("código 12345678901234567890", "123456"), ("código de segurança 987", "987"), ("o cartão é 5502 0911", "5502")])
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


@pytest.mark.parametrize(("said", "read"), [
    (["meu zap é 43 99123", "4567"], ["meu zap é [telefone 1]", "[telefone 2]"]),
    (["43", "99123", "4567"], ["[telefone 1]", "[telefone 2]", "[telefone 3]"]),
    (["43", "991234567"], ["[telefone 1]", "[telefone 2]"]),
    (["meu telefone é (43)", "99812-3456"], ["meu telefone é [telefone 1]", "[telefone 2]"]),
    (["meu cpf é 123.456", "789-09"], ["meu cpf é [documento 1]", "[documento 2]"]),
    (["moro na rua belo horizonte", "900"], ["moro na [endereço 1]", "[número 1]"]),
    (["rua belo horizonte, 900", "902"], ["[endereço 1]", "[número 1]"]),
    (["rua belo horizonte, 900", "4 croissants", "2"], ["[endereço 1]", "4 croissants", "2"]),
    (["quero 1000", "2000"], ["quero 1000", "2000"]),
    (["rua", "Belo Horizonte", "620"], ["rua", "[endereço 1]", "[número 1]"]),
    (["meu zap 43 99123-4567", "100 pães"], ["meu zap [telefone 1]", "100 pães"]),
    (["quero 4 ciabattas", "10 brioches", "às 10h"], ["quero 4 ciabattas", "10 brioches", "às 10h"]),
])
def test_o_que_ele_parte_em_duas_mensagens_some_nas_duas(veil, said, read):
    one = veil()
    assert one.hide_talk(said) == read
    assert [one.restore(each) for each in read] == said


def test_o_cartao_partido_some_sem_volta(veil):
    one = veil()
    read = " ".join(one.hide_talk(["o cartão é 5502 0911", "2233 4456 validade 08/29", "cvv 123"]))
    assert not {"5502", "0911", "2233", "4456", "123"} & set(read.split()) and one.known == {}


def test_a_ultima_porta_cobre_o_que_ja_se_sabe_pessoal_e_nao_toca_no_resto(veil):
    one = veil()
    one.hide("Rua Santos, 350, meu fone é (43) 99912-3456")
    one.hide("meu nome é Ana")
    assert one.cover("Cliente: Ana, 2 Bananas") == "Cliente: [nome 1], 2 Bananas"
    screen = "1 Ciabatta: R$ 61,20 (avisar (43) 99912-3456)\nWHATSAPP-261228-V52, rua santos, 350, 2026-12-29 09:00-12:00, CPF 123.456.789-09"
    assert one.cover(screen) == ("1 Ciabatta: R$ 61,20 (avisar [telefone 1])\nWHATSAPP-261228-V52, [endereço 1], 2026-12-29 09:00-12:00, "
                                 "CPF [documento 1]")


def test_a_mesma_referencia_atravessa_as_mensagens_e_a_desconhecida_fica_como_esta(veil):
    first = veil()
    first.hide("Rua Santos, 350")
    then = veil(first.known, ["WHA-281226-M50"])
    assert then.hide("manda na rua santos, 350") == "manda na [endereço 1]"
    assert then.hide("e o pedido WHA-281226-M50?") == "e o pedido WHA-281226-M50?"  # o dele, que a tela já mostra
    assert then.restore("[endereço 9]") == "[endereço 9]"


def test_a_equipe_le_a_pergunta_sem_segredo_nem_contato(veil):
    veil()
    from shopman.storefront.concierge.turn_veil import for_team

    assert for_team("dá pra pagar metade no pix e metade em dinheiro?") == "dá pra pagar metade no pix e metade em dinheiro?"
    assert for_team("me liga no (43) 99812-3456") == "me liga no [telefone]"


def test_as_mensagens_saem_na_ordem_e_a_ia_rele_sem_o_codigo(veil):
    veil()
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
