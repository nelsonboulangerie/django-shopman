"""O CPF ou o CNPJ que o cliente digita: a casca o reconhece antes da IA e o entrega à loja.

Só vale com a pergunta da loja de pé, com a pontuação de documento ou com o nome dele na fala: celular com DDD também tem
11 dígitos, e um em cada cem passa na conta do CPF. O número que passa na conta e não tem nada disso, a loja pergunta.
"""

from __future__ import annotations

from collections.abc import Iterator
from itertools import groupby

from shopman.utils.documents import is_valid_tax_id

HIDDEN, UNSURE = "[CPF informado]", "[número informado]"
_SHAPES = {"999.999.999-99", "999999999-99", "99.999.999/9999-99"}
_NAMES = {"cpf", "cnpj"}


def typed_document(text: str, *, asked: bool = False) -> tuple[str, str, bool] | None:
    """(os dígitos, a fala sem eles, se é mesmo o documento), ou ``None``. Na dúvida não há dígitos: só a pergunta.

    Todos saem da fala. Dois que conferem e são diferentes vêm separados por espaço, e a loja pergunta qual. O que tem a
    forma de documento sai mesmo que a conta não feche: é um CPF com um dígito errado, e a loja o diz.
    """
    named = any("".join(word) in _NAMES for letters, word in groupby(text.casefold(), str.isalnum) if letters)
    found = list(_found(text))
    valid = [one for one in found if is_valid_tax_id(one[2])]
    shaped = [one for one in found if _shape(text[one[0]:one[1]]) in _SHAPES]
    taken = [one for one in found if one in valid or one in shaped] or (found[:1] if asked else [])
    if not taken:
        return None
    sure = bool(named or asked or shaped)
    said = text
    for start, end, _digits in reversed(taken):
        said = said[:start] + (HIDDEN if sure else UNSURE) + said[end:]
    return " ".join(dict.fromkeys(digits for *_where, digits in valid or taken[:1])) if sure else "", said, sure


def _shape(piece: str) -> str:
    return "".join("9" if mark.isdecimal() else mark for mark in piece)


def _found(text: str) -> Iterator[tuple[int, int, str]]:
    """Cada trecho com os 11 ou os 14 dígitos de um documento, (início, fim, dígitos), do começo ao fim. Nada cruza um que confere."""
    groups = [[at for at, _mark in run] for digit, run in groupby(enumerate(text), lambda pair: pair[1].isdecimal()) if digit]
    first = 0
    while first < len(groups):
        fits = []
        for last in range(first, len(groups)):
            start, end = groups[first][0], groups[last][-1] + 1
            digits = "".join(filter(str.isdecimal, text[start:end]))
            if len(digits) > 14 or set(text[start:end]) - set(digits) - set(" .-/"):
                break
            if len(digits) in (11, 14):
                fits.append((last, (start, end, digits)))
        last, best = max(fits, key=lambda fit: (is_valid_tax_id(fit[1][2]), fit[0]), default=(first, None))
        if best:
            yield best
        first = last + 1 if best and is_valid_tax_id(best[2]) else first + 1
