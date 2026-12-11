"""Aceite do reparo da lacuna da auditoria #4523 na ficha fechada DEV-2026-265.

A auditoria do PR #4518, na árvore `933b2c4a2d9e`, mediu uma lacuna: a ficha dizia que o PR
#4521 trocaria "as quatro menções" de `WatchedFlow` por `WatchedFlowState` antes da tarefa 2,
citando a prova 20; a prova 20 só media a trava C7, e o pendente tinha cinco ocorrências de
`WatchedFlow` em quatro linhas, duas delas em asserções. O `main` resolveu a lacuna pelo
caminho B: o #4524 manteve o nome `WatchedFlow` com a exceção da C7 na baseline, e os PRs do
caminho A (#4518 e #4521) foram fechados. A tarefa 2 (#4513) entregou o aceite com `git mv`.
A ficha fechada não é reescrita (#4991); esta frente registra a decisão e trava os fatos que a
sustentam.

Este arquivo falha por `AssertionError` no `main` de antes (a ficha do reparo não existe) e
passa no PR. Ele lê `docs/`, `shopman/`, `config/`, `packages/` e `scripts/`; não toca rede,
banco, browser nem `packages/`.
"""
from __future__ import annotations

import json
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-1094.md"
FICHA_AUDITADA = RAIZ / "docs/frentes/DEV-2026-265.md"
LEDGER = RAIZ / "docs/coordination/commitments/DEV-2026-1094.json"
ACEITE = "docs/tests/test_lacunas_4523.py"
MODELO = RAIZ / "shopman/shop/models/watched_flow.py"
MIGRACAO = RAIZ / "shopman/shop/migrations/0149_watchedflow.py"
ACEITE_ENTREGUE = RAIZ / "shopman/shop/tests/test_fluxo_parado.py"
PENDENTE = RAIZ / "shopman/shop/tests/pendente_test_fluxo_parado.py"
BASELINE = RAIZ / "scripts/constitution-baseline.json"
FIXTURES = RAIZ / "docs/tests/fixtures"
CHAVE_C7 = "shopman/shop/models/watched_flow.py::<module>::class WatchedFlow"
PASTAS_DE_CODIGO = ("shopman", "config", "packages")

DECISAO = (
    "- Lacuna 1 (`docs/frentes/DEV-2026-265.md`, linha 196 da árvore `933b2c4a2d9e`): a ficha "
    "afirmava que o PR #4521 trocaria \"as quatro menções\" de `WatchedFlow` por "
    "`WatchedFlowState` antes da tarefa 2, citando a prova 20, mas a prova 20 só media a trava "
    "C7, e o pendente tinha cinco ocorrências de `WatchedFlow` em quatro linhas, duas delas em "
    "asserções. Decisão: o `main` resolveu a lacuna pelo caminho B. O PR #4524 manteve o nome "
    "`WatchedFlow`, a baseline da C7 ganhou a exceção com motivo, os PRs do caminho A (#4518 e "
    "#4521) foram fechados, e a tarefa 2 entregou o aceite com `git mv` para "
    "`test_fluxo_parado.py`. Não há nome a trocar nem menção velha a sobrar; a ficha fechada "
    "não é reescrita (#4991), e o aceite novo trava os fatos que sustentam a decisão."
)


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _decisao() -> str:
    texto = _texto(FICHA)
    inicio = texto.find("## Lacunas da auditoria #4523")
    assert inicio >= 0, "a ficha do reparo não registra as lacunas da #4523"
    secao = texto[inicio:]
    inicio = secao.find("- Lacuna 1 (")
    assert inicio >= 0, "a ficha do reparo não separa a lacuna 1"
    fim = secao.find("\n## ", inicio + 1)
    return " ".join(secao[inicio:fim if fim >= 0 else len(secao)].split())


def test_a_ficha_auditada_nao_carrega_mais_a_troca_de_nome_do_caminho_a():
    ficha = _texto(FICHA_AUDITADA)
    assert "WatchedFlowState" not in ficha
    assert "quatro menções" not in ficha
    assert "#4521" not in ficha
    assert "sem mexer em asserção" not in ficha
    assert "O modelo fica `WatchedFlow` (decisão do Chefe, caminho B)" in ficha


def test_o_codigo_do_main_usa_watchedflow_e_o_pendente_foi_entregue():
    assert "class WatchedFlow(models.Model):" in _texto(MODELO)
    assert MIGRACAO.is_file(), "falta a migração 0149_watchedflow"
    assert not PENDENTE.exists(), "a tarefa 2 entregou o aceite com git mv"
    final = _texto(ACEITE_ENTREGUE)
    assert "WatchedFlow" in final
    assert "WatchedFlowState" not in final
    for nome in PASTAS_DE_CODIGO:
        pasta = RAIZ / nome
        assert pasta.is_dir(), f"falta a pasta {nome}"
        for caminho in pasta.rglob("*.py"):
            assert "WatchedFlowState" not in caminho.read_text(encoding="utf-8"), caminho


def test_a_excecao_da_c7_na_baseline_sustenta_o_nome():
    baseline = json.loads(_texto(BASELINE))
    entrada = baseline["lifecycle_functional"][CHAVE_C7]
    assert entrada["classe"] == "excecao"
    assert entrada["motivo"].strip()
    assert entrada["count"] == 1


def test_os_retratos_dos_prs_confirmam_o_fechamento_do_caminho_a():
    for numero, estado in ((4518, "CLOSED"), (4521, "CLOSED"), (4524, "MERGED")):
        retrato = json.loads(_texto(FIXTURES / f"pr{numero}.json"))
        assert retrato["number"] == numero
        assert retrato["state"] == estado
    assert not json.loads(_texto(FIXTURES / "pr4518.json"))["mergedAt"]
    assert not json.loads(_texto(FIXTURES / "pr4521.json"))["mergedAt"]
    fechado = json.loads(_texto(FIXTURES / "pr4524.json"))
    assert fechado["mergedAt"] and fechado["baseRefName"] == "main"
    assert "Os PRs do caminho A (#4518, #4521) foram fechados" in fechado["body"]


def test_a_prova_dos_prs_consulta_ao_vivo_e_cai_nos_retratos_sem_rede():
    provas = _cabecalho(_texto(FICHA))["provas"]
    comandos = "\n".join(p["comando"] for p in provas)
    assert "SHOPMAN_PROVA_OFFLINE" in comandos
    for numero in (4518, 4521, 4524):
        assert f"gh pr view {numero}" in comandos
        assert f"docs/tests/fixtures/pr{numero}.json" in comandos


def test_a_ficha_do_reparo_entra_fechada_e_o_compromisso_feito():
    assert _decisao() == DECISAO, _decisao()
    ficha = _cabecalho(_texto(FICHA))
    assert ficha["id"] == "DEV-2026-1094"
    assert ficha["tipo"] == "reparo"
    assert ficha["estado"] == "FECHADA"
    assert ficha["trilho"] == "rapido"
    assert ficha["aceite"] == [ACEITE]
    tarefa = ficha["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    assert {ACEITE, FICHA.relative_to(RAIZ).as_posix(),
            LEDGER.relative_to(RAIZ).as_posix()} <= set(tarefa["pode_tocar"])

    ledger = json.loads(_texto(LEDGER))
    assert ledger["id"] == "DEV-2026-1094"
    assert ledger["estado"] == "FEITO"
    assert ledger["prova"].startswith("PR #"), "o compromisso FEITO cita o PR da prova"
