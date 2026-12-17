"""DEV-2026-1411: `make revisa-e-enfileira corpo_novo=1` roda de novo o que falhou no head, sem commit vazio.

Desde o DEV-2026-1407 o Quality lê o corpo vivo do PR, então corrigido o corpo, `gh run rerun <run> --failed`
basta. O commit vazio mudava o head: gastava a CI inteira e invalidava o preflight e o veredito do revisor da árvore.
A esteira roda de verdade (`esteira.rodar` real), com `gh`, `git`, `python3` e `make` falsos no PATH que gravam
cada chamada; só o relógio e a varredura de órfãs saem do caminho.
"""

from __future__ import annotations

import json
import os
import stat
import tempfile
from pathlib import Path

import pytest

from scripts import esteira

H = "a" * 40
PR = 7
RUNS_DO_HEAD = [
    {"databaseId": 4242, "workflowName": "Runtime Gate", "status": "completed", "conclusion": "failure",
     "createdAt": "2026-12-17T10:00:00Z"},
    {"databaseId": 4243, "workflowName": "Security Gate", "status": "completed", "conclusion": "success",
     "createdAt": "2026-12-17T10:00:00Z"},
]


def _executavel(pasta: Path, nome: str, corpo: str) -> None:
    alvo = pasta / nome
    alvo.write_text("#!/bin/sh\n" + corpo, encoding="utf-8")
    alvo.chmod(alvo.stat().st_mode | stat.S_IXUSR)


@pytest.fixture
def mundo(tmp_path, monkeypatch):
    """PATH com os falsos; `runs(lista)` troca o que o `gh run list` responde; `log(nome)` lê as chamadas."""
    pasta, dados = tmp_path / "bin", tmp_path / "dados"
    pasta.mkdir()
    dados.mkdir()
    aberto = {"state": "OPEN", "isDraft": False, "title": "fix: coisa", "headRefName": "claude/coisa", "headRefOid": H}
    (dados / "aberto.json").write_text(json.dumps(aberto), encoding="utf-8")
    (dados / "merged.json").write_text(json.dumps({**aberto, "state": "MERGED"}), encoding="utf-8")
    (dados / "runs.json").write_text(json.dumps(RUNS_DO_HEAD), encoding="utf-8")
    _executavel(pasta, "gh", f'''echo "$*" >> "{dados}/gh.log"
case "$1 $2" in
  "pr view") if [ -f "{dados}/ready" ]; then cat "{dados}/merged.json"; else cat "{dados}/aberto.json"; fi ;;
  "run list") cat "{dados}/runs.json" ;;
  "pr update-branch"|"run rerun") : ;;
  *) echo "gh inesperado: $*" >&2; exit 3 ;;
esac
''')
    _executavel(pasta, "git", f'''echo "$*" >> "{dados}/git.log"
[ "$1 $2" = "remote get-url" ] && echo "git@github.com:acme/loja.git"
exit 0
''')
    _executavel(pasta, "python3", f'echo "$*" >> "{dados}/python3.log"\nexit 0\n')  # guardas do corpo e revisor: passam
    _executavel(pasta, "make", f'echo "$*" >> "{dados}/make.log"\ntouch "{dados}/ready"\n')  # na fila, o PR entra
    monkeypatch.setenv("PATH", f"{pasta}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("SHOPMAN_ESTEIRA_LOG", str(tmp_path / "fatos.jsonl"))
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(esteira.tmp_orfaos, "varrer", lambda *a, **k: [])
    monkeypatch.setattr(esteira, "dormir", lambda segundos: None)

    class Mundo:
        def runs(self, lista: list[dict]) -> None:
            (dados / "runs.json").write_text(json.dumps(lista), encoding="utf-8")

        def log(self, nome: str) -> list[str]:
            arquivo = dados / f"{nome}.log"
            return arquivo.read_text(encoding="utf-8").splitlines() if arquivo.exists() else []
    return Mundo()


def _corpo_novo() -> int:
    return esteira.main(["revisa-e-enfileira", "--pr", str(PR), "--sem-preflight", "aceite", "--corpo-novo"])


def test_corpo_novo_roda_de_novo_o_run_que_falhou_no_head_sem_commit(mundo, capsys):
    assert _corpo_novo() == 0
    git = mundo.log("git")
    assert not [c for c in git if c.split()[0] in ("commit", "commit-tree")], f"o --corpo-novo fez commit: {git}"
    assert not [c for c in git if c.startswith("push") and "claude/coisa" in c], f"empurrou no branch do PR: {git}"
    reruns = [c for c in mundo.log("gh") if c.startswith("run rerun")]
    assert reruns == ["run rerun 4242 --repo acme/loja --failed"], mundo.log("gh")
    assert f"checkout --detach {H}" in git, "o head que vai à fila é o mesmo, sem commit novo"
    assert "esteira: PR 7 MERGED (código 0)" in capsys.readouterr().out


def test_corpo_novo_sem_run_com_falha_nao_faz_nada_e_diz(mundo, capsys):
    mundo.runs([{**RUNS_DO_HEAD[0], "conclusion": "success"}, RUNS_DO_HEAD[1]])
    assert _corpo_novo() == 0
    git = mundo.log("git")
    assert not [c for c in git if c.split()[0] in ("commit", "commit-tree")], f"o --corpo-novo fez commit: {git}"
    assert not [c for c in mundo.log("gh") if c.startswith("run rerun")], mundo.log("gh")
    assert f"nenhum run com falha no head {H[:7]}; nada a rodar de novo" in capsys.readouterr().out
