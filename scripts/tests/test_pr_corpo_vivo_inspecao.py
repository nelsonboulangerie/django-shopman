"""DEV-2026-1545 (L197, #5120): inspeção. Nenhuma trava nem workflow lê o corpo do PR do payload do evento.

Sem importar o helper: no main este teste falha por AssertionError (as travas leem `GITHUB_EVENT_PATH`).
"""

from __future__ import annotations

import re
from pathlib import Path

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda (DEV-2026-210).
EXERCISES = (".github/workflows/ficou-de-fora.yml", ".github/workflows/queue-guard.yml",
             ".github/workflows/runtime-gate.yml", "scripts/check_ficou_de_fora.py", "scripts/check_camada.py", "scripts/check_commitments.py")

RAIZ = Path(__file__).resolve().parents[2]


def test_nenhuma_trava_nem_workflow_le_o_corpo_do_evento():
    """Inspeção: o corpo, o título e o autor do PR vêm da API, nunca de `github.event.pull_request` nem do arquivo do evento."""
    lidos_do_evento = re.compile(r"github\.event\.pull_request\.(body|title|user|created_at|draft)")
    for workflow in sorted((RAIZ / ".github/workflows").glob("*.yml")):
        achados = lidos_do_evento.findall(workflow.read_text(encoding="utf-8"))
        # runtime-gate passa o autor e a data por argumento (`--author`, `--pr-created`), metadado que não é o corpo
        permitido = {"user", "created_at"} if workflow.name == "runtime-gate.yml" else set()
        assert not (set(achados) - permitido), f"{workflow.name} lê o payload do evento: {achados}"
    for nome in ("check_ficou_de_fora.py", "check_camada.py"):
        fonte = (RAIZ / "scripts" / nome).read_text(encoding="utf-8")
        assert "GITHUB_EVENT_PATH" not in fonte.replace("# no CI (GITHUB_EVENT_PATH)", ""), \
            f"{nome} lê o arquivo do evento em vez de pr_corpo_vivo"
        assert "pr_corpo_vivo" in fonte


def test_nenhuma_trava_le_o_pr_fora_do_helper():
    """Só `pr_corpo_vivo.py` chama `gh pr view` para o corpo: as travas `check_*.py` passam por `ler_pr`."""
    for fonte in sorted((RAIZ / "scripts").glob("check_*.py")):
        texto = fonte.read_text(encoding="utf-8")
        for linha in texto.splitlines():
            if re.search(r'"pr",\s*"view"|pr view', linha) and "body" in linha:
                raise AssertionError(f"{fonte.name} lê o corpo do PR fora de pr_corpo_vivo.ler_pr: {linha.strip()}")
