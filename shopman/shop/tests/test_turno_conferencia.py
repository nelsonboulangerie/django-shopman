"""A conferência do turno (DEV-2026-1817): nenhum número sai para o cliente sem fato que o sustente.

Os casos são os que o protótipo errou em 28/12/2026, com uma loja inventada: a conferência não conhece padaria.
"""
import ast
import sys
from importlib.util import find_spec
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / "conversational" / "turn"

FACTS = {
    "ROSA": {"name": "Rosas", "price": "R$ 80,00", "quantity@2026-12-28": "32", "quantity@2026-12-29": "42"},
    "LIRIO": {"name": "Lírios", "price": "R$ 60,00", "quantity@2026-12-28": "7", "quantity@2026-12-29": "9"},
    "2026-12-28": {"day": "hoje", "weekday": "segunda-feira", "date": "28/12"},
    "2026-12-29": {"day": "amanhã", "weekday": "terça-feira", "date": "29/12"},
    "slot-09": {"label": "a partir das 9h"},
    "cart": {"total": "R$ 160,00"},
}
ABOUT = {"2026-12-29": {"slot-09"}}


def _check(*parts, said="", shown=(), offer=None):
    assert find_spec("shopman.shop.conversational.turn.check"), "a conferência do turno ainda não mora no repositório"
    from shopman.shop.conversational.turn import check

    return check.message([{"text": text, "from": list(base)} for text, base in parts], FACTS, said, ABOUT, set(shown), offer)


def test_o_nucleo_so_usa_a_biblioteca_padrao():
    assert PACKAGE.is_dir(), "o turno ainda não mora no repositório"
    for source in PACKAGE.glob("*.py"):
        for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
            names = ([alias.name for alias in node.names] if isinstance(node, ast.Import)
                     else [node.module] if isinstance(node, ast.ImportFrom) and not node.level else [])
            assert all(name.split(".")[0] in sys.stdlib_module_names for name in names), (source.name, names)


def test_o_marcador_vira_o_valor_como_a_casa_escreve():
    assert _check(("A {ROSA.name} sai por {ROSA.price}.", ["ROSA"])) == (["A Rosas sai por R$ 80,00."], [])


def test_numero_a_mao_sem_fato_nao_sai():
    texts, problems = _check(("Fica por R$ 70,00.", ["ROSA"]))
    assert texts == [None]
    assert "número sem fato: 70,00" in problems[0]


def test_o_numero_que_o_cliente_disse_a_casa_pode_repetir_e_o_de_uma_referencia_nao():
    assert _check(("Anotei 5 rosas.", ["ROSA"]), said="quero 5 rosas")[1] == []
    assert _check(("Anotei 9 rosas.", ["ROSA"]), said="entrega em [endereço 9]")[0] == [None]


def test_quantidade_de_um_dia_nao_vale_para_outro():
    texts, problems = _check(("{2026-12-29.day} há {ROSA.quantity@2026-12-28}.", ["ROSA"]))
    assert texts == [None]
    assert "é do dia 2026-12-28, e a mensagem fala de 2026-12-29" in problems[0]
    assert _check(("amanhã há {ROSA.quantity@2026-12-29}.", ["ROSA"])) == (["amanhã há 42."], [])


def test_o_estoque_de_um_item_nao_sustenta_o_de_outro():
    texts, _ = _check(("Hoje os lírios são 32.", ["LIRIO"]), ("Hoje as rosas são {ROSA.quantity@2026-12-28}.", ["ROSA"]))
    assert texts == [None, "Hoje as rosas são 32."]


def test_o_dia_ja_dito_na_frase_nao_se_repete():
    assert _check(("Fica para amanhã, {2026-12-29.day}.", ["2026-12-29"]))[0] == ["Fica para amanhã."]


def test_parte_sem_base_marcador_sem_valor_e_chave_solta_nao_saem():
    texts, problems = _check(("Temos sim.", []), ("Custa {ROSA.cost}.", ["ROSA"]), ("Custa {ROSA}.", ["ROSA"]), ("", ["ask"]))
    assert texts == [None] * 4
    assert [text.split(" (em:")[0] for text in problems] == [
        "parte sem base", "o marcador {ROSA.cost} não tem valor", "marcador malformado", "parte sem texto"]


def test_a_pergunta_pode_dizer_a_quantidade_que_propoe():
    offer = {"do": "set_item", "item": "ROSA", "quantity": 3}
    assert _check(("Levo 3 para você?", ["ask"]), offer=offer)[1] == []
    assert _check(("Levo 4 para você?", ["ask"]), offer=offer)[0] == [None]


def test_o_preco_que_so_o_cliente_disse_nao_e_o_da_loja():
    texts, problems = _check(("Isso, sai por R$ 50,00.", ["ROSA"]), said="vocês cobram R$ 50,00?")
    assert texts == [None] and "é o que o cliente disse, não a loja" in problems[0]
    assert _check(("Isso, sai por R$ 80,00.", ["ROSA"]), said="vocês cobram R$ 80,00?")[1] == []


def test_o_valor_de_outro_item_nao_entra_na_frase_deste():
    texts, problems = _check(("As rosas saem por {LIRIO.price}.", ["ROSA", "LIRIO"]))
    assert texts == [None] and "é de outro item" in problems[-1]


def test_os_argumentos_da_acao_saem_da_tela():
    assert find_spec("shopman.shop.conversational.turn.check"), "a conferência do turno ainda não mora no repositório"
    from shopman.shop.conversational.turn import Action, Arg, Choices, Option, check

    action = Action("set_item", "põe na sacola", {
        "item": Arg("item"), "quantity": Arg("quantity"), "slot": Arg("listed", required=False),
        "method": Arg("choice", required=False, values=("pix", "card"))})
    choices = {"slots": Choices("slots", "Quando?", (Option("slot-09", "a partir das 9h"),))}

    def wrong(**given):
        return check.arguments(action, given, FACTS, choices)

    assert wrong(item="ROSA", quantity=2, slot="slot-09", method="pix") == []
    assert wrong(item="ROSA") == ["falta quantity"]
    assert wrong(item="CRAVO", quantity=True) == ["item CRAVO não está na tela", "quantity True precisa ser um número inteiro"]
    assert wrong(item="ROSA", quantity=1, slot="slot-22", method="fiado", color="azul") == [
        "slot slot-22 não está em nenhuma lista da tela", "method fiado precisa ser um de: pix, card",
        "color não existe em set_item"]


def test_a_loja_de_brinquedo_passa_pela_mesma_conferencia():
    assert find_spec("shopman.shop.conversational.turn.check"), "a conferência do turno ainda não mora no repositório"
    from shopman.shop.conversational.turn import check
    from shopman.shop.tests.florist_support import Florist

    shop = Florist()
    put, scene = shop.actions()[0], shop.scene()
    assert check.arguments(put, {"item": "ROSA", "quantity": 2}, scene.facts, scene.choices) == []
    assert check.message([{"text": "Há {ROSA.quantity} {ROSA.name}.", "from": ["ROSA"]}], scene.facts, "", {}, set()) == (["Há 3 Rosas."], [])
