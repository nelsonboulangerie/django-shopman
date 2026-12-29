"""O sigilo do turno (DEV-2026-1811): cada parte do contrato da ficha, e os achados das leituras do #6150."""
import random
import re
from collections import Counter
from importlib.util import find_spec
from pathlib import Path

import pytest


@pytest.fixture
def veil():
    def build(*args, **kwargs):
        assert find_spec("shopman.storefront.concierge.turn_veil"), "o sigilo do turno ainda não mora no repositório"
        from shopman.storefront.concierge.turn_veil import Veil
        return Veil(*args, **kwargs)
    return build


def _clauses(text):  # como ``effect_site.address_clauses`` separa a fala, sem o cardápio do banco
    parts = re.split(r"(\s*[,;!?]\s*|\s+(?:e|mas)\s+)", text)
    return [(part.strip() if n % 2 == 0 else part, None if n % 2 else not re.search("(?i)croissant|retir|pix", part)) for n, part in enumerate(parts) if part]


DATA = ["meu nome é Ana Souza", "aqui é a Marta", "Rua Piauí 900", "av. Brasil, 12", "Rua 10 de Dezembro 45", "rua sexta 45", "Rua das Flores 12 apto 4", "(43) 99912-3456",
        "43 99912 3456", "ana.b@x.com", "ana@pix.com", "pix@gmail.com", "cpf 123.456.789-09", "cep: 86020-060", "meu endereço: Rua Piauí 900", "tenho alergia a amendoim",
        "pedido WHA-281226-X99", "pedido 48291", "meu pix é joana silva", "pix chave ana@x.com", "https://x.com/a?b=1", "pão Ana, para Ana", "obrigada, Marta Souza"]
PRIVATE = ["estou com diabetes", "sou católica", "sou Católica", "meu filho de 4 anos"]  # some sem volta, nem para a loja
PLAIN = ["oi", "quero 2 pães", "pago no pix", "no cartão", "no dinheiro", "amanhã às 10h", "dia 20", "às 10 horas", "29/12", "sexta-feira", "não chegou", "quero 200", "1000 pães", "Lima", "joana"]
GLUE = [" ", " ", ", ", " e ", "\n", ". ", "  ", " - ", "? ", "; ", ",", " (", ") "]


@pytest.mark.parametrize("answering", [False, True])
def test_por_sorteio_nada_que_o_atendimento_de_hoje_esconde_reaparece_fora_da_lista_fechada(veil, answering):
    from shopman.storefront.concierge.observation_privacy import redact_observation_text
    words = lambda text: Counter(each for word in re.split(r"[\s,;()]+", text) if (each := word.strip(".!?-:=")))  # noqa: E731
    draw = random.Random(1811)
    for _ in range(2000):
        said = "".join(draw.choice(DATA * 2 + PRIVATE + PLAIN * 2) + draw.choice(GLUE) for _ in range(draw.randint(1, 5))).strip()
        one = veil(house=[("nome", "Ana Souza")])
        from shopman.storefront.concierge.turn_veil import GONE, LISTED, SECRET, _fold
        read, today = one.hide(said, awaiting_address=_clauses if answering else None), redact_observation_text(said, names=["Ana Souza"]).text
        bare = re.sub(r"\[[^\]]*\]", " ", read)
        bare = re.sub(r"(?i)\bdia \d{1,2}\b|\b\d{1,2} horas?\b|\b\d{1,2}h\b|29/12", " ", bare)  # o dia e a hora, em formato fechado
        back = [word for word in words(bare) - words(re.sub(r"\[[^\]]*\]", " ", today)) if _fold(word) not in LISTED]
        assert not back, (said, read, today)
        given = one.restore(read)
        assert not re.search("(?i)católica|diabetes|filho", given + str(one.known)), (said, read, one.known)
        assert given == said or any(mark in given for mark in (GONE, SECRET)), "a loja lê idêntico"


@pytest.mark.parametrize(("said", "read"), [
    (["quero 200 pães"], ["quero [número 1] pães"]), (["quero 2000", "3000"], ["quero [número 1]", "[número 2]"]), (["passa no cartão 1000 pães"], ["passa no cartão [pagamento 1]"]),
    (["900 2 croissants"], ["[número 1] 2 croissants"]), (["quero 200 10:30, 300 10h"], ["quero [número 1] 10:30, [número 2] 10h"]), (["cpf 123.456.789-09 R$ 9,00"], ["cpf [número 1] R$ 9,00"]), (["43 99912-3456 10h"], ["[número 1] 10h"]), (["ligar 29/12 43 99912-3456"], ["ligar 29/12 [número 1]"]),
    (["sou a Ana\nRua Piauí 900\nalergia a leite"], ["sou a [nome 1]\n[endereço 1] [número 1]\n[saúde 1]"]), (["Rua Piauí 900\nalergia a leite"], ["[endereço 1]\n[saúde 1]"]), (["dia 29/12 às 10h30, total R$ 1.066,20"], ["dia 29/12 às 10h30, total R$ 1.066,20"]),
    (["quero 4 ciabattas\n10 brioches", "às 10h"], ["quero 4 ciabattas\n10 brioches", "às 10h"]), (["Rua Belo Horizonte amanhã às 10h"], ["[endereço 1] amanhã às 10h"]),
    (["Rua Belo Horizonte dinheiro"], ["[endereço 1] dinheiro"]), (["Rua Piauí 900 sala 4, pix, amanhã"], ["[endereço 1] [complemento 1], pix, amanhã"]), (["o pix não chegou"], ["o pix não chegou"]),
    (["pix ana@x.com"], ["pix [e-mail 1]"]), (["pix 43 99912-3456"], ["pix [número 1]"]), (["pago no cartão, sou a Marta Lima"], ["pago no cartão, sou a [nome 1]"]),
    (["quero fazer um pedido para amanhã"], ["quero fazer um pedido para amanhã"]), (["cadê o pedido WHA-281226-X99?"], ["cadê o pedido [pedido 1]?"]),
    (["pago no pix e Rua Piauí 900"], ["pago no pix e [endereço 1]"]), (["Rua das Flores numero 12 no pix às 10 horas"], ["[endereço 1] no pix às 10 horas"]),
    (["o pedido errado chegou dia 20"], ["o pedido errado chegou dia 20"]), (["meu cep é 86020-060"], ["meu cep é [número 1]"]),
    (["pago no cartão", "Rua Piauí 900"], ["pago no cartão", "[endereço 1]"]), (["[endereço 1]"], [" endereço 1 "])], ids=str)
def test_o_que_a_ia_le_e_a_loja_recebe_identico(veil, said, read):
    one = veil()
    assert one.hide_talk(said) == read
    assert said == ["[endereço 1]"] or [one.restore(text) for text in read] == said == one.said(said)


def test_a_lista_fechada_e_a_da_ficha(veil):
    from django.conf import settings
    veil()
    from shopman.storefront.concierge.turn_veil import LISTED
    contract = (Path(settings.BASE_DIR) / "docs/frentes/DEV-2026-1811.md").read_text(encoding="utf-8")
    listed = re.search(r"Lista fechada:((?:\s*`[a-z-]+`)+)\.", contract)
    assert set(LISTED) == set(re.findall(r"[a-z-]+", listed[1])), "palavra que volta à vista entra no contrato antes"


S = "[mensagem não lida: falava de senha, número de cartão ou código]"


@pytest.mark.parametrize(("said", "read", "shop"), [
    pytest.param(["minha senha do wi-fi é", "floresta"], [S, "floresta"], [S, "floresta"], id="1-senha-na-mensagem-seguinte-e-da-6217"),
    pytest.param(["ana@pix.com e pix é pix@gmail.com"], ["[e-mail 1] e pix é [pagamento 1]"], None, id="2-pix-dentro-do-e-mail"),
    pytest.param(["Rua Santos 350, meu filho de 4 anos"], ["[endereço 1], [dado não lido]"], ["Rua Santos 350, [dado não lido]"], id="3-menor-na-resposta-do-endereco"),
    pytest.param(["sou católica e meu email é ana.souza@exemplo.com"], ["[dado não lido]"], ["[dado não lido]"], id="4-crenca-encostada-no-e-mail"),
    pytest.param(["A" * 12, "B" * 28], ["A" * 12, "B" * 28], None, id="5-codigo-partido-e-da-6217"),
    pytest.param(["1234 5678", "9012 3456"], ["[número 1]", "[número 2]"], None, id="6-cartao-partido-e-da-6217"),
    pytest.param(["meu cartão 1234", "5678"], ["meu cartão [número 1]", "[número 2]"], None, id="7-cartao-partido-depois-da-palavra-e-da-6217"),
    pytest.param(["cartão é 1 2 3", "cartão 1234  5678"], [S, S], [S, S], id="8-cartao-com-espacos"),
    pytest.param(["quero 200 29/12"], ["quero [número 1] 29/12"], None, id="9-data-depois-da-quantidade"),
    pytest.param(["Rua A 123, rua a 123", "Rua A  123"], ["[endereço 1], [endereço 2]", "[endereço 3]"], None, id="10-cada-grafia-a-sua-referencia")])
def test_os_dez_achados_da_ultima_leitura(veil, said, read, shop):
    one = veil()
    assert one.hide_talk(said, awaiting_address=_clauses if "Santos" in said[0] else None) == read
    assert [one.restore(text) for text in read] == (shop or said)


@pytest.mark.parametrize(("said", "read", "shop"), [
    pytest.param("Rua Piauí 900,maria@x.com", "[endereço 1],[e-mail 1]", None, id="1-virgula-colada"),
    pytest.param("meu filho de 4 anos\nRua Piauí 900", "[dado não lido]\n[endereço 1]", "[dado não lido]\nRua Piauí 900", id="2-a-linha-do-endereco-fica"),
    pytest.param("3782 8224 6310 005", S, S, id="3-cartao-de-quinze-em-grupos-de-quatro"),
    pytest.param("Rua Piauí, 900, ana@x.com", "[endereço 1], [e-mail 1]", None, id="4-cada-referencia-com-o-seu"),
    pytest.param("(maria@x.com), sou católica?", "([e-mail 1]), [dado não lido]?", "(maria@x.com), [dado não lido]?", id="5-a-pontuacao-fica"),
    pytest.param("av. Brasil, 12/12/34", "[endereço 1], 12/12/34", None, id="data-grudada-no-endereco-fica"),
    pytest.param("Rua Piauí 900 (29/12)", "[endereço 1] (29/12)", None, id="7-a-data-entre-parenteses")])
def test_os_achados_da_quinta_leitura(veil, said, read, shop):
    one = veil()
    assert one.hide(said) == read and one.restore(read) == (shop or said)
    assert "[e-mail 1]" not in read or one.restore("[e-mail 1]") in ("maria@x.com", "ana@x.com")


@pytest.mark.parametrize(("said", "gone"), [
    (["esqueci a senha quero 200 pães"], [0]), (["a senha do wifi é abc123?"], [0]), (["1111222233334444", "2 pães"], [0]), (["3782 822463 10005"], [0]),
    (["qual a senha do wifi?", "2 pães"], [0]), (["o cvv é 123"], [0]), (["passa no cartão 4111 1111 1111 1111"], [0]), (["cartão de crédito é 5502 0911 e 2 pães"], [0]),
    (["12345678901234567890"], [0]), (["A" * 40], [0]), (["código 482913"], [0]), (["quero 4000", "3000", "2000", "1000"], []), (["86020-060", "43 99912-3456"], []), (["https://x.com/" + "a" * 40], []), (["me liga 43 99912-3456 às 10h"], [])], ids=str)
def test_a_mensagem_que_fala_de_segredo_sai_inteira_da_ia_e_da_loja(veil, said, gone):
    one = veil()
    from shopman.storefront.concierge.turn_veil import SECRET, for_team
    for n in range(1, len(said) + 1):  # uma mensagem por vez, como ele escreve
        read, shop = one.hide_talk(said[:n]), one.said(said[:n])
    assert [n for n, text in enumerate(read) if text == SECRET] == [n for n, text in enumerate(shop) if text == SECRET] == gone
    left = " ".join([*(text for n, text in enumerate(read) if n in gone), *(one.known.values() if gone else []), *(for_team(said[0]) if gone == [0] else [])])
    assert not re.search(r"\d", left)


@pytest.mark.parametrize(("said", "read"), [
    ("Rua Piauí, 120", "[endereço 1]"), ("1340, apartamento 902, Higienópolis, o cep é 86015-010", "[número 2], [complemento 1], [endereço 1], o cep é [número 1]"),
    ("apto 12, e põe mais um croissant", "[complemento 1], e põe mais um croissant"), ("apto 12, bloco b e pix", "[complemento 1] e pix"), ("jardim botanico", "[endereço 1]"), ("45 apto 12 bloco b", "[número 1] [complemento 1]"),
    ("rua belo horizonte seiscentos e vinte apartamento trinta e um", "[endereço 1]"), ("bairro bela suíça amanhã às 10h", "[endereço 1] amanhã às 10h"),
    ("sábado 29/12", "sábado 29/12"), ("amanhã às 10h", "amanhã às 10h"), ("sem complemento", "sem complemento"), ("qual bairro atende?", "qual bairro atende?"), ("demora muito?", "demora muito?"),
    ("apto 12?", "[complemento 1]?")])
def test_a_resposta_a_pergunta_do_endereco_some_inteira_e_o_dia_e_o_pagamento_ficam(veil, said, read):
    one = veil()
    assert one.hide(said, awaiting_address=_clauses) == read and one.restore(read) == said


@pytest.mark.parametrize("pending", [True, False])
def test_a_casa_espera_o_endereco_pela_regua_de_hoje_e_o_nome_do_cadastro_fica(veil, monkeypatch, pending):
    from types import SimpleNamespace

    from shopman.storefront.concierge import address, effect_site, model_reader
    veil()
    from shopman.storefront.concierge.turn_veil import awaited
    monkeypatch.setattr(model_reader, "address_detail_pending", lambda conversation: pending)
    monkeypatch.setattr(effect_site, "address_clauses", _clauses)
    monkeypatch.setattr(address, "saved_addresses", lambda ref: ["Trabalho"])
    monkeypatch.setattr(address, "saved_tag", lambda saved: saved)
    clauses = awaited(SimpleNamespace(customer_ref="C1"))
    assert (clauses is not None) is pending
    if pending:
        assert [veil().hide(said, awaiting_address=clauses) for said in ("entrega no trabalho", "la no trabalho", "trabalho, sala 4", "vila do trabalho")] == [
            "entrega no trabalho", "la no trabalho", "trabalho, [complemento 1]", "[endereço 1]"]


def test_o_que_a_casa_conhece_some_como_ele_escrever_e_o_produto_fica(veil):
    one = veil(house=[("nome", "Ana Souza"), ("endereço", "Rua Belo Horizonte, 900"), ("endereço", "Belo Horizonte"), ("bairro", "Jardim Botânico")])
    assert one.hide("ana aqui, manda no jardim botanico, na belo horizonte") == "[nome 1] aqui, manda no [bairro 1], na [endereço 1]"
    assert one.hide("pão Ana e bananas") == "pão Ana e bananas"


def test_a_ultima_porta_cobre_o_que_se_sabe_pessoal_e_nao_toca_no_resto(veil):
    one = veil()
    one.hide("meu nome é Ana")
    screen = "100 Ciabatta: R$ 1.061,20 (avisar (43) 99912-3456)\nWHATSAPP-261228-V52, rua santos, 350, 2026-12-29 09:00-12:00, CPF 123.456.789-09, falar com ana"
    assert one.cover(screen) == "100 Ciabatta: R$ 1.061,20 (avisar [número 1])\nWHATSAPP-261228-V52, [endereço 1], 2026-12-29 09:00-12:00, CPF [número 2], falar com [nome 1]"


def test_a_mesma_referencia_atravessa_as_mensagens_e_a_equipe_le_sem_contato(veil):
    (first := veil()).hide("Rua Santos, 350")
    then = veil(first.known, ["WHA-281226-M50"])
    assert then.hide("manda na Rua Santos, 350 o WHA-281226-M50") == "manda na [endereço 1] o WHA-281226-M50" and then.restore("[endereço 9]") == "[endereço 9]"
    from shopman.storefront.concierge.turn_veil import for_team
    assert for_team("metade no pix? me liga no (43) 99812-3456, são 200 pães") == "metade no pix? me liga no [telefone], são 200 pães"
