"""O que a IA devolve, em texto, vira ``Step``. O que está fora do formato é recusado, nunca adivinhado.

Dois formatos, e só eles: ``{"calls": [{"offer": "...", "args": {...}}]}`` ou ``{"lines": ["..."]}``.
Lista de frases vazia é a IA calando de propósito.
"""

from __future__ import annotations

import json
from typing import Any, NoReturn

from .contracts import Call, Say, Step


def read_step(raw: str) -> Step:
    """Lê a resposta da IA. ``ValueError`` se ela não for exatamente um dos dois formatos."""
    match json.loads(raw, parse_float=_refuse, parse_constant=_refuse):
        case {"calls": [_, *_] as calls, **rest} if not rest:
            return tuple(_call(item) for item in calls)
        case {"lines": [*lines], **rest} if not rest and all(_is_text(line) for line in lines):
            return Say(tuple(lines))
    raise ValueError("a resposta não é uma lista de pedidos nem uma lista de frases")


def _call(item: Any) -> Call:
    match item:
        case {"offer": str(offer), "args": dict(args), **rest} if not rest:
            return Call(offer, args)
    raise ValueError("pedido fora do formato")


def _is_text(line: Any) -> bool:
    return isinstance(line, str) and bool(line.strip())


def _refuse(number: str) -> NoReturn:
    raise ValueError(f"número fora do contrato: {number}")
