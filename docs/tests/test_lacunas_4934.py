"""Aceite da lacuna #4934: a ficha DEV-2026-1033 declara a própria ficha e o compromisso no escopo.

A auditoria do PR #4931, na árvore do primeiro commit (56421b2c7), mediu que a execução da única
tarefa criava a própria ficha e o compromisso FEITO, mas o `pode_tocar` listava só a ficha 279 e o
aceite. O commit 42ba8a702 do próprio PR já incluiu os dois caminhos no `pode_tocar`, e o portão T3
isenta a ficha e o ledger do trilho rápido (`proprios`). A ficha fechada não é reescrita (#4991);
este aceite trava a decisão.

Falha no main de antes por `AssertionError` porque a ficha e o compromisso deste reparo não existem
lá; passa no PR.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA_AUDITADA = RAIZ / "docs/frentes/DEV-2026-1033.md"
FICHA = RAIZ / "docs/frentes/DEV-2026-1113.md"
COMPROMISSO = RAIZ / "docs/coordination/commitments/DEV-2026-1113.json"
ACEITE = "docs/tests/test_lacunas_4934.py"
PR = "5040"
CAMINHOS_DO_REPARO = {
    "docs/frentes/DEV-2026-1033.md",
    "docs/coordination/commitments/DEV-2026-1033.json",
}


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _cabecalho(caminho: Path) -> dict:
    linhas = _texto(caminho).splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1 : fim]))


def test_a_ficha_auditada_declara_a_propria_ficha_e_o_compromisso():
    tarefa = _cabecalho(FICHA_AUDITADA)["tarefas"][0]
    escopo = set(tarefa["pode_tocar"])

    assert CAMINHOS_DO_REPARO <= escopo, escopo


def test_a_ficha_e_o_compromisso_do_reparo_entram_fechados_e_feitos():
    ficha = _cabecalho(FICHA)
    compromisso = json.loads(_texto(COMPROMISSO))

    assert ficha["id"] == "DEV-2026-1113"
    assert ficha["estado"] == "FECHADA"
    assert ficha["trilho"] == "rapido"
    assert ficha["aceite"] == [ACEITE]
    assert ficha["tarefas"] == [
        {
            "n": 1,
            "papel": "execucao",
            "modelo": "deepseek",
            "teto_linhas": 400,
            "pode_tocar": [
                "docs/frentes/DEV-2026-1113.md",
                "docs/coordination/commitments/DEV-2026-1113.json",
                ACEITE,
            ],
        }
    ]
    assert compromisso["id"] == "DEV-2026-1113"
    assert compromisso["estado"] == "FEITO"
    assert re.findall(r"PR #(\d+)", compromisso["prova"]) == [PR], compromisso["prova"]
    assert ACEITE in compromisso["prova"], compromisso["prova"]


def test_a_ficha_auditada_continua_fechada():
    ficha = _cabecalho(FICHA_AUDITADA)

    assert ficha["id"] == "DEV-2026-1033"
    assert ficha["estado"] == "FECHADA"
    assert ficha["trilho"] == "rapido"
