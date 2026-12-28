"""A conferência do turno (DEV-2026-1817): nenhum número sai para o cliente sem fato que o sustente.

Os casos são os que o protótipo errou em 28/12/2026, com uma loja inventada: a conferência não conhece padaria.
"""
import ast
import sys
from importlib.util import find_spec
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[1] / "conversational" / "turn"

FACTS = {
    "ROSA": {"name": "Rosas", "price": "R$ 80,00", "in_cart": "4"}, "BRANCA": {"name": "Orquídea Phalaenopsis", "price": "R$ 90,00"},
    "LIRIO": {"name": "Lírios", "price": "R$ 60,00", "quantity@2030-05-07": "12"},
    "2030-05-07": {"day": "terça, 07/05", "weekday": "terça", "date": "07/05"},
    "2030-05-08": {"day": "quarta, 08/05", "weekday": "quarta", "date": "08/05"},
    "cart": {"total": "R$ 320,00", "slot": "a partir das 9h"},
    "faq:frete": {"question": "Quanto é o frete?", "answer": "O frete custa R$ 5,00 na cidade."},
    "faq:horas": {"question": "Que horas?", "answer": "Para quinta, entregamos a partir das 17h."},
    "R1": {"asked": "900"},
}
LISTS = {"times": {"1": "A partir das 9h"}, "tarde": {"1": "A partir das 15h"}}
ABOUT = {"2030-05-07": {"times"}, "2030-05-08": {"tarde"}, "R1": {"LIRIO"}}


def _check(*parts, said="", offer=None):
    assert find_spec("shopman.shop.conversational.turn.check"), "a conferência do turno ainda não mora no repositório"
    from shopman.shop.conversational.turn import check

    return check.message(list(parts), FACTS, LISTS, ABOUT, said, said, offer)


def test_o_nucleo_so_usa_a_biblioteca_padrao():
    assert PACKAGE.is_dir(), "o turno ainda não mora no repositório"
    for source in PACKAGE.glob("*.py"):
        for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
            names = ([alias.name for alias in node.names] if isinstance(node, ast.Import)
                     else [node.module] if isinstance(node, ast.ImportFrom) and not node.level else [])
            assert all(name.split(".")[0] in sys.stdlib_module_names for name in names), (source.name, names)


def test_o_marcador_vira_o_valor_como_a_casa_escreve_e_o_dia_ja_dito_nao_se_repete():
    assert _check("As {ROSA.name} saem por {ROSA.price}.") == (["As Rosas saem por R$ 80,00."], [])
    assert _check("Fica para terça, {2030-05-07.day}.")[0] == ["Fica para terça, 07/05."]


@pytest.mark.parametrize("text", [
    "Seria para entrega ou retirada?", "Disponha!", "Na terça, 07/05, a partir das 9h.", "Suas 4 rosas saem por R$ 80,00 cada.", "Deu R$ 320,00.",
    "Deu 320 reais.", "O frete custa R$ 5,00 na cidade.", "Na terça há 12 lírios.", "Às 14h não temos.", "Para quinta, entregamos a partir das 17h.",
    "São 900 lírios?"])
def test_o_que_a_loja_mostra_ou_ele_disse_passa_sem_a_ia_dizer_de_onde_tirou(text):
    assert _check(text, said="por 10 reais, umas 14h")[1] == []


@pytest.mark.parametrize("text", [
    "Há 9 lírios.", "A rosa sai por R$ 4,00.", "A rosa sai por R$ 60,00.", "A rosa sai por R$ 10,00.", "O frete é grátis.", "Dou 10% de desconto.",
    "Na quarta há 12 lírios.", "Na terça, a partir das 15h.", "Há 12 lírios.", "São 900 rosas?", "O lírio fica pronto às 15h.",
    "Para quinta, o lírio sai a partir das 17h.", "As rosas saem por {LIRIO.price}.", "Custa {ROSA.cost}.", "Custa {ROSA."])
def test_hora_quantidade_preco_e_dia_so_se_apoiam_em_outro_igual(text):
    texts, problems = _check(text, said="por 10 reais, umas 14h")
    assert texts == [None] and problems


def test_o_preco_que_so_o_cliente_disse_nao_e_o_da_loja_e_o_motivo_volta_para_a_ia():
    _, [problem] = _check("Isso, sai por R$ 50,00.", said="a rosa não é R$ 50,00?")
    assert "é o que ele disse, não a loja" in problem and "(em: Isso, sai por R$ 50,00.)" in problem


def test_o_numero_que_a_ia_nao_ve_serve_de_quantidade_e_nunca_de_preco():
    assert _check("Pus [número 1] rosas.")[1] == []
    for text in ("As rosas saem por [número 1] reais.", "As rosas saem por R$ [número 1]."):
        texts, [problem] = _check(text, said="faz por [número 1] reais?")
        assert texts == [None] and "999999999" not in problem


def test_a_pergunta_pode_dizer_a_quantidade_que_propoe():
    offer = {"do": "set_item", "item": "ROSA", "quantity": 3}
    assert _check("Levo 3 para você?", offer=offer)[1] == [] and _check("Levo 5 para você?", offer=offer)[0] == [None]


def test_os_argumentos_da_acao_saem_da_tela():
    assert find_spec("shopman.shop.conversational.turn.check"), "a conferência do turno ainda não mora no repositório"
    from shopman.shop.conversational.turn import Action, Arg, check

    action = Action("set_item", "põe na sacola", {
        "item": Arg("item"), "quantity": Arg("quantity"), "time": Arg("text", required=False),
        "method": Arg("choice", required=False, values=("pix", "card"))})
    wrong = lambda **given: check.arguments(action, given, FACTS, {})  # noqa: E731
    assert wrong(item="ROSA", quantity=2, time="15h30", method="pix") == [] and wrong(item="ROSA") == ["falta quantity"]
    assert wrong(item="CRAVO", quantity=True) == ["item CRAVO não está na tela", "quantity True precisa ser um número inteiro"]
    assert wrong(item="ROSA", quantity=1, time=15, method="fiado", color="azul") == [
        "time 15 precisa ser texto", "method fiado precisa ser um de: pix, card", "color não existe em set_item"]


def test_a_loja_de_brinquedo_passa_pela_mesma_conferencia():
    assert find_spec("shopman.shop.conversational.turn.check"), "a conferência do turno ainda não mora no repositório"
    from shopman.shop.conversational.turn import check
    from shopman.shop.tests.florist_support import Florist

    shop = Florist()
    put, scene = shop.actions()[0], shop.scene()
    assert check.arguments(put, {"item": "ROSA", "quantity": 2}, scene.facts, scene.choices) == []
    assert check.message(["Há {ROSA.quantity} {ROSA.name}."], scene.facts, {}, {}, "", "") == (["Há 3 Rosas."], [])
