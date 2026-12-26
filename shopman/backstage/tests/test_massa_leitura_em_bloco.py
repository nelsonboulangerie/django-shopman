"""A conta do lote lê o saldo em bloco, e os casos de borda da massa pela ficha (DEV-2026-1669).

A casa, os números e os gestos são os de ``test_massa_sai_pela_ficha`` (DEV-2026-1667).
"""

from __future__ import annotations

from decimal import Decimal as D

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from shopman.craftsman.models import RecipeItem, WorkOrder
from shopman.stockman.models import Hold, HoldStatus, Move, Quant

from shopman.backstage.projections.production import build_production_mise_en_place, build_production_weighing
from shopman.backstage.services import production
from shopman.backstage.services.exceptions import ProductionError
from shopman.backstage.tests.test_massa_sai_pela_ficha import (
    AGUA,
    CEBOLA,
    CUSTO_DO_LOTE,
    FARINHA,
    LEVAIN,
    MASSA,
    METADE,
    PAO,
    PELA_FICHA,
    SAL,
    _abrir,
    _entrada,
    _fazer,
    _fechar,
    _planejar,
    _saiu,
    _saldos,
    _sem_pin,
    casa,  # noqa: F401
)
from shopman.shop.services.production_needs import work_order_needs

pytestmark = pytest.mark.django_db


def test_conferir_o_lote_custa_o_mesmo_com_poucos_ou_com_muitos_insumos(casa):  # noqa: F811
    def consultas():
        lote = WorkOrder.objects.select_related("recipe").get(pk=_planejar(casa, PAO, 10).pk)
        with CaptureQueriesContext(connection) as captura:
            assert production.check_finish_materials(lote) == [], "a massa sai pela ficha"
        return len(captura)

    poucas = consultas()
    for ficha in (MASSA, PAO):
        for numero in range(20):
            sku = f"TEMPERO-{ficha}-{numero}"
            _entrada(sku, 1000, "l1", dias=9)
            RecipeItem.objects.create(recipe=casa[ficha], input_sku=sku, quantity=D(1), unit="g", sort_order=9)
    assert consultas() == poucas


def test_o_levain_registrado_sai_antes_e_o_lote_que_vence_antes_tambem(casa):  # noqa: F811
    _entrada(LEVAIN, 150, "l1", dias=1)
    _entrada(FARINHA, 500, "velho", dias=2)
    antes, ultimo = _saldos(), Move.objects.order_by("-pk").first().pk

    pao = _fazer(casa, PAO, 10)

    assert _saiu(antes) == {LEVAIN: D(150), FARINHA: D(2075), AGUA: D(25), SAL: D(40), CEBOLA: D(250)}
    farinha = Move.objects.filter(pk__gt=ultimo, delta__lt=0, quant__sku=FARINHA).select_related("quant")
    assert {move.quant.batch: -move.delta for move in farinha} == {"FARINHA-velho": D(500), "FARINHA-novo": D(1575)}
    linhas = {item.item_ref: item.meta for item in pao.items.filter(kind="consumption")}
    assert {sku: meta.get("from_preparos") for sku, meta in linhas.items()} == {
        FARINHA: {MASSA: "2025.000", LEVAIN: "25.000"},
        LEVAIN: {MASSA: "150.000"},
        AGUA: {MASSA: "25.000", LEVAIN: "25.000"},
        SAL: {MASSA: "40.000"},
        CEBOLA: {MASSA: "250.000"},
    }, "2.075 de farinha: 2.025 da massa (25 deles do levain) e 50 da ficha do próprio pão"
    assert (D(linhas[CEBOLA]["net_quantity"]), D(linhas[CEBOLA]["usable_factor"])) == (D(200), D("0.8"))


def test_ficha_que_leva_a_si_mesma_para_no_proprio_nome(casa):  # noqa: F811
    RecipeItem.objects.create(recipe=casa[LEVAIN], input_sku=LEVAIN, quantity=D(100), unit="g", sort_order=9)
    linhas = {need.sku: need.quantity for need in work_order_needs(_planejar(casa, PAO, 10))}
    assert linhas == {**PELA_FICHA, LEVAIN: D(20)}


def test_corrigir_ou_estornar_depois_de_fechado_nao_mexe_no_insumo(casa):  # noqa: F811
    antes = _saldos()
    pao = _fazer(casa, PAO, 10)
    production.apply_quality_correction(
        work_order_id=pao.pk, reason="conferido", actor="production:gerente", expected_rev=pao.rev, idempotency_key="c1",
        partition=[
            {"quantity": "8", "quality_grade_ref": "standard"},
            {"quantity": "2", "loss": True, "quality_defect_ref": "misshapen"},
        ],
    )
    pao.refresh_from_db()
    with pytest.raises(ProductionError):
        production.apply_void(
            work_order_id=pao.pk, actor="production:gerente", expected_rev=pao.rev, idempotency_key="v1", reason="engano"
        )

    assert _saiu(antes) == PELA_FICHA
    assert _saldos()[PAO] == D(8)
    assert pao.meta["cost_snapshot"]["total_q"] == CUSTO_DO_LOTE


def test_a_preparacao_e_a_etiqueta_nao_mudam(casa):  # noqa: F811
    """O ticket sai do plano, um nível por vez; o estoque da massa e a abertura do lote não o tocam."""

    def tela():
        hoje = timezone.localdate()
        return (
            [(t.name, t.output_quantity_display, t.sources_display) for t in build_production_weighing(selected_date=hoje).tickets],
            {
                nivel: [(linha.sku, linha.quantity_display)
                        for linha in build_production_mise_en_place(selected_date=hoje, expand=nivel).lines]
                for nivel in (False, True)
            },
        )

    pao = _planejar(casa, PAO, 10)
    plano = tela()
    assert plano == (
        [("Massa Campagne", "3766\xa0g", "10\xa0un. CPG")],
        {
            False: [(MASSA, "3766\xa0g"), (FARINHA, "50\xa0g")],
            True: [
                (AGUA, "104,597\xa0g"), (CEBOLA, "209,193\xa0g"), (FARINHA, "2246,528\xa0g"), (SAL, "41,839\xa0g")
            ],
        },
    ), "um ticket da massa e uma linha de farinha, com a margem da masseira"
    _entrada(MASSA, 1800, "l1", dias=1)
    assert tela() == plano
    with _sem_pin():
        _abrir(pao, 10)
    assert tela() == plano


def test_a_massa_reservada_nao_conta_como_estoque(casa):  # noqa: F811
    quant = _entrada(MASSA, 4000, "l1", dias=1)
    Hold.objects.create(
        sku=MASSA, quant=quant, quantity=D(2200), target_date=timezone.localdate(), status=HoldStatus.CONFIRMED
    )
    antes = _saldos()
    _fazer(casa, PAO, 10)
    assert _saiu(antes) == METADE


def test_falta_de_verdade_diz_farinha_e_continua_pedindo_pin(casa):  # noqa: F811
    Quant.objects.filter(sku=FARINHA).first().moves.create(delta=D(-9000), reason="t", kind=Move.Kind.ADJUST)
    pao = _planejar(casa, PAO, 10)

    with pytest.raises(production.ProductionStockShortError) as ao_abrir:
        _abrir(pao, 10)
    assert [(m.sku, m.needed, m.available) for m in ao_abrir.value.missing] == [(FARINHA, D(2150), D(1000))]
    _abrir(pao, 10, approved_material_shortage=production.production_shortage_snapshot(ao_abrir.value))
    antes = _saldos()

    with pytest.raises(production.ProductionStockShortError) as ao_fechar:
        _fechar(pao, 10)
    assert [(m.sku, m.shortage) for m in ao_fechar.value.missing] == [(FARINHA, D(1150))]
    assert _saiu(antes) == {}, "sem o PIN nada sai"

    _fechar(
        pao, 10, force=True, override_reason="Autorizado", authorized_by="dono",
        approved_shortage=production.production_shortage_snapshot(ao_fechar.value),
    )
    assert _saiu(antes) == {**PELA_FICHA, FARINHA: D(1000)}, "com o PIN sai o que há, e o resto inteiro"
