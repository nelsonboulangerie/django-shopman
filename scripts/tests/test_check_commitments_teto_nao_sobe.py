"""Aceite do #5293: no trilho rápido o `teto_linhas` da ficha do próprio PR não sobe (`check_teto_nao_sobe`).

O `git` é de verdade, num repositório de teste; a prova é o `--format json` do gate de corpo, sem rede.
Tabela de classes (classe → caso); ✓ passa, ✗ reprova. Prefixo dos testes: `test_`.
ficha nova no PR, teto 300 e depois 400 ✗ → ficha_nova_que_sobe_o_teto_no_branch_reprova
ficha nova no PR, com a linha `Teto ajustado pelo Chefe:` ✓ → ficha_nova_que_sobe_o_teto_com_a_linha_do_chefe_passa
ficha que já estava no main, 300 para 400 ✗ → ficha_do_main_que_sobe_o_teto_reprova
ficha do main, baixar o teto ✓ → baixar_o_teto_passa
ficha nova, mesmo teto do início ao fim ✓ → manter_o_teto_passa
corpo com `Teto ajustado pelo Chefe:` sem motivo ✗ → linha_do_chefe_sem_motivo_nao_vale
sem `.git` ✗ (diz que não deu, não aprova calado) → sem_git_o_gate_diz_que_nao_deu
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts import check_commitments as guard  # noqa: E402

ID = "DEV-2026-170"
FICHA = f"docs/frentes/{ID}.md"
ACEITE = "scripts/tests/test_x.py"
CHEFE = "Teto ajustado pelo Chefe: o conserto toca dois arquivos grandes\n"


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True).stdout.strip()


def _ficha(teto: int) -> str:
    dado = {"id": ID, "tipo": "reparo", "estado": "FECHADA", "trilho": "rapido", "aceite": [ACEITE],
            "constituicao": {"nenhuma": "fixture"},
            "tarefas": [{"n": 1, "papel": "execucao", "modelo": "sonnet", "teto_linhas": teto,
                         "pode_tocar": [FICHA, f"{guard.LEDGER_DIR}/{ID}.json", ACEITE]}]}
    return f"---\n{json.dumps(dado)}\n---\n## Contrato\nx\n"


def _entrada() -> str:
    cells = [ID, "compromisso", "#1", "corrigir o fluxo", "Engenharia", "2026-11-01", "2026-12-30", "-", "FEITO", "-"]
    return guard.entry_json(guard.Entry(**dict(zip(guard.COLUMNS, cells, strict=True))))


def _commit(root: Path, arquivos: dict[str, str], msg: str) -> str:
    for caminho, conteudo in arquivos.items():
        (root / caminho).parent.mkdir(parents=True, exist_ok=True)
        (root / caminho).write_text(conteudo, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", msg)
    return _git(root, "rev-parse", "HEAD")


@pytest.fixture(autouse=True)
def _sem_ambiente_da_ci(monkeypatch):
    for nome in ("GITHUB_REF", "PR_BASE_SHA", "PR_BODY", "PR_TITLE", "PR_NUMBER"):
        monkeypatch.delenv(nome, raising=False)


def erros_do_teto(tmp_path: Path, capsys, *, no_main: int | None, no_branch: list[int], corpo_extra: str = "") -> list[str]:
    """Os erros de teto do gate de corpo num PR que escreve a ficha com cada teto de `no_branch`, um commit por teto."""
    root = tmp_path / "repo"
    root.mkdir()
    for args in (("init", "-q", "-b", "main"), ("config", "user.email", "t@t"), ("config", "user.name", "t")):
        _git(root, *args)
    base = {f"{guard.LEDGER_DIR}/{ID}.json": _entrada(), "x.txt": "x\n"}
    if no_main is not None:
        base[FICHA] = _ficha(no_main)
    inicio = _commit(root, base, "base")
    _git(root, "checkout", "-q", "-b", "pr")
    for i, teto in enumerate(no_branch):
        _commit(root, {FICHA: _ficha(teto), ACEITE: f"# {i}\n"}, f"pr{i}")
    corpo = tmp_path / "corpo.md"
    corpo.write_text(f"Compromisso: {ID}\nTarefa: 1\n{corpo_extra}", encoding="utf-8")
    guard.main(["--root", str(root), "--pr-body", str(corpo), "--pr-base", inicio, "--pr-created", "2026-12-05",
                "--today", "2026-12-05", "--no-fail-overdue", "--format", "json"])
    return [e for e in json.loads(capsys.readouterr().out)["errors"] if "teto" in e and ("subiu" in e or "conferir" in e)]


def test_ficha_nova_que_sobe_o_teto_no_branch_reprova(tmp_path, capsys):
    erros = erros_do_teto(tmp_path, capsys, no_main=None, no_branch=[300, 400])
    assert len(erros) == 1, erros
    assert "de 300 para 400" in erros[0] and "Teto ajustado pelo Chefe" in erros[0]


def test_ficha_nova_que_sobe_o_teto_com_a_linha_do_chefe_passa(tmp_path, capsys):
    assert erros_do_teto(tmp_path, capsys, no_main=None, no_branch=[300, 400], corpo_extra=CHEFE) == []


def test_ficha_do_main_que_sobe_o_teto_reprova(tmp_path, capsys):
    erros = erros_do_teto(tmp_path, capsys, no_main=300, no_branch=[400])
    assert len(erros) == 1, erros
    assert "de 300 para 400" in erros[0]


def test_baixar_o_teto_passa(tmp_path, capsys):
    assert erros_do_teto(tmp_path, capsys, no_main=400, no_branch=[300]) == []


def test_manter_o_teto_passa(tmp_path, capsys):
    assert erros_do_teto(tmp_path, capsys, no_main=None, no_branch=[300, 300]) == []


def test_linha_do_chefe_sem_motivo_nao_vale(tmp_path, capsys):
    erros = erros_do_teto(tmp_path, capsys, no_main=300, no_branch=[400], corpo_extra="Teto ajustado pelo Chefe:\n")
    assert len(erros) == 1, erros


def test_sem_git_o_gate_diz_que_nao_deu(tmp_path):
    confere = getattr(guard, "check_teto_nao_sobe", lambda *_: [])
    erros = confere(tmp_path, "abc", FICHA, 1, "")
    assert len(erros) == 1 and "sem .git" in erros[0], erros
