"""Aceite das lacunas da auditoria #4804 na ficha DEV-2026-305 (reparo DEV-2026-1053).

Cada teste reproduz uma lacuna como a auditoria a mediu. A lacuna 5 falha por assertion no main de antes: o aceite
`scripts/tests/test_docstring_reap_stuck.py` só olhava a docstring e aceitava o módulo sem o import de
`save_if_claimed`. As outras quatro já estão fechadas no main e ficam como trava. Lê a ficha real e não toca banco,
rede nem browser.
"""
from __future__ import annotations

import importlib
from pathlib import Path

from scripts.tests.test_scripts_tests_na_fila import ROOT as RAIZ
from scripts.tests.test_scripts_tests_na_fila import _testes_na_fila

ROOT = Path(__file__).resolve().parents[2]
FICHA = ROOT / "docs/frentes/DEV-2026-305.md"
ORIGEM = ROOT / "packages/orderman/shopman/orderman/management/commands/process_directives.py"
ALVO = "scripts/tests/test_docstring_reap_stuck.py"
IMPORT = "from shopman.orderman.claims import save_if_claimed"


def _texto() -> str:
    return FICHA.read_text(encoding="utf-8")


def _tarefa_1() -> str:
    return _texto().split("### Tarefa 1", 1)[1]


def _pronto_e() -> str:
    return _texto().split("## Pronto é", 1)[1].split("## O que a base", 1)[0]


def test_lacuna_1_o_aceite_entra_na_fila():
    assert ALVO in _testes_na_fila(RAIZ), f"{ALVO} não é rodado por nenhum passo da fila"


def test_lacuna_2_a_nota_da_tarefa_diz_a_origem():
    assert "Origem do defeito: #2091" in _tarefa_1()


def test_lacuna_3_o_pronto_e_manda_isolar_a_docstring_por_ast():
    pronto = _pronto_e()
    assert "como texto" not in pronto
    assert "ast" in pronto


def test_lacuna_4_o_pronto_e_nao_promete_grep_do_pacote():
    pronto = _pronto_e()
    assert "Nenhum código do packages/orderman" not in pronto
    assert "docstring" in pronto


def test_lacuna_5_o_aceite_recusa_a_remocao_do_import():
    modulo = importlib.import_module("scripts.tests.test_docstring_reap_stuck")
    guarda = getattr(modulo, "_erros", None)
    assert callable(guarda), "o aceite ainda só olha a docstring: um módulo sem o import passa"
    texto = ORIGEM.read_text(encoding="utf-8")
    remocao = texto.replace(f"{IMPORT}\n", "", 1)
    comentario = texto.replace(f"{IMPORT}\n", f"# {IMPORT}\n", 1)
    apelido = texto.replace(IMPORT, f"{IMPORT} as outro_nome", 1)
    aninhado = texto.replace(f"{IMPORT}\n", "", 1).replace(
        "def _reap_stuck_directives", f"def _outro():\n    {IMPORT}\n\n\ndef _reap_stuck_directives", 1)
    mutacoes = (remocao, comentario, apelido, aninhado)
    assert all(m != texto for m in mutacoes), "o módulo não tem a linha de import da lacuna"
    assert guarda(remocao), "o aceite aceita o módulo sem o import de save_if_claimed"
    assert guarda(comentario), "o aceite aceita o import comentado, que não importa nada"
    assert guarda(apelido), "o aceite aceita o import apelidado, e save_if_claimed some do escopo"
    assert guarda(aninhado), "o aceite aceita o import dentro de uma função, fora do escopo do módulo"
    assert guarda(texto) == []
