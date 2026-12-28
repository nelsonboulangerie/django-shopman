"""A devolução de Pix que a Efí não realiza nunca consta como feita sem ninguém saber.

Estados da devolução na documentação da Efí (https://dev.efipay.com.br/docs/api-pix/status/):
``EM_PROCESSAMENTO``, ``DEVOLVIDO`` e ``NAO_REALIZADO``. O sistema gravava o estorno e
avisava o cliente sem ler o estado.
"""

from __future__ import annotations

from email.message import Message
from unittest.mock import patch
from urllib.error import HTTPError

import pytest
from django.test import override_settings
from rest_framework.test import APIClient
from shopman.orderman.models import Directive, Order
from shopman.payman import PaymentService

from shopman.backstage.models import OperatorAlert
from shopman.shop.adapters import payment_efi
from shopman.shop.models import Channel
from shopman.shop.services import payment as payment_service

pytestmark = pytest.mark.django_db

KEY = "order-refund:ORD-DEV"
REJECTED = {"id": "D-1", "valor": "50.00", "status": "NAO_REALIZADO", "motivo": "Saldo insuficiente"}


@pytest.fixture
def order():
    Channel.objects.create(ref="web", name="Web")
    PaymentService.create_intent(
        "ORD-DEV", 5000, "pix", gateway="efi", gateway_id="TXID-DEV", ref="INT-DEV",
        gateway_data={"provider_environment": "sandbox"},
    )
    PaymentService.authorize("INT-DEV", gateway_id="TXID-DEV", gateway_data={"e2e_id": "E2E-DEV"})
    PaymentService.capture("INT-DEV", gateway_id="TXID-DEV")
    return Order.objects.create(
        ref="ORD-DEV", channel_ref="web", status=Order.Status.COMPLETED, total_q=5000,
        data={"payment": {"method": "pix", "intent_ref": "INT-DEV"}},
    )


class _Efi:
    """A devolução na Efí: um id já usado responde 409, como a documentação diz."""

    def __init__(self, states):
        self.states = list(states)
        self.refunds: dict[str, dict] = {}
        self.calls: list[str] = []

    def __call__(self, method, path, payload=None):
        self.calls.append(method)
        refund_id = path.rsplit("/", 1)[-1]
        if method == "GET":
            return self.refunds[refund_id]
        if refund_id in self.refunds:
            raise HTTPError(path, 409, "devolucao_id_duplicado", Message(), None)
        self.refunds[refund_id] = {"id": refund_id, "valor": payload["valor"], **self.states.pop(0)}
        return self.refunds[refund_id]


def _refund(efi):
    with patch.object(payment_efi, "_request", side_effect=efi):
        return payment_efi.refund("INT-DEV", amount_q=5000, idempotency_key=KEY)


def test_recusa_da_efi_nao_grava_estorno_nem_avisa_o_cliente(order):
    with (
        patch.object(payment_service, "_adapter_for_persisted_intent", return_value=payment_efi),
        patch.object(payment_efi, "_request", side_effect=lambda *a, **k: REJECTED),
    ):
        payment_service.refund(order)

    assert PaymentService.refunded_total("INT-DEV") == 0
    assert not Directive.objects.filter(payload__template="payment_refunded").exists()
    alert = OperatorAlert.objects.get(type="payment_refund_failed")
    assert "Saldo insuficiente" in alert.message


def test_tentar_de_novo_depois_da_recusa_pede_uma_devolucao_nova(order):
    efi = _Efi([{"status": "NAO_REALIZADO"}, {"status": "EM_PROCESSAMENTO"}])

    assert _refund(efi).success is False
    assert _refund(efi).success is True
    assert len(efi.refunds) == 2
    assert PaymentService.refunded_total("INT-DEV") == 5000


def test_a_mesma_chave_reapresentada_nao_abre_segunda_devolucao(order):
    """O pedido ficou sem resposta, mas a Efí o aceitou: a volta acha a mesma devolução."""
    efi = _Efi([{"status": "EM_PROCESSAMENTO"}])
    with patch.object(PaymentService, "refund"):
        _refund(efi)

    assert _refund(efi).success is True
    assert len(efi.refunds) == 1
    assert PaymentService.refunded_total("INT-DEV") == 5000


@override_settings(SHOPMAN_EFI_WEBHOOK={"webhook_token": "test-efi-token"})
def test_a_recusa_que_chega_depois_pelo_aviso_vira_alerta(order):
    item = {
        "endToEndId": "E2E-DEV", "txid": "TXID-DEV", "valor": "50.00",
        "devolucoes": [REJECTED],
    }

    response = APIClient().post(
        "/api/webhooks/efi/pix/", {"pix": [item]}, format="json", HTTP_X_EFI_WEBHOOK_TOKEN="test-efi-token",
    )

    assert response.status_code == 200
    alert = OperatorAlert.objects.filter(type="payment_refund_failed", order_ref="ORD-DEV").first()
    assert alert is not None
    assert "R$ 50,00" in alert.message and "Saldo insuficiente" in alert.message
