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
