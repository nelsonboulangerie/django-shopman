"""O sigilo do turno (DEV-2026-1811): o que é pessoal vira referência para a IA e volta para a loja."""
import re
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


def _clauses(text):
    """Como ``effect_site.address_clauses`` separa a fala, sem o cardápio do banco."""
    parts = re.split(r"(\s*[,;!?]\s*|\s+(?:e|mas)\s+)", text)
    return [(part.strip() if n % 2 == 0 else part, None if n % 2 else not re.search("(?i)croissant|retir", part)) for n, part in enumerate(parts) if part]


#: As falas das duas leituras que reprovaram a versão que tentava adivinhar cada forma (#6150), e o que a IA lê agora.
READ = [
    (["minha senha 1234"], ["minha [dado omitido]"]), (["minha senha segredo"], ["minha [dado omitido]"]),
    (["minha senha 12"], ["minha [dado omitido]"]), (["esqueci a senha, quero 200 pães"], ["esqueci a senha, quero [número 1] pães"]),
    (["código 12345678901234567890"], ["código [dado omitido]"]), (["meu cartão 5502 0911"], ["meu cartão [dado omitido]"]),
    (["o cartão de crédito internacional é 5502 0911"], ["o cartão de crédito internacional é [dado omitido]"]),
    (["passa no cartão 1000 pães"], ["passa no cartão [número 1] pães"]), (["43", "991234567"], ["[número 1]", "[número 2]"]),
    (["meu cpf é 123.456", "789-09"], ["meu cpf é [número 1]", "[número 2]"]), (["quero 1000", "2000"], ["quero [número 1]", "[número 2]"]),
    (["Rua Belo Horizonte", "900"], ["[endereço 1]", "[número 1]"]), (["moro na rua belo horizonte", "4"], ["moro na [endereço 1]", "[número 1]"]),
    (["moro na rua belo horizonte", "120 amanhã às 10h"], ["moro na [endereço 1]", "[número 1] amanhã às 10h"]),
    (["o bairro tem estacionamento?"], ["o bairro tem estacionamento?"]), (["meu nome é Ana"], ["meu nome é [nome 1]"]),
    (["quero 4 ciabattas", "10 brioches", "às 10h"], ["quero 4 ciabattas", "10 brioches", "às 10h"]),
    (["900 2 croissants"], ["[número 1] 2 croissants"]), (["dia 29/12 às 10h30, total R$ 1.066,20"], ["dia 29/12 às 10h30, total R$ 1.066,20"]),
    (["Rua Piauí 900 sala 4, 86020-060, amanhã às 10h?"], ["[endereço 1] [complemento 1], [número 1], amanhã às 10h?"]),
    (["quarenta e três nove nove um dois três quatro cinco"], ["quarenta e [número 1]"]),
    (["manda no maria@x.com, sou a Marta Souza"], ["manda no [e-mail 1], sou a [nome 1]"]), (["qual a senha do wifi?"], ["qual a senha do wifi?"]),
]


@pytest.mark.parametrize(("said", "read"), READ, ids=[" / ".join(said) for said, _ in READ])
def test_o_que_a_ia_le_do_que_ele_escreve(veil, said, read):
    from shopman.storefront.concierge.observation_privacy import redact_observation_text

    assert veil().hide_talk(said) == read
    today = redact_observation_text("\n".join(said)).text  # o que o atendimento de hoje manda à IA
    assert not set(re.findall(r"\d{3,}", " ".join(read))) - set(re.findall(r"\d{3,}", today)), "a IA leria mais do que lê hoje"


@pytest.mark.parametrize(("said", "read"), [
    ("Rua Piauí, 120", "[endereço 1], [número 1]"),
    ("1340, apartamento 902, Higienópolis, o cep é 86015-010", "[número 1], [complemento 1], [endereço 1], o cep é [número 2]"),
    ("apto 12, e põe mais um croissant", "[complemento 1], e põe mais um croissant"), ("45 apto 12 bloco b", "[número 1] [complemento 1]"),
    ("jardim botanico", "[endereço 1]"), ("qual bairro atende?", "qual bairro atende?"), ("sem complemento", "sem complemento"), ("amanhã às 10h", "amanhã às 10h"), ("sábado", "sábado"),
])
def test_a_resposta_a_pergunta_do_endereco_some_e_a_pergunta_dele_fica(veil, said, read):
    assert veil().hide(said, awaiting_address=_clauses) == read


@pytest.mark.parametrize("whole", [
    "apto 12 bloco b", "Apto 12, bloco B", "ap 34 torre 2", "apartamento 1201 torre norte", "bl 5 ap 32", "apto 12-b e bloco c", "quadra 3 lote 14",
    "casa dos fundos", "casa 2, fundos", "sala 12, 3º andar, edifício Itália", "conjunto 51, térreo", "apto 12 bloco a, perto da praça", "apto 12 portão azul",
    "referência: portão azul ao lado do mercado", "apto 12 torre jasmim"])
def test_o_complemento_some_inteiro_e_volta_inteiro(veil, whole):
    """No pedido, na resposta à pergunta da casa e com um pedaço dele já no cadastro."""
    for one in (veil(), veil({"complemento 1": "apto 12"}, house=[("complemento", "apto 12"), ("complemento", "casa 2")])):
        for said, clauses in ((f"Rua Piauí 900, {whole}, amanhã às 10h, 4 pães", None), (whole, _clauses), (f"{whole}, e 2 croissants", _clauses)):
            read = one.hide(said, awaiting_address=clauses)
            [ref] = re.findall(r"\[complemento \d\]", read)
            assert one.restore(ref) == whole and one.restore(read) == said and not re.search("(?i)ap|bl|torre|fundos|port", read)


def test_o_complemento_em_duas_mensagens_e_um_so_e_a_correcao_e_outro(veil):
    one = veil({"complemento 1": "apto 12"})
    assert one.hide_talk(["apto 12", "bloco b"]) == ["[complemento 2]"] * 2 and one.known["complemento 2"] == "apto 12 bloco b"
    assert one.hide_talk(["apto 12", "é apto 14"]) == ["[complemento 1]", "é [complemento 3]"]
    for said in ("tem lugar na sala?", "vocês ficam perto da praça?", "2 pães pra casa e croissant", "qual a referência?", "lote de pães"):
        assert one.hide(said) == said


def test_da_referencia_de_um_numero_a_loja_recebe_so_os_algarismos(veil):
    one = veil()
    assert one.hide("quero 1.200 pães, meu zap é (43) 99912-3456") == "quero [número 1] pães, meu zap é [número 2]"
    assert (one.restore("[número 1]"), one.restore("[número 2]"), one.restore("[número 9]")) == ("1200", "43999123456", "[número 9]")


def test_o_que_a_casa_conhece_some_como_ele_escrever_e_o_produto_fica(veil):
    house = [("nome", "Ana Souza"), ("endereço", "Rua Belo Horizonte, 900"), ("endereço", "Belo Horizonte"), ("bairro", "Jardim Botânico")]
    one = veil(house=house)
    assert one.hide("ana aqui, manda no jardim botanico, na belo horizonte") == "[nome 1] aqui, manda no [bairro 1], na [endereço 1]"
    assert one.hide("pão Ana e bananas") == "pão Ana e bananas"
    assert one.known == {"nome 1": "Ana", "bairro 1": "Jardim Botânico", "endereço 1": "Belo Horizonte"}


def test_a_ultima_porta_cobre_o_que_se_sabe_pessoal_e_nao_toca_no_resto(veil):
    one = veil()
    one.hide("meu nome é Ana")
    screen = ("100 Ciabatta: R$ 1.061,20 (avisar (43) 99912-3456)\nWHATSAPP-261228-V52, rua santos, 350, 2026-12-29 09:00-12:00, "
              "CPF 123.456.789-09, falar com ana")
    assert one.cover(screen) == ("100 Ciabatta: R$ 1.061,20 (avisar [número 1])\nWHATSAPP-261228-V52, [endereço 1], 2026-12-29 09:00-12:00, "
                                 "CPF [número 2], falar com [nome 1]")


def test_a_mesma_referencia_atravessa_as_mensagens_e_a_que_ele_digita_e_so_texto(veil):
    first = veil()
    first.hide("Rua Santos, 350")
    then = veil(first.known, ["WHA-281226-M50"])
    assert then.hide("manda na rua santos, 350") == "manda na [endereço 1]"
    assert then.hide("e o WHA-281226-M50 e o WHA-281226-X99?") == "e o WHA-281226-M50 e o [pedido 1]?"  # o dele a tela já mostra
    assert "[" not in then.hide_talk(["[endereço 1]", "e aí"])[0] and then.restore("[endereço 9]") == "[endereço 9]"


@pytest.mark.parametrize("said", [
    ["passa no cartão 4111 1111 1111 1111"], ["4111111111111111"], ["meu cartão é 5502 0911 e quero 2 pães"], ["o cvv é 123"],
    ["4111 1111", "1111 1111"], ["4111", "1111", "1111", "1111"]], ids=" / ".join)
def test_o_cartao_nao_volta_para_lugar_nenhum(veil, said):
    one = veil()
    from shopman.storefront.concierge.turn_veil import for_team
    for n in range(1, len(said) + 1):  # uma mensagem por vez, como ele escreve
        read, shop = one.hide_talk(said[:n]), one.said(said[:n])
    everywhere = [*read, *shop, *(one.restore(text) for text in read), for_team(" ".join(shop)), *one.known.values()]
    assert not re.search(r"\d{3,}", " ".join(everywhere)), everywhere


def test_quantidades_seguidas_nao_sao_cartao_e_a_equipe_le_a_pergunta_sem_segredo_nem_contato(veil):
    one = veil()
    from shopman.storefront.concierge.turn_veil import for_team
    assert one.hide_talk(["quero 4000", "3000", "2000", "1000"]) == ["quero [número 1]", "[número 2]", "[número 3]", "[número 4]"]
    assert one.said(["passa no cartão 1000 pães"]) == ["passa no cartão 1000 pães"]
    assert for_team("dá pra pagar metade no pix e metade em dinheiro?") == "dá pra pagar metade no pix e metade em dinheiro?"
    assert for_team("me liga no (43) 99812-3456, são 200 pães") == "me liga no [telefone], são 200 pães"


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
