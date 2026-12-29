"""O leitor de JSON das APIs: número que não é finito não entra."""

import codecs
import json
import math

from django.conf import settings
from rest_framework.exceptions import ParseError, ValidationError
from rest_framework.parsers import JSONParser


class FiniteJSONParser(JSONParser):
    """``JSONParser`` que recusa ``1e400``, ``NaN`` e ``Infinity`` com 400, e diz o campo se der.

    O do DRF deixa passar ``1e400`` (o Python lê infinito) e não abre lugar para o ``parse_float``.
    """

    def parse(self, stream, media_type=None, parser_context=None):
        encoding, refused = (parser_context or {}).get("encoding", settings.DEFAULT_CHARSET), []

        def number(text):  # a trava: o ``json`` passa por aqui todo número do texto, mesmo o de chave repetida
            value = float(text)
            if not math.isfinite(value):
                refused.append(text)
            return value

        try:
            data = json.load(codecs.getreader(encoding)(stream), parse_constant=number, parse_float=number)
        except (ValueError, RecursionError) as exc:
            raise ParseError(f"JSON parse error - {exc}") from exc
        field, pending = "", [("", data)] if refused else []
        while pending and not field:  # pilha, e não recursão: corpo muito aninhado não estoura
            path, value = pending.pop()
            field = path if isinstance(value, float) and not math.isfinite(value) else ""
            items = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
            pending.extend((f"{path}.{key}" if path else str(key), item) for key, item in items)
        if refused:
            raise ValidationError({field or "non_field_errors": ["Número inválido. Confira o valor."]})
        return data
