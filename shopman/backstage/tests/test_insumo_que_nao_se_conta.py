"""A água do filtro e o levain líquido não faltam e custam zero, por marca no cadastro (DEV-2026-1672).

A casa, os números e os gestos são os de ``test_massa_sai_pela_ficha`` (DEV-2026-1667).
"""

from __future__ import annotations

from decimal import Decimal as D
from importlib import import_module
from importlib.util import find_spec
from types import SimpleNamespace

import pytest
from django.apps import apps
from django.core import signing
from django.db import transaction
from django.utils import timezone
from shopman.buyman.models import Material, Supplier, SupplierMaterialCost
from shopman.craftsman.contrib.formula.service import _material_availability
from shopman.craftsman.exceptions import CraftError
from shopman.craftsman.models import WorkOrder
from shopman.stockman.models import Move, Quant

from shopman.backstage.api.operations import PURCHASE_REQUEST_SALT, _purchase_request_proof
from shopman.backstage.projections.bi_production import _batch_margins
from shopman.backstage.projections.production import _suggestion_material_checks, build_production_mise_en_place
from shopman.backstage.projections.purchase import build_purchase
from shopman.backstage.services import production
from shopman.backstage.tests.test_massa_sai_pela_ficha import (
    AGUA,
    CUSTO_DO_LOTE,
    FARINHA,
    LEVAIN,
    PAO,
    PELA_FICHA,
    _abrir,
    _fazer,
    _ficha,
    _planejar,
    _saiu,
    _saldos,
    casa,  # noqa: F401
)

pytestmark = pytest.mark.django_db


def _sem_saldo_nem_custo(sku):
    SupplierMaterialCost.objects.filter(material__sku=sku).delete()
    Quant.objects.get(sku=sku).moves.create(delta=D(-10000), reason="t", kind=Move.Kind.ADJUST)


def test_agua_marcada_nao_falta_nao_sai_e_custa_zero(casa):  # noqa: F811
    _sem_saldo_nem_custo(AGUA)
    Material.objects.filter(sku=AGUA).update(metadata={"uncounted": True})
    antes = _saldos()

    pao = _fazer(casa, PAO, 10)

    assert _saiu(antes) == {sku: qtd for sku, qtd in PELA_FICHA.items() if sku != AGUA}
    assert pao.meta["cost_snapshot"]["gaps"] == []
    assert pao.meta["cost_snapshot"]["total_q"] == CUSTO_DO_LOTE - 100, "os 100 g de água custam zero"


def test_sem_a_marca_a_falta_de_agua_continua_pedindo_pin(casa):  # noqa: F811
    _sem_saldo_nem_custo(AGUA)
    Material.objects.filter(sku=AGUA).update(metadata={"uncounted": False})
    with pytest.raises(production.ProductionStockShortError) as falta:
        _abrir(_planejar(casa, PAO, 10), 10)
    assert [(m.sku, m.shortage) for m in falta.value.missing] == [(AGUA, D(100))]


def test_com_a_marca_a_solicitacao_ao_compras_leva_so_o_que_a_casa_compra(casa):  # noqa: F811
    for sku in (AGUA, FARINHA):
        _sem_saldo_nem_custo(sku)
    Material.objects.filter(sku=AGUA).update(metadata={"uncounted": True})
    with pytest.raises(production.ProductionStockShortError) as falta:
        _abrir(_planejar(casa, PAO, 10), 10)
    prova = signing.loads(_purchase_request_proof(falta.value, set()), salt=PURCHASE_REQUEST_SALT)
    assert [item["sku"] for item in prova["items"]] == [FARINHA]


def test_build_purchase_diz_qual_insumo_nao_se_conta(casa):  # noqa: F811
    Material.objects.filter(sku=AGUA).update(metadata={"uncounted": True})

    materiais = {material.sku: material for material in build_purchase().materials}

    assert getattr(materiais[AGUA], "uncounted", None) is True
    assert getattr(materiais[FARINHA], "uncounted", None) is False


def _recusa(gesto):
    """O que o gesto diz que falta; vazio quando ele passa."""
    try:
        gesto()
    except (production.ProductionError, CraftError) as exc:
        return str(exc) or type(exc).__name__
    return ""


def _planejado(casa, gramas, **ajuste):  # noqa: F811
    return production.apply_planned(
        recipe_id=casa[LEVAIN].pk, quantity=gramas, target_date_value=timezone.localdate(), position_ref="producao",
        actor="production:x", idempotency_key=f"p{gramas}", **ajuste,
    )


def _ajustar(casa):  # noqa: F811
    assert _recusa(lambda: _planejado(casa, 1000)) == "", "planejar não confere insumo"
    lote = WorkOrder.objects.get()
    return _recusa(lambda: _planejado(casa, 1200, expected_rev=lote.rev, work_order_id=lote.pk))


def _sugestao_do_dia(casa):  # noqa: F811
    sugestao = SimpleNamespace(recipe=casa[LEVAIN], quantity=D(1000))
    return _suggestion_material_checks([sugestao], (casa[LEVAIN],), skip_skus=set())


def _aceitar_a_sugestao(casa):  # noqa: F811
    return _material_availability(recipe=casa[LEVAIN], quantity=D(1000))["shortages"]


def _abertura(casa):  # noqa: F811
    lote = _planejar(casa, LEVAIN, 1000)
    return _recusa(lambda: _abrir(lote, 1000))


def _fechamento(casa):  # noqa: F811
    return production.check_finish_materials(_planejar(casa, LEVAIN, 1000))


def _avulso(casa):  # noqa: F811
    return _recusa(
        lambda: production.apply_quick_finish(
            recipe_id=casa[LEVAIN].pk, quantity="1000", position_id="", actor="production:x", idempotency_key="q1"
        )
    )


def _preparacao(casa):  # noqa: F811
    _planejar(casa, LEVAIN, 1000)
    linhas = build_production_mise_en_place(selected_date=timezone.localdate()).lines
    assert AGUA in [linha.sku for linha in linhas], "a água continua na lista de separar"
    return [linha.sku for linha in linhas if linha.sku == AGUA and (linha.is_short or linha.missing_display)]


def _compras(casa):  # noqa: F811
    return [m.sku for m in build_purchase().materials if m.sku == AGUA and m.suggestedQty > 0]


LEITORES = {
    "ajustar a quantidade": _ajustar,
    "sugestão do dia": _sugestao_do_dia,
    "aceitar a sugestão": _aceitar_a_sugestao,
    "abrir": _abertura,
    "fechar": _fechamento,
    "avulso": _avulso,
    "Preparação": _preparacao,
    "sugestão de compra": _compras,
}


@pytest.mark.parametrize("leitor", LEITORES)
def test_todo_leitor_de_falta_consulta_a_mesma_marca(casa, leitor):  # noqa: F811
    _sem_saldo_nem_custo(AGUA)
    with transaction.atomic():
        assert LEITORES[leitor](casa), "sem a marca, este leitor acusa a falta"
        transaction.set_rollback(True)
    Material.objects.filter(sku=AGUA).update(metadata={"uncounted": True})
    assert not LEITORES[leitor](casa), "com a marca, a água não falta aqui"


#: O que alimenta a sugestão além do consumo (``_material_projection``); o consumo é o leitor "sugestão de compra".
ALIMENTA_A_COMPRA = {
    "estoque mínimo": {"min_stock": "500"},
    "solicitação aberta": {"internal_requests": [{"status": "open", "quantity": "500", "unit": "g"}]},
    "solicitação já pedida": {"internal_requests": [{"status": "ordered", "quantity": "500", "unit": "g"}]},
}


@pytest.mark.parametrize("entrada", ALIMENTA_A_COMPRA)
def test_nada_do_que_alimenta_a_sugestao_de_compra_passa_da_marca(casa, entrada):  # noqa: F811
    for marca, sugestao in ((False, 500), (True, 0)):
        perfil = {"purchase": ALIMENTA_A_COMPRA[entrada], "uncounted": marca}
        Material.objects.update_or_create(sku="GAS", defaults={"name": "Gás", "unit": "g", "metadata": perfil})
        assert [m.suggestedQty for m in build_purchase().materials if m.sku == "GAS"] == [sugestao]


@pytest.mark.parametrize("pela_massa", [False, True], ids=["direto na ficha", "pela ficha do preparo"])
def test_fornada_so_de_insumo_que_nao_se_conta_custa_zero(casa, pela_massa):  # noqa: F811
    _sem_saldo_nem_custo(AGUA)
    Material.objects.filter(sku=AGUA).update(metadata={"uncounted": True})
    casa["GELO"] = _ficha("gelo", "Gelo", "GELO", 100, [(AGUA, 100, {})])
    casa["RASPADINHA"] = _ficha("raspadinha", "Raspadinha", "RASPADINHA", 100, [("GELO", 100, {})])

    lote = _fazer(casa, "RASPADINHA" if pela_massa else "GELO", 100)

    assert (lote.meta["cost_snapshot"]["gaps"], lote.meta["cost_snapshot"]["total_q"]) == ([], 0)
    margem = next(m for m in _batch_margins(timezone.localdate(), timezone.localdate()) if m.ref == lote.ref)
    assert (margem.cost_status, margem.total_q) == ("complete", 0), "o B.I. lê o mesmo custo"


def test_a_migracao_marca_os_dois_e_respeita_o_que_a_casa_compra(casa):  # noqa: F811
    Material.objects.bulk_create(
        Material(sku=sku, name=sku, unit="g", metadata={"diet": "vegan"}) for sku in ("AGUA-FILTRADA", "LEVAIN-LIQUIDO")
    )
    SupplierMaterialCost.objects.create(
        material=Material.objects.get(sku="LEVAIN-LIQUIDO"), supplier=Supplier.objects.first(), cost_q=500
    )
    com_alternativo = Material.objects.get(sku="AGUA-FILTRADA")
    nome = "shopman.shop.migrations.0160_agua_e_levain_liquido_nao_se_contam"
    assert find_spec(nome), "o dado da loja ainda não tem a marca"
    migracao = import_module(nome)
    for _vez in range(2):
        migracao.forwards(apps, None)
    marcas = dict(Material.objects.values_list("sku", "metadata"))
    assert marcas["AGUA-FILTRADA"] == {"diet": "vegan", "uncounted": True}
    assert marcas["LEVAIN-LIQUIDO"] == {"diet": "vegan"}, "tem custo no Compras: fica como está"
    assert marcas[AGUA] == {}

    com_alternativo.metadata = {"alt_suppliers": ["forn"]}
    com_alternativo.save()
    migracao.forwards(apps, None)
    com_alternativo.refresh_from_db()
    assert com_alternativo.metadata == {"alt_suppliers": ["forn"]}, "tem fornecedor alternativo: fica como está"
