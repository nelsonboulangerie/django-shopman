"""A nota retida por pagamento abaixo do total: a tela diz a verdade e o gesto do aviso existe.

O aviso mandava tocar em Reprocessar NFC-e. Nada estava na fila, o pedido dizia "em
emissão" e o botão não aparecia, porque o estado só lia a emissão que chegou a ser tentada.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from django.test import override_settings
from shopman.orderman.models import Directive, Order, OrderItem

from shopman.backstage.models import OperatorAlert
from shopman.shop.directives import FISCAL_EMIT_NFCE
from shopman.shop.services import fiscal

pytestmark = pytest.mark.django_db

ALWAYS = override_settings(SHOPMAN_FISCAL_EMISSION_RESOLVER="shopman.shop.fiscal_resolvers.always")


@pytest.fixture(autouse=True)
def _backend_present():
    with patch("shopman.shop.services.fiscal.fiscal_pool.get_backend", return_value=object()):
        yield


def _withheld(ref: str, status: str = "completed") -> Order:
    order = Order.objects.create(
        ref=ref, channel_ref="pdv", status=status, total_q=1000,
        data={"origin_channel": "pos", "fulfillment_type": "pickup", "payment": {"method": "cash", "amount_q": 700}},
    )
    OrderItem.objects.create(order=order, line_id="1", sku="PAO-1", name="Pão", qty=1, unit_price_q=1000, line_total_q=1000)
    fiscal.emit(order)
    assert OperatorAlert.objects.filter(type="fiscal_payment_mismatch", order_ref=ref, resolved_at=None).exists()
    assert not Directive.objects.filter(topic=FISCAL_EMIT_NFCE).exists()
    return order


@ALWAYS
def test_o_pedido_diz_que_a_nota_nao_saiu_e_oferece_reprocessar():
    from shopman.backstage.projections import order_queue
    from shopman.backstage.projections.pos import build_pos_recent_sales

    order = _withheld("RET-1")

    assert fiscal.fiscal_state(order) == "failed"
    assert order_queue._fiscal_status(order)[:2] == ("failed", "NFC-e não autorizada")
    # O quadro lê em lote: a mesma resposta, sem perguntar pedido a pedido.
    evidence = order_queue._fiscal_states_for([order])
    assert order.ref in evidence.failed_alert_refs
    sale = next(row for row in build_pos_recent_sales()["sales"] if row["order_ref"] == order.ref)
    assert sale["can_requeue_fiscal"] is True


@ALWAYS
def test_a_pendencia_do_pedido_diz_o_que_segura_a_nota():
    from shopman.backstage.projections.order_pending import _fiscal_pending

    pending = _fiscal_pending(_withheld("RET-2"), "failed", {})

    assert "R$ 7,00" in pending.reason and "R$ 10,00" in pending.reason


@ALWAYS
def test_reprocessar_diz_o_motivo_e_emite_quando_o_pagamento_fecha():
    from shopman.backstage.services.exceptions import OrderError
    from shopman.backstage.services.orders import requeue_fiscal_emission

    order = _withheld("RET-3")
    refusal = ""
    try:
        requeue_fiscal_emission(order, actor="gerente")
    except OrderError as exc:
        refusal = str(exc)
    assert "R$ 7,00" in refusal and "R$ 10,00" in refusal

    order.refresh_from_db()
    order.data["payment"]["amount_q"] = 1000
    order.save(update_fields=["data"])
    requeue_fiscal_emission(order, actor="gerente")

    assert Directive.objects.filter(topic=FISCAL_EMIT_NFCE, status="queued").count() == 1
    assert not OperatorAlert.objects.filter(type="fiscal_payment_mismatch", resolved_at=None).exists()
    assert fiscal.fiscal_state(order) == "queued"


@ALWAYS
def test_cancelado_com_a_nota_retida_nao_oferece_reprocessar():
    """Nada foi tentado e a nota não vai sair: o cancelado segue dizendo isso."""
    order = _withheld("RET-4")
    order.status = "cancelled"

    assert fiscal.fiscal_state(order) == "not_issued"
