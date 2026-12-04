"""T6 (I6): o título do PR interpolado num `run:` vira injeção de shell; só por `env:` (`PR_TITLE`)."""

from __future__ import annotations

import re
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"


def _runs(texto: str):
    linhas = texto.splitlines()
    for i, linha in enumerate(linhas):
        if achado := re.match(r"^(\s*)(?:-\s+)?run:", linha):
            recuo = len(achado.group(1))
            fim = next((j for j in range(i + 1, len(linhas))
                        if linhas[j].strip() and len(linhas[j]) - len(linhas[j].lstrip()) <= recuo), len(linhas))
            yield "\n".join(linhas[i:fim])


def test_nenhum_run_de_workflow_interpola_o_titulo_do_pr():
    arquivos = sorted(WORKFLOWS.glob("*.yml"))
    ruins = [a.name for a in arquivos for run in _runs(a.read_text(encoding="utf-8"))
             if "github.event.pull_request.title" in run]
    assert arquivos and ruins == []
    assert list(_runs("- run: |\n    echo ${{ github.event.pull_request.title }}\n"))  # o guarda enxerga um run


def test_t6_esta_ligada_nos_workflows():
    fila = (WORKFLOWS / "queue-guard.yml").read_text(encoding="utf-8")
    gate = (WORKFLOWS / "runtime-gate.yml").read_text(encoding="utf-8")
    passo = gate.split("Compromissos: adiamento tem ID", 1)[1].split("- name:", 1)[0]
    assert "--t6-pr" in fila and "docs/frentes/" in fila.split("sparse-checkout-cone-mode")[0]
    assert "docs/coordination/commitments/" in fila.split("sparse-checkout-cone-mode")[0]  # `carregar_frentes` lê o ledger
    assert "PR_TITLE: ${{ github.event.pull_request.title }}" in passo and "PR_NUMBER:" in passo
    assert "test_placar.py" in gate and "test_workflows_sem_titulo_no_shell.py" in gate
