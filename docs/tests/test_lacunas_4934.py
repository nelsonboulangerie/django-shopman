"""Aceite da lacuna #4934: a ficha DEV-2026-1033 declara a própria ficha e o compromisso no escopo.

A auditoria do PR #4931, na árvore do primeiro commit (56421b2c7), mediu que a execução da única
tarefa criava a própria ficha e o compromisso FEITO, mas o `pode_tocar` listava só a ficha 279 e o
aceite; o portão T3 recusaria os dois como fora do escopo. O commit 42ba8a702 do próprio PR já
incluiu os dois caminhos no `pode_tocar`, e o T3 isenta a ficha e o ledger do trilho rápido
(`proprios`). A ficha fechada não é reescrita (#4991); este aceite trava a decisão.

Falha no main de antes por `AssertionError` porque a ficha e o compromisso deste reparo não existem
lá; passa no PR.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA_AUDITADA = RAIZ / "docs/frentes/DEV-2026-1033.md"
FICHA = RAIZ / "docs/frentes/DEV-2026-1113.md"
COMPROMISSO = RAIZ / "docs/coordination/commitments/DEV-2026-1113.json"
ACEITE = "docs/tests/test_lacunas_4934.py"

# O `pode_tocar` da árvore auditada (primeiro commit do PR #4931, 56421b2c7), copiado do
# cabeçalho da ficha naquele commit. A ficha e o compromisso já estavam no diff, mas não no
# escopo: é este o vermelho que a #4934 descreve. O snapshot é JSON para o teste ler o conteúdo,
# não comparar duas constantes do próprio aceite.
SNAPSHOT_DO_PODE_TOCAR = """[
    "docs/frentes/DEV-2026-279.md",
    "docs/tests/test_lacuna_4643.py",
    "shopman/shop/tests/test_nota_lida_do_documento.py"
]"""
SNAPSHOT_SHA256 = "eed7e87515f6707ba34968e7c40bbd88501f2a55e8fcac344c4a80da37d21b73"
CAMINHOS_DO_REPARO = (
    "docs/frentes/DEV-2026-1033.md",
    "docs/coordination/commitments/DEV-2026-1033.json",
)


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _cabecalho_do_texto(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1 : fim]))


def _cabecalho(caminho: Path) -> dict:
    return _cabecalho_do_texto(_texto(caminho))


def test_a_ficha_auditada_declara_a_propria_ficha_e_o_compromisso():
    tarefa = _cabecalho(FICHA_AUDITADA)["tarefas"][0]
    escopo = set(tarefa["pode_tocar"])

    assert set(CAMINHOS_DO_REPARO) <= escopo, escopo


def _escopo_da_arvore_auditada() -> list[str]:
    return json.loads(SNAPSHOT_DO_PODE_TOCAR)


def test_o_snapshot_bate_com_a_arvore_auditada():
    assert hashlib.sha256(SNAPSHOT_DO_PODE_TOCAR.encode("utf-8")).hexdigest() == SNAPSHOT_SHA256
    if not (RAIZ / ".git").exists():
        assert _escopo_da_arvore_auditada(), "o snapshot da árvore auditada ficou vazio"
        return
    proc = subprocess.run(
        ["git", "show", "56421b2c7:docs/frentes/DEV-2026-1033.md"],
        cwd=RAIZ,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    escopo = _cabecalho_do_texto(proc.stdout)["tarefas"][0]["pode_tocar"]

    assert escopo == _escopo_da_arvore_auditada()


def test_a_arvore_auditada_reprovava_os_dois_caminhos():
    escopo = set(_escopo_da_arvore_auditada())

    assert escopo, "o snapshot da árvore auditada ficou vazio"
    assert not set(CAMINHOS_DO_REPARO) & escopo, escopo


def test_o_portao_t3_aceita_a_ficha_e_o_ledger_do_proprio_pr():
    sys.path.insert(0, str(RAIZ / "scripts"))
    from check_commitments import check_task
    from check_frentes import Frente

    tarefa = {"n": 1, "papel": "execucao", "pode_tocar": _escopo_da_arvore_auditada()}
    frente = Frente(id="DEV-2026-1033", tipo="reparo", estado="FECHADA", tarefas=(tarefa,), aceite=(), trilho="rapido")
    arquivos = [
        *CAMINHOS_DO_REPARO,
        "docs/tests/test_lacuna_4643.py",
        "shopman/shop/tests/test_nota_lida_do_documento.py",
    ]

    erros = check_task(
        "Compromisso: DEV-2026-1033\nTarefa: 1\n",
        ["DEV-2026-1033"],
        created=dt.date(2026, 12, 11),
        files=arquivos,
        frentes=[frente],
        added=None,
        entrega={},
        vigente=True,
        feitos=frozenset({"DEV-2026-1033"}),
    )

    assert erros == [], erros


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
    assert "PR #5040" in compromisso["prova"], compromisso["prova"]
    assert ACEITE in compromisso["prova"], compromisso["prova"]


def test_a_ficha_auditada_continua_fechada():
    ficha = _cabecalho(FICHA_AUDITADA)

    assert ficha["id"] == "DEV-2026-1033"
    assert ficha["estado"] == "FECHADA"
    assert ficha["trilho"] == "rapido"
