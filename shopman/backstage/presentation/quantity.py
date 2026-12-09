"""Quantidade escrita para o operador: número e unidade presos.

O espaço não separável impede que a tela quebre "2,5" numa linha e "kg" na outra
(#3669, #4677). É o espelho do ``joinQty`` da superfície da Produção (#4593).
"""

from __future__ import annotations

import re

NBSP = "\u00a0"
_NUMBER_THEN_WORD = re.compile(r"(\d)[ \t]+(?=[^\d\s])")


def join_qty(amount: str, unit: str | None = "") -> str:
    """Prende o número à unidade: ``join_qty("2,5", "kg")`` dá ``2,5`` e ``kg`` sem quebra.

    A unidade é aparada; vazia, só de espaços ou ``None``, volta só o número. O número
    passa como veio: quem chama manda sempre o texto de um número formatado.
    """
    word = (unit or "").strip()
    return f"{amount}{NBSP}{word}" if word else amount


def keep_number_with_unit(text: str) -> str:
    """Prende cada número à palavra que vem logo depois ("potes de 100 g").

    Espelho do ``keepNumberWithUnit`` da superfície da Produção (#3656): serve ao texto
    cadastrado, como o rótulo de uma conversão, em que número e unidade já vêm juntos.
    """
    return _NUMBER_THEN_WORD.sub(rf"\1{NBSP}", text)
