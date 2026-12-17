"""Aceite DEV-2026-1403: a trava do estorno do Gerente não cai por coincidência de dígitos.

Na fila do #5456 (run 50096321589, Shop rest-1) a trava achou "8100" (o total do OUTRO
pedido) dentro da chave de idempotência que a resposta ecoa em ``intention``:
``95ec75bb810045e380e713a3fb3e4ed0``. O estorno servia só o pedido dele; quem errava era a
trava, que procurava os dígitos no JSON inteiro. O hash da revisão (``base_revision``) tem o
mesmo risco na trava das duas cobranças ("4100").

Aqui os dois identificadores aleatórios trazem os dígitos de propósito, e as duas travas
originais rodam sob eles: têm de seguir verdes, porque nenhum valor do outro pedido foi servido.
"""
from __future__ import annotations

import json

import pytest
from django.urls import reverse

from shopman.shop.tests import test_gerente_sem_permissao_financeira as trava

pytestmark = pytest.mark.django_db

#: A chave de idempotência do run 50096321589, que trazia "8100".
KEY_DA_FILA = "95ec75bb810045e380e713a3fb3e4ed0"


@pytest.mark.channels("web")
def test_a_chave_com_os_digitos_do_outro_pedido_nao_reprova_o_estorno(client, monkeypatch):
    def post_com_a_chave_da_fila(client, user, order, **body):
        return client.post(
            reverse("api-backstage-order-refund", args=[order.ref]),
            data=json.dumps(trava._refund_body(user, order, **body)),
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY=KEY_DA_FILA,
        )

    monkeypatch.setattr(trava, "_post_refund", post_com_a_chave_da_fila)

    trava.test_o_gerente_estorna_um_pedido_e_ve_so_os_valores_dele(client)


@pytest.mark.channels("web")
def test_a_revisao_com_os_digitos_da_soma_nao_reprova_as_duas_cobrancas(monkeypatch):
    from shopman.backstage.services import order_refund

    monkeypatch.setattr(order_refund, "revision", lambda order, current: "0" * 30 + "4100" + "0" * 30)

    trava.test_o_que_o_estorno_serve_ao_gerente_nunca_soma_dois_pedidos()
