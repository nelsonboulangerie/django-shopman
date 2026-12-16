"""Desfazer venda em dinheiro quando o autor não vira um usuário (DEV-2026-1241).

``cancel_recent_order`` cancela e devolve o dinheiro no mesmo gesto. A linha
``refund`` do livro exige um operador (``Entry.operator`` não é nulo): quando o
``actor`` não resolve para um User, quem assina é quem abriu a gaveta
(``Shift.opened_by``), a mesma regra de todo lançamento do orquestrador. O
``Shift`` não tem ``operator``; a leitura desse campo inexistente levantava
``AttributeError`` dentro do ``atomic`` e desfazia o cancelamento: o operador via
erro de sistema e a venda continuava de pé.
"""

from __future__ import annotations

import pytest
from django.contrib.auth import get_user_model
from shopman.cashman import Entry
from shopman.cashman import services as cash
from shopman.orderman.models import Order

from shopman.shop.models import Channel, Shop
from shopman.shop.services import pos as pos_service

pytestmark = pytest.mark.django_db


@pytest.fixture
def venda_em_dinheiro():
    from shopman.offerman.models import Product

    Shop.objects.create(name="Test Shop", brand_name="Test")
    Channel.objects.create(
        ref="pdv",
        name="PDV",
        is_active=True,
        config={
            "confirmation": {"mode": "immediate"},
            "payment": {"method": "cash", "timing": "external"},
            "stock": {"check_on_commit": False},
        },
    )
    Product.objects.create(sku="PAO", name="Pão", base_price_q=1200, is_published=True, is_sellable=True)
    abriu = get_user_model().objects.create_user(username="marina", password="x")
    shift = cash.open_shift(operator=abriu, float_q=10000)
    payload = {
        "items": [{"sku": "PAO", "name": "Pão", "qty": 1, "unit_price_q": 1200}],
        "customer_name": "Cliente",
        "payment_method": "cash",
        "client_request_id": "estorno-sem-autor",
        "cash_shift_id": shift.pk,
        "tendered_q": 1200,
        "pos_terminal_ref": shift.terminal.ref,
    }
    payload["expected_total_q"] = pos_service.review_sale(
        channel_ref="pdv", payload=payload, operator_username=abriu.username
    ).total_q
    result = pos_service.close_sale(
        channel_ref="pdv", payload=payload, actor="pos:marina", operator_username="marina"
    )
    return result.order_ref, shift, abriu


def test_autor_sem_usuario_cancela_e_a_devolucao_sai_assinada_por_quem_abriu_a_gaveta(
    venda_em_dinheiro, django_capture_on_commit_callbacks
):
    order_ref, shift, abriu = venda_em_dinheiro

    try:
        with django_capture_on_commit_callbacks(execute=True):
            pos_service.cancel_recent_order(order_ref=order_ref, actor="pos:quem-nao-existe")
    except AttributeError as exc:  # o defeito: campo que o Shift não tem
        raise AssertionError(f"o cancelamento com devolução quebrou: {exc}") from exc

    assert Order.objects.get(ref=order_ref).status == Order.Status.CANCELLED
    refund = Entry.objects.get(shift=shift, kind=Entry.Kind.REFUND)
    assert refund.amount_q == -1200
    assert refund.operator == abriu
    assert cash.balance(shift) == 10000
