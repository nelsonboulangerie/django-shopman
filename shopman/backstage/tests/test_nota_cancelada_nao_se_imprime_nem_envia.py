"""Nota cancelada não oferece papel nem e-mail nas Últimas vendas do PDV."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from shopman.orderman.models import Order

from shopman.backstage.projections.pos import build_pos_recent_sales
from shopman.shop.models import Channel, Shop
from shopman.shop.tests.fiscal_document_support import note_like_mirror

pytestmark = pytest.mark.django_db


@pytest.fixture
def sale():
    Shop.objects.create(name="Loja", brand_name="Loja")
    Channel.objects.create(ref="pdv", name="PDV")

    def make(ref: str, *, cancelled: bool) -> Order:
        order = Order.objects.create(
            ref=ref, channel_ref="pdv", status="cancelled" if cancelled else "completed", total_q=1500,
            data={"origin_channel": "pos", "payment": {"method": "cash", "amount_q": 1500}},
        )
        note_like_mirror(order, {"nfce_cancelled": cancelled})
        return order

    return make


def test_a_lista_oferece_papel_e_email_so_da_nota_que_vale(sale):
    sale("NOTA-VALE", cancelled=False)
    sale("NOTA-CANCELADA", cancelled=True)

    rows = {row["order_ref"]: row for row in build_pos_recent_sales()["sales"]}

    assert (rows["NOTA-VALE"]["can_print_danfe"], rows["NOTA-VALE"]["can_resend_email"]) == (True, True)
    assert rows["NOTA-CANCELADA"]["fiscal_label"] == "NFC-e cancelada"
    assert (rows["NOTA-CANCELADA"]["can_print_danfe"], rows["NOTA-CANCELADA"]["can_resend_email"]) == (False, False)


def test_o_reenvio_recusa_a_cancelada_mesmo_pedido_por_tela_antiga(sale, client):
    sale("NOTA-CANCELADA", cancelled=True)
    client.force_login(get_user_model().objects.create_superuser("dono", password="x"))

    with patch("shopman.shop.fiscal.fiscal_pool.get_backend") as backend:
        backend.return_value.send_email.return_value = (True, "enviado")
        response = client.post(
            "/api/v1/backstage/pos/orders/NOTA-CANCELADA/resend-fiscal-email/",
            data={"email": "ana@example.org"}, content_type="application/json",
        )

    assert response.status_code == 409
    assert "cancelada" in response.json()["detail"]
    backend.return_value.send_email.assert_not_called()
