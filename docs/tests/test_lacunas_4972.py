"""Aceite do reparo das três lacunas da auditoria #4972.

A auditoria do PR #4963 publicou três lacunas:

1. a ficha fechada DEV-2026-1054 autorizava quatro caminhos e entregava um quinto,
   ``docs/reports/DEV-2026-304-baseline-historica.json``, fora do ``pode_tocar``;
2. o aceite da DEV-2026-304 provava ``parse_version_ref`` diretamente, sem exercitar a
   resposta de ``RecipeCompareView`` com ``recipe_compare_refused`` nem uma resposta
   ``order_refused``; a view devolvia o código sem a saída obrigatória de O1;
3. a prova histórica da DEV-2026-304 conferia os totais 19 e 8, mas não a distribuição
   publicada de 7 violações no catálogo, 11 em operações e 1 no livro de receitas.

Este PR de docs trata as lacunas 1 e 3, defeitos do documento que autoriza e mede a
execução, corrigidos no lugar onde moram. A lacuna 2, que exige código e teste de
resposta, fica no PR DEV-2026-1121. No ``main`` de antes este arquivo falha por
``AssertionError``; no PR, passa.

Não toca Django, banco nem rede: lê as fichas, a baseline e os testes citados, como os
outros testes de ``docs/``.
"""

from __future__ import annotations

import collections
import json
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA_1054 = RAIZ / "docs/frentes/DEV-2026-1054.md"
FICHA_304 = RAIZ / "docs/frentes/DEV-2026-304.md"
FICHA_DO_REPARO = RAIZ / "docs/frentes/DEV-2026-1117.md"
COMPROMISSO = RAIZ / "docs/coordination/commitments/DEV-2026-1117.json"
BASELINE = RAIZ / "docs/reports/DEV-2026-304-baseline-historica.json"
ACEITE = "docs/tests/test_lacunas_4972.py"
ISSUE = "#4972"
DISTRIBUICAO = {
    "shopman/backstage/api/catalog.py": 7,
    "shopman/backstage/api/operations.py": 11,
    "shopman/backstage/api/recipe_book.py": 1,
}


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _prova_historica(cabecalho: dict) -> dict:
    return next(p for p in cabecalho["provas"] if "medição histórica" in p["afirma"])


def test_a_ficha_1054_declara_a_baseline_no_pode_tocar():
    cabecalho = _cabecalho(_texto(FICHA_1054))
    caminhos = cabecalho["tarefas"][0]["pode_tocar"]
    assert "docs/reports/DEV-2026-304-baseline-historica.json" in caminhos, (
        "a ficha autoriza a execução sem o relatório que ela mesma entrega"
    )


def test_a_prova_historica_mede_a_distribuicao_por_arquivo():
    comando = _prova_historica(_cabecalho(_texto(FICHA_304)))["comando"]
    for arquivo in DISTRIBUICAO:
        assert arquivo in comando, f"a prova histórica não mede {arquivo}"
    assert "Counter" in comando, "a prova histórica não separa as violações por arquivo"


def test_a_baseline_historica_tem_a_distribuicao_publicada():
    dado = json.loads(_texto(BASELINE))["refusal_has_detail"]
    violacoes = {chave: entrada for chave, entrada in dado.items() if entrada["classe"] == "violacao"}
    excecoes = [chave for chave, entrada in dado.items() if entrada["classe"] == "excecao"]
    por_arquivo = collections.Counter(chave.split("::")[0] for chave in violacoes)

    assert dict(por_arquivo) == DISTRIBUICAO
    assert len(excecoes) == 8


def test_a_ficha_do_reparo_entra_no_trilho_rapido_fechada():
    cabecalho = _cabecalho(_texto(FICHA_DO_REPARO))
    assert cabecalho["id"] == "DEV-2026-1117"
    assert cabecalho["tipo"] == "reparo"
    assert cabecalho["estado"] == "FECHADA"
    assert cabecalho["trilho"] == "rapido"
    assert cabecalho["aceite"] == [ACEITE]
    assert len(cabecalho["tarefas"]) == 1
    tarefa = cabecalho["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    assert ACEITE in tarefa["pode_tocar"]
    assert "docs/tests/fixtures/lacunas_4972_ee3dae777.json" in tarefa["pode_tocar"]
    assert "docs/frentes/DEV-2026-1054.md" in tarefa["pode_tocar"]
    assert "docs/frentes/DEV-2026-304.md" in tarefa["pode_tocar"]


def test_o_compromisso_esta_feito_com_a_prova():
    dado = json.loads(_texto(COMPROMISSO))
    assert dado["estado"] == "FEITO"
    assert ISSUE in dado["prova"]
    assert ACEITE in dado["prova"]


def test_o_snapshot_de_ee3dae777_prova_o_vermelho():
    dado = json.loads(_texto(RAIZ / "docs/tests/fixtures/lacunas_4972_ee3dae777.json"))

    assert dado["commit"] == "ee3dae777"
    assert "docs/reports/DEV-2026-304-baseline-historica.json" not in dado["pode_tocar_1054"]
    assert "Counter" not in dado["prova_historica_304"]
    assert "api/catalog.py" not in dado["prova_historica_304"]
    assert "recovery=" not in dado["parse_version_ref_ee3dae777"]
    assert "Referência de versão inválida" in dado["parse_version_ref_ee3dae777"]
