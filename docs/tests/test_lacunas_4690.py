"""Aceite do reparo da lacuna da auditoria #4690 na ficha DEV-2026-290.

A auditoria do PR #4674 (árvore 269b487f5852) mediu que a descrição da trava de fonte da ficha
(``${...} ${...unit}``) casa a linha 1514 de ``ProductionStageGrid.vue``, que junta um rótulo de estado
a uma quantidade já formatada. A linha não está no ``pode_tocar`` da DEV-2026-290; sem a decisão, o
executor teria de alterar uma linha fora do escopo ou afrouxar a trava.

No main de antes este aceite falha por ``AssertionError``: a ficha não decide a exclusão. No PR, a ficha
registra que a trava só reprova a unidade escrita direto na segunda interpolação, sem chamada antes
dela, e que a linha da grade não é ofensora; a trava não muda. O segundo teste trava os dois lados no
arquivo real.

Sem banco, rede ou browser.
"""

from __future__ import annotations

import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-290.md"
TRAVA = RAIZ / "surfaces/production-nuxt/tests/presentation/v6Conformity.test.ts"
GRADE = RAIZ / "surfaces/production-nuxt/app/components/ProductionStageGrid.vue"
BRACO = r"\$\{[^}]+\} \$\{[^}(]*unit[^}(]*\}"
LARGO = r"\$\{[^}]*\} \$\{[^}]*unit"


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _pronto_e() -> str:
    texto = _texto(FICHA)
    assert "## Pronto é" in texto, "a ficha não tem a seção Pronto é"
    return texto.split("## Pronto é", 1)[1].split("## O que a base já resolve", 1)[0]


def _linha_da_grade() -> str:
    return next(
        linha
        for linha in _texto(GRADE).splitlines()
        if "plannedStateLabel(row)" in linha and "formatQty" in linha
    )


def test_a_ficha_decide_o_falso_positivo_da_grade():
    pronto = _pronto_e()
    assert "ProductionStageGrid.vue" in pronto, "a ficha não cita a grade do falso positivo"
    assert "não é ofensora" in pronto, "a ficha não decide que a linha da grade não é ofensora"
    assert "sem chamada antes dela" in pronto, "a ficha não diz por que a unidade da grade fica fora"
    assert "a trava não afrouxa" in pronto, "a ficha não promete a trava intacta"
    assert "docs/tests/test_lacunas_4690.py" in pronto, "a ficha não aponta para o aceite"


def test_a_trava_nao_reprova_a_grade_e_reprova_numero_com_unidade_a_mao():
    trava = _texto(TRAVA)
    assert BRACO in trava, "a trava não tem o braço da unidade por variável"
    linha = _linha_da_grade()
    assert re.search(LARGO, linha), "a linha da grade deixou de ser o falso positivo que a auditoria mediu"
    assert not re.search(BRACO, linha), "a trava reprova a linha da grade"
    assert re.search(BRACO, "`${quantity} ${row.unit}`"), "a trava deixou de reprovar número e unidade à mão"
