"""O sigilo do turno (DEV-2026-1811): cada parte do contrato da ficha, e os achados das leituras do #6150."""
import re
from collections import Counter
from importlib.util import find_spec
from itertools import product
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


LEAD = ["", "oi, ", "quero 2 pães, ", "manda pra ", "pago no pix e "]
DATA = ["meu nome é Ana Souza", "aqui é a Marta", "Rua Piauí 900", "av. Brasil, 12", "Rua 10 de Dezembro 45", "rua sexta 45", "(43) 99912-3456", "43 99912 3456", "ana.b@x.com",
        "cpf 123.456.789-09", "cep: 86020-060", "meu endereço: Rua Piauí 900", "tenho alergia a amendoim", "estou com diabetes", "sou católica", "meu filho de 4 anos",
        "pedido WHA-281226-X99", "meu pix é joana silva", "pix: 43999123456", "https://x.com/a?b=1", "pão Ana, para Ana", "obrigada, Marta Souza"]
TRAIL = ["", ", amanhã às 10h", " amanhã às 10h", " no dinheiro", "\nsexta às 15h, 2 croissants", " e 2 croissants?"]
#: A lista fechada do que o atendimento de hoje leva junto e aqui volta à vista.
ALLOWED = re.compile(r"(?i)pix|cartão|dinheiro|amanhã|hoje|sexta|às|\d{1,2}h|no|e|é|a|meu|pedido")


def test_o_que_o_atendimento_de_hoje_esconde_a_ia_nao_le(veil):
    from shopman.storefront.concierge.observation_privacy import redact_observation_text
    words = lambda text: Counter(re.findall(r"[\w@.:/-]*\w", re.sub(r"\[[^\]]*\]", " ", text)))  # noqa: E731
    for said in map("".join, product(LEAD, DATA, TRAIL)):
        one = veil(house=[("nome", "Ana Souza")])
        alike = said.replace("pago no pix e ", "pago no dinheiro, ")  # depois da forma de pagamento, o piso recomeça
        read, today = one.hide(said), redact_observation_text(alike, names=["Ana Souza"]).text
        more = [word for word in words(read) - words(today) if not ALLOWED.fullmatch(word)]
        assert not more, (said, read, today)
        assert "sensível" in read or one.restore(read) == said, "a loja lê idêntico"


@pytest.mark.parametrize(("said", "read"), [
    (["quero 200 pães"], ["quero [número 1] pães"]), (["quero 2000", "3000"], ["quero [número 1]", "[número 2]"]), (["passa no cartão 1000 pães"], ["passa no cartão [número 1] pães"]),
    (["900 2 croissants"], ["[número 1] 2 croissants"]), (["43 99912-3456 10h"], ["[número 1] 10h"]), (["ligar 29/12 43 99912-3456"], ["ligar 29/12 [número 1]"]),
    (["sou a Ana\nRua Piauí 900\nalergia a leite"], ["sou a [nome 1]\n[endereço 1] [número 1]\n[saúde 1]"]), (["Rua Piauí 900\nalergia a leite"], ["[endereço 1]\n[saúde 1]"]), (["dia 29/12 às 10h30, total R$ 1.066,20"], ["dia 29/12 às 10h30, total R$ 1.066,20"]),
    (["quero 4 ciabattas\n10 brioches", "às 10h"], ["quero 4 ciabattas\n10 brioches", "às 10h"]), (["Rua Belo Horizonte amanhã às 10h"], ["[endereço 1] amanhã às 10h"]),
    (["Rua Belo Horizonte dinheiro"], ["[endereço 1] dinheiro"]), (["Rua Piauí 900 sala 4, pix, amanhã"], ["[endereço 1] [complemento 1], pix, amanhã"]), (["o pix não chegou"], ["o pix não chegou"]),
    (["pix ana@x.com"], ["pix [e-mail 1]"]), (["pix 43 99912-3456"], ["pix [número 1]"]), (["pago no cartão, sou a Marta Lima"], ["pago no cartão, sou a [nome 1]"]),
    (["quero fazer um pedido para amanhã"], ["quero fazer um pedido para amanhã"]), (["cadê o pedido WHA-281226-X99?"], ["cadê o pedido [pedido 1]?"]),
    (["pago no cartão", "Rua Piauí 900"], ["pago no cartão", "[endereço 1]"]), (["[endereço 1]"], [" endereço 1 "])], ids=str)
def test_o_que_a_ia_le_e_a_loja_recebe_identico(veil, said, read):
    one = veil()
    assert one.hide_talk(said) == read
    assert said == ["[endereço 1]"] or [one.restore(text) for text in read] == said == one.said(said)


def test_a_lista_do_que_volta_a_vista_e_a_da_ficha(veil):
    from django.conf import settings
    veil()
    from shopman.storefront.concierge import turn_veil
    contract = (Path(settings.BASE_DIR) / "docs/frentes/DEV-2026-1811.md").read_text(encoding="utf-8")
    listed = re.search(r"Palavras da lista fechada[^:]*:((?:\s*`[a-z]+`)+)\.", contract)
    code = turn_veil._SEEN.pattern + turn_veil._PAID.pattern + turn_veil._ORDER_WORD.pattern
    code = re.sub(r"\\[a-zA-Z]|\(\?i\)|n\[[^\]]*\]", " ", code.replace("[ãa]", "a").replace("horas?", "horas"))
    assert set(re.findall(r"[a-z]+", code)) == set(re.findall(r"[a-z]+", listed[1])), "palavra que volta à vista entra no contrato antes"


@pytest.mark.parametrize(("said", "gone"), [
    (["esqueci a senha quero 200 pães"], [0]), (["a senha do wifi é abc123?"], [0]), (["minha senha é", "segredo", "2 pães"], [0, 1]), (["minha senha", "é", "segredo"], [0, 1, 2]),
    (["qual a senha do wifi?", "2 pães"], [0]), (["o cvv é 123"], [0]), (["passa no cartão 4111 1111 1111 1111"], [0]), (["cartão de crédito é 5502 0911 e 2 pães"], [0]),
    (["meu cartão é", "5502 0911", "2 pães"], [1]), (["4111 11", "11 1111 1111"], [0, 1]), (["oi", "2223", "0031", "2200", "3222"], [1, 2, 3, 4]), (["12345678901234567890"], [0]),
    (["A" * 25, "B" * 25], [0, 1]), (["código 482913"], [0]), (["quero 4000", "3000", "2000", "1000"], []), (["86020-060", "43 99912-3456"], []), (["https://x.com/" + "a" * 40], []), (["me liga 43 99912-3456 às 10h"], [])], ids=str)
def test_a_mensagem_que_fala_de_segredo_sai_inteira_da_ia_e_da_loja(veil, said, gone):
    one = veil()
    from shopman.storefront.concierge.turn_veil import SECRET, for_team
    for n in range(1, len(said) + 1):  # uma mensagem por vez, como ele escreve
        read, shop = one.hide_talk(said[:n]), one.said(said[:n])
    assert [n for n, text in enumerate(read) if text == SECRET] == [n for n, text in enumerate(shop) if text == SECRET] == gone
    left = " ".join([*(text for n, text in enumerate(read) if n in gone), *(one.known.values() if gone else []), *(for_team(said[0]) if gone == [0] else [])])
    assert not re.search(r"\d", left)


@pytest.mark.parametrize(("said", "read"), [
    ("Rua Piauí, 120", "[endereço 1], [número 1]"), ("1340, apartamento 902, Higienópolis, o cep é 86015-010", "[número 1], [complemento 1], [endereço 1], o cep é [número 2]"),
    ("apto 12, e põe mais um croissant", "[complemento 1], e põe mais um croissant"), ("apto 12, bloco b e pix", "[complemento 1] e pix"), ("jardim botanico", "[endereço 1]"), ("45 apto 12 bloco b", "[número 1] [complemento 1]"),
    ("rua belo horizonte seiscentos e vinte apartamento trinta e um", "[endereço 1] e [endereço 2] e [endereço 3]"), ("bairro bela suíça amanhã às 10h", "[endereço 1] amanhã às 10h"),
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
        assert [veil().hide(said, awaiting_address=clauses) for said in ("entrega no trabalho", "trabalho, sala 4", "vila do trabalho")] == [
            "entrega no trabalho", "trabalho, [complemento 1]", "[endereço 1]"]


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
    assert then.hide("manda na rua santos, 350 o WHA-281226-M50") == "manda na [endereço 1] o WHA-281226-M50" and then.restore("[endereço 9]") == "[endereço 9]"
    from shopman.storefront.concierge.turn_veil import for_team
    assert for_team("metade no pix? me liga no (43) 99812-3456, são 200 pães") == "metade no pix? me liga no [telefone], são 200 pães"
