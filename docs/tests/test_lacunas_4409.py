"""Aceite do reparo da lacuna da auditoria #4409 na ficha fechada DEV-2026-253.

A auditoria do PR #4403 mediu que a ficha decidia o plano com `expected_rev` nulo, mas não a
chave ausente: tornar `ProductionPlanMutationSerializer.expected_rev` opcional deixava todo o
aceite prometido verde e fazia a chave ausente criar o lote. A decisão conservadora mora na ficha
DEV-2026-1107: a chave ausente é recusa `required`; só o nulo explícito diz "célula vazia".

A ficha fechada não é reescrita (#4991). Este arquivo falha por `AssertionError` no `main` de
antes (a ficha do reparo e o teste novo não existem) e passa neste PR. Lê `docs/` e `shopman/`;
não toca rede, banco nem browser.
"""

from __future__ import annotations

import json
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-1107.md"
FICHA_AUDITADA = RAIZ / "docs/frentes/DEV-2026-253.md"
LEDGER = RAIZ / "docs/coordination/commitments/DEV-2026-1107.json"
SERIALIZER = RAIZ / "shopman/backstage/api/_production_mutations.py"
TESTE_API = RAIZ / "shopman/backstage/tests/test_api_production_surface.py"
ACEITE = "docs/tests/test_lacunas_4409.py"
NOME_DO_TESTE = "test_plano_sem_revisao_e_recusado_e_so_o_nulo_cria_na_celula_vazia"


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _classe(texto: str, nome: str) -> str:
    inicio = texto.find(f"class {nome}(")
    assert inicio >= 0, f"a classe {nome} sumiu do serializer"
    seguinte = texto.find("\nclass ", inicio + 1)
    return texto[inicio:seguinte if seguinte >= 0 else len(texto)]


def test_a_chave_ausente_do_plano_tem_teste_de_recusa_e_nao_cria_lote():
    teste = _texto(TESTE_API)
    assert f"def {NOME_DO_TESTE}(" in teste, "o teste da chave ausente no plano não existe"
    corpo = teste.split(f"def {NOME_DO_TESTE}(", 1)[1].split("\ndef ", 1)[0]
    assert '("expected_rev", "required")' in corpo, "a chave ausente não afirma o código required"
    assert "assert sem_revisao.status_code == 400" in corpo, "a chave ausente deixou de ser recusa 400"
    assert "assert not WorkOrder.objects.filter(recipe=recipe).exists()" in corpo, (
        "a chave ausente deixou de afirmar que nenhum lote nasce"
    )
    assert '"expected_rev": None' in corpo, "o nulo explícito não afirma a criação na célula vazia"
    assert "assert nulo.json()[\"result\"] == \"created\"" in corpo, (
        "o nulo explícito deixou de afirmar a criação"
    )


def test_o_serializer_do_plano_so_aceita_o_nulo_explicito():
    serializer = _texto(SERIALIZER)
    existente = _classe(serializer, "ExistingWorkOrderMutationSerializer")
    plano = _classe(serializer, "ProductionPlanMutationSerializer")
    assert "    expected_rev = serializers.IntegerField(min_value=0)\n" in existente, (
        "a mutação de lote existente deixou de exigir a revisão"
    )
    assert "    expected_rev = serializers.IntegerField(allow_null=True, min_value=0)\n" in plano, (
        "o plano deixou de exigir a chave e aceitar só o nulo explícito"
    )
    linha = next(linha for linha in plano.splitlines() if linha.strip().startswith("expected_rev ="))
    assert "required=False" not in linha, "o plano aceita a chave ausente como se fosse nulo"


def test_a_ficha_do_reparo_entra_fechada_e_o_compromisso_feito():
    ficha = _cabecalho(_texto(FICHA))
    assert ficha["id"] == "DEV-2026-1107"
    assert ficha["tipo"] == "reparo"
    assert ficha["estado"] == "FECHADA"
    assert ficha["trilho"] == "rapido"
    assert ficha["aceite"] == [ACEITE]
    assert len(ficha["tarefas"]) == 1
    tarefa = ficha["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    assert ACEITE in tarefa["pode_tocar"]

    ledger = json.loads(_texto(LEDGER))
    assert ledger["id"] == "DEV-2026-1107"
    assert ledger["estado"] == "FEITO"
    assert ledger["prova"].startswith("PR #"), "o compromisso FEITO cita o PR da prova"


def test_a_ficha_fechada_nao_e_reescrita():
    ficha = _cabecalho(_texto(FICHA_AUDITADA))
    assert ficha["estado"] == "FECHADA"
    assert len(ficha["provas"]) == 6, "a ficha fechada perdeu ou ganhou provas no reparo"
