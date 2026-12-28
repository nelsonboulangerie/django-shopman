"""O fornecedor que não aceita mais o modelo fixado vira a causa `modelo`, com a ação de trocar (28/12/2026).

O Codex passou a recusar `gpt-5.6-sol` às 15h15 e o aviso dizia `fora`, "a issue fecha sozinha": ninguém trocaria o
modelo. As três frases abaixo são as que cada CLI escreveu em 28/12/2026. Sem rede e sem Django: roda com
``-p no:django``."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import revisor  # noqa: E402

RECUSAS = {
    "codex": "codex saiu com 1: ERROR: The 'gpt-5.6-sol' model is not supported when using Codex with a ChatGPT account.",
    "opus": "opus saiu com 1: There's an issue with the selected model (claude-opus-9-9). It may not exist or you may not "
            "have access to it. Run --model to pick a different model.",
    "deepseek": "deepseek saiu com 1: dsh: INVALID_REQUEST: The supported API model names are deepseek-flash, "
                "deepseek-v4-pro, but you passed deepseek-v9-pro.",
}


@pytest.mark.parametrize("nome", sorted(RECUSAS))
def test_modelo_recusado_tem_causa_e_acao_proprias(nome):
    assert revisor.causa_do_motivo(RECUSAS[nome]) == "modelo"
    acao = revisor.ACOES.get((nome, "modelo"), "")
    assert "scripts/revisor.json" in acao and "fecha sozinha" not in acao


@pytest.mark.parametrize("motivo", ["deepseek saiu com 1: 503 Service Unavailable", "o model.py do PR não foi lido"])
def test_queda_comum_segue_fora(motivo):
    assert revisor.causa_do_motivo(motivo) == "fora"
