"""O pão fechado sem massa em estoque baixa os insumos da ficha da massa (DEV-2026-1667).

A massa registrada sai primeiro; só o que falta dela vira farinha, água e sal, em cadeia.
"Pediu PIN" é a recusa por falta, no caminho da tela.

Dez pães pedem 3.600 g de massa (duas receitas) e 50 g de farinha de bancada. Pela ficha
inteira saem: farinha 2.150 (2.000 da massa, 100 do levain, 50 de bancada), água 100, sal 40
e cebola 250 (200 limpos, aproveitamento de 80%).
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal as D

import pytest
from django.utils import timezone
from shopman.buyman.models import Material, Supplier, SupplierMaterialCost
from shopman.craftsman import craft
from shopman.craftsman.models import Recipe, RecipeItem, WorkOrderEvent
from shopman.offerman.models import Product
from shopman.stockman import stock
from shopman.stockman.models import Batch, Hold, HoldStatus, Move, Position, Quant

from shopman.backstage.models import OperatorAlert
from shopman.backstage.services import production
from shopman.shop.handlers.alert_resolution import resolve_alerts_ended_by_fact
from shopman.shop.models import Shop

pytestmark = pytest.mark.django_db

FARINHA, AGUA, SAL, CEBOLA = "FARINHA", "AGUA", "SAL", "CEBOLA"
LEVAIN, MASSA, PAO = "LEVAIN", "MASSA-CAMPAGNE", "CPG"
PELA_FICHA = {FARINHA: D(2150), AGUA: D(100), SAL: D(40), CEBOLA: D(250)}
METADE = {MASSA: D(1800), FARINHA: D(1100), AGUA: D(50), SAL: D(20), CEBOLA: D(125)}
CUSTO_DO_LOTE = 2540  # um centavo por grama de tudo o que sai pela ficha


def _ficha(ref, nome, sku, rende, itens, **meta):
    recipe = Recipe.objects.create(ref=ref, name=nome, output_sku=sku, batch_size=D(rende), meta={"output_unit": "g", **meta})
    for n, (insumo, gramas, extra) in enumerate(itens):
        RecipeItem.objects.create(recipe=recipe, input_sku=insumo, quantity=D(gramas), unit="g", sort_order=n, **extra)
    return recipe


@pytest.fixture
def casa(db):
    Shop.objects.create(name="Casa")
    Position.objects.create(ref="vitrine", name="Vitrine", is_saleable=True)
    Position.objects.create(ref="producao", name="Produção", is_default=True)
    Position.objects.create(ref="deposito", name="Depósito")
    fornecedor = Supplier.objects.create(ref="forn", name="Fornecedor")
    for sku in (FARINHA, AGUA, SAL, CEBOLA, "AZEITONA", "GERGELIM"):
        material = Material.objects.create(sku=sku, name=sku.title(), unit="g")
        SupplierMaterialCost.objects.create(material=material, supplier=fornecedor, cost_q=1000, is_preferred=True)
        _entrada(sku, 10000, "novo", dias=30)
    Product.objects.create(sku=PAO, name="Campagne", unit="un", base_price_q=2500, shelf_life_days=1)
    return {
        LEVAIN: _ficha("levain", "Levain", LEVAIN, 1000, [(FARINHA, 500, {}), (AGUA, 500, {})], shelf_life_days=1),
        MASSA: _ficha(
            "massa", "Massa Campagne", MASSA, 1800,
            [(FARINHA, 1000, {}), (LEVAIN, 100, {}), (SAL, 20, {}), (CEBOLA, 100, {"usable_factor": D("0.8")}),
             ("AZEITONA", 90, {"is_optional": True})],
            shelf_life_days=1,
        ),
        PAO: _ficha("pao", "Campagne", PAO, 1, output_unit="un", itens=[(MASSA, 360, {}), (FARINHA, 5, {}), ("GERGELIM", 3, {"is_optional": True})]),
    }


def _entrada(sku, gramas, lote, *, dias):
    """Entrada no depósito, em lote com validade daqui a ``dias``."""
    hoje, ref = timezone.localdate(), f"{sku}-{lote}"
    Batch.objects.create(ref=ref, sku=sku, production_date=hoje, expiry_date=hoje + timedelta(days=dias))
    return stock.receive(quantity=D(gramas), sku=sku, position=Position.objects.get(ref="deposito"), batch=ref, reason="t")


def _saldos():
    saldos: dict[str, D] = {}
    for quant in Quant.objects.filter(target_date__isnull=True):
        saldos[quant.sku] = saldos.get(quant.sku, D(0)) + quant.quantity
    return saldos


def _saiu(antes):
    depois = _saldos()
    return {sku: qtd - depois.get(sku, D(0)) for sku, qtd in antes.items() if qtd != depois.get(sku, D(0))}


def _planejar(casa, sku, qtd, dias=0):
    return craft.plan(casa[sku], qtd, date=timezone.localdate() + timedelta(days=dias), position_ref="producao")


def _abrir(wo, qtd, **extra):
    production.apply_start(
        work_order_id=wo.pk, quantity=qtd, actor="production:x", expected_rev=wo.rev, idempotency_key=f"a{wo.pk}", **extra
    )
    wo.refresh_from_db()


def _fechar(wo, qtd, *, rev=None, **extra):
    production.apply_finish(
        work_order_id=wo.pk, quantity=str(qtd), actor="production:x", expected_rev=wo.rev if rev is None else rev,
        idempotency_key=f"f{wo.pk}", partition=[{"quantity": str(qtd), "quality_grade_ref": "standard"}], **extra,
    )
    wo.refresh_from_db()


@contextmanager
def _sem_pin():
    try:
        yield
    except production.ProductionStockShortError as exc:
        raise AssertionError(f"pediu PIN: {exc}") from exc


def _fazer(casa, sku, qtd):
    wo = _planejar(casa, sku, qtd)
    with _sem_pin():
        _abrir(wo, qtd)
        _fechar(wo, qtd)
        _fechar(wo, qtd, rev=wo.rev - 1)  # repetir não tira de novo
    assert not WorkOrderEvent.objects.filter(work_order=wo, kind="shortage_overridden").exists()
    return wo


@pytest.mark.parametrize(
    ("massa", "sai"),
    [("nenhuma", PELA_FICHA), ("em parte", METADE), ("inteira", {MASSA: D(3600), FARINHA: D(50)}),
     ("vencida", PELA_FICHA), ("reservada", METADE)],
)
def test_a_massa_registrada_sai_primeiro_e_o_resto_sai_pela_ficha(casa, massa, sai):
    lotes = {"em parte": (1800, 1), "inteira": (6000, 0), "vencida": (5000, -1), "reservada": (4000, 1)}
    if massa in lotes:
        quant = _entrada(MASSA, lotes[massa][0], "l1", dias=lotes[massa][1])
    if massa == "reservada":
        hoje = timezone.localdate()
        Hold.objects.create(sku=MASSA, quant=quant, quantity=D(2200), target_date=hoje, status=HoldStatus.CONFIRMED)
    antes = _saldos()

    pao = _fazer(casa, PAO, 10)

    assert _saiu(antes) == sai, "o opcional (azeitona, gergelim) não sai"
    assert pao.meta["cost_snapshot"]["total_q"] == CUSTO_DO_LOTE, "o custo é o da ficha, saia massa ou farinha"


def test_falta_de_verdade_diz_farinha_e_continua_pedindo_pin(casa):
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


@pytest.mark.parametrize("massa_primeiro", [True, False])
def test_com_o_lote_da_massa_em_aberto_a_farinha_sai_uma_vez_so(casa, massa_primeiro):
    antes = _saldos()
    massa, pao = _planejar(casa, MASSA, 3600), _planejar(casa, PAO, 10)
    with _sem_pin():
        _abrir(massa, 3600)
        _abrir(pao, 10)
        for lote, qtd in ((massa, 3600), (pao, 10)) if massa_primeiro else ((pao, 10), (massa, 3600)):
            _fechar(lote, qtd)
    assert _saiu(antes) == PELA_FICHA


def test_massa_registrada_depois_do_pao_avisa_que_os_insumos_ja_sairam(casa):
    def avisos():
        return list(OperatorAlert.objects.filter(type="stock_discrepancy", resolved_at=None).values_list("message", flat=True))

    pao = _fazer(casa, PAO, 10)
    assert pao.items.get(item_ref=AGUA, kind="consumption").meta["from_preparos"] == {MASSA: "100.000", LEVAIN: "100.000"}
    mesma, outra = _planejar(casa, MASSA, 3600, dias=1), _planejar(casa, MASSA, 1800)

    _abrir(mesma, 3600)
    [aviso] = avisos()
    assert pao.ref in aviso and f"{mesma.ref} é a mesma massa, cancele-o antes de finalizar" in aviso
    production.apply_void(work_order_id=mesma.pk, actor="p:g", expected_rev=mesma.rev, idempotency_key="v1", reason="engano")
    assert avisos() == [], "cancelado o lote, o aviso perde a causa"

    _abrir(outra, 1800)
    rev = outra.rev
    for _vez in range(2):
        _fechar(outra, 1800, rev=rev)
    [aviso] = avisos()
    assert f"{outra.ref} tirou os insumos outra vez" in aviso and "conte os insumos" in aviso
    for quant in Quant.objects.filter(sku__in=[*PELA_FICHA, MASSA], target_date=None, _quantity__gt=0):
        assert resolve_alerts_ended_by_fact() == 0, "falta contar"
        stock.adjust(quant, quant.quantity - 1, reason="contagem")
    assert resolve_alerts_ended_by_fact() == 1 and avisos() == []
