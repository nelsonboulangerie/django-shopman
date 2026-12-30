"""O CPF ou o CNPJ que o cliente digita: a casca o reconhece antes da IA e o entrega à loja.

Só vale com a pergunta da loja de pé, com a pontuação de documento ou com o nome dele na fala: celular com DDD também tem
11 dígitos, e um em cada cem passa na conta do CPF. O número que passa na conta e não tem nada disso, a loja pergunta.
"""

from __future__ import annotations

from itertools import groupby

from shopman.utils.documents import is_valid_tax_id

HIDDEN, UNSURE = "[CPF informado]", "[número informado]"
_SHAPES = {"999.999.999-99", "999999999-99", "99.999.999/9999-99"}
_NAMES = {"cpf", "cnpj"}


def typed_document(text: str, *, asked: bool = False) -> tuple[str, str, bool] | None:
    """(os dígitos, a fala sem eles, se é mesmo o documento), ou ``None``. Na dúvida não há dígitos: só a pergunta.

    O que tem a forma de documento sai da fala mesmo que a conta não feche: é um CPF com um dígito errado, e a loja o diz.
    """
    named = any("".join(word) in _NAMES for letters, word in groupby(text.casefold(), str.isalnum) if letters)
    runs = ["".join(run) for _inside, run in groupby(text, lambda mark: mark.isdecimal() or mark in " .-/")]
    for piece in (piece.strip(" .-/") for run in runs for piece in (run, *run.split())):
        digits = "".join(filter(str.isdecimal, piece))
        shaped = "".join("9" if mark.isdecimal() else mark for mark in piece) in _SHAPES
        valid = is_valid_tax_id(digits)
        if shaped or (asked and len(digits) in (11, 14)) or (valid and named):
            return digits, text.replace(piece, HIDDEN), True
        if valid:
            return "", text.replace(piece, UNSURE), False
    return None
