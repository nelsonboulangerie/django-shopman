"""O aviso da baixa que falhou pede o gesto que existe para o item (#5409, DEV-2026-1364).

A contagem só existe para o que se compra (aba Contagem do Compras). O que é feito aqui em lote e
saiu de um lote sem registro se registra na Produção, e esse lote completa a baixa. O feito na hora
não tem lote a baixar: a reserva de demanda dele não é divergência (ADR-040).
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.utils import timezone
from shopman.craftsman.models import ProductionMode, Recipe
from shopman.offerman.models import Product
from shopman.orderman.models import Order
from shopman.stockman import HoldStatus, Move, PositionKind
from shopman.stockman.models import Hold, Position
from shopman.stockman.services.holds import QUALITY_GRADE_POLICY_VERSION, QUALITY_GRADE_POLICY_VERSION_METADATA_KEY
from shopman.stockman.services.movements import StockMovements
from shopman.stockman.services.planning import StockPlanning

from shopman.backstage.models import OperatorAlert
from shopman.shop.handlers.alert_resolution import resolve_alerts_ended_by_fact
from shopman.shop.services import stock as stock_service
from shopman.shop.services.observability import create_operator_alert

pytestmark = pytest.mark.django_db


def _croque(mode: str) -> Product:
    product = Product.objects.create(sku="CQMO", name="Croque Monsieur", unit="un", base_price_q=2400)
    Recipe.objects.create(
        ref="croque-monsieur", name="Croque Monsieur", output_sku="CQMO", batch_size=Decimal("1"),
        production_mode=mode, is_active=True,
    )
    return product


def _sold_without_lot(ref: str, sku: str = "CQMO") -> tuple[Order, Hold]:
    """O balcão vendeu o item sem lote no sistema: a reserva é de demanda (sem saldo)."""
    hold = Hold.objects.create(
        sku=sku, quantity=Decimal("1"), status=HoldStatus.CONFIRMED, target_date=timezone.localdate(),
        metadata={"reference": f"order:{ref}", QUALITY_GRADE_POLICY_VERSION_METADATA_KEY: QUALITY_GRADE_POLICY_VERSION},
    )
    order = Order.objects.create(
        ref=ref, channel_ref="pdv", status="completed", total_q=2400,
        data={"hold_ids": [{"hold_id": hold.hold_id, "sku": sku, "qty": 1}]},
    )
    return order, hold


def _closed_by(alert):
    alert.refresh_from_db()
    return alert.resolved_by if alert.resolved_at else None


def test_item_feito_aqui_em_lote_sem_cadastro_de_compra_pede_o_lote_na_producao(django_capture_on_commit_callbacks):
    product = _croque(ProductionMode.BATCH)
    order, hold = _sold_without_lot("PDV-LOTE-1")

    stock_service.fulfill(order)

    alert = OperatorAlert.objects.get(type="stock_fulfill_failed", order_ref=order.ref)
    assert "Registre esse lote na Produção." in alert.message, alert.message
    assert "Conte" not in alert.message, "o CQMO não tem cadastro de compra: não há onde contá-lo"

    # A Produção registra o lote do dia: a reserva ganha o lote e a baixa sai.
    hoje = timezone.localdate()
    cozinha = Position.objects.create(ref="cozinha", name="Cozinha", kind=PositionKind.PHYSICAL, is_saleable=False)
    vitrine = Position.objects.create(ref="vitrine", name="Vitrine", kind=PositionKind.PHYSICAL, is_saleable=True)
    StockMovements.receive(quantity=Decimal("6"), sku="CQMO", position=cozinha, target_date=hoje, reason="lote do dia")
    with django_capture_on_commit_callbacks(execute=True):
        StockPlanning.realize(product, hoje, Decimal("6"), vitrine, from_position=cozinha)

    hold.refresh_from_db()
    assert hold.status == HoldStatus.FULFILLED, "o lote registrado completa a baixa do que já saiu"
    assert hold.quant.quantity == Decimal("5"), "a vitrine tem o lote menos o que saiu"
    assert resolve_alerts_ended_by_fact() == 1
    assert _closed_by(alert) == "sistema: baixa feita depois do aviso"


def test_item_feito_na_hora_sem_lote_nao_e_divergencia():
    _croque(ProductionMode.MADE_TO_ORDER)
    order, _hold = _sold_without_lot("PDV-NA-HORA-1")

    stock_service.fulfill(order)

    assert not OperatorAlert.objects.filter(type="stock_fulfill_failed").exists(), (
        "o feito na hora não tem lote a baixar: não há prateleira a contar"
    )

    # O aviso que nasceu antes (alpha, out-nov) fecha pelo mesmo fato.
    velho, _ = _sold_without_lot("PDV-NA-HORA-2")
    create_operator_alert(
        type="stock_fulfill_failed", severity="critical", order_ref=velho.ref,
        message=(
            f"A baixa de estoque do pedido {velho.ref} não saiu (1 item(ns): CQMO). O estoque do sistema ficou "
            f"acima do que há na prateleira. {stock_service.FULFILL_COUNT_ASK}"
        ),
        dedupe_key=f"stock_fulfill_failed:{velho.ref}",
    )
    alert = OperatorAlert.objects.get(type="stock_fulfill_failed", order_ref=velho.ref)
    assert resolve_alerts_ended_by_fact() == 1
    assert _closed_by(alert) == "sistema: item feito na hora, sem lote a baixar"


def test_lote_registrado_depois_sem_ganhar_a_reserva_tambem_fecha_o_aviso():
    _croque(ProductionMode.BATCH)
    order, _hold = _sold_without_lot("PDV-LOTE-2")
    stock_service.fulfill(order)
    alert = OperatorAlert.objects.get(type="stock_fulfill_failed", order_ref=order.ref)
    assert resolve_alerts_ended_by_fact() == 0, "nada foi registrado ainda"

    vitrine = Position.objects.create(ref="vitrine", name="Vitrine", kind=PositionKind.PHYSICAL, is_saleable=True)
    StockMovements.receive(quantity=Decimal("4"), sku="CQMO", position=vitrine, reason="lote", kind=Move.Kind.MAKE)

    assert resolve_alerts_ended_by_fact() == 1
    assert _closed_by(alert) == "sistema: lote registrado na Produção depois do aviso"


def test_item_que_nao_se_compra_nem_se_produz_pede_o_cadastro_de_compra_antes_da_contagem():
    Product.objects.create(sku="SEM-CADASTRO", name="Sem cadastro", unit="un", base_price_q=1000)
    order, _hold = _sold_without_lot("PDV-SEM-CADASTRO", sku="SEM-CADASTRO")

    stock_service.fulfill(order)

    message = OperatorAlert.objects.get(type="stock_fulfill_failed", order_ref=order.ref).message
    assert 'Ligue "Permitir compra" no Catálogo. Conte esses itens na Contagem do Compras.' in message, message
    assert "ajuste no Estoque" not in message, "sem cadastro de compra a Contagem do Compras não o lista"


def test_feito_na_hora_com_saldo_menor_que_a_baixa_segue_avisando():
    _croque(ProductionMode.MADE_TO_ORDER)
    vitrine = Position.objects.create(ref="vitrine", name="Vitrine", kind=PositionKind.PHYSICAL, is_saleable=True)
    quant = StockMovements.receive(quantity=Decimal("1"), sku="CQMO", position=vitrine, reason="saldo antes da venda")
    hold = Hold.objects.create(
        sku="CQMO", quant=quant, quantity=Decimal("1"), status=HoldStatus.CONFIRMED, target_date=timezone.localdate(),
        metadata={QUALITY_GRADE_POLICY_VERSION_METADATA_KEY: QUALITY_GRADE_POLICY_VERSION},
    )
    order = Order.objects.create(
        ref="PDV-NA-HORA-3", channel_ref="pdv", status="completed", total_q=4800,
        data={"hold_ids": [{"hold_id": hold.hold_id, "sku": "CQMO", "qty": 2}]},
    )

    stock_service.fulfill(order)

    assert OperatorAlert.objects.filter(type="stock_fulfill_failed", order_ref=order.ref).exists(), (
        "só a reserva de demanda do feito na hora não tem lote; saldo menor que a baixa é divergência"
    )
