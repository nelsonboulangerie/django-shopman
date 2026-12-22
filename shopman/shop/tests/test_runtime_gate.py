"""O gate de runtime cobre TODO teste que só roda em PostgreSQL.

Um teste marcado com ``requires_postgres`` (``skipif`` em SQLite) não roda no
``make test`` — e o único lugar do projeto que o executa é o gate de runtime,
que lê ``DEFAULT_RUNTIME_TEST_PATHS`` em ``scripts/run_runtime_tests.py``.

Quem esquece de acrescentar o arquivo à lista não recebe erro nenhum: o teste
some do CI, some do local, e ainda conta como "passou" no relatório do dia
porque ``skipped`` não é ``failed``. Foi assim que cinco corridas de dinheiro e
estoque (venda simultânea, dupla submissão, cupom de uso único, fechar a gaveta
com venda em voo, notificação duplicada) ficaram escritas e mortas.

Este teste é a costura: varre a árvore atrás do marcador e reprova quando um
arquivo com ``requires_postgres`` não está na lista do gate. Ele roda em SQLite
como qualquer outro, então avisa no `make test` de quem escreveu o teste novo,
não três meses depois.
"""

from __future__ import annotations

import ast
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]

#: Diretórios que não são código do projeto (venv, builds, worktrees aninhadas).
_IGNORED_PARTS = {".git", ".venv", "node_modules", "build", "dist", ".claude", ".codex", ".revisor", "__pycache__"}

#: O marcador canônico: `requires_postgres = pytest.mark.skipif("sqlite" in ...)`.
_MARKER = re.compile(r"^\s*requires_postgres\s*=\s*pytest\.mark\.skipif", re.MULTILINE)


#: Qualquer pista de que a condição de um skip olha o banco: vendor, motor, SQLite em
#: memória, trava de linha. O texto do `reason` não conta, só a condição.
_DB_CONDITION = re.compile(r"vendor|postgres|sqlite|DATABASES|ENGINE|has_select_for_update|is_in_memory_db", re.I)

#: Dívida declarada, só encolhe: testes que ainda se pulam por vendor fora do marcador.
#: Dois de `packages/` (Core, fora do escopo do #5710): saem daqui no #5712.
_DEBITO_EM_PACKAGES = {
    "packages/guestman/shopman/guestman/tests/test_admin_contact_point_invariants.py",
    "packages/orderman/shopman/orderman/tests/test_order_customer_ref_index.py",
}

_SKIP_DECORATORS = {"skipif", "skipIf", "skipUnless"}
_SKIP_CALLS = {"skip", "skipTest"}


def _skip_condition(call: ast.Call, source: str) -> str:
    """Só a condição do skip (1º argumento ou `condition=`); `reason` e demais keywords não contam."""
    if call.args:
        return ast.get_source_segment(source, call.args[0]) or ""
    for keyword in call.keywords:
        if keyword.arg == "condition":
            return ast.get_source_segment(source, keyword.value) or ""
    return ""


def _db_skips_outside_the_marker(source: str) -> list[int]:
    """Linhas onde o teste se pula pelo banco por outro caminho que não o marcador.

    Há UMA definição de "só roda em PostgreSQL": `requires_postgres`. Um `skipif`
    inline, um `pytestmark` com `settings.DATABASES`, ou um `pytest.skip` dentro de
    `if connection.vendor != ...` pulam no SQLite igual ao marcador, mas escapam da
    trava de lista e ficam fora do gate (DEV-2026-1537, achado no #5706).
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    found: list[int] = []

    def walk(node: ast.AST, conditions: tuple[str, ...], canonical: bool = False) -> None:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "requires_postgres" for target in node.targets
        ):
            # A definição canônica é UMA forma: `requires_postgres = pytest.mark.skipif(<condição do banco>, ...)`,
            # escrita no topo de cada arquivo que a usa. Qualquer outra atribuição ao nome é violação.
            value = ast.get_source_segment(source, node.value) or ""
            condition = _skip_condition(node.value, source) if isinstance(node.value, ast.Call) else ""
            if not value.startswith("pytest.mark.skipif(") or not _DB_CONDITION.search(condition):
                found.append(node.lineno)
            return
        if isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if name in _SKIP_DECORATORS:
                if _DB_CONDITION.search(_skip_condition(node, source)):
                    found.append(node.lineno)
            elif name in _SKIP_CALLS and any(_DB_CONDITION.search(c) for c in conditions):
                found.append(node.lineno)
        if isinstance(node, (ast.If, ast.While)):
            test = ast.get_source_segment(source, node.test) or ""
            for child in node.body:
                walk(child, (*conditions, test), canonical)
            for child in node.orelse:
                walk(child, (*conditions, test), canonical)
            walk(node.test, conditions, canonical)
            return
        for child in ast.iter_child_nodes(node):
            walk(child, conditions, canonical)

    walk(tree, (), False)
    return sorted(set(found))


def _runtime_paths() -> set[str]:
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        from run_runtime_tests import DEFAULT_RUNTIME_TEST_PATHS
    finally:
        sys.path.pop(0)
    return set(DEFAULT_RUNTIME_TEST_PATHS)


def _files_with_marker() -> set[str]:
    found = set()
    for path in ROOT.rglob("test_*.py"):
        if _IGNORED_PARTS & set(path.relative_to(ROOT).parts):
            continue
        if _MARKER.search(path.read_text(encoding="utf-8", errors="ignore")):
            found.add(str(path.relative_to(ROOT)))
    return found


def _files_with_db_skip_outside_the_marker() -> dict[str, list[int]]:
    found = {}
    for path in ROOT.rglob("test_*.py"):
        if _IGNORED_PARTS & set(path.relative_to(ROOT).parts) or str(path.relative_to(ROOT)) in _DEBITO_EM_PACKAGES:
            continue
        lines = _db_skips_outside_the_marker(path.read_text(encoding="utf-8", errors="ignore"))
        if lines:
            found[str(path.relative_to(ROOT))] = lines
    return found


def _subprocess_pythonpath() -> str:
    """Resolve this checkout's namespace packages before editable installs.

    Worktree validation commonly reuses a venv created by another checkout.
    Pointing only at ``ROOT`` lets that venv supply stale ``shopman.*`` package
    portions, so the probe can fail before it reaches the skip collector.
    """
    package_roots = sorted(str(path) for path in (ROOT / "packages").iterdir() if path.is_dir())
    return os.pathsep.join((str(ROOT), *package_roots))


def test_every_requires_postgres_file_is_listed_in_the_runtime_gate():
    """Nenhum arquivo `requires_postgres` pode ficar fora do gate de runtime."""
    orphans = sorted(_files_with_marker() - _runtime_paths())

    assert not orphans, (
        "arquivos com `requires_postgres` fora de DEFAULT_RUNTIME_TEST_PATHS "
        "(scripts/run_runtime_tests.py) — eles NÃO rodam em lugar nenhum:\n  " + "\n  ".join(orphans)
    )


def test_no_test_skips_on_the_database_without_the_marker():
    """Pular por banco só pelo `requires_postgres`: é ele que a trava acima enxerga."""
    stray = _files_with_db_skip_outside_the_marker()

    assert not stray, (
        "arquivos que se pulam por vendor de banco SEM o marcador `requires_postgres` "
        "(skipif inline, pytestmark com DATABASES, pytest.skip dentro de `if connection.vendor`): "
        "no SQLite pulam e fora do gate nunca rodam. Use `@requires_postgres` e liste o arquivo em "
        "DEFAULT_RUNTIME_TEST_PATHS:\n  " + "\n  ".join(f"{p}:{','.join(map(str, ls))}" for p, ls in sorted(stray.items()))
    )


def test_the_trava_reproves_a_vendor_skip_that_hides_from_the_marker(tmp_path, monkeypatch):
    """Prova viva da trava: um `skipif` inline de PostgreSQL, fora do gate, reprova.

    Antes (#5710) a trava só via o marcador e deixava este arquivo passar: pulado
    no SQLite, nunca coletado no gate. Cada forma de pular por banco entra aqui.
    """
    forms = {
        "inline": (
            "import pytest\nfrom django.db import connection\n\n\n"
            '@pytest.mark.skipif(connection.vendor != "postgresql", reason="x")\ndef test_a():\n    pass\n'
        ),
        "pytestmark": (
            "import pytest\nfrom django.conf import settings\n\n"
            'pytestmark = [pytest.mark.skipif("sqlite" in settings.DATABASES["default"]["ENGINE"], reason="x")]\n'
        ),
        "body": (
            "import pytest\nfrom django.db import connection\n\n\n"
            'def test_a():\n    if connection.vendor != "postgresql":\n        pytest.skip("x")\n'
        ),
    }
    _runtime_paths()  # importa o gate pelo ROOT real, antes de ROOT apontar para o tmp
    this_module = sys.modules[__name__]
    for kind, text in forms.items():
        root = tmp_path / kind
        root.mkdir()
        (root / "test_orfao.py").write_text(text, encoding="utf-8")
        monkeypatch.setattr(this_module, "ROOT", root)
        reproved = False
        for trava in (
            test_every_requires_postgres_file_is_listed_in_the_runtime_gate,
            test_no_test_skips_on_the_database_without_the_marker,
        ):
            try:
                trava()
            except AssertionError:
                reproved = True
        assert reproved, f"a trava deixou passar um skip de banco fora do marcador ({kind}): o teste ficaria fora de toda CI"

    forms_ok_nao = {
        "reason_nao_conta": (
            "import pytest\nFLAG = True\n\n"
            '@pytest.mark.skipif(not FLAG, reason="so existe no PostgreSQL")\ndef test_a():\n    pass\n'
        ),
    }
    for kind, text in forms_ok_nao.items():
        assert _db_skips_outside_the_marker(text) == [], f"o reason não é condição ({kind})"
    for kind, text in {
        "definicao_alheia": (
            "import unittest\nfrom django.db import connection\n\n"
            'requires_postgres = unittest.skipIf(connection.vendor != "postgresql", "x")\n'
        ),
        "definicao_sem_banco": "import pytest\n\nrequires_postgres = pytest.mark.skipif(False, reason='x')\n",
    }.items():
        assert _db_skips_outside_the_marker(text), f"só `requires_postgres = pytest.mark.skipif(<banco>)` é a definição ({kind})"

    clean = tmp_path / "clean"
    clean.mkdir()
    (clean / "test_ok.py").write_text(
        'import pytest\nfrom django.db import connection\n\nrequires_postgres = pytest.mark.skipif(connection.vendor != "postgresql", reason="x")\n\n\n'
        "def test_a():\n    if pytest.__name__ != 'pytest':\n        pytest.skip('outro motivo')\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(this_module, "ROOT", clean)
    assert _files_with_db_skip_outside_the_marker() == {}, "o marcador canônico e skips de outro motivo não são violação"


def test_runtime_gate_tolerates_a_declared_xfail_but_not_another_exception():
    """`xfail(raises=X)` com issue é defeito conhecido: não reprova. Outra exceção reprova."""
    declared = _probe(
        "xfail_probe",
        "import pytest\n\n\n@pytest.mark.xfail(raises=ValueError, strict=False, reason='#0: sonda')\n"
        "def test_conhecido():\n    raise ValueError('previsto')\n",
    )
    other = _probe(
        "xfail_other_probe",
        "import pytest\n\n\n@pytest.mark.xfail(raises=ValueError, strict=False, reason='#0: sonda')\n"
        "def test_outro():\n    raise KeyError('imprevisto')\n",
    )
    broad = _probe(
        "xfail_broad_probe",
        "import pytest\n\n\n@pytest.mark.xfail(reason='sem raises nem issue')\ndef test_largo():\n    assert False\n",
    )
    passer = _probe("passing_probe", "def test_passa():\n    pass\n")
    try:
        wide = _run_gate_against(f"{broad.relative_to(ROOT)} {passer.relative_to(ROOT)}")
        ok = _run_gate_against(f"{declared.relative_to(ROOT)} {passer.relative_to(ROOT)}")
        bad = _run_gate_against(f"{other.relative_to(ROOT)} {passer.relative_to(ROOT)}")
    finally:
        for probe in (declared, other, broad, passer):
            probe.unlink(missing_ok=True)

    assert ok.returncode == 0, f"xfail declarado reprovou o gate.\nstdout:\n{ok.stdout}\nstderr:\n{ok.stderr}"
    assert wide.returncode == 1, "xfail sem `raises=` e sem issue não pode silenciar o gate"
    assert bad.returncode == 1, "outra exceção, fora do `raises=`, deveria reprovar o gate"


def test_runtime_gate_paths_all_exist():
    """Caminho que sumiu no rename vira coleta vazia, não erro. Aqui vira erro."""
    missing = sorted(p for p in _runtime_paths() if not (ROOT / p).is_file())

    assert not missing, (
        f"DEFAULT_RUNTIME_TEST_PATHS aponta para arquivo inexistente (o gate coletaria vazio e passaria): {missing}"
    )


def test_runtime_gate_fails_when_a_test_is_skipped():
    """Prova viva do SkipCollector: um skip reprova o gate, mesmo com pytest verde.

    É esta regra que transforma "esqueci o Postgres" em vermelho em vez de um
    relatório verde cheio de `s`. Sem ela, rodar o gate sem banco real seria
    indistinguível de rodá-lo com banco real.
    """
    fixture = _probe(
        "probe",
        "import pytest\n\n\n@pytest.mark.skip(reason='sonda do gate de runtime')\ndef test_sonda():\n    pass\n",
    )
    try:
        result = subprocess.run(
            [sys.executable, "scripts/run_runtime_tests.py", "-p", "no:randomly"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            # Herda o ambiente inteiro de propósito. Montar um env mínimo à mão
            # parecia mais limpo e escondia o teste: sem `DJANGO_SECRET_KEY`, o
            # subprocesso morria no assert de settings antes de chegar ao gate,
            # e o `returncode == 1` continuava verdadeiro pelo motivo errado —
            # verde local (onde existe .env) e vermelho no CI (onde não existe).
            env={
                **os.environ,
                "SHOPMAN_RUNTIME_TEST_PATHS": str(fixture.relative_to(ROOT)),
                "DJANGO_SETTINGS_MODULE": "config.settings",
                "PYTHONPATH": _subprocess_pythonpath(),
            },
        )
    finally:
        fixture.unlink(missing_ok=True)

    assert result.returncode == 1, (
        "o gate de runtime deu verde com um teste pulado — o SkipCollector "
        f"parou de reprovar skips.\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    assert "Runtime gate failed because tests were skipped" in result.stderr


def _probe(kind: str, text: str) -> Path:
    """Arquivo-sonda com nome ÚNICO por chamada.

    Dois testes escreviam e apagavam o mesmo ``_runtime_gate_passing_probe_test.py``:
    com xdist, o ``finally`` de um apagava a sonda do outro no meio do subprocesso
    (5/5 verde isolado, vermelho na suíte; medido no preflight do F08, #3650, 26/11).
    """
    path = ROOT / "scripts" / f"_runtime_gate_{kind}_{uuid.uuid4().hex[:8]}_test.py"
    path.write_text(text, encoding="utf-8")
    return path


def _run_gate_against(fixture_paths: str, env_extra: dict[str, str] | None = None):
    """Roda o gate de runtime num subprocesso, como o `make test-runtime` faz."""
    return subprocess.run(
        [sys.executable, "scripts/run_runtime_tests.py", "-p", "no:randomly"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        # Herda o ambiente inteiro de propósito — ver a nota longa acima.
        env={
            **os.environ,
            "SHOPMAN_RUNTIME_TEST_PATHS": fixture_paths,
            "DJANGO_SETTINGS_MODULE": "config.settings",
            "PYTHONPATH": _subprocess_pythonpath(),
            **(env_extra or {}),
        },
    )


def test_runtime_gate_fails_when_a_whole_module_skips_itself_at_collection():
    """O skip que o SkipCollector NÃO via: o módulo que se pula na coleta.

    ``pytest.skip(..., allow_module_level=True)`` acontece antes de existir
    teste para reportar, então ele não gera ``pytest_runtest_logreport``
    nenhum. O pytest imprime ``0 collected, 1 skipped`` e sai com 0, e até
    23/09/2026 o gate lia esse 0 e dizia verde — justamente o silêncio contra o
    qual ele foi escrito.

    O arquivo verde ao lado é de propósito: sozinho, o módulo pulado faz o
    pytest sair com 5 ("nenhum teste coletado") e o gate reprovaria pelo motivo
    errado, sem provar nada. Com um teste que passa junto, o pytest sai 0 — e só
    o hook de coleta transforma isso em vermelho.
    """
    skipper = _probe(
        "module_skip_probe",
        "import pytest\n\n"
        "pytest.skip('sonda: modulo pulado na coleta', allow_module_level=True)\n\n\n"
        "def test_nunca_roda():\n    raise AssertionError('inalcancavel')\n",
    )
    passer = _probe("passing_probe", "def test_passa():\n    pass\n")
    try:
        result = _run_gate_against(
            f"{skipper.relative_to(ROOT)} {passer.relative_to(ROOT)}",
        )
    finally:
        skipper.unlink(missing_ok=True)
        passer.unlink(missing_ok=True)

    assert result.returncode == 1, (
        "o gate de runtime deu verde com um MÓDULO inteiro pulado na coleta — "
        "o arquivo se declara coberto pelo gate e não roda.\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    assert "whole modules were skipped at collection" in result.stderr
    assert skipper.name in result.stderr, (
        "o gate reprovou sem NOMEAR o arquivo culpado; sem o nome ninguém acha o defeito"
    )


def test_runtime_gate_fails_when_a_listed_file_collects_nothing():
    """Rede final: arquivo listado que não entrega teste nenhum reprova.

    O skip de coleta é só um dos caminhos para "listado e morto". Um arquivo
    que perdeu seus testes num rename, ou cujo conteúdo virou helper, coleta
    zero sem pular nada — e continua na lista dizendo que está coberto.
    """
    empty = _probe("empty_probe", "# sonda: arquivo de teste sem teste nenhum\n")
    passer = _probe("passing_probe", "def test_passa():\n    pass\n")
    try:
        result = _run_gate_against(f"{empty.relative_to(ROOT)} {passer.relative_to(ROOT)}")
    finally:
        empty.unlink(missing_ok=True)
        passer.unlink(missing_ok=True)

    assert result.returncode == 1, (
        "o gate de runtime deu verde com um arquivo listado que coletou ZERO testes.\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    assert "collected zero tests" in result.stderr
    assert empty.name in result.stderr
