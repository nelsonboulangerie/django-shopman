"""O pão fechado sem massa em estoque baixa os insumos da ficha da massa (DEV-2026-1667).

Dez pães pedem 3.600 g de massa (duas receitas) e 50 g de farinha de bancada. Pela ficha
inteira saem: farinha 2.150 (2.000 da massa, 100 do levain, 50 de bancada), água 100, sal 40
e cebola 250 (200 limpos, aproveitamento de 80%).
"""

from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal as D
from importlib.util import find_spec

import pytest
from django.db.models import Sum
from django.utils import timezone
from shopman.buyman.models import Material, Supplier, SupplierMaterialCost
from shopman.craftsman import craft
from shopman.craftsman.contrib.stockman.handlers import consumable_quants
from shopman.craftsman.models import Recipe, RecipeItem, WorkOrderEvent
from shopman.offerman.models import Product
from shopman.stockman import stock
from shopman.stockman.models import Batch, Position, Quant

from shopman.backstage.services import production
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
        MASSA: _ficha("massa", "Massa Campagne", MASSA, 1800, shelf_life_days=1, itens=[
            (FARINHA, 1000, {}), (LEVAIN, 100, {}), (SAL, 20, {}), (CEBOLA, 100, {"usable_factor": D("0.8")}),
            ("AZEITONA", 90, {"is_optional": True})]),
        PAO: _ficha("pao", "Campagne", PAO, 1, output_unit="un", itens=[(MASSA, 360, {}), (FARINHA, 5, {}), ("GERGELIM", 3, {"is_optional": True})]),
    }


def _entrada(sku, gramas, lote, *, dias):
    """Entrada no depósito, em lote com validade daqui a ``dias``."""
    hoje, ref = timezone.localdate(), f"{sku}-{lote}"
    Batch.objects.create(ref=ref, sku=sku, production_date=hoje, expiry_date=hoje + timedelta(days=dias))
    return stock.receive(quantity=D(gramas), sku=sku, position=Position.objects.get(ref="deposito"), batch=ref, reason="t")


def _saldos():
    saldos = Quant.objects.filter(target_date=None).values_list("sku").annotate(total=Sum("_quantity"))
    return dict(saldos.order_by())


def _saiu(antes):
    depois = _saldos()
    return {sku: qtd - depois.get(sku, D(0)) for sku, qtd in antes.items() if qtd != depois.get(sku, D(0))}


def _planejar(casa, sku, qtd, dias=0):
    return craft.plan(casa[sku], qtd, date=timezone.localdate() + timedelta(days=dias), position_ref="producao")


def _abrir(wo, qtd, **extra):
    fato = {"actor": "p:x", "expected_rev": wo.rev, "idempotency_key": f"a{wo.pk}"}
    production.apply_start(work_order_id=wo.pk, quantity=qtd, **fato, **extra)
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
     ("vencida", PELA_FICHA)],
)
def test_a_massa_registrada_sai_primeiro_e_o_resto_sai_pela_ficha(casa, massa, sai):
    lotes = {"em parte": (1800, 1), "inteira": (6000, 0), "vencida": (5000, -1)}
    if massa in lotes:
        _entrada(MASSA, lotes[massa][0], "l1", dias=lotes[massa][1])
    antes = _saldos()

    pao = _fazer(casa, PAO, 10)

    assert _saiu(antes) == sai, "o opcional (azeitona, gergelim) não sai"
    assert pao.meta["cost_snapshot"]["total_q"] == CUSTO_DO_LOTE, "o custo é o da ficha, saia massa ou farinha"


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


@pytest.mark.parametrize("em_estoque", [False, True])
def test_a_massa_registrada_depois_do_pao_pergunta_so_se_os_insumos_dela_sairam(casa, em_estoque):
    """A marca que o pão grava é a que a pergunta lê (DEV-2026-1674)."""
    if em_estoque:
        _entrada(MASSA, 3600, "l1", dias=1)
    pao = _fazer(casa, PAO, 10)
    agua = pao.items.filter(item_ref=AGUA, kind="consumption").values_list("meta__from_preparos", flat=True)
    assert list(agua) == ([] if em_estoque else [{MASSA: "100.000", LEVAIN: "100.000"}])

    depois, pergunta = _planejar(casa, MASSA, 3600), ""
    try:
        _abrir(depois, 3600)
    except production.ProductionStockShortError as exc:
        pergunta = str(exc)

    assert ("Os insumos de Massa Campagne já saíram com Campagne" in pergunta) is not em_estoque


@pytest.mark.parametrize("vitrine", [False, True])
def test_o_saldo_do_preparo_e_lido_pela_regua_do_consumo(casa, settings, vitrine):
    """O Core consome por ``consumable_quants``; a conta do lote lê os mesmos quants, até hoje."""
    assert find_spec("shopman.shop.services.production_needs"), "a conta do lote ainda não existe"
    from shopman.shop.services.production_needs import _consumable_quants

    settings.CRAFTSMAN = {**settings.CRAFTSMAN, "CONSUME_FROM_SALEABLE_POSITIONS": vitrine}
    for n, dias in enumerate((-1, 0, 3)):
        _entrada(MASSA, 100, f"l{n}", dias=dias)
    na_loja = {"position": Position.objects.get(ref="vitrine"), "reason": "t"}
    stock.receive(quantity=D(50), sku=MASSA, **na_loja)
    for dias in (0, 1):
        Quant.objects.create(sku=MASSA, position=Position.objects.get(ref="producao"), target_date=timezone.localdate() + timedelta(days=dias), _quantity=D(10))

    do_core = {q.pk for q in consumable_quants(MASSA) if q.target_date is None or q.target_date <= timezone.localdate()}
    assert {q.pk for q in _consumable_quants(MASSA)} == do_core
    assert len(do_core) == (4 if vitrine else 3), "valendo hoje: dois lotes e o plano de hoje; a vitrine só se liberada"
