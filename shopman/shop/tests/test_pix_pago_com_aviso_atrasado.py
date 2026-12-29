"""O Pix que entrou na cobrança que o pedido espera paga o pedido, mesmo com o aviso atrasado.

O cliente paga aos 14min50 de uma cobrança de 15 minutos, e o aviso da Efí chega aos
15min10. O dinheiro ia para um lançamento à parte, abria alerta crítico e o pedido
seguia "aguardando pagamento" com o Pix já na conta da loja.
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

import pytest
from django.utils import timezone
from shopman.orderman.models import Order
from shopman.payman import PaymentService
from shopman.payman.models import PaymentIntent

from shopman.backstage.models import OperatorAlert
from shopman.shop.adapters import payment_mock
from shopman.shop.models import Channel
from shopman.shop.services.pix_confirmation import confirm_pix

pytestmark = pytest.mark.django_db

TXID = "txid-aviso-atrasado-0001"

#: O pedido neste estado, ainda sem pagamento, espera a cobrança dele? Todo estado do
#: Orderman tem resposta aqui: estado novo reprova até alguém decidir.
AWAITS_WHEN_UNPAID = {
    "new": True,
    "accepted": True,
    "preparing": True,
    "ready": True,
    "dispatched": True,
    "delivered": True,
    "completed": False,
    "cancelled": False,
    "returned": False,
}


def _order(status: str = "new", paid: str = "", **payment) -> Order:
    """Um pedido com a cobrança Pix ``TXID`` vencida há cinco minutos.

    ``paid``: ``"marked"`` é o pedido que já disse estar pago; ``"cash"``, o que já
    recebeu em dinheiro no Payman e não ganhou a marca.
    """
    Channel.objects.get_or_create(ref="web", defaults={"name": "Web"})
    intent = PaymentService.create_intent("ORD-1", 2200, "pix", gateway="efi", gateway_id=TXID, ref="INT-1")
    PaymentIntent.objects.filter(pk=intent.pk).update(expires_at=timezone.now() - timedelta(minutes=5))
    payment = {"method": "pix", "intent_ref": intent.ref, **payment}
    if paid == "marked":
        payment["captured_at"] = "2026-12-28T12:00:00+00:00"
    elif paid == "cash":
        cash = PaymentService.settle("ORD-1", 2200, "cash", idempotency_key="t:cash", gateway_data={})
        payment["tenders"] = [{"method": "cash", "amount_q": 2200, "status": "received", "intent_ref": cash.ref}]
    return Order.objects.create(
        ref="ORD-1", channel_ref="web", status=status, total_q=2200,
        data={"fulfillment_type": "pickup", "payment": payment},
    )


def _late_pix(order: Order, *, times: int = 1) -> tuple[str, int, set[str]]:
    """Chega o aviso: o estado da cobrança, quanto Pix ficou no livro e os alertas."""
    with patch("shopman.shop.adapters.payment_efi.refund", side_effect=payment_mock.refund):
        for _ in range(times):
            confirm_pix(txid=TXID, e2e_id="E2E-ATRASO", amount="22.00")
    pix = PaymentIntent.objects.filter(order_ref=order.ref, method="pix")
    alerts = set(OperatorAlert.objects.filter(order_ref=order.ref).values_list("type", flat=True))
    return PaymentService.get("INT-1").status, sum(PaymentService.captured_total(i.ref) for i in pix), alerts


def _check(status: str, paid: str) -> None:
    awaits = AWAITS_WHEN_UNPAID[status] and not paid

    charge, booked_q, alerts = _late_pix(_order(status, paid))

    assert charge == ("captured" if awaits else "pending")
    assert booked_q == 2200  # o dinheiro que entrou está no livro nos dois casos, uma vez só
    expected = set() if awaits else {"payment_after_cancel" if status == "cancelled" else "pix_on_closed_charge"}
    assert alerts & {"pix_on_closed_charge", "payment_after_cancel"} == expected


def test_a_tabela_responde_por_todos_os_estados_do_pedido():
    assert set(AWAITS_WHEN_UNPAID) == set(Order.Status.values)


@pytest.mark.parametrize("paid", ["", "marked", "cash"])
@pytest.mark.parametrize("status", list(AWAITS_WHEN_UNPAID))
def test_o_pix_atrasado_so_paga_o_pedido_que_ainda_o_espera(status, paid):
    _check(status, paid)


def test_pix_atrasado_em_pedido_devolvido_nao_captura_a_cobranca():
    """O achado da revisão do #6306."""
    _check("returned", "")


def test_o_aviso_atrasado_marca_o_pedido_como_pago_e_repetido_nao_dobra():
    order = _order()

    assert _late_pix(order, times=2)[:2] == ("captured", 2200)

    order.refresh_from_db()
    assert order.data["payment"].get("captured_at")
    assert PaymentService.get("INT-1").gateway_data["e2e_id"] == "E2E-ATRASO"


def test_pix_na_cobranca_velha_de_um_pedido_que_espera_outra_segue_com_alerta():
    charge, booked_q, alerts = _late_pix(_order(intent_ref="INT-OUTRA-COBRANCA"))

    assert (charge, booked_q) == ("pending", 2200)
    assert "pix_on_closed_charge" in alerts
