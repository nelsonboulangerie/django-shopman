"""A perda da massa aparece no B.I. da Produção uma vez (#5904)."""

from __future__ import annotations

import pytest

from shopman.backstage.projections.bi_production import build_bi_production

from .test_massa_que_vence_vira_perda import _conta, _vencer, pessoa  # noqa: F401
from .test_massa_vai_para_o_estoque import MASSA, PAO, _fazer, casa  # noqa: F401

pytestmark = pytest.mark.django_db


def test_o_quadro_separa_o_que_venceu_da_diferenca_e_da_sobra(client, pessoa, casa):  # noqa: F811
    velho = _fazer(casa, MASSA, 1000)
    lote = _vencer().batch
    _fazer(casa, MASSA, 7000)
    _fazer(casa, PAO, 10)
    antes = build_bi_production()
    assert getattr(antes, "stock_losses", None) == (), "sem contagem, o quadro existe e está vazio"
    assert _conta(client, "1800").status_code == 200
    assert _conta(client, "1900", motivo="achei mais").status_code == 200

    bi = build_bi_production()
    linhas = {row.kind: row for row in bi.stock_losses}
    assert len(bi.stock_losses) == 3
    venceu = linhas["expired"]
    assert (venceu.kind_label, venceu.cause, venceu.who, venceu.lot) == ("Venceu", "azedou", "Ana", lote)
    assert (venceu.name, venceu.cost_q) == ("Massa Campagne", 600)
    assert (linhas["difference"].kind_label, linhas["difference"].cost_q) == ("Diferença de contagem", 120)
    assert (linhas["surplus"].kind_label, linhas["surplus"].cost_q) == ("Sobra de contagem", None)
    assert {k: v.quantity_display.replace("\xa0", " ") for k, v in linhas.items()} == {
        "expired": "1 kg", "difference": "200 g", "surplus": "100 g",
    }, "nunca negativa"

    assert [day.loss for day in bi.days] == [day.loss for day in antes.days], "a perda do dia é da fornada, em peça"
    [massa] = [row for row in bi.batch_margins if row.ref == velho.ref]
    assert (massa.recipe, massa.total_q, massa.margin_q) == ("Massa Campagne", 600, None), "a linha e o custo ficam"
    assert massa.lot_status == "material"


def test_a_massa_que_ja_acabou_nao_mostra_margem_negativa(pessoa, casa):  # noqa: F811
    massa = _fazer(casa, MASSA, 5000)
    pao = _fazer(casa, PAO, 10)
    linhas = {row.ref: row for row in build_bi_production().batch_margins}
    assert (linhas[massa.ref].margin_q, linhas[massa.ref].total_q) == (None, 3000)
    assert linhas[pao.ref].lot_status != "material", "o pão continua como antes"
