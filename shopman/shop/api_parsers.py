"""O leitor de JSON das APIs: número que não é finito não entra."""

from __future__ import annotations

import math

from rest_framework.exceptions import ValidationError
from rest_framework.parsers import JSONParser


class FiniteJSONParser(JSONParser):
    """``JSONParser`` que recusa ``1e400``, ``NaN`` e ``Infinity`` com 400, dizendo o campo.

    O ``STRICT_JSON`` do DRF barra ``NaN`` e ``Infinity`` escritos, em inglês e sem campo, e deixa
    passar ``1e400``: o Python lê infinito, e a rota quebra adiante (500 na impressão digital da
    tentativa). Aqui o ``strict`` sai para os três chegarem juntos à mesma recusa.
    """

    strict = False

    def parse(self, stream, media_type=None, parser_context=None):
        data = super().parse(stream, media_type, parser_context)
        pending = [("", data)]
        while pending:  # pilha, e não recursão: corpo muito aninhado não estoura
            path, value = pending.pop()
            if isinstance(value, float) and not math.isfinite(value):
                raise ValidationError({path or "non_field_errors": ["Número inválido. Confira o valor."]})
            items = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
            pending.extend((f"{path}.{key}" if path else str(key), item) for key, item in items)
        return data
