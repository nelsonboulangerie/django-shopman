"""Aceite da ficha das lacunas da auditoria #4833 (DEV-2026-303).

A auditoria do PR #4815 mediu quatro lacunas na ficha e no e2e da frente do operator-kit
(#3629, #3708):

1. A varredura do menu não enxerga a função importada de pacote externo nem a que retorna
   Promise sem `async`/`await`, mas a ficha não declarava esse limite.
2. O `aceite` da ficha não incluía `deliveriesHouseRide.spec.ts`, e a prova do toast só
   fazia grep do código: a região podia sumir em execução sem nenhum aceite reprovar.
3. O contrato promecia `/Notifica/` (as duas grafias do locale), enquanto a prova e o e2e
   exigiam o nome exato `Notificações (F8)`.
4. A prova do picker da Produção só procurava três strings; não executava a escolha nem
   cobria unidade, ficha, quantidade padrão e foco.

O código e os testes executáveis entraram no PR #4983 (e2e com `/Notifica/` e teste de
componente do picker). Este PR é só de docs: ele corrige a ficha histórica e prende o
contrato que o executor lê. O aceite abaixo falha por `AssertionError` no main de antes e
passa com a ficha corrigida. Lê só `docs/` e o ledger; não toca Django, banco, rede nem
browser.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = Path(os.environ.get("LACUNAS_4833_FICHA") or RAIZ / "docs/frentes/DEV-2026-303.md")
FICHA_DO_REPARO = RAIZ / "docs/frentes/DEV-2026-1063.md"
COMPROMISSO = RAIZ / "docs/coordination/commitments/DEV-2026-1063.json"
E2E = "surfaces/orders-nuxt/tests/e2e/deliveriesHouseRide.spec.ts"
PICKER_TESTE = "surfaces/production-nuxt/tests/components/IngredientPicker.fallback.test.ts"
RECEITA = "surfaces/production-nuxt/tests/e2e/recipeCrud.spec.ts"
E2E_ARQ = RAIZ / E2E
PICKER_ARQ = RAIZ / PICKER_TESTE
RECEITA_ARQ = RAIZ / RECEITA
PICKER = RAIZ / "surfaces/production-nuxt/app/components/IngredientPicker.vue"
ACEITE = "docs/tests/test_lacunas_4833.py"


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _prosa(caminho: Path) -> str:
    return " ".join(_texto(caminho).split())


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _secao(texto: str, titulo: str) -> str:
    inicio = texto.find(titulo)
    assert inicio >= 0, f"a ficha não tem a seção {titulo!r}"
    fim = texto.find("\n## ", inicio + 1)
    return texto[inicio:fim if fim >= 0 else len(texto)]


def _prova(cabecalho: dict, inicio: str) -> str:
    prova = next((p for p in cabecalho["provas"] if p["afirma"].startswith(inicio)), None)
    assert prova is not None, f"a ficha não tem a prova que começa por {inicio!r}"
    return prova["comando"]


def test_lacuna_1_a_ficha_declara_o_limite_do_import_e_da_promise():
    secao = _secao(_texto(FICHA), "## Correção da auditoria #4833")
    assert any(
        frase in secao
        for frase in (
            "não resolve a função importada",
            "não vê a função importada",
            "fica fora a função importada",
            "não enxerga a função importada",
        )
    ), "a seção da auditoria não declara que a função importada fica fora"
    assert any(
        frase in secao
        for frase in ("retorna uma Promise", "devolve uma Promise", "retorna Promise", "devolve Promise")
    ), "a seção da auditoria não declara o limite da Promise sem async"
    assert "$fetch" in secao, "a seção da auditoria não dá o exemplo concreto da Promise sem async"
    assert "revisão humana" in secao or "revisão manual" in secao, (
        "a seção da auditoria não diz quem cobre o limite"
    )


def test_lacuna_2_o_aceite_inclui_o_e2e_e_o_picker():
    cabecalho = _cabecalho(_texto(FICHA))
    assert E2E in cabecalho["aceite"], "o aceite da ficha não inclui o e2e que exercita o toast"
    assert PICKER_TESTE in cabecalho["aceite"], "o aceite da ficha não inclui o teste do picker"
    assert RECEITA in cabecalho["aceite"], "o aceite da ficha não inclui o e2e da receita (foco)"
    assert E2E_ARQ.is_file(), f"falta {E2E}"
    assert PICKER_ARQ.is_file(), f"falta {PICKER_TESTE}"
    assert RECEITA_ARQ.is_file(), f"falta {RECEITA}"
    execucao = next(t for t in cabecalho["tarefas"] if t["papel"] == "execucao")
    for caminho in (E2E, PICKER_TESTE, RECEITA):
        assert caminho in execucao["pode_tocar"], f"{caminho} fora do escopo da tarefa"


def test_lacuna_3_a_prova_do_toast_usa_o_localizador_tolerante():
    e2e = _texto(E2E_ARQ)
    assert 'from "@playwright/test"' in e2e and "test.describe(" in e2e, (
        "o arquivo do toast não é um teste executável do Playwright"
    )
    assert 'await expect(page.getByRole("region", { name: /Notifica/ })' in e2e, (
        "o e2e ainda prende o nome exato da região; o locale pode mudar"
    )
    assert (
        '.getByText("Este dispositivo não tem impressora. A via sai no dispositivo que tem impressora.")).toBeVisible();'
        in e2e
    ), "o e2e não afirma a visibilidade do toast com a cópia certa"
    assert '{ name: "Notificações (F8)" }' not in e2e, "o e2e ainda tem o localizador exato"
    comando = _prova(_cabecalho(_texto(FICHA)), "o e2e do Gestor")
    assert "/Notifica/" in comando, "a prova da ficha não usa o localizador tolerante ao locale"
    assert E2E in comando, "a prova da ficha não aponta para o e2e do toast"


def test_lacuna_4_a_prova_do_picker_aponta_para_o_teste():
    teste = _texto(PICKER_ARQ)
    assert 'from "vitest"' in teste and "describe(" in teste and "it(" in teste, (
        "o arquivo do picker não é um teste executável do vitest"
    )
    assert 'import IngredientPicker from "../../app/components/IngredientPicker.vue"' in teste, (
        "o teste do picker não importa o componente real"
    )
    assert "mount(IngredientPicker" in teste and "expect(" in teste, (
        "o teste do picker não monta o componente nem tem asserção"
    )
    assert 'it("emite select' in teste, "o teste do picker não nomeia o caso da escolha"
    assert "it.skip" not in teste and "describe.skip" not in teste and "test.skip" not in teste, (
        "o teste do picker pode pular o caso da escolha"
    )
    assert 'emitted("select")' in teste, "o teste do picker não confere o evento select"
    assert "update:searchTerm" in teste, "o teste do picker não simula a limpeza da busca"
    assert "unit" in teste and "has_recipe" in teste and "default_quantity" in teste, (
        "o teste do picker não confere unidade, ficha e quantidade padrão"
    )
    assert "optionFor(value, lastItems.value)" in _texto(PICKER), (
        "o picker não resolve a opção pela última lista com linhas"
    )
    comando = _prova(_cabecalho(_texto(FICHA)), "o picker da Produção")
    assert PICKER_TESTE in comando, "a prova do picker não aponta para o teste de componente"
    assert RECEITA in comando, "a prova do picker não aponta para o e2e da receita (foco)"
    assert "optionFor(value, lastItems.value)" in comando, "a prova não cita o fallback do picker"


def test_a_ficha_do_reparo_e_o_compromisso_estao_fechados():
    cabecalho = _cabecalho(_texto(FICHA_DO_REPARO))
    assert cabecalho["id"] == "DEV-2026-1063"
    assert cabecalho["trilho"] == "rapido"
    assert cabecalho["estado"] == "FECHADA"
    assert cabecalho["tipo"] == "reparo"
    assert cabecalho["aceite"] == [ACEITE]
    assert len(cabecalho["tarefas"]) == 1
    tarefa = cabecalho["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    for caminho in (
        ACEITE,
        "docs/frentes/DEV-2026-1063.md",
        "docs/frentes/DEV-2026-303.md",
        "docs/coordination/commitments/DEV-2026-1063.json",
    ):
        assert caminho in tarefa["pode_tocar"], f"{caminho} fora do pode_tocar"
    compromisso = json.loads(_texto(COMPROMISSO))
    assert compromisso["estado"] == "FEITO"
    assert "#4833" in compromisso["prova"]
    assert "#4983" in compromisso["prova"], "o compromisso não cita o PR de código que executou os testes"
