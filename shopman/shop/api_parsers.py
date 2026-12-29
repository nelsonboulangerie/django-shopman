"""O leitor de JSON das APIs: número que não é finito não entra."""

import codecs
import json
import logging
import math

from django.conf import settings
from rest_framework.exceptions import ParseError
from rest_framework.parsers import JSONParser

logger = logging.getLogger(__name__)


class FiniteJSONParser(JSONParser):
    """``JSONParser`` que recusa ``1e400``, ``NaN`` e ``Infinity`` com 400, sem repetir nada do corpo.

    O do DRF deixa passar ``1e400`` (o Python lê infinito), não abre lugar para o ``parse_float`` e
    responde com o texto da exceção. A recusa segue sendo ``ParseError``, que uma rota já trata.
    """

    def parse(self, stream, media_type=None, parser_context=None):
        # Aqui dentro: o ``api_errors`` importa as views do DRF, que carregam este leitor.
        from shopman.shop.api_errors import FALLBACK_DETAIL, validation_error_payload

        def finite(text):  # o ``json`` passa por aqui todo número do texto; o primeiro ruim encerra a leitura
            value = float(text)
            if not math.isfinite(value):
                raise ParseError(validation_error_payload(["Número inválido. Confira o valor."]))
            return value

        encoding = (parser_context or {}).get("encoding", settings.DEFAULT_CHARSET)
        try:
            return json.load(codecs.getreader(encoding)(stream), parse_constant=finite, parse_float=finite)
        except (ValueError, RecursionError) as exc:
            logger.warning("api_json_unreadable type=%s: %s", type(exc).__name__, exc)
            raise ParseError(validation_error_payload([FALLBACK_DETAIL])) from exc
