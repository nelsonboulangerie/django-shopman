"""Cada pacote do Core declara no próprio pyproject o módulo de terceiro que os models dele importam (DEV-2026-1317).
"""

from __future__ import annotations

import ast
import re
import sys
import tomllib
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
PACOTES = RAIZ / "packages"

# Módulo importável -> distribuição que o traz. Módulo de terceiro fora daqui reprova: mapeie antes.
DISTRIBUICAO = {"django": "django", "simple_history": "django-simple-history", "taggit": "django-taggit"}

# Dívida medida, com a issue que a fecha. Só encolhe: a entrada que deixa de faltar reprova até sair daqui.
DIVIDA: dict[tuple[str, str], str] = {("stockman", "django-simple-history"): "#5341"}

_FORA = {"tests", "migrations", "build", "node_modules", ".venv"}


def _arquivos_de_models(pacote: Path) -> list[Path]:
    achados = []
    for arquivo in pacote.rglob("*.py"):
        partes = arquivo.relative_to(pacote).parts
        if len(partes) == 1 or _FORA.intersection(partes):
            continue  # raiz do pacote é apoio da suíte (settings, conftest), não código instalado
        if arquivo.name == "models.py" or "models" in partes[:-1]:
            achados.append(arquivo)
    return sorted(achados)


def _imports_na_carga(no: ast.AST):
    """Os imports que rodam ao carregar o módulo: fora de corpo de função e de `if TYPE_CHECKING:`."""
    if isinstance(no, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        return
    if isinstance(no, (ast.Import, ast.ImportFrom)):
        yield no
    elif isinstance(no, ast.If) and "TYPE_CHECKING" in (getattr(no.test, "id", 0), getattr(no.test, "attr", 0)):
        yield from (i for filho in no.orelse for i in _imports_na_carga(filho))
    else:
        yield from (i for filho in ast.iter_child_nodes(no) for i in _imports_na_carga(filho))


def _modulos_de_terceiro(arquivo: Path) -> set[str]:
    modulos = set()
    for no in _imports_na_carga(ast.parse(arquivo.read_text(), filename=str(arquivo))):
        if isinstance(no, ast.ImportFrom) and (no.level or not no.module):
            continue
        for nome in [a.name for a in no.names] if isinstance(no, ast.Import) else [no.module]:
            raiz = nome.split(".")[0]
            if raiz not in sys.stdlib_module_names and raiz not in {"shopman", "__future__"}:
                modulos.add(raiz)
    return modulos


def _declaradas(pacote: Path) -> set[str]:  # nomes normalizados como no PEP 503
    projeto = tomllib.loads((pacote / "pyproject.toml").read_text())["project"]
    nomes = (re.split(r"[\s<>=!~;\[(]", dep, maxsplit=1)[0] for dep in projeto.get("dependencies", []))
    return {re.sub(r"[-_.]+", "-", nome).lower() for nome in nomes}


def _faltas() -> tuple[set[tuple[str, str]], list[str]]:
    faltas: set[tuple[str, str]] = set()
    sem_mapa: list[str] = []
    for pyproject in sorted(PACOTES.glob("*/pyproject.toml")):
        pacote = pyproject.parent
        declaradas = _declaradas(pacote)
        for arquivo in _arquivos_de_models(pacote):
            for modulo in _modulos_de_terceiro(arquivo):
                distribuicao = DISTRIBUICAO.get(modulo)
                if distribuicao is None:
                    sem_mapa.append(f"{arquivo.relative_to(RAIZ)}: {modulo}")
                elif distribuicao not in declaradas:
                    faltas.add((pacote.name, distribuicao))
    return faltas, sem_mapa


def test_models_do_core_importam_so_o_que_o_pacote_declara():
    faltas, sem_mapa = _faltas()
    assert not sem_mapa, f"módulo de terceiro sem distribuição em DISTRIBUICAO: {sem_mapa}"
    novas = sorted(faltas - DIVIDA.keys())
    assert not novas, f"models importam o que o pyproject do pacote não declara em dependencies: {novas}"


def test_divida_so_encolhe():
    faltas, _ = _faltas()
    pagas = sorted(DIVIDA.keys() - faltas)
    assert not pagas, f"a dívida foi paga, tire a entrada de DIVIDA: {pagas}"


def test_import_em_bloco_do_modulo_conta_e_o_de_funcao_nao(tmp_path):
    model = tmp_path / "models.py"
    model.write_text("try:\n    import simple_history\nexcept ImportError:\n    raise\n"
                     "if TYPE_CHECKING:\n    import yaml\nif not TYPE_CHECKING:\n    import django\ndef f():\n    import taggit\n")
    assert _modulos_de_terceiro(model) == {"simple_history", "django"}


def test_nome_de_distribuicao_normalizado(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[project]\ndependencies = ["Django.Simple_History>=3.11"]\n')
    assert _declaradas(tmp_path) == {"django-simple-history"}
