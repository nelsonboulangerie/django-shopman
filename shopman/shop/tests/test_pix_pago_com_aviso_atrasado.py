"""O Pix que entrou na cobrança que o pedido espera paga o pedido, mesmo com o aviso atrasado.

O cliente paga aos 14min50 de uma cobrança de 15 minutos, e o aviso da Efí chega aos
15min10. O dinheiro ia para um lançamento à parte, abria alerta crítico e o pedido
seguia "aguardando pagamento" com o Pix já na conta da loja.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone
from shopman.orderman.models import Order
from shopman.payman import PaymentService
from shopman.payman.models import PaymentIntent

from shopman.backstage.models import OperatorAlert
from shopman.shop.models import Channel
from shopman.shop.services.pix_confirmation import confirm_pix

pytestmark = pytest.mark.django_db

TXID = "txid-aviso-atrasado-0001"


def _order(ref: str, *, payment: dict | None = None, status: str = "new") -> Order:
    """Um pedido com a cobrança Pix ``TXID`` vencida há cinco minutos."""
    Channel.objects.get_or_create(ref="web", defaults={"name": "Web"})
    intent = PaymentService.create_intent(ref, 2200, "pix", gateway="efi", gateway_id=TXID, ref=f"INT-{ref}")
    PaymentIntent.objects.filter(pk=intent.pk).update(expires_at=timezone.now() - timedelta(minutes=5))
    return Order.objects.create(
        ref=ref, channel_ref="web", status=status, total_q=2200,
        data={
            "fulfillment_type": "pickup",
            "payment": {"method": "pix", "intent_ref": intent.ref, **(payment or {})},
        },
    )


def _alerts(order: Order) -> list[str]:
    return list(OperatorAlert.objects.filter(order_ref=order.ref).values_list("type", flat=True))


def test_o_aviso_atrasado_paga_o_pedido_sem_alerta():
    order = _order("ORD-ATRASO")

    confirm_pix(txid=TXID, e2e_id="E2E-ATRASO", amount="22.00")

    order.refresh_from_db()
    intent = PaymentService.get("INT-ORD-ATRASO")
    assert intent.status == "captured"
    assert PaymentService.captured_total(intent.ref) == 2200
    assert intent.gateway_data["e2e_id"] == "E2E-ATRASO"
    assert order.data["payment"].get("captured_at")
    assert "pix_on_closed_charge" not in _alerts(order)


def test_o_aviso_repetido_nao_conta_o_dinheiro_duas_vezes():
    order = _order("ORD-REPETE")

    for _ in range(2):
        confirm_pix(txid=TXID, e2e_id="E2E-REPETE", amount="22.00")

    assert sum(PaymentService.captured_total(i.ref) for i in PaymentIntent.objects.filter(order_ref=order.ref)) == 2200


@pytest.mark.parametrize(
    "payment",
    [
        {"intent_ref": "INT-OUTRA-COBRANCA"},
        {"captured_at": "2026-12-28T12:00:00+00:00"},
    ],
)
def test_pix_em_cobranca_que_o_pedido_nao_espera_segue_com_alerta(payment):
    """Pagou o QR velho, ou pagou duas vezes: isso continua pedindo gente."""
    order = _order("ORD-VELHO", payment=payment)

    confirm_pix(txid=TXID, e2e_id="E2E-VELHO", amount="22.00")

    assert PaymentService.get("INT-ORD-VELHO").status == "pending"
    assert "pix_on_closed_charge" in _alerts(order)
