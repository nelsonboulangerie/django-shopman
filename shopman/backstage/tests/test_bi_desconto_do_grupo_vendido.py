"""O desconto do grupo dado no balcão aparece no B.I. › Vendas, com o valor que o pedido guardou."""

from __future__ import annotations

import pytest
from django.utils import timezone
from shopman.orderman.models import Order

from shopman.backstage.projections.bi_sales import build_bi_sales
from shopman.backstage.tests.test_pos_desconto_por_grupo import _group_discount, _items, balcao  # noqa: F401
from shopman.shop.services import pos as pos_service

pytestmark = pytest.mark.django_db


def _vende(balcao, request_id: str, **customer) -> Order:  # noqa: F811
    payload = {
        "items": _items(), "payment_method": "cash", "client_request_id": request_id,
        "cash_shift_id": balcao["shift"].pk, **customer,
    }
    payload["expected_total_q"] = pos_service.review_sale(
        channel_ref="pdv", payload=payload, operator_username="marina",
    ).total_q
    result = pos_service.close_sale(channel_ref="pdv", payload=payload, actor="pos:marina", operator_username="marina")
    return Order.objects.get(ref=result.order_ref)


def test_o_desconto_do_grupo_vendido_no_balcao_chega_ao_bi(balcao):  # noqa: F811
    _group_discount()
    aluno = _vende(balcao, "bi-aluno", customer_ref="ALUNO", customer_phone="43999990010", customer_name="Louise")
    _vende(balcao, "bi-sem-grupo")
    guardado = aluno.snapshot["pricing"]["discount"]["savings"]["amount_q"]
    assert guardado == 200

    hoje = timezone.localdate()
    report = build_bi_sales(date_from=hoje, date_to=hoje)

    assert [(row.kind, row.amount_q) for row in report.discount_by_kind] == [("parceiro", guardado)]
    assert report.discount_kind_total_q == guardado
