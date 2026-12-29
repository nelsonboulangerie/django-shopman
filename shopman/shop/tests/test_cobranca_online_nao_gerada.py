"""A cobrança da Loja ou da Concierge que não nasce tem prazo, e a tela sai do estado dela (DEV-2026-1862)."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

import pytest
from django.utils import timezone
from shopman.orderman.models import Directive, Order
from shopman.payman import PaymentService

from shopman.shop.adapters import payment_mock, payment_stripe
from shopman.shop.directives import PAYMENT_TIMEOUT
from shopman.shop.handlers.payment_timeout import PaymentTimeoutHandler
from shopman.shop.models import Channel, Shop
from shopman.shop.projections.order_tracking import build_tracking
from shopman.shop.services import payment as payment_service
from shopman.shop.services import payment_status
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
    assert (first := _deadlines(order).first()), "o pedido sem Pix ficou sem prazo"
    _fail(order)
    assert list(_deadlines(order).values_list("pk", "available_at")) == [(first.pk, first.available_at)]


def test_o_pix_que_nasce_na_segunda_tentativa_vale_o_prazo_dele():
    order = _order()
    _fail(order)
    assert (hold := _deadlines(order).first()), "o pedido sem Pix ficou sem prazo"
    payment_service.initiate(order)
    order.refresh_from_db()
    assert order.data["payment"].get("copy_paste") or order.data["payment"].get("qr_code")

    _expire(hold)
    PaymentTimeoutHandler().handle(message=hold, ctx={})
    order.refresh_from_db()
    assert order.status == Order.Status.NEW, "o prazo da falha cancelou um pedido com Pix vivo"
    assert _deadlines(order).filter(payload__intent_ref=order.data["payment"]["intent_ref"]).exists()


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
    assert (hold := _deadlines(order).first()), "o pedido sem Pix ficou sem prazo"
    order.data = {**order.data, "payment": {"method": "cash", "collection": "on_delivery"}}
    order.save(update_fields=["data"])

    _expire(hold)
    PaymentTimeoutHandler().handle(message=hold, ctx={})
    order.refresh_from_db()
    assert order.status == Order.Status.NEW


def _sells_by_pix_and_card(order: Order) -> Order:
    channel = Channel.objects.get(ref=order.channel_ref)
    channel.config = {**(channel.config or {}), "payment": {"method": ["pix", "card"], "timing": "at_commit"}}
    channel.save(update_fields=["config"])
    return order


def _charged(method: str, *, minutes: int = 8, status: str = "pending", **payment) -> Order:
    order = _sells_by_pix_and_card(_order())
    intent = PaymentService.create_intent(order_ref=order.ref, amount_q=1500, method=method, gateway="mock")
    if status != "pending":
        PaymentService.authorize(intent.ref)
    if status == "captured":
        PaymentService.capture(intent.ref)
    expires_at = (timezone.now() + timedelta(minutes=minutes)).isoformat()
    order.data["payment"] = {"method": method, "intent_ref": intent.ref, "expires_at": expires_at, **payment}
    order.save(update_fields=["data"])
    return order


def _timer(order: Order, *, minutes: int, intent_ref: str = "", **payload) -> Directive:
    at = timezone.now() + timedelta(minutes=minutes)
    return Directive.objects.create(
        topic=PAYMENT_TIMEOUT, available_at=at,
        dedupe_key=f"{PAYMENT_TIMEOUT}:{order.ref}:{payload.get('reason') or intent_ref}",
        payload={"order_ref": order.ref, "intent_ref": intent_ref, "expires_at": at.isoformat(), **payload},
    )


_CODE, _URL, _FAILED = {"copy_paste": "000201"}, {"checkout_url": "https://pagar.test/x"}, {"error": "gateway fora"}
_RETRY = ("payment_retry", ["retry_payment"])
_RETRY_OR_PIX = ("payment_retry", ["retry_payment", "pay_with_pix"])

#: Estado da cobrança × forma × tela (vazia: a bola não é do cliente) × frase se o prazo acabar.
STANDINGS = [
    ("unborn", "pix", {}, ("", []), "payment_deadline_passed"),
    ("waiting", "pix", {**_CODE, "intent": 8}, ("payment_pix_ready", ["copy_pix"]), "pix_expired"),
    ("expired", "pix", {**_CODE, "intent": -1}, ("payment_expired", []), "pix_expired"),
    ("failed", "pix", _FAILED, _RETRY, "payment_deadline_passed"),
    ("failed", "pix", {**_FAILED, "intent": 8}, _RETRY, "payment_deadline_passed"),
    ("paid", "pix", {**_CODE, "intent": 8, "status": "captured"}, ("payment_confirmed", []), None),
    ("unborn", "card", {}, _RETRY, "payment_deadline_passed"),
    ("waiting", "card", {**_URL, "intent": 8}, ("payment_card_ready", ["pay_card"]), "payment_deadline_passed"),
    ("expired", "card", {**_URL, "intent": -1}, ("payment_expired", []), "payment_deadline_passed"),
    ("failed", "card", _FAILED, _RETRY_OR_PIX, "payment_deadline_passed"),
    ("failed", "card", {**_FAILED, "intent": 8}, _RETRY_OR_PIX, "payment_deadline_passed"),
    ("paid", "card", {**_URL, "intent": 8, "status": "authorized"}, ("payment_authorized", []), None),
]


def _assert_standing(state: str, method: str, fields: dict, screen: tuple, reason_key: str | None) -> Order:
    facts = {k: v for k, v in fields.items() if k not in {"intent", "status"}}
    if "intent" in fields:
        order = _charged(method, minutes=fields["intent"], status=fields.get("status", "pending"), **facts)
    else:
        order = _sells_by_pix_and_card(_order(payment={"method": method, **facts}))
    if state == "failed" and "intent" not in fields:
        _timer(order, minutes=8, reason="charge_not_created")

    read = getattr(payment_status, "charge_state", None)
    assert read is not None, "ninguém responde em que pé está a cobrança"
    assert read(order) == state
    promise = build_tracking(order).promise
    invites = promise.state.startswith("payment_")
    assert ((promise.state, [a.ref for a in promise.actions]) if invites else ("", [])) == screen
    if state in {"waiting", "failed"}:
        assert promise.deadline_at and promise.deadline_at == payment_status.charge_deadline(order)
    if reason_key:
        assert payment_status.deadline_reason_key(order) == reason_key
    return order


@pytest.mark.parametrize(("state", "method", "fields", "screen", "reason_key"), STANDINGS)
def test_a_tela_o_prazo_e_a_frase_saem_do_estado_da_cobranca(state, method, fields, screen, reason_key):
    _assert_standing(state, method, fields, screen, reason_key)


def test_revisor_1_a_varredura_arma_a_falha_que_tem_prazo_velho_de_outra_cobranca():
    order = _order(payment={"method": "pix", **_FAILED})
    old = _timer(order, minutes=120, intent_ref="OLD-INTENT")

    assert rearm_charge_deadlines() == 1, "o prazo de outra cobrança escondeu o pedido da varredura"
    old.refresh_from_db()
    assert old.status == Directive.Status.DONE, "o prazo velho ficou convivendo com o novo"
    assert _deadlines(order).filter(status=Directive.Status.QUEUED, payload__reason="charge_not_created").count() == 1


def test_revisor_2_a_tela_mostra_o_prazo_que_cancela_e_nao_o_de_outra_cobranca():
    order = _order()
    _timer(order, minutes=2, intent_ref="OLD-INTENT")
    _fail(order)
    assert (hold := _deadlines(order).filter(payload__reason="charge_not_created").first()), "o pedido sem Pix ficou sem prazo"
    assert build_tracking(order).promise.deadline_at == hold.available_at.isoformat()


def test_revisor_3_o_pix_que_caiu_antes_do_codigo_nao_venceu():
    order = _charged("pix", minutes=-1, **_FAILED)
    hold = _timer(order, minutes=-1, reason="charge_not_created")
    with patch.object(payment_service, "settle_from_gateway", return_value="unpaid"):
        PaymentTimeoutHandler().handle(message=hold, ctx={})
    order.refresh_from_db()
    assert order.status == Order.Status.CANCELLED
    assert order.data["cancellation_reason_key"] == "payment_deadline_passed"


def test_revisor_4_o_cartao_que_caiu_antes_do_link_sai_por_pix():
    order = _assert_standing("failed", "card", {**_FAILED, "intent": 8}, _RETRY_OR_PIX, "payment_deadline_passed")

    with patch.object(payment_stripe, "_get_stripe"):  # o Stripe nunca devolveu nada desta cobrança
        assert payment_service.switch_declined_card_to_pix(order), "a tela ofereceu o Pix e a troca recusou"
    order.refresh_from_db()
    assert order.data["payment"]["method"] == "pix"
    assert _deadlines(order).filter(status=Directive.Status.QUEUED).count() == 1, "sobrou mais de um prazo vivo"
