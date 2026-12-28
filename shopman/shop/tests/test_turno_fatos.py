"""De que item o texto fala (DEV-2026-1981): o nome escrito inteiro vale por si, e o ingrediente não é o item que o leva no nome."""
import pytest

from shopman.shop.conversational.turn import check

FACTS = {sku: {"name": name, "price": "R$ 9,00"} for sku, name in {
    "BG": "Baguete com Gergelim", "BA": "Baguete", "CP": "Croissant (Pequeno)", "CC": "Croissant de Chocolate", "PC": "Pão de Campanha"}.items()}


@pytest.mark.parametrize(("text", "said", "about"), [
    ("A Baguete acabou.", "", {"BA"}),
    ("Temos Baguete com Gergelim.", "", {"BG"}),
    ("Leva gergelim, sim.", "o Pão de Campanha leva gergelim?", {"PC"}),
    ("O Croissant está disponível.", "", {"CP"}),
    ("Croissant de Chocolate e Baguete, sim.", "", {"CC", "BA"}),
])
def test_o_item_de_que_o_texto_fala(text, said, about):
    assert check.subjects(text, said, FACTS)[0] == about
