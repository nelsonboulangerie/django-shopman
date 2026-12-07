"""O veredito do CodeQL separa falha real de grupo da fila desmontado (DEV-2026-127)."""
from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda (DEV-2026-210).
EXERCISES = ("scripts/codeql_analyze_verdict.sh",)

SCRIPT = Path(__file__).resolve().parents[1] / "codeql_analyze_verdict.sh"


def run(tmp_path, outcome, event, ls_remote_code):
    git = tmp_path / "git"
    git.write_text(f"#!/bin/sh\nexit {ls_remote_code}\n")
    git.chmod(git.stat().st_mode | stat.S_IEXEC)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}"}
    return subprocess.run([str(SCRIPT), outcome, event, "refs/heads/gh-readonly-queue/main/pr-1-x"],
                          env=env, capture_output=True, text=True).returncode


def test_analise_ok_nao_reprova(tmp_path):
    assert run(tmp_path, "success", "merge_group", 0) == 0


def test_grupo_desmontado_nao_reprova(tmp_path):
    assert run(tmp_path, "failure", "merge_group", 2) == 0


def test_falha_com_o_ref_presente_reprova(tmp_path):
    assert run(tmp_path, "failure", "merge_group", 0) == 1


def test_erro_de_rede_no_ls_remote_reprova(tmp_path):
    assert run(tmp_path, "failure", "merge_group", 128) == 1


def test_falha_em_pull_request_reprova_mesmo_sem_ref(tmp_path):
    assert run(tmp_path, "failure", "pull_request", 2) == 1
