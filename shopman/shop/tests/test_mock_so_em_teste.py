"""Invariante: ``mock.patch`` e ``monkeypatch`` só existem em código de teste.

Um patch troca um nome global do processo inteiro. Num teste, o pytest o desfaz no fim; em código de
produção, roda dentro de um processo que vive (o worker, o servidor) e o que ele troca vaza para tudo
que roda ao mesmo tempo. Foi o #5647: a sonda ``fantasma_alpha`` fazia ``mock.patch`` de funções
globais dentro do ``maintenance_worker``. A classe inteira fica fora de ``shopman/`` e ``config/``.

Varre o código de produção (fora de ``tests/``, ``test_*.py`` e ``conftest.py``). ``DIVIDA`` é o que
ainda existe, por arquivo, com issue: só encolhe (número acima do medido também reprova).
"""

from __future__ import annotations

import ast
import functools
from pathlib import Path

import pytest

pytestmark = pytest.mark.varredura

#: Dívida declarada, por arquivo: quantos sítios (import e chamada) ainda restam. Só encolhe.
DIVIDA: dict[str, int] = {
    # Datas de auto_now_add/imutáveis (PaymentTransaction) entram pelo relógio trocado no insert (#5667).
    "config/management/commands/seed.py": 9,
    # A sonda roda num processo filho próprio (#5651), mas ainda troca as portas por patch (#5668).
    "shopman/backstage/services/fantasma_alpha.py": 2,
    # O replay da Concierge corta o envio e a troca de atendimento por patch (#5670).
    "shopman/storefront/concierge/conversation_eval.py": 3,
}

_REPO = Path(__file__).resolve().parents[3]
_RAIZES = ("shopman", "config")
_MODULOS_DE_MOCK = frozenset({"unittest.mock", "mock"})
_PATCHES = frozenset({"patch", "object", "dict", "multiple"})


def _e_teste(path: Path) -> bool:
    return "tests" in path.parts or path.name.startswith("test_") or path.name == "conftest.py"


def _nomes_do_mock(tree: ast.AST) -> dict[str, str]:
    """Nome local -> nome completo de onde veio, para ``unittest`` e ``mock`` (com ou sem ``as``)."""
    nomes: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name.split(".")[0] in {"unittest", "mock"}:
                    nomes[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[0] in {"unittest", "mock"}:
            nomes |= {a.asname or a.name: f"{node.module}.{a.name}" for a in node.names}
    return nomes


def _e_patch(func: ast.expr, nomes: dict[str, str]) -> bool:
    """A chamada resolve para ``unittest.mock.patch`` (ou ``.object``, ``.dict``, ``.multiple``), por qualquer alias.

    Só conta o que vem do mock: o ``client.patch(url)`` do HTTP não é patch.
    """
    cadeia = []
    while isinstance(func, ast.Attribute):
        cadeia.insert(0, func.attr)
        func = func.value
    if not isinstance(func, ast.Name) or func.id not in nomes:
        return False
    nome = ".".join([nomes[func.id], *cadeia])
    if nome.rsplit(".", 1)[-1] in _PATCHES - {"patch"}:
        nome = nome.rsplit(".", 1)[0]
    return nome in {"unittest.mock.patch", "mock.patch"}


def sitios_de_mock(source: str) -> list[tuple[int, str]]:
    """(linha, forma) de cada import de mock, chamada de patch e uso de monkeypatch; cada um conta."""
    tree = ast.parse(source)
    nomes = _nomes_do_mock(tree)
    sitios = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            sitios += [(node.lineno, node.col_offset, a.name) for a in node.names if a.name in _MODULOS_DE_MOCK]
        elif isinstance(node, ast.ImportFrom):
            if node.module in _MODULOS_DE_MOCK:
                sitios.append((node.lineno, node.col_offset, node.module))
            elif node.module == "unittest" and any(a.name == "mock" for a in node.names):
                sitios.append((node.lineno, node.col_offset, "unittest.mock"))
            elif node.module == "pytest" and any(a.name == "MonkeyPatch" for a in node.names):
                sitios.append((node.lineno, node.col_offset, "MonkeyPatch"))
        elif isinstance(node, ast.Call) and _e_patch(node.func, nomes):
            sitios.append((node.lineno, node.col_offset, "patch"))
        elif isinstance(node, ast.Attribute) and node.attr == "MonkeyPatch":
            sitios.append((node.lineno, node.col_offset, "MonkeyPatch"))
        elif isinstance(node, ast.Name) and node.id == "monkeypatch":
            sitios.append((node.lineno, node.col_offset, "monkeypatch"))
    return [(linha, forma) for linha, _, forma in sorted(sitios)]


@functools.cache
def _medir() -> dict[str, list[tuple[int, str]]]:
    """Os sítios por arquivo; uma leitura da árvore por processo (#5798), os dois testes leem a mesma medida."""
    achados: dict[str, list[tuple[int, str]]] = {}
    for raiz in _RAIZES:
        for path in sorted((_REPO / raiz).rglob("*.py")):
            if _e_teste(path) or "migrations" in path.parts:
                continue
            sitios = sitios_de_mock(path.read_text(encoding="utf-8"))
            if sitios:
                achados[path.relative_to(_REPO).as_posix()] = sitios
    return achados


def test_o_detector_ve_as_formas_de_mock():
    fonte = (
        "from unittest import mock\n"
        "from unittest.mock import patch\n"
        "import unittest.mock\n"
        'mock.patch("a.b", 1)\n'
        'patch.object(x, "y", 1)\n'
        "mock.patch.dict(d, {})\n"
        "monkeypatch.setattr(x, 'y', 1)\n"
        "pytest.MonkeyPatch()\n"
        'unittest.mock.patch("a.b")\n'
        "mock.MagicMock()\n"
        "obj.patch_notes()\n"
        "requests.patch(url)\n"
        "from unittest.mock import patch as p\n"
        'p("a"); p("b")\n'
        "import unittest as u\n"
        'u.mock.patch("a")\n'
    )
    assert [forma for _, forma in sitios_de_mock(fonte)] == [
        "unittest.mock",
        "unittest.mock",
        "unittest.mock",
        "patch",
        "patch",
        "patch",
        "monkeypatch",
        "MonkeyPatch",
        "patch",
        "unittest.mock",
        "patch",
        "patch",
        "patch",
    ]


def test_codigo_de_producao_nao_faz_mock_fora_da_divida():
    achados = _medir()
    novos = {arquivo: sitios for arquivo, sitios in achados.items() if len(sitios) > DIVIDA.get(arquivo, 0)}
    assert not novos, (
        "mock.patch/monkeypatch em código de produção troca um nome global do processo inteiro e vaza "
        "para o que roda junto (#5647). Use o seam que já existe (adaptador por settings, parâmetro, "
        "relógio injetado). Sítios: "
        + "; ".join(f"{arquivo}:{','.join(str(linha) for linha, _ in s)}" for arquivo, s in novos.items())
    )


def test_a_divida_so_encolhe():
    achados = _medir()
    sobra = {
        arquivo: (teto, len(achados.get(arquivo, ())))
        for arquivo, teto in DIVIDA.items()
        if len(achados.get(arquivo, ())) < teto
    }
    assert not sobra, f"Dívida paga: baixe DIVIDA para o medido (arquivo: (teto, medido)): {sobra}"
