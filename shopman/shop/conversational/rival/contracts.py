# ruff: noqa: E702
"""O contrato da loja, copiado como foi dado. Nada aqui é desta frente."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

Json = Any


@dataclass(frozen=True, slots=True)
class Party:
    conversation: str            # nunca nasce de texto do cliente
    assurance: str               # "anonymous" | "transported" | "verified"
    rev: int                     # a revisão da conversa que este turno leu


@dataclass(frozen=True, slots=True)
class Block:                     # texto da loja; sai como está
    text: str                    # o que o cliente lê
    read: str                    # o que a IA e os conferentes leem. Obrigatório, sem padrão
    sole: bool = False           # com ele na mensagem, nenhuma frase da IA sai


@dataclass(frozen=True, slots=True)
class Offer:                     # espelha shop.projections.types.Action
    ref: str; kind: str          # "look" | "act"
    what: str                    # para que serve, na frase da loja
    args: Mapping[str, Json]     # {"enum": [...]} | {"int": [min, max]} | {"text": max}
                                 # Todo argumento listado é obrigatório: o pedido leva todos, e só eles.
                                 # "Manter como está" é um valor que a loja põe no enum, nunca um argumento que falta
    enabled: bool; reason: str   # reason: por que não, na frase da loja; sai ao cliente se a IA a pedir
    asks: bool                   # True: pedir não executa, abre a pergunta de consentimento. Sem padrão


@dataclass(frozen=True, slots=True)
class Ask:                       # a pergunta da loja que está de pé: no máximo uma por cliente
    id: str                      # fechado: o que a resposta faz, com que argumentos, sobre qual estado.
                                 # Muda se qualquer coisa mudar. Vale uma vez
    kind: str                    # "consent" | "sealed:<tipo>"
    block: Block                 # a pergunta como o cliente a lê
    options: tuple[tuple[str, str], ...]    # (valor, rótulo) para canal com botão; () se não há


@dataclass(frozen=True, slots=True)
class View:
    ref: str
    read: str                    # a vista como a IA a lê
    facts: Mapping[str, str]     # id -> valor escrito como a casa escreve
    blocks: tuple[Block, ...]
    offers: tuple[Offer, ...]
    ask: Ask | None              # só a raiz a traz
    missing: str                 # a pergunta da loja para o que falta; só sai se a IA não falou
    complete: bool               # o que não está aqui não existe nesta vista


@dataclass(frozen=True, slots=True)
class Call:
    offer: str; args: Mapping[str, Json]


@dataclass(frozen=True, slots=True)
class Answer:
    ask: str                     # Ask.id
    value: Json                  # o valor do botão, o conteúdo lacrado, ou None para o sim
    evidence: tuple[str, ...]    # ids das entradas, nunca o texto


@dataclass(frozen=True, slots=True)
class Receipt:
    state: str                   # "applied" | "refused" | "unknown"
    block: Block                 # o que a loja diz do que foi pedido: feito, ou por que não


class Store(Protocol):
    def look(self, who: Party, ref: str, args: Mapping[str, Json]) -> View: ...
    def act(self, who: Party, change: tuple[Call, ...] | Answer, *, slot: str) -> Receipt: ...
