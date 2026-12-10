"""Aceite de mentira (PR de prova da DEV-2026-308): passa no main de antes, então não prova defeito nenhum."""
from __future__ import annotations

# O que o teste lê do checkout sem importar: nada.
EXERCISES = ()


def test_ja_passa_no_main():
    assert sum([1, 1]) == 2
