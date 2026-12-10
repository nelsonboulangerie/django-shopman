"""Aceite da DEV-2026-308 (trilho rápido pré-go-live), escrito para falhar por assertion no main de antes.

Só importa módulos que já existiam no main; o que é novo se confere por `hasattr`/`find_spec` antes de usar. O
detalhe de cada trava mora em `test_check_frentes_trilho_rapido.py`.
"""
from __future__ import annotations

import importlib.util
import inspect
import json
import subprocess
from pathlib import Path

from scripts import brief, check_commitments, check_frentes, local_ci, revisor

# O que o teste lê do checkout sem importar: nada; tudo nasce na pasta temporária.
EXERCISES = ()

ID = "DEV-2099-002"
ACEITE = "pkg/tests/test_soma.py"
TAREFA = {"n": 1, "papel": "execucao", "modelo": "haiku", "pode_tocar": ["pkg/*.py", ACEITE]}


def _ficha(root: Path) -> None:
    head = {"id": ID, "tipo": "reparo", "estado": "FECHADA", "trilho": "rapido", "aceite": [ACEITE],
            "constituicao": {"nenhuma": "fixture"}, "tarefas": [dict(TAREFA)]}
    (root / "docs/coordination/commitments").mkdir(parents=True, exist_ok=True)
    (root / f"docs/coordination/commitments/{ID}.json").write_text("{}", encoding="utf-8")
    (root / "docs/frentes").mkdir(parents=True, exist_ok=True)
    (root / f"docs/frentes/{ID}.md").write_text(f"---\n{json.dumps(head)}\n---\n", encoding="utf-8")


def test_a_ficha_declara_o_trilho_rapido(tmp_path: Path):
    _ficha(tmp_path)
    frentes, erros = check_frentes.carregar_frentes(tmp_path)
    assert erros == [] and getattr(frentes[0], "trilho", None) == "rapido"


def test_um_pr_so_passa_na_t2_t3_t5_e_a_tag_desliga(tmp_path: Path):
    assert {"vigente", "feitos"} <= set(inspect.signature(check_commitments.check_task).parameters)
    _ficha(tmp_path)
    frentes, _ = check_commitments.carregar_frentes(tmp_path)
    files = [f"docs/frentes/{ID}.md", f"docs/coordination/commitments/{ID}.json", ACEITE, "pkg/soma.py"]
    corpo = f"Compromisso: {ID}\nTarefa: 1\n"
    novo = {ACEITE: ((None, None), (None, "blob"))}

    def t2(vigente: bool) -> list[str]:
        return check_commitments.check_task(corpo, [ID], created=None, files=files, frentes=frentes, added={},
                                            entrega=novo, vigente=vigente, feitos=frozenset({ID}))

    assert t2(True) == []
    assert t2(False)[0].startswith("T2: frente se abre")
    assert hasattr(check_frentes, "trilho_rapido_vigente")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    assert check_frentes.trilho_rapido_vigente(tmp_path) is True


def test_a_ci_prova_vermelho_verde_e_barra_o_aceite_que_ja_passa(tmp_path: Path, monkeypatch):
    assert importlib.util.find_spec("scripts.prova_vermelho_verde") is not None
    from scripts import prova_vermelho_verde

    monkeypatch.delenv("GITHUB_REF", raising=False)
    root = tmp_path / "repo"
    (root / "pkg/tests").mkdir(parents=True)
    (root / "Makefile").write_text('pythonpath: ; @echo "$(CURDIR)"\n', encoding="utf-8")
    (root / "pkg/__init__.py").write_text("", encoding="utf-8")
    (root / "pkg/soma.py").write_text("def soma(a, b):\n    return a - b\n", encoding="utf-8")

    def git(*args: str) -> str:
        return subprocess.run(["git", "-C", str(root), "-c", "user.email=a@b", "-c", "user.name=a", *args],
                              check=True, capture_output=True, text=True).stdout.strip()

    git("init", "-q", "-b", "main")
    git("add", ".")
    git("commit", "-q", "-m", "base")
    base = git("rev-parse", "HEAD")
    _ficha(root)
    (root / "pkg/soma.py").write_text("def soma(a, b):\n    return a + b\n", encoding="utf-8")
    corpo = f"Compromisso: {ID}\nTarefa: 1\n"
    for aceite, provado in (("from pkg.soma import soma\n\n\ndef test_soma():\n    assert soma(2, 2) == 4\n", True),
                            ("def test_nada():\n    assert True\n", False)):
        (root / ACEITE).write_text(aceite, encoding="utf-8")
        git("add", ".")
        git("commit", "-q", "-m", "pr")
        falhas, _ = prova_vermelho_verde.provar(root, corpo, base)
        assert (falhas == []) is provado, falhas


def test_ready_sem_preflight_brief_e_revisor_convergente():
    assert hasattr(local_ci, "trilho_rapido_do_pr")
    assert hasattr(brief, "RAPIDO")
    assert hasattr(revisor, "convergir") and hasattr(revisor, "rodada_convergente")
    anterior = {"arquivo": "a.py", "linha": 10, "gravidade": "importante", "certeza": "CONFIRMADO", "cenario": "c",
                "classe": "defeito", "teste": ""}
    novo_fora = {**anterior, "arquivo": "b.py"}
    continua = {**anterior, "cenario": "[anterior 1] c"}
    saida = revisor.convergir({"achados": [continua, novo_fora]}, {"anteriores": [anterior], "mudadas": {}})
    assert [a["gravidade"] for a in saida["achados"]] == ["importante", "menor"]
