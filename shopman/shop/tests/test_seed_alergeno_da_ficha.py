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


def _linhas_contem(arvore: ast.AST) -> dict[str, str]:
    """``sku`` -> o que vem depois de "CONTÉM:" no texto de ingredientes escrito à mão."""
    linhas: dict[str, str] = {}
    for node in ast.walk(arvore):
        if not isinstance(node, ast.Dict):
            continue
        for sku, campos in zip(node.keys, node.values, strict=True):
            if not isinstance(sku, ast.Constant) or not isinstance(campos, ast.Dict):
                continue
            for chave, valor in zip(campos.keys, campos.values, strict=True):
                if getattr(chave, "value", None) == "ingredients_text" and isinstance(valor, ast.Constant):
                    _, marca, resto = valor.value.partition("CONTÉM:")
                    if marca:
                        linhas[sku.value] = resto.partition("PODE CONTER")[0].casefold()
    return linhas


def _cita(linha: str, alergeno: str) -> bool:
    """"castanhas" na linha cobre a castanha específica: o próprio texto já a nomeia nos ingredientes."""
    return alergeno in linha or (alergeno.startswith("castanha-") and "castanhas" in linha)


def test_a_linha_contem_cita_todo_alergeno_que_a_ficha_comprova():
    """O cliente lê o texto de ingredientes tanto quanto a lista: os dois dizem o mesmo (DEV-2026-1615)."""
    arvore = ast.parse(SEED.read_text(encoding="utf-8"))
    receitas = _receitas(arvore)
    perfis = _dict_literal(arvore, "INGREDIENT_PROFILES")
    linhas = {sku: linha for sku, linha in _linhas_contem(arvore).items() if sku in receitas}

    omissoes = {
        sku: faltam
        for sku, linha in linhas.items()
        if (faltam := [a for a in _alergenos_da_ficha(sku, receitas, perfis) or () if not _cita(linha, a)])
    }

    assert len(linhas) >= 10, "a varredura não achou as linhas CONTÉM; o filtro quebrou"
    assert not omissoes, f"a linha CONTÉM omite alérgeno que a ficha comprova: {omissoes}"


def test_todo_produto_com_ficha_tem_alergeno_declarado_ou_derivavel():
    """Sem lista à mão, quem escreve é a derivação; insumo sem perfil a para, e o produto sairia sem lista."""
    arvore = ast.parse(SEED.read_text(encoding="utf-8"))
    receitas = _receitas(arvore)
    perfis = _dict_literal(arvore, "INGREDIENT_PROFILES")
    declarados = _dict_literal(arvore, "PDP_METADATA")
    produtos = [linha.elts[0].value for linha in _no_da_atribuicao(arvore, "products_data").elts]

    sem_lista = [
        sku for sku in produtos
        if sku in receitas
        and declarados.get(sku, {}).get("allergens") is None
        and _alergenos_da_ficha(sku, receitas, perfis) is None
    ]

    assert sem_lista == []


def test_ratatouille_leva_nata_e_nao_se_diz_vegetal():
    """Sem ficha, vale a palavra do dono (24/09/2026): o patê é feito com nata."""
    arvore = ast.parse(SEED.read_text(encoding="utf-8"))
    rotulo = _dict_literal(arvore, "PDP_METADATA")["RTAT"]

    assert (rotulo["allergens"], rotulo["dietary_info"]) == (["leite"], [])
    assert _linhas_contem(arvore).get("RTAT", "").strip() == "leite."


def test_todo_assado_com_ficha_diz_que_pode_conter_soja():
    """A forma é untada com óleo de soja: assado novo no seed entra na lista (DEV-2026-1643)."""
    arvore = ast.parse(SEED.read_text(encoding="utf-8"))
    receitas = _receitas(arvore)
    lista = set(_no_da_atribuicao(arvore, "BAKED_IN_GREASED_TINS").func.value.value.split())
    produtos = {linha.elts[0].value for linha in _no_da_atribuicao(arvore, "products_data").elts}

    assados: set[str] = set()
    antes = -1
    while len(assados) != antes:
        antes = len(assados)
        assados |= {
            sku for sku, ficha in receitas.items()
            if sku in produtos and any(i.startswith(("MASSA-", "FARINHA-")) or i in assados for i in ficha["itens"])
        }

    assert len(assados) >= 45, "a varredura não achou os assados; o filtro quebrou"
    assert not assados - lista, f"Assado fora da lista de `pode conter soja`: {sorted(assados - lista)}"


def test_o_ovo_do_croque_e_o_caipira_e_continua_declarado():
    """Dono, 29/12/2026: o croque leva ovo caipira; massas e cremes seguem no ovo de caixa (DEV-2026-2054)."""
    arvore = ast.parse(SEED.read_text(encoding="utf-8"))
    receitas = _receitas(arvore)
    perfis = _dict_literal(arvore, "INGREDIENT_PROFILES")
    ovos = {sku: {i for i in ficha["itens"] if i.startswith("OVO")} for sku, ficha in receitas.items()}
    [frito] = [o for g in _dict_literal(arvore, "option_groups")["CQMO"] for o in g["options"] if o["ref"] == "ovo-frito"]

    assert ovos["CQMA"] == ovos["CQCOM"] == {"OVO-CAIPIRA"}
    assert frito["consumes"] == [{"sku": "OVO-CAIPIRA", "qty": "50", "unit": "g"}]
    caixa = [skus for sku, skus in ovos.items() if skus and sku not in {"CQMA", "CQCOM"}]
    assert len(caixa) >= 8 and all(skus == {"OVOS"} for skus in caixa)

    # O alérgeno e o que o cliente lê são os do ovo de caixa: só o nome do cadastro muda.
    assert perfis["OVO-CAIPIRA"] == {**perfis["OVOS"], "name": "Ovo caipira vermelho"}
    com_ovo_de_caixa = {**perfis, "OVO-CAIPIRA": perfis["OVOS"]}
    for sku in ("CQMA", "CQCOM"):
        alergenos = _alergenos_da_ficha(sku, receitas, perfis)
        assert "ovos" in alergenos and alergenos == _alergenos_da_ficha(sku, receitas, com_ovo_de_caixa)
