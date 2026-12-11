"""A trava da segunda lacuna da #4823: o aceite da ficha 304 declara o teste extra.

A ficha DEV-2026-304 delega a `test_o1_recusa_extra.py` o geocoding de transporte,
os quatro códigos do `CatalogError`, o `parse_version_ref` e as invariantes
internas, mas o `aceite` declarava só o teste da recusa honesta. O teste que
descreve a lacuna lê o cabeçalho da ficha e falha por `AssertionError` enquanto a
lista não inclui o arquivo.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

FICHA = Path(__file__).resolve().parents[1] / "frentes" / "DEV-2026-304.md"
EXTRA = "shopman/backstage/tests/test_o1_recusa_extra.py"

COBERTURAS = (
    "test_geocoding_falha_de_transporte_fala_portugues_com_saida",
    "test_catalog_error_do_core_e_traduzido_por_codigo",
    "test_recipe_compare_invalid_version_e_recusa_nomeada",
    "test_invariantes_internas_continuam_value_error",
)


def _cabecalho() -> dict:
    texto = FICHA.read_text(encoding="utf-8")
    return json.loads(texto.split("---", 2)[1])


def _funcoes(caminho: Path) -> set[str]:
    arvore = ast.parse(caminho.read_text(encoding="utf-8"))
    return {
        no.name
        for no in ast.walk(arvore)
        if isinstance(no, (ast.FunctionDef, ast.AsyncFunctionDef))
    }


def test_aceite_da_ficha_304_declara_o_teste_extra() -> None:
    assert EXTRA in _cabecalho()["aceite"]


def test_teste_extra_cobre_os_caminhos_delegados_pela_ficha() -> None:
    funcoes = _funcoes(FICHA.parents[2] / EXTRA)

    faltam = sorted(set(COBERTURAS) - funcoes)
    assert not faltam, faltam
