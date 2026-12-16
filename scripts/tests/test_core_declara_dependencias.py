"""Cada pacote do Core declara no próprio pyproject o módulo de terceiro que os models dele importam (DEV-2026-1317).

Medido em 16/12/2026: desde a a65af419d (10/12, DEV-2026-1019), os models do buyman, do guestman e do stockman
importam ``simple_history`` sem que o pyproject deles declare ``django-simple-history``. Na árvore o teste passa,
porque a ``.venv`` da raiz tem a biblioteca; a wheel limpa (``scripts/wheel_suite.py``) cai em
``ModuleNotFoundError``. Este aceite lê os imports de módulo dos models de cada pacote (``ast``) e confere contra
``[project].dependencies``: o que o models importa ao carregar não pode depender de extra nem da raiz.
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
DISTRIBUICAO = {
    "django": "django",
    "simple_history": "django-simple-history",
    "taggit": "django-taggit",
}

# Dívida medida, com a issue que a fecha. Só encolhe: a entrada que deixa de faltar reprova até sair daqui.
DIVIDA: dict[tuple[str, str], str] = {
    ("stockman", "django-simple-history"): "#5341",
}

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


def _modulos_de_terceiro(arquivo: Path) -> set[str]:
    """Os imports absolutos do nível do módulo: os que rodam quando o Django carrega o app."""
    modulos = set()
    for no in ast.parse(arquivo.read_text(), filename=str(arquivo)).body:
        if isinstance(no, ast.Import):
            nomes = [alias.name for alias in no.names]
        elif isinstance(no, ast.ImportFrom) and no.level == 0 and no.module:
            nomes = [no.module]
        else:
            continue
        for nome in nomes:
            raiz = nome.split(".")[0]
            if raiz not in sys.stdlib_module_names and raiz not in {"shopman", "__future__"}:
                modulos.add(raiz)
    return modulos


def _declaradas(pacote: Path) -> set[str]:
    projeto = tomllib.loads((pacote / "pyproject.toml").read_text())["project"]
    return {re.split(r"[\s<>=!~;\[(]", dep, maxsplit=1)[0].lower().replace("_", "-") for dep in projeto.get("dependencies", [])}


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
