"""O cliente cancela depois que o Pix entrou e antes de o pedido saber: o pedido cancelado não vira pago.

O dinheiro já voltava. O que sobrava era o resto do ``on_paid`` sobre o pedido cancelado: ticket na
cozinha, "pagamento confirmado" ao cliente e, onde o preparo começa sozinho, um erro.
"""

from __future__ import annotations

import pytest
from django.core.cache import cache
from django.db import transaction
from shopman.orderman.models import Directive, Order
from shopman.payman import PaymentService

from shopman.backstage.models import KDSInstance, KDSTicket, OperatorAlert
from shopman.shop.models import Channel
from shopman.shop.services import customer_orders, pix_confirmation

pytestmark = pytest.mark.django_db(transaction=True)


def _awaiting_pix(*, status: str, prep_start: str) -> Order:
    Channel.objects.create(ref="web-pix", name="Loja", config={
        "confirmation": {"mode": "auto_confirm", "timeout_minutes": 5},
        "payment": {"method": ["pix"], "timing": "post_commit", "timeout_minutes": 10},
        "fulfillment": {"prep_start": prep_start},
    })
    cache.clear()
    KDSInstance.objects.create(ref="separacao", name="Separação", type="picking")
    intent = PaymentService.create_intent("PIX-MEIO", 5000, "pix", gateway="mock", gateway_id="tx-meio")
    order = Order.objects.create(
        ref="PIX-MEIO", channel_ref="web-pix", session_key="SESS-MEIO", status=status, total_q=5000,
        data={"fulfillment_type": "pickup", "payment": {"method": "pix", "intent_ref": intent.ref}},
    )
    order.items.create(line_id="L1", sku="PAO", name="Pão", qty=2, unit_price_q=2500, line_total_q=5000)
    return order


def _pix_arrives() -> None:
    pix_confirmation.confirm_pix(txid="tx-meio", e2e_id="e2e-meio", amount="50.00")


def _notices() -> set[str]:
    return {row.payload.get("template") for row in Directive.objects.filter(topic="notification.send")}


@pytest.mark.parametrize(("status", "prep_start"), [("new", "operator"), ("accepted", "operator"), ("accepted", "auto")],
                         ids=["novo", "aceito", "aceito, preparo começa sozinho"])
def test_o_pedido_cancelado_entre_o_pix_e_o_aviso_nao_segue_como_pago(monkeypatch, status, prep_start):
    order = _awaiting_pix(status=status, prep_start=prep_start)
    claim = pix_confirmation._claim_paid_dispatch

    def cancelled_in_between(late):
        with transaction.atomic():
            assert customer_orders.cancel(Order.objects.get(pk=order.pk))
        return claim(late)

    monkeypatch.setattr(pix_confirmation, "_claim_paid_dispatch", cancelled_in_between)
    _pix_arrives()

    order.refresh_from_db()
    intent = order.data["payment"]["intent_ref"]
    assert order.status == "cancelled"
    assert (PaymentService.captured_total(intent), PaymentService.refunded_total(intent)) == (5000, 5000)
    assert not KDSTicket.objects.exists()
    assert "payment_confirmed" not in _notices()
    alerts = set(OperatorAlert.objects.filter(order_ref=order.ref).values_list("type", flat=True))
    assert not alerts & {"payment_awaiting_confirmation", "stock_fulfill_failed"}


@pytest.mark.parametrize(("prep_start", "status"), [("operator", "accepted"), ("auto", "preparing")])
def test_sem_cancelamento_o_mesmo_pix_manda_o_pedido_para_a_cozinha(prep_start, status):
    """O controle: a estação recebe o pedido e o cliente é avisado, então a ausência acima prova alguma coisa."""
    order = _awaiting_pix(status="accepted", prep_start=prep_start)
    _pix_arrives()
    order.refresh_from_db()
    assert order.status == status
    assert KDSTicket.objects.filter(session_key="SESS-MEIO", status="pending").count() == 1
    assert "payment_confirmed" in _notices()
