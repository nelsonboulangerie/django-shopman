"""O leitor de JSON das APIs: número que não é finito não entra."""

import codecs
import json
import logging
import math

from django.conf import settings
from rest_framework.exceptions import ParseError
from rest_framework.parsers import JSONParser


class NonFiniteNumber(ParseError):
    """O corpo traz número que não é finito. Quem trata ``ParseError`` deixa esta recusa passar."""


class FiniteJSONParser(JSONParser):
    """O do DRF deixa passar ``1e400``, não abre lugar para o ``parse_float`` e responde com o texto da exceção."""

    def parse(self, stream, media_type=None, parser_context=None):
        # Aqui dentro: o ``api_errors`` importa as views do DRF, que carregam este leitor.
        from shopman.shop.api_errors import FALLBACK_DETAIL, validation_error_payload

        def finite(text):  # o ``json`` passa por aqui todo número do texto; o primeiro ruim encerra a leitura
            if not math.isfinite(value := float(text)):
                raise NonFiniteNumber(validation_error_payload(["Número inválido. Confira o valor."]))
            return value

        encoding = (parser_context or {}).get("encoding", settings.DEFAULT_CHARSET)
        try:
            return json.load(codecs.getreader(encoding)(stream), parse_constant=finite, parse_float=finite)
        except (ValueError, RecursionError) as exc:
            logging.getLogger(__name__).warning("api_json_unreadable type=%s: %s", type(exc).__name__, exc)
            raise ParseError(validation_error_payload([FALLBACK_DETAIL])) from exc
