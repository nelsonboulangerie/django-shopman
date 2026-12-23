"""O alérgeno declarado à mão tem de ser o mesmo que a ficha prova.

O seed declara alérgenos de duas formas: à mão, em ``PDP_METADATA``, e pela
cadeia de insumos das fichas. A ficha é a fonte da verdade da composição, então
o rótulo manual só pode repetir o que ela deriva; quando os dois discordam, um
deles está mentindo para o cliente e nenhuma tela avisa.

Este teste lê o ``seed.py`` como DADO, sem rodá-lo (mesmo motivo do
``test_seed_catalog_coerente.py``: o seed completo custa minutos e monta dois
anos de histórico). A expansão de sub-receitas é a mesma regra de
``shop/services/recipe_bom.py``: item opcional não entra, e um insumo que tem
ficha própria é substituído pelos itens dela, até a folha.
"""

from __future__ import annotations

import ast
import pathlib

import pytest

pytestmark = pytest.mark.varredura

SEED = pathlib.Path(__file__).resolve().parents[3] / "config/management/commands/seed.py"
MAX_BOM_DEPTH = 5


def _no_da_atribuicao(arvore: ast.AST, nome: str) -> ast.expr:
    for node in ast.walk(arvore):
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == nome:
            return node.value
    raise AssertionError(f"`{nome}` não encontrado no seed")


def _dict_literal(arvore: ast.AST, nome: str) -> dict:
    return ast.literal_eval(_no_da_atribuicao(arvore, nome))


def _receitas(arvore: ast.AST) -> dict[str, dict]:
    """``output_sku`` -> itens e opcionais, sem avaliar o código do seed."""
    receitas: dict[str, dict] = {}
    for elemento in _no_da_atribuicao(arvore, "recipes_data").elts:
        campos = {
            chave.value: valor
            for chave, valor in zip(elemento.keys, elemento.values, strict=True)
        }
        output_sku = campos["output_sku"].value
        opcionais_node = campos.get("optional")
        opcionais = (
            {item.value for item in opcionais_node.elts}
            if isinstance(opcionais_node, ast.Set)
            else set()
        )
        receitas[output_sku] = {
            "itens": [linha.elts[0].value for linha in campos["items"].elts],
            "opcionais": opcionais,
        }
    return receitas


def _alergenos_da_ficha(
    sku: str,
    receitas: dict[str, dict],
    perfis: dict[str, dict],
    *,
    depth: int = 0,
) -> list[str] | None:
    """Alérgenos das folhas da ficha, ou ``None`` quando não dá para derivar."""
    ficha = receitas.get(sku)
    if ficha is None:
        perfil = perfis.get(sku)
        if perfil is None:
            return None
        return list(perfil.get("allergens") or ())

    if depth > MAX_BOM_DEPTH:
        return None

    alergenos: list[str] = []
    for input_sku in ficha["itens"]:
        if input_sku in ficha["opcionais"]:
            continue
        folha = _alergenos_da_ficha(
            input_sku, receitas, perfis, depth=depth + 1,
        )
        if folha is None:
            return None
        alergenos.extend(folha)

    # Mesma união da derivação: um insumo repetido na cadeia conta uma vez.
    unicos: list[str] = []
    for alergeno in alergenos:
        if alergeno not in unicos:
            unicos.append(alergeno)
    return unicos


def test_alergeno_declarado_a_mao_e_o_derivado_da_ficha():
    arvore = ast.parse(SEED.read_text(encoding="utf-8"))
    receitas = _receitas(arvore)
    perfis = _dict_literal(arvore, "INGREDIENT_PROFILES")
    declarados = _dict_literal(arvore, "PDP_METADATA")

    divergencias: list[str] = []
    nao_derivaveis: list[str] = []
    conferidos = 0

    for sku, rotulo in declarados.items():
        manual = rotulo.get("allergens")
        if manual is None or sku not in receitas:
            continue

        derivado = _alergenos_da_ficha(sku, receitas, perfis)
        if derivado is None:
            # Insumo sem perfil completo: a derivação real também para, mas
            # aqui isso não pode virar "passou". O rótulo manual ficaria sem
            # prova nenhuma, calado.
            nao_derivaveis.append(sku)
            continue

        conferidos += 1
        if sorted(manual) != sorted(derivado):
            divergencias.append(
                f"{sku}: declara {sorted(manual)}, a ficha deriva {sorted(set(derivado))}"
            )

    assert not nao_derivaveis, (
        "Produto com ficha e alérgeno manual sem a cadeia de insumos completa:\n  "
        + "\n  ".join(nao_derivaveis)
    )
    assert conferidos >= 30, (
        "a varredura não achou produtos com rótulo manual e ficha; o filtro quebrou"
    )
    assert not divergencias, (
        "O alérgeno declarado à mão diverge da ficha (a ficha é a verdade):\n  "
        + "\n  ".join(divergencias)
    )
