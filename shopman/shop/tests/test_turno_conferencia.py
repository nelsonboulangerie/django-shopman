"""A conferência do turno (DEV-2026-1817): nenhum número sai para o cliente sem fato que o sustente. A loja é inventada: a conferência não conhece padaria."""
import ast
import sys
from importlib.util import find_spec
from itertools import product
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[1] / "conversational" / "turn"

FACTS = {
    "ROSA": {"name": "Rosas", "price": "R$ 80,00", "in_cart": "4", "size": "40 cm"}, "BRANCA": {"name": "Orquídea Phalaenopsis", "price": "R$ 90,00"},
    "LIRIO": {"name": "Lírios", "price": "R$ 60,00", "quantity@2030-05-07": "12"},
    "2030-05-07": {"day": "terça, 07/05", "weekday": "terça", "date": "07/05", "hours": "9h às 18h"},
    "2030-05-08": {"day": "quarta, 08/05", "weekday": "quarta", "date": "08/05"},
    "cart": {"total": "R$ 320,00", "slot": "a partir das 9h"}, "R1": {"asked": "900"},
    "faq:frete": {"question": "Quanto é o frete?", "answer": "O frete custa R$ 5,00 na cidade."}, "faq:horas": {"question": "Que horas?", "answer": "Para quinta, entregamos a partir das 17h."},
}
LISTS = {"times": {"1": "A partir das 9h"}, "tarde": {"1": "A partir das 15h"}}
ABOUT = {"2030-05-07": {"times"}, "2030-05-08": {"tarde"}, "R1": {"LIRIO"}}


def _module():
    assert find_spec("shopman.shop.conversational.turn.check"), "a conferência do turno ainda não mora no repositório"
    from shopman.shop.conversational.turn import check

    return check


def _check(*parts, said="", offer=None):
    return _module().message(list(parts), FACTS, LISTS, ABOUT, said, said, offer)


def test_o_nucleo_so_usa_a_biblioteca_padrao():
    assert PACKAGE.is_dir(), "o turno ainda não mora no repositório"
    for source in PACKAGE.glob("*.py"):
        for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module] if isinstance(node, ast.ImportFrom) and not node.level else []
            assert all(name.split(".")[0] in sys.stdlib_module_names for name in names), (source.name, names)


def test_o_marcador_vira_o_valor_como_a_casa_escreve_e_o_dia_ja_dito_nao_se_repete():
    assert _check("As {ROSA.name} saem por {ROSA.price}.") == (["As Rosas saem por R$ 80,00."], [])
    assert _check("Fica para terça, {2030-05-07.day}.")[0] == ["Fica para terça, 07/05."]


@pytest.mark.parametrize("text", [
    "Seria para entrega ou retirada?", "Disponha!", "Na terça, 07/05, a partir das 9h.", "Suas 4 rosas saem por R$ 80,00 cada.", "Deu R$ 320,00.",
    "Deu 320 reais.", "O frete custa R$ 5,00 na cidade.", "Na terça há 12 lírios.", "Às 8h não temos.", "Para quinta, entregamos a partir das 17h.",
    "São 900 lírios?", "Pus [número omitido] rosas."])
def test_o_que_a_loja_mostra_ou_ele_disse_passa_sem_a_ia_dizer_de_onde_tirou(text):
    assert _check(text, said="por 10 reais, umas 8h")[1] == []


THREE = {"do": "set_item", "item": "ROSA", "quantity": 3}
LIES = {
    "preco_por_frase": "As rosas custam R$ 60,00. Os lírios custam R$ 80,00.",
    "estoque_do_dia_da_frase": ["Na terça há lírios.", "Na quarta há 12 lírios."], "quantidade_nao_vira_preco": "As rosas custam R$ {ROSA.in_cart}.",
    "estoque_do_dia_da_frase_marcador": ["Na terça há lírios.", "Na quarta há {LIRIO.quantity@2030-05-07} lírios."],
    "estoque_datado_exige_dia": "Há {LIRIO.quantity@2030-05-07} lírios.", "proposta_de_outra_quantidade": "Levo 5 para você?",
    "preco_no_singular_so_do_cliente": "As rosas custam 1 real.", "preco_por_extenso": "As rosas custam oitenta reais.",
    "preco_inventado_entre_colchetes": "As rosas custam [R$ 777,00].", "numero_literal_sem_fonte": "Há 999999999 rosas.",
    "proposta_nao_comprova_estoque": "Temos 3 rosas.", "medida_nao_e_estoque": "Temos 40 rosas.",
    "total_da_sacola_nao_e_preco_unitario": "Cada uma das rosas custa {cart.total}.", "total_da_sacola_a_mao": "Cada uma das rosas custa R$ 320,00.",
} | {text: text for text in (
    "A rosa sai por R$ 10,00.", "O frete é grátis.", "Dou 10% de desconto.", "Na terça, a partir das 15h.", "O lírio fica pronto às 15h.", "Custa {ROSA.cost}.",
    "Para quinta, o lírio sai a partir das 17h.", "Custa {ROSA.", "Sai por R$ [número omitido].", "Sai por [número omitido] reais.")}


@pytest.mark.parametrize("name", LIES)
def test_o_que_a_loja_nao_sustenta_nao_sai(name):
    texts, problems = _check(*([LIES[name]] if isinstance(LIES[name], str) else LIES[name]), said="por 10 reais, 1 real ou [número omitido] reais, umas 14h", offer=THREE)
    assert texts[-1] is None and problems and not {"\0", "\1"} & set("".join(problems))


HEARD = "pode entregar dia 20 às 10h ou às 8h? chega em 30 minutos? devolvem em 2 dias? 15/08 dá? quero 50 lírios, umas 19h"


@pytest.mark.parametrize("text", [
    "Sim, entregamos na terça às 10h.", "Combinado, sua entrega chega às 10h.", "Sim, chega em 30 minutos.", "Devolvemos o valor em 2 dias.", "Entregamos até as 10.", "Fica para o dia 20.",
    "Sim, em 15/08 entregamos.", "Não se preocupe, chega às 8h.", "Não tem problema entregar às 8h.", "Às 10h não dá.", "Fica pronto em 2h.", "Chega em 30 min."])
def test_hora_data_e_prazo_que_so_o_cliente_disse_nao_viram_promessa_da_loja(text):
    """A casa oferece "a partir das 9h": às 10h ela entrega, então negar também seria falso."""
    texts, [problem] = _check(text, said=HEARD + " em 2h?")
    assert texts == [None] and "só a loja diz" in problem, problem


@pytest.mark.parametrize("text", ["Às 8h não dá, só a partir das 9h.", "Não entregamos às 8h.", "Na terça, 07/05, a partir das 9h.", "Pode ser no dia 07, a partir das 9h.", "Coloquei 50 lírios.",
                                  "Dos 50 lírios que você pediu, na terça há 12 lírios.", "São 50?", "Hoje a loja fecha às 18h, então não consigo às 19h.", "De qual deles você gostaria, para as 50 unidades?"])
def test_a_hora_dele_se_nega_quando_a_loja_nao_a_oferece_e_a_quantidade_dele_se_repete(text):
    assert _check(text, said=HEARD)[1] == []


def test_varredura_so_sai_o_valor_daquele_item_daquele_dia_e_daquela_especie():
    """Cada valor da loja, por marcador e à mão, no lugar do preço e no da quantidade, na frase de cada item, sem dia e em cada dia. Quantidade não vira preço."""
    values = [(ref, field, value) for ref in ("ROSA", "BRANCA", "LIRIO", "cart", "R1") for field, value in FACTS[ref].items() if field not in ("name", "slot", "size")]
    for item, when, (ref, field, value) in product(("ROSA", "BRANCA", "LIRIO"), ("", "Na terça, 07/05, ", "Na quarta, 08/05, "), values):
        name, day = FACTS[item]["name"], field.partition("@")[2]
        own = item in {ref, *ABOUT.get(ref, ())} and (not day or FACTS[day]["date"] in when)
        for written, price in product((f"{{{ref}.{field}}}", value), (True, False)):
            text = f"{when}há {written} {name}." if not price else f"{when}{name} custa {written}." if "R$" in value else f"{when}{name} custa R$ {written}."
            assert (_check(text)[0] != [None]) == (own and ("R$" in value or not price)), text


def test_o_preco_que_so_o_cliente_disse_nao_e_o_da_loja_e_o_motivo_volta_para_a_ia():
    _, [problem] = _check("Isso, sai por R$ 50,00.", said="a rosa não é R$ 50,00?")
    assert "é o que ele disse, não a loja" in problem and "(em: Isso, sai por R$ 50,00.)" in problem
    assert _check("Levo 3 para você?", offer=THREE)[1] == []


def test_os_argumentos_da_acao_saem_da_tela():
    check = _module()
    from shopman.shop.conversational.turn import Action, Arg

    action = Action("set_item", "põe na sacola", {"item": Arg("item"), "quantity": Arg("quantity"), "time": Arg("text", required=False),
                                                  "method": Arg("choice", required=False, values=("pix", "card"))})
    wrong = lambda **given: check.arguments(action, given, FACTS, {})  # noqa: E731
    assert wrong(item="ROSA", quantity=2, time="15h30", method="pix") == [] and wrong(item="ROSA") == ["falta quantity"]
    assert wrong(item="CRAVO", quantity=True) == ["item CRAVO não está na tela", "quantity True precisa ser um número inteiro"]
    assert wrong(item="ROSA", quantity=1, time=15, method="fiado", color="azul") == [
        "time 15 precisa ser texto", "method fiado precisa ser um de: pix, card", "color não existe em set_item"]


def test_a_loja_de_brinquedo_passa_pela_mesma_conferencia():
    check = _module()
    from shopman.shop.tests.florist_support import Florist

    put, scene = (shop := Florist()).actions()[0], shop.scene()
    assert check.arguments(put, {"item": "ROSA", "quantity": 2}, scene.facts, scene.choices) == []
    assert check.message(["Há {ROSA.quantity} {ROSA.name}."], scene.facts, {}, {}, "", "") == (["Há 3 Rosas."], [])
