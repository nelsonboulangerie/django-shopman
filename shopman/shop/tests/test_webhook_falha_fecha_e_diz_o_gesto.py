"""O ``webhook_failed`` de pagamento e de entrega fecha sozinho e diz o pedido e o gesto (#5416).

Duas lacunas medidas no ``main`` (DEV-2026-1369):

1. A falha do Pix gravava o provedor ``efi-pix`` e o sucesso procurava ``efi``: o aviso
   do Pix que falhou uma vez ficava aberto para sempre, mesmo com a Efí voltando a entregar.
2. A frase era ``Webhook <provedor> falhou (processing_failed). external_ref=... status=500``:
   sem o pedido, sem o provedor nas palavras da casa e sem o que fazer.
"""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest
from django.test import override_settings
from rest_framework.test import APIClient

from shopman.backstage.models import OperatorAlert
from shopman.shop.models import Channel
from shopman.shop.services import observability
from shopman.shop.tests.test_machine_webhook import MACHINE, MOCK_ADAPTER, _order_with_ride, _raw_post, _url
from shopman.shop.tests.test_machine_webhook import _client as machine_client
from shopman.shop.tests.test_payment_webhooks import (
    EFI_WEBHOOK_SETTINGS,
    _create_order_with_payment,
    _create_pix_intent,
)

pytestmark = pytest.mark.django_db

EFI_URL = "/api/webhooks/efi/pix/"
JARGAO = ("external_ref", "processing_failed", "status=", "webhook", "Webhook", "txid", "—")


def _post_pix(intent, order):
    payload = {"pix": [{"txid": intent.gateway_id, "endToEndId": "E-5416", "valor": f"{order.total_q / 100:.2f}"}]}
    return APIClient().post(EFI_URL, payload, format="json", HTTP_X_EFI_WEBHOOK_TOKEN="test-efi-token")


def _sem_jargao(message: str) -> None:
    frase = message.split("\n\nDedupe: ")[0]
    for palavra in JARGAO:
        assert palavra not in frase, f"{palavra!r} na frase do aviso: {frase}"


@pytest.fixture
def pedido_pix():
    Channel.objects.create(ref="web", name="Web", is_active=True)
    order = _create_order_with_payment("web", "pix")
    return order, _create_pix_intent(order)


@override_settings(SHOPMAN_EFI_WEBHOOK=EFI_WEBHOOK_SETTINGS)
def test_pix_que_falhou_fecha_quando_a_efi_volta_a_entregar(pedido_pix):
    order, intent = pedido_pix
    with patch("shopman.shop.webhooks.efi.confirm_pix", side_effect=RuntimeError("drift")):
        assert _post_pix(intent, order).status_code == 500
    alert = OperatorAlert.objects.get(type="webhook_failed")
    assert alert.resolved_at is None

    assert _post_pix(intent, order).status_code == 200

    alert.refresh_from_db()
    assert alert.resolved_at is not None, "a Efí voltou a entregar e o aviso do Pix continuou aberto"
    assert alert.resolved_by == "sistema: webhook efi voltou a entregar"


@override_settings(SHOPMAN_EFI_WEBHOOK=EFI_WEBHOOK_SETTINGS)
def test_pix_que_falhou_diz_o_pedido_e_o_gesto(pedido_pix):
    order, intent = pedido_pix
    with patch("shopman.shop.webhooks.efi.confirm_pix", side_effect=RuntimeError("drift")):
        _post_pix(intent, order)

    alert = OperatorAlert.objects.get(type="webhook_failed")
    assert alert.order_ref == order.ref
    assert f"O Pix do pedido {order.ref} chegou da Efí" in alert.message
    assert f"Antes de entregar o pedido {order.ref}, confira no app da Efí se o Pix caiu." in alert.message
    _sem_jargao(alert.message)
    assert intent.gateway_id in alert.technical_detail, "o rastro de engenharia fica no detalhe técnico"


@override_settings(SHOPMAN_MACHINE=MACHINE, SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_corrida_que_falhou_diz_o_pedido_e_o_gesto():
    _order_with_ride("WH-5416")
    with patch("shopman.shop.services.courier.apply_status", side_effect=RuntimeError("drift")):
        resp = machine_client().post(_url(), {"id_mch": "184532", "status": "E"}, format="json")
    assert resp.status_code == 500

    alert = OperatorAlert.objects.get(type="webhook_failed")
    assert alert.order_ref == "WH-5416"
    assert "avisou uma mudança na corrida 184532 do pedido WH-5416" in alert.message
    assert "Confira a corrida no painel da" in alert.message
    _sem_jargao(alert.message)


@override_settings(SHOPMAN_MACHINE=MACHINE)
def test_corrida_com_assinatura_errada_diz_onde_se_acerta():
    body = json.dumps({"id_mch": "184532", "status": "E"}).encode()
    assert _raw_post(body, HTTP_SIGNATURE_V2="0" * 128).status_code == 401

    alert = OperatorAlert.objects.get(type="webhook_failed")
    assert "O sistema recusou um aviso de corrida" in alert.message
    assert "é a mesma do cofre" in alert.message
    _sem_jargao(alert.message)


def test_quem_nao_sabe_o_pedido_diz_o_provedor_nas_palavras_da_casa():
    observability.record_webhook_failure(provider="ifood", reason="processing_failed", status_code=500)

    alert = OperatorAlert.objects.get(type="webhook_failed")
    assert "Chegou um aviso de pedidos do iFood" in alert.message
    assert "acompanhe os pedidos pelo Gestor de Pedidos do iFood" in alert.message
    _sem_jargao(alert.message)


def test_o_aviso_gravado_na_frase_antiga_tambem_fecha():
    """O aviso aberto antes desta frase (o do iFood de 07/11 no alpha) casa pelo mesmo marcador."""
    old = OperatorAlert.objects.create(
        type="webhook_failed",
        severity="critical",
        message="Webhook ifood falhou (processing_failed). external_ref=- status=500\n\nDedupe: ifood:processing_failed:",
    )

    assert observability.record_webhook_success("ifood") == 1
    old.refresh_from_db()
    assert old.resolved_at is not None
