"""O pão fechado sem massa em estoque baixa os insumos da ficha da massa (DEV-2026-1667).

Dez pães pedem 3.600 g de massa (duas receitas) e 50 g de farinha de bancada. Pela ficha
inteira saem: farinha 2.150 (2.000 da massa, 100 do levain, 50 de bancada), água 100, sal 40
e cebola 250 (200 limpos, aproveitamento de 80%).
"""

from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal as D

import pytest
from django.contrib.auth import get_user_model
from django.db.models import Sum
from django.utils import timezone
from shopman.buyman.models import Material, Supplier, SupplierMaterialCost
from shopman.craftsman import craft
from shopman.craftsman.models import Recipe, RecipeItem, WorkOrderEvent
from shopman.offerman.models import Product
from shopman.stockman import stock
from shopman.stockman.models import Batch, Position, Quant

from shopman.backstage.models import OperatorAlert
from shopman.backstage.services import production
from shopman.backstage.services.closing import perform_day_closing
from shopman.backstage.services.purchase_count import submit_count
from shopman.shop.handlers.alert_resolution import resolve_alerts_ended_by_fact
from shopman.shop.models import Shop
from shopman.shop.services.production_needs import work_order_needs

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


def _avisos():
    return list(OperatorAlert.objects.filter(type="stock_discrepancy", resolved_at=None).values_list("message", flat=True))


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
        assert {need.sku for need in work_order_needs(pao)} == {MASSA, FARINHA}
        for lote, qtd in ((massa, 3600), (pao, 10)) if massa_primeiro else ((pao, 10), (massa, 3600)):
            _fechar(lote, qtd)
    assert _saiu(antes) == PELA_FICHA


def test_massa_registrada_depois_do_pao_avisa_que_os_insumos_ja_sairam(casa):
    pao = _fazer(casa, PAO, 10)
    assert pao.items.get(item_ref=AGUA, kind="consumption").meta["from_preparos"] == {MASSA: "100.000", LEVAIN: "100.000"}
    mesma = _planejar(casa, MASSA, 3600, dias=1)

    _abrir(mesma, 3600)
    [aviso] = _avisos()
    assert pao.ref in aviso and f"{mesma.ref} é a mesma massa, cancele-o antes de finalizar" in aviso
    production.apply_void(work_order_id=mesma.pk, actor="p:g", expected_rev=mesma.rev, idempotency_key="v1", reason="engano")
    assert _avisos() == [], "cancelado o lote, o aviso perde a causa"


def _contar(gramas):
    submit_count({"counts": [{"materialSku": MASSA, "countedQty": str(gramas), "reason": "contei"}]}, user=None)


def _vencer(lote):
    Batch.objects.filter(notes=f"Produção {lote.ref}").update(expiry_date=timezone.localdate() - timedelta(days=1))


def _corrigir(lote, bons):
    partes = [{"quantity": str(bons), "quality_grade_ref": "standard"}] if bons else []
    partes += [{"quantity": str(1800 - bons), "loss": True, "quality_defect_ref": "misshapen"}]
    fato = {"reason": "c", "actor": "p:g", "expected_rev": lote.rev, "idempotency_key": "c"}
    production.apply_quality_correction(work_order_id=lote.pk, partition=partes, **fato)


def _mudar(lote):
    ref, (de, para) = lote.items.get(kind="output").batch_ref, Position.objects.filter(is_saleable=False).order_by("ref")
    stock.transfer(D(1800), MASSA, de, para, batch=ref)


SO_A_MASSA = {"items": [], "quantities_by_sku": {}, "expired_quantities": {MASSA: "1800"}}
SAIDAS = {  # tudo o que tira, ou não tira, a massa do lote: (o gesto, o aviso se encerra)
    "usada em outro pão": (lambda casa, lote: _fazer(casa, PAO, 5), 1),
    "contada, só resta a outra": (lambda casa, lote: _contar(500), 1),
    "contada a menos": (lambda casa, lote: _contar(1000), 0),
    "vencida na Contagem": (lambda casa, lote: (_vencer(lote), _contar(500)), 1),
    "vencida no Fechamento": (lambda casa, lote: (_vencer(lote), perform_day_closing(user=get_user_model().objects.create_superuser("dono"), **SO_A_MASSA)), 1),
    "virou perda na correção": (lambda casa, lote: _corrigir(lote, 0), 1),
    "corrigida a menos": (lambda casa, lote: _corrigir(lote, 1000), 0),
    "mudou de lugar": (lambda casa, lote: _mudar(lote), 0),
}


@pytest.mark.parametrize("saida", SAIDAS)
def test_o_aviso_se_encerra_quando_a_massa_daquele_lote_acaba(casa, saida):
    _fazer(casa, PAO, 10)
    lote = _fazer(casa, MASSA, 1800)
    [aviso] = _avisos()
    assert lote.ref in aviso and "A mais: AGUA 50 g; CEBOLA 125 g; FARINHA 1050 g; SAL 20 g." in aviso
    _entrada(MASSA, 500, "outra", dias=9)
    assert resolve_alerts_ended_by_fact() == 0, "a massa do lote ainda está em estoque"

    gesto, encerra = SAIDAS[saida]
    gesto(casa, lote)

    assert [resolve_alerts_ended_by_fact() for _vez in range(2)] == [encerra, 0] and len(_avisos()) == 1 - encerra
