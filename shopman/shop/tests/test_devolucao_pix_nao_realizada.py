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
    """A devolução na Efí: id já usado responde 409, e a consulta do Pix traz a lista delas."""

    def __init__(self, states, *, before_put=None, hidden=()):
        self.states = list(states)
        self.refunds: dict[str, dict] = {}
        self.before_put = before_put
        self.hidden = hidden

    def __call__(self, method, path, payload=None):
        if method == "GET" and "/devolucao/" in path:
            return self.refunds[path.rsplit("/", 1)[-1]]
        if method == "GET":
            assert path == "/v2/pix/E2E-DEV", path
            return {"endToEndId": "E2E-DEV", "devolucoes": [r for r in self.refunds.values() if r["id"] not in self.hidden]}
        refund_id = path.rsplit("/", 1)[-1]
        if self.before_put:
            self.before_put(self, refund_id)
        if refund_id in self.refunds:
            raise HTTPError(path, 409, "devolucao_id_duplicado", Message(), None)
        self.refunds[refund_id] = {"id": refund_id, "valor": payload["valor"], **self.states.pop(0)}
        return self.refunds[refund_id]

    @property
    def alive(self) -> list[str]:
        """O dinheiro que saiu da loja: uma devolução viva, nunca duas."""
        return [r["id"] for r in self.refunds.values() if r["status"] != "NAO_REALIZADO"]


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


def _raised(efi) -> str:
    """O nome da falha que subiu para a Directive tentar mais tarde; vazio quando não subiu."""
    try:
        _refund(efi)
    except Exception as exc:
        return type(exc).__name__
    return ""


REFUSED = {"status": "NAO_REALIZADO", "motivo": "Saldo insuficiente"}
IN_PROGRESS = {"status": "EM_PROCESSAMENTO"}


@pytest.mark.parametrize("refusals", [1, 5, 8])
def test_a_tentativa_depois_de_qualquer_numero_de_recusas_pede_uma_devolucao_nova(order, refusals):
    """Cada chamada pede no máximo uma devolução nova; a 6ª tentativa não para no teto que havia."""
    efi = _Efi([REFUSED] * refusals + [IN_PROGRESS])

    for attempt in range(1, refusals + 1):
        assert _refund(efi).success is False
        assert len(efi.refunds) == attempt, "uma chamada pediu mais de uma devolução"
    assert _refund(efi).success is True, "a Efí aceitaria, e a devolução nunca mais foi pedida"

    assert len(efi.alive) == 1
    assert _refund(efi).success is True  # repetir depois do aceite acha a mesma
    assert len(efi.alive) == 1
    assert PaymentService.refunded_total("INT-DEV") == 5000


@pytest.mark.parametrize("refusals", [0, 2])
def test_resposta_perdida_acha_a_mesma_devolucao(order, refusals):
    """A Efí aceitou e a resposta não chegou: a volta acha aquela, sem abrir outra."""
    efi = _Efi([REFUSED] * refusals + [IN_PROGRESS])
    for _ in range(refusals):
        _refund(efi)

    def lost(method, path, payload=None):
        answer = efi(method, path, payload)
        if method == "PUT":
            raise TimeoutError("a resposta não chegou")
        return answer

    assert _raised(lost) == "TimeoutError"
    assert PaymentService.refunded_total("INT-DEV") == 0

    assert _refund(efi).success is True
    assert len(efi.alive) == 1
    assert PaymentService.refunded_total("INT-DEV") == 5000


@pytest.mark.parametrize("refusals", [0, 1, 5])
def test_duas_chamadas_ao_mesmo_tempo_devolvem_uma_vez(order, refusals):
    """A outra chamada pede a mesma devolução entre a consulta e o pedido desta."""
    efi = _Efi([REFUSED] * refusals + [IN_PROGRESS])
    for _ in range(refusals):
        _refund(efi)

    def the_other_goes_first(efi, refund_id):
        if refund_id not in efi.refunds:
            efi.before_put = None
            assert _refund(efi).success is True

    efi.before_put = the_other_goes_first
    if refusals:
        assert _raised(efi) == "HTTPError", "na dúvida, quem repete é a Directive"
    assert _refund(efi).success is True

    assert len(efi.alive) == 1
    assert PaymentService.refunded_total("INT-DEV") == 5000
    assert not OperatorAlert.objects.filter(type="payment_ledger_drift").exists()


def test_id_usado_que_a_consulta_ainda_nao_mostra_nao_abre_outra(order):
    efi = _Efi([IN_PROGRESS])
    with patch.object(PaymentService, "refund"):
        _refund(efi)
    efi.hidden = tuple(efi.refunds)

    assert _raised(efi) == "HTTPError"
    assert len(efi.refunds) == 1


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
