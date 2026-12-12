"""Aceite da lacuna de prova da auditoria do PR #5044 (issue #5047).

A auditoria da ficha DEV-2026-1117 mediu que a ficha afirma ter medido as três
lacunas da #4972 no ``origin/main`` ``ee3dae777``, mas as provas do cabeçalho
consultavam só as fichas DEV-2026-1054 e DEV-2026-304. Nenhuma prova ligava o
retrato de ``parse_version_ref`` ao ``recipe_book.py`` daquele commit, então a
ausência histórica de ``recovery`` ficava presa ao arquivo de retrato, sem a
prova que o prende ao commit.

A lacuna de código da mesma auditoria, a resposta de ``RecipeCompareView`` sem
``error.recovery`` e com ``field: a`` quando a referência inválida é a ``b``,
fecha no PR #5049 (DEV-2026-1121), com o aceite
``shopman/backstage/tests/test_o1_recusa_extra.py``.

Este arquivo trava a lacuna de prova no lugar onde ela mora: o cabeçalho da
ficha fechada. Não toca Django, banco nem rede.
"""

from __future__ import annotations

import json
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-1117.md"
RETRATO = RAIZ / "docs/tests/fixtures/lacunas_4972_ee3dae777.json"
COMANDO = "git show ee3dae777:shopman/backstage/projections/recipe_book.py"


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def test_a_prova_historica_consulta_o_recipe_book_de_ee3dae777():
    cabecalho = _cabecalho(_texto(FICHA))
    comandos = [prova["comando"] for prova in cabecalho["provas"]]
    assert any(COMANDO in comando for comando in comandos), (
        "a ficha afirma medir a lacuna no recipe_book.py de ee3dae777, "
        "mas nenhuma prova consulta o arquivo daquele commit"
    )


def test_o_retrato_guarda_o_parse_version_ref_sem_recovery():
    retrato = json.loads(_texto(RETRATO))
    fonte = retrato["parse_version_ref_ee3dae777"]

    assert "Referência de versão inválida" in fonte
    assert "recovery=" not in fonte
