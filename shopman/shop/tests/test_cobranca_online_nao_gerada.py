"""O Pix da Loja ou da Concierge que não nasce tem o prazo que ele teria (DEV-2026-1862).

Antes, só a venda do PDV ganhava o ``payment.timeout`` sem cobrança: o pedido da
Loja cuja Efí recusou a criação ficava NEW, com o estoque reservado, sem prazo
nenhum, até a varredura de 48 h das reservas.
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

import pytest
from django.utils import timezone
from shopman.orderman.models import Directive, Order

from shopman.shop.adapters import payment_mock
from shopman.shop.directives import PAYMENT_TIMEOUT
from shopman.shop.handlers.payment_timeout import PaymentTimeoutHandler
from shopman.shop.models import Channel, Shop
from shopman.shop.projections.order_tracking import build_tracking
from shopman.shop.services import payment as payment_service
from shopman.shop.services.pos_sale_recovery import rearm_charge_deadlines

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _shop():
    Shop.objects.get_or_create(name="Loja de teste", defaults={"brand_name": "Loja de teste"})


def _order(channel: str = "web", *, origin: str | None = None, payment: dict | None = None) -> Order:
    Channel.objects.get_or_create(ref=channel, defaults={"name": channel, "is_active": True})
    return Order.objects.create(
        ref=f"SEMPIX-{channel}-{Order.objects.count()}",
        channel_ref=channel,
        status=Order.Status.NEW,
        total_q=1500,
        handle_type="phone",
        handle_ref="+5543999990000",
        data={"origin_channel": origin or channel, "payment": payment or {"method": "pix"}},
    )


def _fail(order: Order) -> None:
    with patch.object(payment_mock, "create_intent", side_effect=RuntimeError("gateway fora")):
        payment_service.initiate(order)
    order.refresh_from_db()


def _deadlines(order: Order):
    return Directive.objects.filter(topic=PAYMENT_TIMEOUT, payload__order_ref=order.ref)


def _expire(directive: Directive) -> None:
    past = timezone.now() - timedelta(seconds=1)
    directive.payload = {**directive.payload, "expires_at": past.isoformat()}
    directive.available_at = past
    directive.save(update_fields=["payload", "available_at"])


@pytest.mark.parametrize("channel", ["web", "whatsapp"])
def test_o_pix_que_nao_nasce_tem_prazo_e_vencido_cancela(channel):
    order = _order(channel)
    _fail(order)

    assert _deadlines(order).count() == 1, "o pedido sem Pix ficou segurando o estoque sem prazo"
    deadline = _deadlines(order).get()
    minutes = payment_service._adapter_config(order, method="pix")["pix_timeout_minutes"]
    assert abs(deadline.available_at - timezone.now() - timedelta(minutes=minutes)) < timedelta(minutes=1)

    _expire(deadline)
    PaymentTimeoutHandler().handle(message=deadline, ctx={})
    order.refresh_from_db()
    assert order.status == Order.Status.CANCELLED
    # "O Pix venceu" seria falso: ele nunca existiu.
    assert order.data["cancellation_reason_key"] == "payment_deadline_passed"


def test_tentar_de_novo_sem_sucesso_nao_estica_o_prazo():
    order = _order()
    _fail(order)
    first = _deadlines(order).first()
    assert first is not None, "o pedido sem Pix ficou sem prazo"
    _fail(order)
    assert list(_deadlines(order).values_list("pk", "available_at")) == [(first.pk, first.available_at)]


def test_o_pix_que_nasce_na_segunda_tentativa_vale_o_prazo_dele():
    order = _order()
    _fail(order)
    hold = _deadlines(order).first()
    assert hold is not None, "o pedido sem Pix ficou sem prazo"
    payment_service.initiate(order)
    order.refresh_from_db()
    assert order.data["payment"].get("copy_paste") or order.data["payment"].get("qr_code")

    _expire(hold)
    PaymentTimeoutHandler().handle(message=hold, ctx={})
    order.refresh_from_db()
    assert order.status == Order.Status.NEW, "o prazo da falha cancelou um pedido com Pix vivo"
    assert _deadlines(order).filter(payload__intent_ref=order.data["payment"]["intent_ref"]).exists()


def test_o_acompanhamento_mostra_ate_quando_tentar():
    order = _order()
    _fail(order)
    promise = build_tracking(order).promise
    assert promise.state == "payment_retry"
    assert promise.deadline_at, "a tela pede para tentar de novo e não diz até quando"
    assert promise.deadline_at == _deadlines(order).get().available_at.isoformat()
    assert promise.deadline_kind == "payment"


def test_a_varredura_arma_o_pedido_que_ja_tinha_falhado_sem_prazo():
    stuck = _order(payment={"method": "pix", "error": "gateway fora"})
    waiting = _order(payment={"method": "pix"})  # ainda não foi cobrado: a fila, ou o aceite
    from_pos = _order("pdv", origin="pos", payment={"method": "pix", "error": "gateway fora"})
    counter = _order(payment={"method": "pix", "error": "x", "counter_pix": {"amount_q": 1500}})

    rearm_charge_deadlines()

    assert _deadlines(stuck).exists(), "o pedido preso seguiu sem prazo depois da varredura"
    for untouched in (waiting, from_pos, counter):
        assert not _deadlines(untouched).exists(), untouched.data
    assert rearm_charge_deadlines() == 0


def test_o_pix_do_balcao_que_nao_nasce_nao_vence_a_encomenda():
    order = _order(payment={"method": "pix", "counter_pix": {"amount_q": 1500}})
    _fail(order)
    assert not _deadlines(order).exists()


def test_o_pedido_que_passou_a_pagar_na_retirada_nao_cancela():
    order = _order()
    _fail(order)
    hold = _deadlines(order).first()
    assert hold is not None, "o pedido sem Pix ficou sem prazo"
    order.data = {**order.data, "payment": {"method": "cash", "collection": "on_delivery"}}
    order.save(update_fields=["data"])

    _expire(hold)
    PaymentTimeoutHandler().handle(message=hold, ctx={})
    order.refresh_from_db()
    assert order.status == Order.Status.NEW


def _failed_with_pix_available() -> Order:
    order = _order(payment={"method": "card"})
    channel = Channel.objects.get(ref=order.channel_ref)
    channel.config = {**(channel.config or {}), "payment": {"method": ["pix", "card"], "timing": "at_commit"}}
    channel.save(update_fields=["config"])
    _fail(order)
    assert order.data["payment"].get("error"), "a cobrança do cartão deveria ter falhado ao nascer"
    return order


def test_o_cartao_que_nao_nasce_mostra_o_prazo_e_a_saida_por_pix():
    order = _failed_with_pix_available()
    hold = _deadlines(order).first()
    assert hold is not None, "o cartão que não nasceu ficou sem prazo"

    promise = build_tracking(order).promise
    assert promise.state == "payment_retry"
    assert promise.deadline_at == hold.available_at.isoformat()
    assert [action.ref for action in promise.actions] == ["retry_payment", "pay_with_pix"]


def test_quem_saiu_do_cartao_por_pix_nao_cai_no_prazo_do_cartao():
    order = _failed_with_pix_available()
    hold = _deadlines(order).first()
    assert hold is not None, "o cartão que não nasceu ficou sem prazo"

    assert payment_service.switch_declined_card_to_pix(order)
    order.refresh_from_db()
    pix_ref = order.data["payment"]["intent_ref"]
    assert order.data["payment"]["method"] == "pix"
    assert _deadlines(order).filter(payload__intent_ref=pix_ref).exists(), "o Pix nasceu sem o prazo dele"

    _expire(hold)
    PaymentTimeoutHandler().handle(message=hold, ctx={})
    order.refresh_from_db()
    assert order.status == Order.Status.NEW, "o prazo do cartão cancelou um pedido com Pix vivo"
