"""Aceite de código das lacunas 3 e 4 da auditoria #4833 (ficha DEV-2026-303).

A lacuna 3 pedia um localizador de toast que aceitasse as duas grafias do locale; a
lacuna 4 pedia que a prova do picker executasse a escolha, em vez de só procurar
strings. Este aceite lê o e2e e o teste de componente reais e exige as construções
executáveis, não comentários: o e2e precisa do `await expect` em volta do localizador
e o teste precisa montar o picker e conferir o `select`.

No main de antes este aceite falha por `AssertionError`: o e2e ainda prende
`"Notificações (F8)"` e o teste de componente do picker não existe. No PR, o e2e usa
`/Notifica/` e o teste monta o picker, simula o vendor limpando a busca e confere o
`select` com a opção inteira. Não toca Django, banco, rede nem browser.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
E2E = RAIZ / "surfaces/orders-nuxt/tests/e2e/deliveriesHouseRide.spec.ts"
PICKER = RAIZ / "surfaces/production-nuxt/app/components/IngredientPicker.vue"
PICKER_TESTE = RAIZ / "surfaces/production-nuxt/tests/components/IngredientPicker.fallback.test.ts"
FICHA = RAIZ / "docs/frentes/DEV-2026-1065.md"
COMPROMISSO = RAIZ / "docs/coordination/commitments/DEV-2026-1065.json"


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _codigo(texto: str) -> str:
    """O texto sem comentários de bloco e de linha: comentário não prova caso nenhum."""
    texto = re.sub(r"/\*.*?\*/", "", texto, flags=re.S)
    return "\n".join(linha for linha in texto.splitlines() if not linha.lstrip().startswith("//"))


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def test_lacuna_3_o_localizador_do_toast_aceita_as_duas_grafias():
    e2e = _codigo(_texto(E2E))
    assert 'await expect(page.getByRole("region", { name: /Notifica/ })' in e2e, (
        "o e2e ainda prende o nome exato da região; o locale pode mudar"
    )
    assert (
        '.getByText("Este dispositivo não tem impressora. A via sai no dispositivo que tem impressora.")).toBeVisible();'
        in e2e
    ), "o e2e não afirma o toast na região localizada"
    assert 'test("Imprimir a via sem impressora diz o motivo e não mexe na corrida (#2406)"' in e2e, (
        "o caso do toast não é um teste do Playwright"
    )
    assert '{ name: "Notificações (F8)" }' not in e2e, "o e2e ainda tem o localizador exato"


def test_lacuna_4_a_prova_do_picker_executa_a_escolha():
    teste = _codigo(_texto(PICKER_TESTE))
    assert 'import IngredientPicker from "../../app/components/IngredientPicker.vue"' in teste, (
        "o teste do picker não importa o componente real"
    )
    assert "mount(IngredientPicker" in teste, "o teste do picker não monta o componente"
    assert 'menu.vm.$emit("update:searchTerm", "lev")' in teste, (
        "o teste do picker não simula a digitação"
    )
    assert 'menu.vm.$emit("update:searchTerm", "")' in teste, (
        "o teste do picker não simula o vendor limpando a busca"
    )
    assert 'expect(wrapper.emitted("select")?.at(-1)?.[0]).toEqual(levain)' in teste, (
        "o teste do picker não confere o select com a opção inteira"
    )
    assert "unit:" in teste and "has_recipe:" in teste and "default_quantity:" in teste, (
        "a opção do teste não tem unidade, ficha e quantidade padrão"
    )
    assert "optionFor(value, lastItems.value)" in _texto(PICKER), (
        "o picker não resolve a opção pela última lista com linhas"
    )


def test_a_ficha_do_reparo_e_o_compromisso_estao_fechados():
    cabecalho = _cabecalho(_texto(FICHA))
    assert cabecalho["id"] == "DEV-2026-1065"
    assert cabecalho["trilho"] == "rapido"
    assert cabecalho["estado"] == "FECHADA"
    assert cabecalho["tipo"] == "reparo"
    assert cabecalho["aceite"] == ["docs/tests/test_lacunas_4833_codigo.py"]
    assert len(cabecalho["tarefas"]) == 1
    tarefa = cabecalho["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    for caminho in (
        "docs/tests/test_lacunas_4833_codigo.py",
        "docs/frentes/DEV-2026-1065.md",
        "docs/coordination/commitments/DEV-2026-1065.json",
        "surfaces/orders-nuxt/tests/e2e/deliveriesHouseRide.spec.ts",
        "surfaces/production-nuxt/tests/components/IngredientPicker.fallback.test.ts",
    ):
        assert caminho in tarefa["pode_tocar"], f"{caminho} fora do pode_tocar"
    compromisso = json.loads(_texto(COMPROMISSO))
    assert compromisso["estado"] == "FEITO"
    assert "#4833" in compromisso["prova"]
