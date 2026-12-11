"""Aceite do reparo da lacuna da auditoria #4690 na ficha DEV-2026-290.

A auditoria do PR #4674 (árvore 269b487f5852) mediu que a descrição da trava de fonte da ficha
(``${...} ${...unit}``) casa a linha 1514 de ``ProductionStageGrid.vue``, que junta um rótulo de estado
a uma quantidade já formatada. A linha não está no ``pode_tocar`` da DEV-2026-290; sem a decisão, o
executor teria de alterar uma linha fora do escopo ou afrouxar a trava.

No main de antes este aceite falha por ``AssertionError``: a ficha não registra a decisão. No PR, a ficha
tem o item "Falso positivo decidido (#4690)" e a trava real é lida do arquivo. O segundo teste usa os
padrões de ``HAND_JOINED`` extraídos da trava, não uma cópia em Python: a linha da grade não é ofensora,
``${quantity} ${row.unit}`` continua reprovado e o braço não se estreita ao nome ``quantity``, porque
``${amount} ${row.unit}`` também reprova (#4945).

Sem banco, rede ou browser.
"""

from __future__ import annotations

import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-290.md"
TRAVA = RAIZ / "surfaces/production-nuxt/tests/presentation/v6Conformity.test.ts"
GRADE = RAIZ / "surfaces/production-nuxt/app/components/ProductionStageGrid.vue"
MARCADOR = "Falso positivo decidido (#4690):"
LARGO = r"\$\{[^}]*\} \$\{[^}]*unit"


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _pronto_e() -> str:
    texto = _texto(FICHA)
    assert "## Pronto é" in texto, "a ficha não tem a seção Pronto é"
    return texto.split("## Pronto é", 1)[1].split("## O que a base já resolve", 1)[0]


def _linha_da_grade() -> str:
    linhas = [
        linha
        for linha in _texto(GRADE).splitlines()
        if "plannedStateLabel(row)" in linha and "formatQty" in linha
    ]
    assert linhas, "a linha da grade com plannedStateLabel e formatQty sumiu"
    return linhas[0]


def _braco_da_unidade() -> re.Pattern[str]:
    """O padrão da unidade por variável, lido do ``HAND_JOINED`` real da trava."""
    trava = _texto(TRAVA)
    assert "const HAND_JOINED = [" in trava, "a trava não tem o array HAND_JOINED"
    bloco = trava.split("const HAND_JOINED = [", 1)[1].split("];", 1)[0]
    linhas = [linha.strip() for linha in bloco.splitlines() if linha.strip().startswith("new RegExp")]
    bracos = [linha for linha in linhas if "[^}(]*unit" in linha and "\\$\\{" in linha]
    assert len(bracos) == 1, f"a trava não tem um braço único da unidade por variável: {linhas}"
    achado = re.search(r"String\.raw`([^`]+)`", bracos[0])
    assert achado, f"o braço da unidade não é um String.raw: {bracos[0]}"
    return re.compile(achado.group(1))


def test_a_ficha_decide_o_falso_positivo_da_grade():
    pronto = _pronto_e()
    assert MARCADOR in pronto, "a ficha não registra a decisão do falso positivo"
    assert "ProductionStageGrid.vue" in pronto, "a ficha não cita a grade do falso positivo"
    assert "docs/tests/test_lacunas_4690.py" in pronto, "a ficha não aponta para o aceite"
    assert "é ofensora" not in pronto.replace("não é ofensora", "não ofensora"), (
        "a ficha afirma o contrário da decisão"
    )


def test_a_trava_nao_reprova_a_grade_e_reprova_numero_com_unidade_a_mao():
    braco = _braco_da_unidade()
    linha = _linha_da_grade()
    assert re.search(LARGO, linha), "a linha da grade deixou de ser o falso positivo que a auditoria mediu"
    assert not braco.search(linha), "a trava reprova a linha da grade"
    assert braco.search("`${quantity} ${row.unit}`"), "a trava deixou de reprovar número e unidade à mão"
    assert braco.search("`${amount} ${row.unit}`"), (
        "a trava estreitou o primeiro braço para o nome quantity e deixa outro número com unidade escapar"
    )
