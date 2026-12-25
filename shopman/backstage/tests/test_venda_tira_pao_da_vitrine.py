"""A venda do croque tira o pão da vitrine, e nunca do plano (DEV-2026-1651).

Finalizar o lote põe o pão direto na vitrine, e a venda do feito na hora não olhava
lá: não baixava nada, ou baixava do plano velho e do de amanhã, e o lote que rendia
menos que o previsto não fechava mais. O lote passa pelos serviços da tela.
"""

# A fixture ``ficha`` vem do teste irmão e entra como parâmetro de cada teste.
# ruff: noqa: F811

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from shopman.craftsman.models import ProductionMode, Recipe, RecipeItem, WorkOrder
from shopman.offerman.models import Product
from shopman.orderman.models import Order, OrderItem
from shopman.stockman import stock
from shopman.stockman.models import Batch, Hold, HoldStatus, Position

from shopman.backstage.models import KDSInstance, KDSTicket, OperatorAlert
from shopman.backstage.tests.test_iniciar_lote_leva_a_reserva import (  # noqa: F401 (fixtures)
    SKU,
    _fechar,
    _hoje,
    _iniciar,
    _planejar,
    _saldos,
    ficha,
)
from shopman.shop.services import made_to_order

pytestmark = pytest.mark.django_db

CROQUE = "CROQUE"
POTE = "MANTEIGA-POTE"
ZERO = Decimal("0")


@pytest.fixture
def croque(ficha):
    """1 croque leva 0,2 do pão que a casa faz em lote."""
    Product.objects.create(sku=CROQUE, name="Croque", base_price_q=3000, is_published=True, is_sellable=True)
    recipe = Recipe.objects.create(
        ref="croque", name="Croque", output_sku=CROQUE, batch_size=Decimal("1"),
        production_mode=ProductionMode.MADE_TO_ORDER,
    )
    RecipeItem.objects.create(recipe=recipe, input_sku=SKU, quantity=Decimal("0.2"), unit="un")
    return recipe


def _entra(qty, place: str, *, sku: str = SKU, day=None, expiry=None):
    batch = ""
    if expiry is not None:
        batch = f"{sku}-{expiry:%d%m}"
        Batch.objects.create(ref=batch, sku=sku, expiry_date=expiry)
    return stock.receive(
        quantity=Decimal(str(qty)), sku=sku, position=Position.objects.get(ref=place),
        target_date=day, batch=batch, reason="entrada do teste",
    )


def _vende(ref: str = "CQ-1") -> Order:
    order = Order.objects.create(
        ref=ref, channel_ref="pdv", session_key=f"S-{ref}", status=Order.Status.ACCEPTED, total_q=3000, data={},
        snapshot={"items": [{"line_id": "1", "sku": CROQUE, "qty": 1}]},
    )
    OrderItem.objects.create(
        order=order, line_id="1", sku=CROQUE, name="Croque", qty=1, unit_price_q=3000, line_total_q=3000,
    )
    made_to_order.consume(order)
    order.refresh_from_db()
    return order


def _avisos() -> list[str]:
    return list(
        OperatorAlert.objects.filter(type="stock_sale_ingredient_short", resolved_at__isnull=True)
        .values_list("message", flat=True)
    )


def _q(value) -> tuple[Decimal, Decimal]:
    return (Decimal(value), ZERO)


# ── De onde sai o pão ────────────────────────────────────────────────


def test_so_na_vitrine_sai_da_vitrine_sem_aviso(croque):
    _entra(10, "vitrine")
    _vende()
    assert _saldos() == {"vitrine": _q("9.8")}
    assert _avisos() == []


def test_so_na_producao_sai_da_producao(croque):
    _entra(10, "producao")
    _vende()
    assert _saldos() == {"producao": _q("9.8")}


def test_nos_dois_a_vitrine_fica_por_ultimo(croque):
    _entra("0.1", "producao")
    _entra(10, "vitrine")
    _vende()
    assert _saldos() == {"vitrine": _q("9.9")}


@pytest.mark.parametrize("dias", [-3, 0, 1])
def test_plano_velho_de_hoje_ou_de_amanha_nunca_paga_a_venda(croque, dias):
    _entra(10, "vitrine")
    _entra(10, "producao", day=_hoje() + timedelta(days=dias))
    _vende()
    assert _saldos() == {"vitrine": _q("9.8"), "planejado": _q("10")}


def test_lote_vencido_na_vitrine_nao_sai(croque):
    vencido = _entra(5, "vitrine", expiry=_hoje() - timedelta(days=1))
    _entra(10, "vitrine", expiry=_hoje())
    _vende()
    assert _saldos() == {"vitrine": _q("14.8")}
    vencido.refresh_from_db()
    assert vencido.quantity == Decimal("5")


# ── O que fica protegido ─────────────────────────────────────────────


def test_o_pote_comprado_exposto_fica_intocado(croque):
    """O motivo do #1062: o que se compra e também se vende não sai da vitrine pela ficha."""
    RecipeItem.objects.create(recipe=croque, input_sku=POTE, quantity=Decimal("1"), unit="un")
    pote = _entra(4, "vitrine", sku=POTE)
    _entra(10, "vitrine")
    _vende()
    pote.refresh_from_db()
    assert pote.quantity == Decimal("4")
    assert _saldos() == {"vitrine": _q("9.8")}
    assert [m for m in _avisos() if POTE in m], "a falta do comprado segue avisada"


def test_o_pao_reservado_da_encomenda_fica_de_pe(croque):
    quant = _entra(2, "vitrine")
    Hold.objects.create(sku=SKU, quant=quant, quantity=Decimal("2"), target_date=_hoje(), status=HoldStatus.CONFIRMED)
    _vende()
    assert _saldos() == {"vitrine": (Decimal("2"), Decimal("2"))}
    assert len(_avisos()) == 1


# ── Cancelamento ─────────────────────────────────────────────────────


def test_cancelar_antes_de_preparar_devolve_ao_mesmo_saldo(croque):
    quant = _entra(10, "vitrine")
    order = _vende()
    quant.refresh_from_db()
    assert quant.quantity == Decimal("9.8")
    station = KDSInstance.objects.create(ref="lanches", name="Lanches", type="prep")
    KDSTicket.objects.create(
        session_key=order.session_key, kds_instance=station, items=[{"sku": CROQUE, "qty": 1, "line_id": "1"}],
    )
    Order.objects.filter(pk=order.pk).update(status=Order.Status.CANCELLED)
    order.refresh_from_db()
    made_to_order.settle_cancellation(order)
    quant.refresh_from_db()
    assert quant.quantity == Decimal("10")


# ── O lote de hoje aberto: a venda não come o plano, e o lote fecha com o que rendeu ──


@pytest.mark.parametrize(("iniciado", "rendeu"), [(10, 9), (6, 6), (None, 9)])
def test_o_lote_que_rendeu_menos_fecha_depois_do_croque(croque, ficha, iniciado, rendeu):
    lote = _planejar(ficha, 10, _hoje())
    if iniciado:
        _iniciar(lote, iniciado)
    antes = _saldos()
    _vende()
    assert _saldos() == antes, "o plano não paga a venda"
    [aviso] = _avisos()
    assert "O lote de Baguete de hoje ainda está aberto: finalize na Produção." in aviso

    _fechar(lote, rendeu, sem_iniciar=not iniciado)

    lote.refresh_from_db()
    assert lote.status == WorkOrder.Status.FINISHED
    assert _saldos()["vitrine"] == _q(rendeu)
    # O gesto do aviso resolve: a venda seguinte tira do pão que entrou.
    _vende("CQ-2")
    assert _saldos()["vitrine"] == _q(Decimal(rendeu) - Decimal("0.2"))


def test_sem_pao_e_sem_lote_o_aviso_pede_o_lote(croque):
    _vende()
    [aviso] = _avisos()
    assert "Registre na Produção o lote de Baguete." in aviso
    assert "—" not in aviso
