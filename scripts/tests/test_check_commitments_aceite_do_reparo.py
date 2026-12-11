"""#4678/#4552: no reparo com pendente, a T5 e o brief tratam o aceite como entrega, não como alteração.

O caso do reparo cujo defeito é o próprio teste (DEV-2026-167) continua alterável; o reparo com pendente no main
entrega o final por ``git mv``, sem mudar um byte. O teste planta a ficha numa raiz temporária: nenhum literal
aqui nomeia ficha que existe no repositório. Sem Django, sem rede e sem git.
"""

from __future__ import annotations

import json
from pathlib import Path

from scripts import brief
from scripts import check_commitments as guard
from scripts import check_frentes as cf

ID = "DEV-2099-901"
FINAL = "scripts/tests/test_x.py"
PEND = "scripts/tests/pendente_test_x.py"
X, Y = "blob-x", "blob-y"
ERRO_T5 = f"T5: o aceite {FINAL} só pode ficar como está ou ser renomeado do pendente, sem mudar um byte"

TAREFA_ACEITE = {"n": 1, "papel": "aceite", "modelo": "sonnet", "pode_tocar": [PEND]}
TAREFA_EXECUCAO = {"n": 2, "papel": "execucao", "modelo": "sonnet", "pode_tocar": [PEND, FINAL]}


def _frente(tmp_path: Path, tarefas: list[dict]):
    """A ficha do reparo e o ledger numa raiz temporária; a frente lida pelo caminho de verdade."""
    raiz = tmp_path / "repo"
    (raiz / "docs/frentes").mkdir(parents=True)
    (raiz / "docs/coordination/commitments").mkdir(parents=True)
    (raiz / f"docs/coordination/commitments/{ID}.json").write_text("{}", encoding="utf-8")
    ficha = {"id": ID, "tipo": "reparo", "estado": "FECHADA", "aceite": [FINAL], "tarefas": tarefas}
    caminho = raiz / f"docs/frentes/{ID}.md"
    caminho.write_text("---\n" + json.dumps(ficha) + "\n---\n", encoding="utf-8")
    frente, erros = cf.ler_frente(caminho, raiz)
    assert erros == []
    return raiz, frente


def test_reparo_com_pendente_nao_libera_o_aceite(tmp_path):
    _, frente = _frente(tmp_path, [TAREFA_ACEITE, TAREFA_EXECUCAO])
    tarefa = next(t for t in frente.tarefas if t["n"] == 2)
    assert guard.aceite_alteravel(frente, tarefa) == []


def test_reparo_sem_pendente_segue_alteravel(tmp_path):
    tarefa = {"n": 1, "papel": "execucao", "modelo": "sonnet", "pode_tocar": [FINAL]}
    _, frente = _frente(tmp_path, [tarefa])
    assert guard.aceite_alteravel(frente, tarefa) == [FINAL]


def test_t5_recusa_o_final_alterado_no_reparo_com_pendente(tmp_path):
    _, frente = _frente(tmp_path, [TAREFA_ACEITE, TAREFA_EXECUCAO])
    tarefa = next(t for t in frente.tarefas if t["n"] == 2)
    assert guard.check_aceite(frente, tarefa, {FINAL: ((X, None), (Y, None))}) == [ERRO_T5]
    assert guard.check_aceite(frente, tarefa, {FINAL: ((X, None), (None, X))}) == []


def test_brief_manda_entregar_o_aceite_do_reparo_com_pendente(tmp_path):
    raiz, frente = _frente(tmp_path, [TAREFA_ACEITE, TAREFA_EXECUCAO])
    (raiz / PEND).parent.mkdir(parents=True, exist_ok=True)
    (raiz / PEND).write_text("def test_x(): pass\n", encoding="utf-8")
    tarefa = next(t for t in frente.tarefas if t["n"] == 2)
    texto = brief.aceite_por_caso(frente, tarefa, root=raiz)
    assert "Não toque no aceite" in texto
    assert f"git mv {PEND} {FINAL}" in texto
    assert "pode alterá-lo" not in texto
