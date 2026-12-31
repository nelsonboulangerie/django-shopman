"""Quem atende: a IA lê a mesa e devolve um passo. As instruções são as mesmas para qualquer IA e qualquer casa."""

from __future__ import annotations

from dataclasses import dataclass, replace
from itertools import zip_longest
from pathlib import Path

from .contracts import Step, Table
from .wire import Think, as_text, read_step, step_shape

INSTRUCTION = Path(__file__).with_name("instruction.md").read_text(encoding="utf-8")


@dataclass(frozen=True, slots=True)
class Attendant:
    """``Model`` sobre uma função de IA. ``voice`` é como a casa fala: dado que entra de fora."""

    think: Think
    voice: str

    def step(self, table: Table) -> Step:
        instruction = f"{INSTRUCTION}\n## VOZ\n\n{self.voice}"
        seen = [{"requests": asked, "happened": text} for asked, text in zip_longest(table.asked, table.results, fillvalue=())]
        return read_step(self.think(instruction, as_text(replace(table, results=seen)), step_shape(table.offers)))
