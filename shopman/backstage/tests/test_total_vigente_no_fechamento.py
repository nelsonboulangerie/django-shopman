"""O fechamento e as telas do operador contam a encomenda editada pelo total novo (DEV-2026-1694)."""

from __future__ import annotations

from datetime import datetime, time
from decimal import Decimal

import pytest
from django.utils import timezone
from shopman.orderman.models import Order, OrderItem, Session

from shopman.backstage.models import ConsumptionRole, DayContext, ProductConsumptionTag, Reading
from shopman.backstage.projections.order_queue import _payment_status
from shopman.backstage.services.closing import _payment_method_totals
from shopman.backstage.services.room import room_days
from shopman.shop.services import order_composition

pytestmark = pytest.mark.django_db


def _pedido(*, channel_ref="pdv", status=Order.Status.DISPATCHED, session_key="", **data):
    order = Order.objects.create(ref="ENC-FECHA", channel_ref=channel_ref, status=status, total_q=5000,
                                 session_key=session_key, snapshot={}, data=data)
    OrderItem.objects.create(order=order, line_id="L1", sku="CAFE", name="Café", qty=Decimal("1"),
                             unit_price_q=5000, line_total_q=5000)
    linha = {"line_id": "L1", "sku": "CAFE", "name": "Café", "qty": 1, "unit_price_q": 3600, "line_total_q": 3600, "meta": {}}
    order.data = {**data, "adjustment": order_composition.record(
        order, items=[linha], total_q=3600, source="pos_edit", event_id="e:1")}
    order.save(update_fields=["data"])
    return order


def test_a_cobranca_pendente_do_fechamento_e_a_da_encomenda_editada():
    _pedido(payment={"method": "cash", "collection": "on_delivery"})
    totais = _payment_method_totals(timezone.localdate())
    assert (totais["cod_pending_q"], totais["cod_pending_count"]) == (3600, 1)


def test_o_pedido_do_ifood_alterado_e_pago_aparece_pago():
    order = _pedido(channel_ref="ifood", ifood={"payments": {"prepaid_q": 3600, "pending_q": 0, "methods": []}})
    assert _payment_status(order) == "paid"


def test_o_salao_fatura_a_conta_editada():
    hoje, fuso = timezone.localdate(), timezone.get_current_timezone()
    DayContext.objects.create(date=hoje, opens_at=time(9), closes_at=time(18), open_minutes=540)
    papel = ConsumptionRole.objects.create(ref="aqui", label="Consome aqui", reading=Reading.ANCHOR)
    ProductConsumptionTag.objects.create(sku="CAFE", role=papel)
    Session.objects.create(session_key="s-1", channel_ref="pdv", state="committed", handle_type="pos_tab", handle_ref="1")
    Session.objects.filter(session_key="s-1").update(opened_at=datetime.combine(hoje, time(9), tzinfo=fuso),
                                                     committed_at=datetime.combine(hoje, time(10), tzinfo=fuso))
    _pedido(status=Order.Status.COMPLETED, session_key="s-1")
    assert room_days(hoje, hoje)[hoje].revenue_q == 3600
