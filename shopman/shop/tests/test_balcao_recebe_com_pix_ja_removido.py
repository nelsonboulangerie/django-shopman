"""O balcão recebe em dinheiro a encomenda cuja cobrança Pix já morreu na Efí.

A Efí só deixa remover cobrança ATIVA; nas outras responde ``status_cobranca_invalido``
(https://dev.efipay.com.br/docs/api-pix/cobrancas-imediatas/). A cobrança que já tinha sido
removida (pelo banco depois do vencimento, ou por uma tentativa que caiu no meio) fazia o
"Receber e entregar" recusar para sempre, com o cliente no balcão e o dinheiro na mão.
"""

from __future__ import annotations

from email.message import Message
from unittest.mock import patch
from urllib.error import HTTPError

import pytest
from shopman.orderman.models import Order
from shopman.payman import PaymentService

from shopman.shop.adapters import payment_efi
from shopman.shop.services import counter_takeover
from shopman.shop.services import payment as payment_service

pytestmark = pytest.mark.django_db


@pytest.fixture
def order():
    PaymentService.create_intent(
        "ENC-PIX", 3600, "pix", gateway="efi", gateway_id="TXID-ENC", ref="INT-ENC",
        gateway_data={"provider_environment": "sandbox"},
    )
    return Order.objects.create(
        ref="ENC-PIX", channel_ref="web", status="ready", total_q=3600,
        data={"fulfillment_type": "pickup", "payment": {"method": "pix", "intent_ref": "INT-ENC", "amount_q": 3600}},
    )


def _efi(charge_status: str, *, code: int = 400):
    def remote(method, path, payload=None):
        if method == "PATCH":
            raise HTTPError(path, code, "status_cobranca_invalido", Message(), None)
        return {"status": charge_status}

    return remote


def _take_over(order, remote) -> str:
    """``""`` quando o balcão pode receber; senão, por que não."""
    with (
        patch.object(payment_service, "_adapter_for_persisted_intent", return_value=payment_efi),
        patch.object(payment_efi, "_request", side_effect=remote),
    ):
        try:
            counter_takeover.take_over_pending_digital_charge(order, actor="pos:marina")
        except counter_takeover.TakeoverFailed as exc:
            return str(exc)
    return ""


@pytest.mark.parametrize("charge_status", ["REMOVIDA_PELO_PSP", "REMOVIDA_PELO_USUARIO_RECEBEDOR"])
def test_cobranca_ja_removida_nao_impede_o_balcao_de_receber(order, charge_status):
    assert _take_over(order, _efi(charge_status)) == ""

    order.refresh_from_db()
    assert PaymentService.get("INT-ENC").status == "cancelled"
    assert order.data["payment"]["counter_takeover"]["cancelled_intent_ref"] == "INT-ENC"


@pytest.mark.parametrize(("charge_status", "code"), [("ATIVA", 400), ("REMOVIDA_PELO_PSP", 503)])
def test_na_duvida_o_balcao_continua_sem_receber(order, charge_status, code):
    """Cobrança ainda de pé, ou Efí fora do ar: receber agora arriscaria cobrar duas vezes."""
    assert _take_over(order, _efi(charge_status, code=code)) != ""
    assert PaymentService.get("INT-ENC").status == "pending"
