"""A justificativa do cancelamento da NFC-e (item 3 do lote Fiscal do balcão, DEV-2026-1253).

A Focus e a SEFAZ aceitam ``justificativa`` (``xJust``) de 15 a 255 caracteres
(https://doc.focusnfe.com.br/reference/cancelar_nfce). O adapter só completava a
curta: a longa ia inteira e voltava recusada, e a nota da venda cancelada
seguia valendo. E o serviço mandava o código de máquina do pedido, com
``"cancelled"`` por padrão, em vez do motivo em português.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from django.test import override_settings
from django.utils import timezone
from shopman.orderman.models import Directive, Order

from shopman.shop.adapters.fiscal_focusnfe import FocusNFeBackend
from shopman.shop.models import Channel
from shopman.shop.services import fiscal as fiscal_service
from shopman.shop.tests.fiscal_document_support import access_key_for, authorized_note


@pytest.fixture
def fiscal_backend(settings):
    """``fiscal.cancel`` só age com backend configurado, como em produção."""
    from shopman.shop.fiscal import fiscal_pool

    settings.SHOPMAN_FISCAL_ADAPTER = "shopman.shop.tests.test_fiscal_handlers.FakeBackend"
    fiscal_pool.reset()
    yield
    fiscal_pool.reset()


FOCUS = {"environment": "homologacao", "token": "focus-token", "cnpj_emitente": "12.345.678/0001-99", "timeout": 5}


def _sent_justification(reason) -> str:
    sent = {}

    def fake_request(method, path, payload, config):
        sent.update(payload or {})
        return {"status": "cancelado", "protocolo_cancelamento": "P1"}

    with override_settings(SHOPMAN_FOCUS_NFE=FOCUS), patch(
        "shopman.shop.adapters.fiscal_focusnfe._request", side_effect=fake_request,
    ):
        FocusNFeBackend().cancel(reference="ORD-J-1", reason=reason)
    return sent["justificativa"]


@pytest.mark.parametrize("reason", [
    "Cliente desistiu da compra no balcão depois de pagar. " * 8,
    "linha um\nlinha   dois " + "x" * 300,
    "",
    "curto",
], ids=["longa", "quebra-de-linha", "vazia", "curta"])
def test_justificativa_cabe_no_leiaute_da_focus(reason):
    sent = _sent_justification(reason)

    assert 15 <= len(sent) <= 255
    assert "\n" not in sent and "  " not in sent
    assert sent == sent.strip()


@pytest.mark.django_db
@override_settings(SHOPMAN_NFCE_CANCELLATION_WINDOW_MINUTES=30)
@pytest.mark.parametrize("data, expected", [
    ({"cancellation_reason": "pix_timeout"}, "Venda cancelada pela loja. Motivo: O Pix venceu."),
    ({"cancellation_reason_key": "customer_request"}, "Venda cancelada pela loja. Motivo: O cliente pediu."),
    ({}, "Venda cancelada pela loja."),
], ids=["codigo-de-maquina", "motivo-escolhido", "sem-motivo"])
def test_o_motivo_que_vai_a_sefaz_e_o_rotulo_em_portugues(data, expected, fiscal_backend):
    Channel.objects.create(ref="pdv", name="PDV")
    order = Order.objects.create(
        ref="ORD-J-2", channel_ref="pdv", status=Order.Status.CANCELLED, total_q=1000, data=data,
    )
    authorized_note(order, access_key=access_key_for(order.ref), authorized_at=timezone.now().isoformat())

    fiscal_service.cancel(order)

    directive = Directive.objects.get(topic="fiscal.cancel_nfce")
    assert directive.payload["reason"] == expected
