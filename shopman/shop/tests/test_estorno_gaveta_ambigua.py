"""Desfazer venda em dinheiro sem gaveta registrada, com duas gavetas (DEV-2026-1247).

O dinheiro devolvido sai da gaveta do terminal da venda (``order.data.pos.terminal_ref``).
Quando a venda não diz qual é (pedido antigo, ou gaveta desativada depois), com uma
gaveta só é ela; com duas ou mais, escolher a primeira ativa em ordem alfabética
tirava o dinheiro da gaveta errada em silêncio. A régua é a do ``resolve_terminal``
do backstage: na ambiguidade, a mutação de dinheiro recusa, e a recusa diz o que
houve e por onde seguir. Nada é cancelado e nenhuma linha entra no livro.
"""

from __future__ import annotations

import pytest
from django.contrib.auth import get_user_model
from shopman.cashman import Entry, Terminal
from shopman.cashman import services as cash
from shopman.orderman.models import Order

from shopman.shop.models import Channel, Shop
from shopman.shop.services import pos as pos_service
from shopman.shop.services.refusals import OperatorRefusal

pytestmark = pytest.mark.django_db


@pytest.fixture
def balcao():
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
    marina = get_user_model().objects.create_user(username="marina", password="x")
    gaveta_1 = cash.open_shift(operator=marina, float_q=10000)
    gaveta_2 = cash.open_shift(operator=marina, terminal=Terminal.objects.create(ref="balcao-2"), float_q=10000)
    return gaveta_1, gaveta_2


def _venda(shift, *, crid: str, terminal_ref: str = "") -> str:
    payload = {
        "items": [{"sku": "PAO", "name": "Pão", "qty": 1, "unit_price_q": 1200}],
        "customer_name": "Cliente",
        "payment_method": "cash",
        "client_request_id": crid,
        "cash_shift_id": shift.pk,
        "tendered_q": 1200,
    }
    if terminal_ref:
        payload["pos_terminal_ref"] = terminal_ref
    payload["expected_total_q"] = pos_service.review_sale(
        channel_ref="pdv", payload=payload, operator_username="marina"
    ).total_q
    return pos_service.close_sale(
        channel_ref="pdv", payload=payload, actor="pos:marina", operator_username="marina"
    ).order_ref


def test_venda_sem_gaveta_com_duas_gavetas_recusa_e_nao_tira_dinheiro_de_nenhuma(balcao):
    gaveta_1, gaveta_2 = balcao
    order_ref = _venda(gaveta_1, crid="sem-gaveta")
    assert not (Order.objects.get(ref=order_ref).data.get("pos") or {}).get("terminal_ref")

    recusa = None
    try:
        pos_service.cancel_recent_order(order_ref=order_ref, actor="pos:marina")
    except OperatorRefusal as exc:
        recusa = exc

    assert recusa is not None, "com duas gavetas, a devolução escolheu uma em silêncio"
    assert recusa.code == "pos_refund_terminal_ambiguous"
    assert "não foi cancelada" in recusa.message
    assert "Devolvi em dinheiro" in recusa.recovery
    assert Order.objects.get(ref=order_ref).status != Order.Status.CANCELLED
    assert not Entry.objects.filter(kind=Entry.Kind.REFUND).exists()
    assert cash.balance(gaveta_2) == 10000


def test_venda_com_gaveta_registrada_devolve_dela_mesmo_com_duas_gavetas(
    balcao, django_capture_on_commit_callbacks
):
    gaveta_1, gaveta_2 = balcao
    order_ref = _venda(gaveta_2, crid="com-gaveta", terminal_ref="balcao-2")

    with django_capture_on_commit_callbacks(execute=True):
        pos_service.cancel_recent_order(order_ref=order_ref, actor="pos:marina")

    refund = Entry.objects.get(kind=Entry.Kind.REFUND)
    assert refund.shift == gaveta_2
    assert cash.balance(gaveta_2) == 10000
    assert cash.balance(gaveta_1) == 10000


def test_gaveta_da_venda_desativada_recusa_dizendo_que_foi_desativada(balcao):
    gaveta_1, gaveta_2 = balcao
    Terminal.objects.create(ref="balcao-3")
    order_ref = _venda(gaveta_2, crid="gaveta-desativada", terminal_ref="balcao-2")
    Terminal.objects.filter(ref="balcao-2").update(is_active=False)

    with pytest.raises(OperatorRefusal) as exc:
        pos_service.cancel_recent_order(order_ref=order_ref, actor="pos:marina")

    assert exc.value.code == "pos_refund_terminal_ambiguous"
    assert "foi desativado" in exc.value.message
    # A tela mostra o motivo e a saída juntos: a saída não repete a causa.
    assert "desativado" not in exc.value.recovery
    assert exc.value.recovery.startswith("Cancele pelo Gestor de pedidos")
    assert not Entry.objects.filter(kind=Entry.Kind.REFUND).exists()
