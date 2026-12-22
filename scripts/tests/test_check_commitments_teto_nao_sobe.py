"""Aceite do #5293: no trilho rápido o `teto_linhas` da ficha do próprio PR não sobe (`check_teto_nao_sobe`).

Git de verdade num repositório de teste. Casos: sobe e reprova, sobe com a linha do Chefe, linha sem motivo (com outra
linha logo depois), baixa, e sem `.git`.
"""
from __future__ import annotations

import json
import subprocess

import pytest

from scripts import check_commitments as guard

# no main a função não existe: a falta aparece como asserção, não como AttributeError
confere = getattr(guard, "check_teto_nao_sobe", lambda *_: [])

ID, ACEITE = "DEV-2026-170", "scripts/tests/test_x.py"
FICHA = f"docs/frentes/{ID}.md"
CHEFE = "Teto ajustado pelo Chefe: toca dois arquivos grandes\n"
SEM_MOTIVO = "Teto ajustado pelo Chefe:\nOrigem do defeito: anterior ao esquema\n"


def _ficha(teto):
    tarefa = {"n": 1, "papel": "execucao", "teto_linhas": teto, "pode_tocar": [FICHA, ACEITE]}
    return "---\n" + json.dumps({"id": ID, "tipo": "reparo", "trilho": "rapido", "tarefas": [tarefa]}) + "\n---\n"


def _repo(raiz, no_main, no_branch):
    """Um commit no main (com a ficha de teto `no_main`, ou sem ela) e um por teto de `no_branch`; devolve a base."""
    def git(*args):
        return subprocess.run(["git", *args], cwd=raiz, check=True, capture_output=True, text=True).stdout.strip()

    (raiz / "docs/frentes").mkdir(parents=True)
    for a in ("init -q -b main", "config user.email t@t", "config user.name t"):
        git(*a.split())
    for i, teto in enumerate([no_main, *no_branch]):
        (raiz / "x.txt").write_text(f"{i}\n")
        if teto:
            (raiz / FICHA).write_text(_ficha(teto))
        git("add", "-A")
        git("commit", "-qm", "c")
        if i == 0:
            base = git("rev-parse", "HEAD")
            git("checkout", "-q", "-b", "pr")
    return base


@pytest.mark.parametrize("no_main, no_branch, corpo, reprova", [
    (300, [400], "", True),
    (300, [400], CHEFE, False),
    (300, [400], SEM_MOTIVO, True),
    (400, [300], "", False),
    (None, [300, 400], "", True),
])
def test_teto_da_ficha_nao_sobe_no_pr(tmp_path, no_main, no_branch, corpo, reprova):
    raiz = tmp_path
    base = _repo(raiz, no_main, no_branch)
    erros = confere(raiz, base, FICHA, 1, "Tarefa: 1\n" + corpo)
    assert bool(erros) is reprova, erros


def test_sem_git_diz_que_nao_conferiu(tmp_path):
    erros = confere(tmp_path, "abc", FICHA, 1, "")
    assert len(erros) == 1 and "sem .git" in erros[0], erros
