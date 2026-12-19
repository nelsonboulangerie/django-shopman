"""A recusa do Payman chega à tela do PDV na frase da casa, nunca na de máquina (#4787).

O "Estornei na maquininha" registra o estorno no Payman sem gateway
(``payment._refund_without_gateway``). Quando o Payman recusa, a mensagem dele é
de máquina ("Intent não tem saldo capturado para devolver", "Reembolso (1500q)
excede disponível (0q)"), e ela ia inteira para o ``detail`` da resposta, que o
PDV mostra no toast. O caso real é o de dois dispositivos: os dois leem a mesma
pendência, um registra, e o outro chega ao Payman com a leitura velha
("Intent não tem saldo capturado para devolver" na tela).

O orquestrador traduz pelo ``code`` do erro; a mensagem do Payman fica no log.
"""

from __future__ import annotations

from unittest import mock

import pytest
from django.contrib.auth.models import User
from django.urls import reverse
from shopman.cashman.models import Terminal
from shopman.doorman.models import PinCredential
from shopman.offerman.models import Product
from shopman.orderman.models import Order
from shopman.payman import PaymentService

from shopman.backstage.tests.pos_test_runtime import bind_station
from shopman.backstage.tests.test_api_order_edit import MANAGER_PIN, _grant, _order
from shopman.shop.models import Channel, Shop
from shopman.shop.services import payment as payment_service

pytestmark = pytest.mark.django_db

# O que só o Payman escreve: nome de modelo, centavos com "q", a frase crua dele.
TEXTO_DE_MAQUINA = ("Intent", "q)", "saldo capturado", "Reembolso (")


@pytest.fixture
def loja(db):
    Channel.objects.create(ref="web", name="Loja", config={"payment": {"timing": "external", "method": "cash"}})
    Product.objects.create(sku="SKU", name="Produto", base_price_q=1500, is_published=True, is_sellable=True)
    return Shop.objects.create(name="Loja")


@pytest.fixture
def caixa(loja):
    user = User.objects.create_user("caixa-4787", password="pw", is_staff=True)
    _grant(user, "cashman", "shift", "operate_pos")
    return user


@pytest.fixture
def gerente(loja):
    user = User.objects.create_user("gerente-4787", password="pw", is_staff=True)
    _grant(user, "cashman", "shift", "adjust_shift")
    PinCredential.set_for(user, MANAGER_PIN)
    return user


def _venda_cancelada_com_estorno_pendente():
    """Venda no crédito, cancelada: a maquininha deve o estorno inteiro."""
    order = _order("ED-4787", qty=1, method="credit", paid=True)
    Order.objects.filter(pk=order.pk).update(status=Order.Status.CANCELLED)
    order.refresh_from_db()
    (pending,) = payment_service.pending_card_machine_refunds()
    assert pending.amount_q == 1500
    return order


def test_estornei_na_maquininha_com_leitura_velha_mostra_a_frase_da_casa(client, caixa, gerente):
    order = _venda_cancelada_com_estorno_pendente()
    (intent,) = PaymentService.get_by_order(order.ref)

    # O outro dispositivo registrou primeiro.
    assert payment_service.record_card_machine_refund(
        order, actor="outro", amount_q=1500, approved_by=gerente,
    ) == 1500

    client.force_login(caixa)
    bind_station(client, Terminal.default().ref)
    # Este dispositivo leu o saldo antes do outro registro e conta os estornos depois
    # dele: chega ao Payman com a leitura velha e uma chave nova.
    with (
        mock.patch.object(payment_service, "card_machine_refund_due", return_value=(1500, [intent.ref])),
        mock.patch.object(payment_service, "_payman_refundable_amount", return_value=1500),
    ):
        response = client.post(
            reverse("api-backstage-pos-card-machine-refund", args=[order.ref]),
            data={
                "client_request_id": "t-4787",
                "amount_q": 1500,
                "manager_approval": {"username": gerente.username, "pin": MANAGER_PIN},
            },
            content_type="application/json",
        )

    assert response.status_code == 400, response.json()
    detail = response.json()["detail"]
    assert not [texto for texto in TEXTO_DE_MAQUINA if texto in detail], detail
    assert detail == payment_service.PAYMAN_REFUND_ALREADY_RECORDED
    # Nada foi gravado de novo: o estorno é o do outro dispositivo, um só.
    assert PaymentService.refunded_total(intent.ref) == 1500


def test_a_ponte_do_estorno_sem_gateway_traduz_pelo_codigo(loja):
    order = _order("ED-4787-B", qty=1, method="credit", paid=True)
    (intent,) = PaymentService.get_by_order(order.ref)

    result = payment_service._refund_without_gateway(intent.ref, amount_q=9999, idempotency_key="t-4787-b")

    assert result.success is False
    assert result.error_code == "amount_exceeds_captured"
    assert not [texto for texto in TEXTO_DE_MAQUINA if texto in result.message], result.message
    assert result.message == payment_service.PAYMAN_REFUND_ALREADY_RECORDED


def test_cada_codigo_do_payman_tem_a_sua_frase(loja):
    """As outras recusas reais do Payman: pagamento não pago e o resto (o fallback)."""
    order = _order("ED-4787-C", qty=1, method="credit", paid=True)
    (pago,) = PaymentService.get_by_order(order.ref)

    nada_a_devolver = payment_service._refund_without_gateway(pago.ref, amount_q=0, idempotency_key="t-4787-d")
    pendente = PaymentService.create_intent("ED-4787-D", 1500, "pix")
    nao_pago = payment_service._refund_without_gateway(pendente.ref, amount_q=1500, idempotency_key="t-4787-e")

    assert (nada_a_devolver.error_code, nada_a_devolver.message) == (
        "invalid_amount", "Não deu para registrar o estorno.",
    )
    assert nao_pago.error_code == "invalid_transition"
    assert nao_pago.message == "Este pagamento não consta como pago, então não há o que estornar."


def test_o_aviso_do_estorno_que_nao_saiu_le_a_frase_sem_ponto_dobrado(loja):
    from shopman.backstage.models import OperatorAlert

    order = _order("ED-4787-E", qty=1, method="credit", paid=True)
    payment_service.alert_refund_failed(order, "", 1500, "Outro registro de estorno deste pagamento entrou antes deste.")

    alerta = OperatorAlert.objects.get(type="payment_refund_failed", order_ref=order.ref)
    assert "não saiu: Outro registro de estorno deste pagamento entrou antes deste. O dinheiro" in alerta.message
