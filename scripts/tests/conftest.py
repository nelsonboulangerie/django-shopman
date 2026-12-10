"""Peças comuns dos testes de scripts: o `gh` falso das vigias de shell (DEV-2026-205)."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

GH_FALSO = f'''#!{sys.executable}
import json, os, sys
args = sys.argv[1:]
with open(os.environ["GH_FALSO_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps(args) + "\\n")
if os.environ.get("GH_FALSO_FALHA") == "1":
    sys.exit(1)  # o GitHub fora do ar
issues = json.loads(os.environ["GH_FALSO_ISSUES"])
if args[:2] == ["issue", "list"]:
    if "--jq" in args or args[2:4] != ["--state", "open"]:
        sys.exit("gh falso: só lista issue aberta e não aplica jq; peça o JSON e filtre")
    campos = args[args.index("--json") + 1].split(",")
    print(json.dumps([{{c: i[c] for c in campos}} for i in issues]))
elif args[:2] == ["issue", "view"]:
    print(next((i.get("body", "") for i in issues if str(i["number"]) == args[2]), ""))
'''


@pytest.fixture
def gh_falso(tmp_path):
    """`rodar(argv, issues, cwd, env)` roda `argv` com um `gh` falso no PATH: (processo, chamadas ao gh)."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "gh").write_text(GH_FALSO, encoding="utf-8")
    (bin_ / "gh").chmod(0o755)
    (bin_ / "python3").symlink_to(sys.executable)
    log = tmp_path / "gh.log"

    def rodar(argv, issues, cwd, env=None):
        log.write_text("", encoding="utf-8")
        extra = {"PATH": f"{bin_}{os.pathsep}{os.environ['PATH']}", "GH_FALSO_LOG": str(log), "GH_FALSO_ISSUES": json.dumps(issues)}
        proc = subprocess.run(argv, cwd=cwd, env={**os.environ, **(env or {}), **extra}, capture_output=True, text=True)
        return proc, [tuple(json.loads(linha)) for linha in log.read_text(encoding="utf-8").splitlines()]

    return rodar


@pytest.fixture(scope="module")
def copia_guardada():
    """`revisor.na_copia` que monta a cópia de cada head uma vez por módulo (DEV-2026-209, #4190).

    O `na_copia` de verdade extrai a árvore inteira do head (mais de 200 MB) a cada chamada; no
    `test_constituicao_no_revisor.py` eram 15 cópias por rodada, quase todo o tempo da linha na fila. Aqui
    a primeira chamada de um head monta a cópia pela função real e a guarda; as seguintes a reusam com a
    `.revisor/` vazia de novo. Serve só a revisor falso, que não grava fora da `.revisor/`: o de verdade, sob o
    sandbox, grava na cópia inteira, e por isso no produto cada rodada monta a sua. A chamada aninhada no mesmo
    head (a medição da auditoria, dentro da revisão) e a de outro `root` vão à função real: cópia própria, como no
    produto.
    O mecanismo da cópia (sem `.git`, nada volta ao checkout) se prova no `test_revisor.py`."""
    import shutil
    import tempfile
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import revisor

    real, guardadas, em_uso, montagens = revisor.na_copia, {}, set(), []

    def guardar(copia: Path) -> Path:  # tira a cópia da pasta que a real apaga, no mesmo disco
        destino = Path(tempfile.mkdtemp(prefix="shopman-revisor-guardada-", dir=copia.parent.parent)) / "copia"
        copia.rename(destino)
        return destino

    def na_copia(root, head, chamar):
        if root != revisor.ROOT or head in em_uso:
            return real(root, head, chamar)
        if head not in guardadas:
            montagens.append(head)
            guardadas[head] = real(root, head, guardar)
        copia = guardadas[head]
        shutil.rmtree(copia / ".revisor")
        (copia / ".revisor").mkdir()
        em_uso.add(head)
        try:
            return chamar(copia)
        finally:
            em_uso.discard(head)

    na_copia.montagens = montagens
    yield na_copia
    for copia in guardadas.values():
        shutil.rmtree(copia.parent, ignore_errors=True)


@pytest.fixture
def copia_nova():
    """Marca do teste que pede o `revisor.na_copia` de verdade (#4208): o que observa a cópia (some ao fim, nasce fora
    do checkout) ou mede nela (a medição grava na cópia inteira). A `na_copia_guardada` não troca nada nele."""


@pytest.fixture
def na_copia_guardada(request, monkeypatch):
    """Troca o `revisor.na_copia` pela `copia_guardada` no teste, salvo no que pede `copia_nova` (#4208): cada
    `rodar` dos testes do revisor extraía a árvore inteira de novo, quase todo o tempo da linha na fila."""
    if "copia_nova" not in request.fixturenames:
        guardada = request.getfixturevalue("copia_guardada")
        import revisor

        monkeypatch.setattr(revisor, "na_copia", guardada)


@pytest.fixture(autouse=True)
def _tmpdir_de_teste(tmp_path_factory, monkeypatch):
    """O TMPDIR real da máquina nunca é varrido nem apagado por teste (DEV-2026-1010): revisor e esteira
    limpam órfãs ao começar, e o `tempfile` de cada teste aponta para uma pasta do pytest, irmã do `tmp_path`
    (dentro dele, mexeria na árvore dos testes que fazem `git` no próprio `tmp_path`)."""
    pasta = tmp_path_factory.mktemp("tmpdir")
    monkeypatch.setattr("tempfile.tempdir", str(pasta))
