"""Aceite DEV-2026-1580 (#5120): o `make ready` roda sozinho as travas que só rodavam na fila.

De 14 a 23/12, 18 PRs caíram da fila (mais 9 em cascata) por trava que varre o repositório e só roda lá. O dono
não as quis na CI do PR: o grave era depender de alguém lembrar de rodá-las. Aqui o `ready` roda, na árvore do
HEAD, (a) `make varredura`, (b) os guardrails do operator-kit e das superfícies tocadas e (c) o corpo e o teto
do PR com a base, como a CI; falhou um, não enfileira e diz o comando que reproduz.

Sem rede nem Django: gh, git e os processos são dublês; o que se prova é a decisão do `ready`.
"""

from __future__ import annotations

import contextlib
import json
import subprocess
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import local_ci  # noqa: E402

HEAD, BASE = "a" * 40, "b" * 40


def _superficie(tree: Path, app: str, *, guardrail: bool = True) -> None:
    pasta = tree / "surfaces" / app
    (pasta / "tests").mkdir(parents=True)
    (pasta / "package.json").write_text(json.dumps({"scripts": {"test": "vitest run"}}))
    (pasta / "package-lock.json").write_text("{}")
    if guardrail:
        (pasta / "tests" / "guardrails.copy.test.ts").write_text("")


def _ready(monkeypatch, tmp_path, capsys, *, files: list[str], reprova: str | None, local: str = HEAD, gits: list | None = None):
    """Roda o `cmd_ready` com o PR limpo e devolve (saída, código, comandos rodados, ambientes).

    ``local`` é o HEAD desta worktree: outro que o do PR, em outro branch, é o PR de outra sessão."""
    tree = tmp_path / "wt"
    tree.mkdir()
    _superficie(tree, "operator-kit")
    _superficie(tree, "pos-nuxt")
    _superficie(tree, "status-nuxt", guardrail=False)
    rodados: list[str] = []
    ambientes: dict[str, dict] = {}

    def fake_gh(*args):
        assert args[:2] == ("pr", "view")
        return json.dumps({"headRefOid": HEAD, "headRefName": "l216/x", "isDraft": False, "state": "OPEN",
                           "baseRefName": "main", "body": "Compromisso: DEV-2026-1580\n", "mergeable": "MERGEABLE",
                           "author": {"login": "p"}, "createdAt": "2026-12-23T10:00:00Z", "files": []})

    def fake_git(*args, cwd=None, env=None):
        if gits is not None:
            gits.append((args, cwd))
        if args == ("rev-parse", "HEAD"):
            return local
        if args[:2] == ("rev-parse", "--path-format=absolute"):
            return str(tmp_path / "principal" / ".git")
        if args[:1] == ("status",):
            return ""
        if args[:1] == ("merge-base",):
            return BASE
        if args[:2] == ("diff", "--name-only"):
            return "\n".join(files)
        if args[:1] == ("rev-list",):
            return "0"
        return "t" * 40

    def fake_run(cmd, *a, **kw):
        texto = cmd if isinstance(cmd, str) else " ".join(map(str, cmd))
        if texto.startswith("git branch"):
            return subprocess.CompletedProcess(cmd, 0, ("l216/x" if local == HEAD else "outra") + "\n", "")
        rodados.append(texto)
        ambientes[texto] = {**(kw.get("env") or {}), "_cwd": str(kw.get("cwd"))}
        falha = reprova is not None and reprova in texto
        return subprocess.CompletedProcess(cmd, 1 if falha else 0, "FAILED tests/x.py::y\n" if falha else "ok\n", "")

    monkeypatch.setenv("SHOPMAN_LOCAL_CI_HOME", str(tmp_path / "estado"))  # o registro da exceção não sai do teste
    monkeypatch.setattr(local_ci, "fetch_main", lambda root: None)
    monkeypatch.setattr(local_ci, "gh", fake_gh)
    monkeypatch.setattr(local_ci, "git", fake_git)
    monkeypatch.setattr(local_ci, "veredito_problem", lambda pr: None)
    monkeypatch.setattr(local_ci.revisor, "repo_slug", lambda: "dono/repo")
    monkeypatch.setattr(local_ci, "machine_budget", lambda: (2, 4))
    monkeypatch.setattr(local_ci, "machine_slot", lambda kind, slots: contextlib.nullcontext({"seconds": 0}))
    monkeypatch.setattr(local_ci, "base_env", lambda root, py, workers: {"PYTHONPATH": str(root)})
    monkeypatch.setattr(local_ci.subprocess, "run", fake_run)
    code = local_ci.cmd_ready(tree, Path("/v/bin/python"), 77, "aceite", False)
    return capsys.readouterr().out, code, rodados, ambientes


def _merge(rodados: list[str]) -> bool:
    return any(r.startswith("gh pr merge") for r in rodados)


def test_varredura_que_reprova_barra_a_fila_e_diz_o_comando(monkeypatch, tmp_path, capsys):
    saida, code, rodados, _ = _ready(monkeypatch, tmp_path, capsys, files=["scripts/x.py"], reprova="make varredura")
    assert "make varredura" in rodados, "o `ready` não rodou a varredura"
    assert code == 1 and not _merge(rodados), "varredura vermelha e o PR foi para a fila"
    assert "reproduza com `make varredura`" in saida


def test_guardrail_da_superficie_tocada_roda_com_o_do_kit_e_barra_a_fila(monkeypatch, tmp_path, capsys):
    saida, code, rodados, _ = _ready(monkeypatch, tmp_path, capsys, files=["surfaces/pos-nuxt/app/pages/index.vue"],
                                     reprova="vitest run guardrail")
    vitest = [r for r in rodados if "vitest run guardrail" in r]
    assert vitest, "o `ready` não rodou os guardrails da superfície tocada"
    assert code == 1 and not _merge(rodados)
    assert "cd surfaces/operator-kit && " in saida and "cd surfaces/pos-nuxt && " in saida
    assert not any("status-nuxt" in r for r in rodados), "rodou superfície que o diff não tocou"


def test_corpo_e_teto_conferem_com_a_base_do_pr_e_o_verde_enfileira(monkeypatch, tmp_path, capsys):
    saida, code, rodados, ambientes = _ready(monkeypatch, tmp_path, capsys, files=["scripts/x.py"], reprova=None)
    compromissos = [r for r in rodados if "check_commitments.py --pr-body-env" in r]
    assert compromissos, "o `ready` não conferiu o corpo do PR"
    assert ambientes[compromissos[0]].get("PR_BASE_SHA") == BASE, "sem PR_BASE_SHA o teto da tarefa não é conferido"
    assert not any("vitest" in r for r in rodados), "diff sem superfície não roda guardrail de superfície"
    assert code == 0 and _merge(rodados)


def test_corpo_que_reprova_diz_o_comando_com_a_base(monkeypatch, tmp_path, capsys):
    saida, code, rodados, _ = _ready(monkeypatch, tmp_path, capsys, files=["scripts/x.py"], reprova="check_commitments.py")
    assert code == 1 and not _merge(rodados)
    assert 'PR_BASE_SHA="$(git merge-base origin/main HEAD)"' in saida


def test_pr_de_outra_sessao_roda_as_travas_numa_worktree_no_head_dele_e_a_apaga(monkeypatch, tmp_path, capsys):
    gits: list = []
    saida, code, rodados, ambientes = _ready(monkeypatch, tmp_path, capsys, files=["scripts/x.py"], reprova=None,
                                             local="c" * 40, gits=gits)
    destino = str(tmp_path / "principal" / ".claude" / "worktrees" / f"ready-77-{HEAD[:9]}")
    assert (("worktree", "add", "--detach", "-f", destino, HEAD), tmp_path / "wt") in gits, "não pôs a árvore do PR à parte"
    assert ambientes["make varredura"]["_cwd"] == destino, "a varredura rodou noutra árvore que a do PR"
    depois = rodados[rodados.index("make varredura"):]
    assert f"git worktree remove --force {destino}" in depois, "a worktree descartável ficou"
    assert code == 0 and _merge(rodados)


def test_recusa_de_pr_de_outra_sessao_diz_o_head_e_como_refazer_a_arvore(monkeypatch, tmp_path, capsys):
    """Achado do revisor (rodada 1): a worktree descartável some no fim; `make varredura` aqui testaria outro código."""
    saida, code, rodados, _ = _ready(monkeypatch, tmp_path, capsys, files=["scripts/x.py"], reprova="make varredura",
                                     local="c" * 40)
    assert code == 1 and not _merge(rodados)
    recusa = next(linha for linha in saida.splitlines() if "reproduza com" in linha)
    assert f"git worktree add --detach ../ready-77 {HEAD}" in recusa and recusa.endswith("make varredura`:"), recusa
