"""A fronteira com a IA: o que ela recebe em texto, a forma que se pede e a leitura do que ela devolve.

Um passo é um pedido, ``{"calls": [{"offer": "...", "args": {...}}]}``, ou uma fala, ``{"lines": ["..."]}``; lista de
frases vazia, sozinha, é a IA calando. Vieram os dois: se há pedido, vale ele, e a IA fala de novo depois de ver o
resultado; se não há, vale a fala. O que está fora disso é recusado, nunca adivinhado.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import fields, is_dataclass
from typing import Any

from .contracts import Call, Json, Offer, Say, Step

#: A única função de IA, igual para todo provedor: (instrução, material, forma) -> o JSON já decodificado.
#: A forma é um JSON Schema. Quem não consegue responder levanta erro.
Think = Callable[[str, str, dict[str, Json]], Json]


def as_text(value: Any) -> str:
    """O material que a IA lê: o próprio contrato em JSON, com os nomes dos campos, menos o que ele esconde (``repr=False``)."""
    return json.dumps(value, ensure_ascii=False, default=_as_json)


def closed(**properties: Json) -> dict[str, Json]:
    """Objeto com exatamente estes campos."""
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def step_shape(offers: tuple[Offer, ...]) -> dict[str, Json]:
    """A forma de um passo: falar, ou pedir uma das ofertas da mesa com os argumentos dela."""
    calls = [
        closed(
            offer={"type": "string", "enum": [offer.ref]},
            args=closed(**{name: _argument(rule) for name, rule in offer.args.items()}),
        )
        for offer in offers
    ]
    speak = closed(lines={"type": "array", "items": {"type": "string"}})
    if not calls:
        return speak
    return {"anyOf": [closed(calls={"type": "array", "items": {"anyOf": calls}}), speak]}


def read_step(answer: Json) -> Step:
    """Lê a resposta da IA. ``ValueError`` se ela não for um pedido nem uma fala."""
    match answer:
        case {"calls": [_, *_] as calls, "lines": [*_], **rest} | {"calls": [_, *_] as calls, **rest} if not rest:
            return tuple(_call(item) for item in calls)
        case {"calls": [], "lines": [_, *_] as lines, **rest} | {"lines": [*_] as lines, **rest} if not rest and all(
            isinstance(line, str) and line.strip() for line in lines
        ):
            return Say(tuple(lines))
    raise ValueError("a resposta não é uma lista de pedidos nem uma lista de frases")


def _call(item: Json) -> Call:
    match item:
        case {"offer": str(offer), "args": dict(args), **rest} if not rest:
            return Call(offer, args)
    raise ValueError("pedido fora do formato")


def _argument(rule: Json) -> Json:
    """Só o tipo: o limite de número e de tamanho a IA lê na oferta, e quem o confere é o núcleo."""
    match rule:
        case {"enum": choices}:
            return {"enum": choices}
        case {"int": _}:
            return {"type": "integer"}
    return {"type": "string"}


def _as_json(value: Any) -> dict[str, Any]:
    if is_dataclass(value):
        return {field.name: getattr(value, field.name) for field in fields(value) if field.repr}
    return dict(value)
