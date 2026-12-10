"""Quantidade que o servidor manda escrita prende número e unidade (#4677).

A superfície da Produção prende o que ela mesma monta (``joinQty``, #4593); o que chega
pronto das projections tem de chegar preso também, senão a tela quebra "2,5" numa linha e
"kg" na outra (#3669).
"""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

from shopman.backstage.projections import production, recipe_book

try:
    from shopman.backstage.presentation.quantity import join_qty, keep_number_with_unit
except ImportError:  # antes do conserto: o servidor junta com espaço comum e não mexe no rótulo

    def join_qty(amount: str, unit: str | None = "") -> str:
        return f"{amount} {(unit or '').strip()}".rstrip()

    def keep_number_with_unit(text: str) -> str:
        return text


NBSP = "\u00a0"
PROJECTIONS = Path(recipe_book.__file__).parent
# f-string que junta à mão um valor e a unidade com espaço comum: `f"{x} g"`, `{x} kg"`, `f"0 {unit}"`.
JUNTA_A_MAO = re.compile(r"\} (g|kg|mg|ml|l|un\.)[\"' ]|f\"\d+ \{")


def test_join_qty_prende_e_some_sem_unidade():
    assert join_qty("2,5", "kg") == f"2,5{NBSP}kg"
    assert join_qty("2", " dz ") == f"2{NBSP}dz"
    assert join_qty("52") == "52"
    assert join_qty("700", " ") == "700"
    assert join_qty("3", None) == "3"
    assert join_qty("", "kg") == f"{NBSP}kg"
    assert join_qty(" 2 ", "kg") == f" 2 {NBSP}kg"


def test_rotulo_cadastrado_prende_cada_numero_a_palavra_seguinte():
    assert keep_number_with_unit("potes de 100 g") == f"potes de 100{NBSP}g"
    assert keep_number_with_unit("100\tg") == f"100{NBSP}g"
    assert keep_number_with_unit("3 potes") == f"3{NBSP}potes"
    assert keep_number_with_unit("litros") == "litros"


def test_livro_de_receitas_prende_gramas_e_quantidade():
    assert recipe_book._grams_display(Decimal("850")) == f"850{NBSP}g"
    assert recipe_book._grams_display(Decimal("1200")) == f"1,2{NBSP}kg"
    assert recipe_book._delta_grams_display(Decimal("50")) == f"+50{NBSP}g"
    assert recipe_book._quantity_display(Decimal("3"), "un") == f"3{NBSP}un"
    assert recipe_book._quantity_display(Decimal("700"), "") == "700"


def test_producao_prende_medida_preparo_soma_e_anotacao():
    assert production._measure(Decimal("2.5"), "kg") == f"2,5{NBSP}kg"
    assert production._measure(Decimal("4"), "un.") == f"4{NBSP}un."
    assert production._preparation_measure(Decimal("1.2"), "kg") == f"1200{NBSP}g"
    assert production._amount_display("kg", Decimal("0")) == f"0{NBSP}g"
    assert production._amounts_display([("un", Decimal("3")), ("g", Decimal("1500")), ("ml", Decimal("200"))]) == (
        f"3{NBSP}un. · 1,5{NBSP}kg · 200{NBSP}ml"
    )
    assert production._amounts_display([("g", Decimal("850"))]) == f"850{NBSP}g"
    assert production._amounts_display([("ml", Decimal("1500"))]) == f"1,5{NBSP}l"
    assert production._amounts_display([("caixa", Decimal("2"))]) == f"2{NBSP}caixa"
    potes = production._CountingConversion(
        label="potes de 100 g", factor=Decimal("100"), base_unit="g", is_approximate=False
    )
    assert production._preparation_annotation(Decimal("300"), "g", potes) == f"(3{NBSP}potes de 100{NBSP}g)"


def test_nenhuma_projection_da_producao_junta_numero_e_unidade_a_mao():
    achados = [
        f"{arquivo.name}:{n}: {linha.strip()}"
        for arquivo in (PROJECTIONS / "recipe_book.py", PROJECTIONS / "production.py")
        for n, linha in enumerate(arquivo.read_text(encoding="utf-8").splitlines(), start=1)
        if JUNTA_A_MAO.search(linha)
    ]
    assert achados == []
