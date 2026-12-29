# ruff: noqa: F811
"""Acrescentar a pedido já feito pela Concierge (OBS0310-P, dono 03/10/2026).

"Se é possível fazer dentro dos guardrails do sistema, via PDV, por que a
Concierge não poderia fazer?" O que se prova aqui:

- dentro da etapa: a pergunta de uma linha traz os dados do sistema (itens,
  pedido, total novo, saldo) e só o "sim" aplica, pelo MESMO serviço do PDV
  (``order_edit``), com o histórico "Itens acrescentados pela Concierge a pedido
  do cliente"; o cliente recebe UMA mensagem (a resposta leva o total novo e o
  destino da diferença, e o aviso ``order_updated`` não sai);
- pedido pago: a diferença vira saldo a receber, como no balcão;
- fora da etapa, NFC-e autorizada, iFood, sem estoque: nada muda, o motivo é o
  verdadeiro; no pedido do dia, a oferta de pedido novo; na encomenda, a equipe
  já chamada na mesma mensagem (handoff de verdade);
- pedido de outra pessoa: não é achado;
- o valor mudou entre a pergunta e o "sim": pergunta de novo.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone
from shopman.orderman.models import Directive, Order, OrderItem
from shopman.payman import PaymentService

from shopman.shop.models import ConversationMessage
from shopman.shop.services import order_composition, order_edit, payment, stock
from shopman.shop.tests.fiscal_document_support import note_like_mirror
from shopman.storefront.concierge import order_addition
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401  (fixtures)
    CHANNEL,
    SKU,
    conversation,
    ctx,
    customer,
    surface,
)

pytestmark = pytest.mark.django_db

PRICE_Q = 90


def _order(ref: str, owner_ref: str, *, offset: int = 0, qty: int = 2, status=Order.Status.ACCEPTED,
           channel: str = CHANNEL, **data) -> Order:
    day = timezone.localdate() + timedelta(days=offset)
    total = PRICE_Q * qty
    order = Order.objects.create(
        ref=ref,
        channel_ref=channel,
        session_key=f"SESS-{ref}",
        status=status,
        snapshot={"items": [{"line_id": "L1", "sku": SKU, "name": "Pão Francês", "qty": qty, "unit_price_q": PRICE_Q}]},
        data={
            "customer_ref": owner_ref,
            "fulfillment_type": "pickup",
            "payment": {"method": "cash"},
            "delivery_date": day.isoformat(),
            "delivery_time_slot": "slot-09",
            **data,
        },
        total_q=total,
    )
    OrderItem.objects.create(
        order=order, line_id="L1", sku=SKU, name="Pão Francês", qty=qty, unit_price_q=PRICE_Q, line_total_q=total,
    )
    if channel != "ifood":
        stock.hold(order)
    order.refresh_from_db()
    if "nfce_access_key" in data:
        note_like_mirror(order, data)
    return order


def _paid_cash(order, amount_q: int) -> None:
    intent = PaymentService.settle(order.ref, amount_q, "cash", idempotency_key=f"test:{order.ref}:cash")
    data = dict(order.data)
    data["payment"] = {**(data.get("payment") or {}), "method": "cash", "intent_ref": intent.ref}
    order.data = data
    order.save(update_fields=["data", "updated_at"])


def _unchanged(order) -> bool:
    order.refresh_from_db()
    return not order_composition.is_adjusted(order) and not order.events.filter(type="order_edited").exists()


def _notices(order):
    return Directive.objects.filter(
        topic="notification.send", payload__order_ref=order.ref, payload__template="order_updated",
    )


# ── Dentro da etapa ───────────────────────────────────────────────────


def test_inside_the_stage_asks_with_system_data_and_applies_only_on_yes(ctx, customer):
    order = _order("NB-ADD-1", customer.ref)
    _paid_cash(order, 180)

    asked = order_addition.propose(ctx.conversation, order_ref="NB-ADD-1", additions=[{"sku": SKU, "qty": 2}])

    assert asked.code == "asked"
    assert asked.text == (
        "Acrescento 2 Pão Francês ao pedido NB-ADD-1, retirada hoje a partir das 9h? "
        "Total novo R$ 3,60, saldo a pagar R$ 1,80. Responda sim ou não."
    )
    assert asked.pending["kind"] == "confirm_add" and asked.pending["total_q"] == 360
    # A pergunta não muda nada.
    assert _unchanged(order)

    done = order_addition.apply(ctx.conversation, asked.pending)

    assert done.code == "added"
    assert done.text == (
        "Pronto, acrescentei 2 Pão Francês ao pedido NB-ADD-1. "
        "O novo total é R$ 3,60. A diferença de R$ 1,80 fica para a retirada. 💛"
    )
    order.refresh_from_db()
    record = order_composition.adjustment(order)
    assert record["source"] == order_edit.CONCIERGE_SOURCE and record["event_id"] == "concierge-edit:NB-ADD-1:1"
    assert order_composition.effective_total_q(order) == 360
    # O selado continua intacto.
    assert order.total_q == 180
    # Pedido pago: a diferença é saldo a receber, como no balcão.
    assert payment.balance_due_q(order) == 180
    # Histórico: quem fez e a frase do cliente.
    event = order.events.get(type="order_edited")
    assert event.actor == "concierge" and event.payload["source"] == "concierge:add"
    from shopman.backstage.projections.order_queue import _build_timeline

    labels = [row.label for row in _build_timeline(order)]
    assert "Itens acrescentados pela Concierge a pedido do cliente" in labels
    # A conversa registra para quem lê no Admin. Uma mensagem só ao cliente: a da
    # Concierge; o aviso ``order_updated`` não sai nesse caso.
    assert ConversationMessage.objects.filter(
        conversation=ctx.conversation, kind=ConversationMessage.Kind.NOTE,
        text__startswith="Itens acrescentados pela Concierge a pedido do cliente",
    ).exists()
    assert not _notices(order).exists()


def test_the_second_addition_says_what_was_paid_and_what_is_missing(ctx, customer):
    order = _order("NB-ADD-PARTE", customer.ref)
    _paid_cash(order, 180)
    for _ in range(2):
        order.refresh_from_db()
        asked = order_addition.propose(ctx.conversation, order_ref="NB-ADD-PARTE", additions=[{"sku": SKU, "qty": 1}])
        done = order_addition.apply(ctx.conversation, asked.pending)

    assert "O novo total é R$ 3,60. Já pago R$ 1,80. Falta R$ 1,80, a pagar na retirada. 💛" in done.text


def test_value_changed_between_question_and_yes_asks_again(ctx, customer):
    order = _order("NB-ADD-2", customer.ref)
    asked = order_addition.propose(ctx.conversation, order_ref=order.ref, additions=[{"sku": SKU, "qty": 1}])
    stale = {**asked.pending, "total_q": asked.pending["total_q"] - 10}

    again = order_addition.apply(ctx.conversation, stale)

    assert again.code == "asked" and again.pending["total_q"] == asked.pending["total_q"]
    assert _unchanged(order)


# ── Fora da etapa e portas fechadas ───────────────────────────────────


def test_ready_order_refuses_with_the_true_reason_and_offers_a_new_order(ctx, customer):
    order = _order("NB-ADD-3", customer.ref, status=Order.Status.READY)

    refused = order_addition.propose(ctx.conversation, order_ref=order.ref, additions=[{"sku": SKU, "qty": 2}])

    assert refused.code == "refused"
    assert refused.text == (
        "O pedido NB-ADD-3 já está pronto, e aí não dá mais para acrescentar itens nele. "
        "Quer que eu faça um pedido novo com 2 Pão Francês? Responda sim ou não."
    )
    assert refused.pending == {"kind": "confirm_new", "order_ref": order.ref, "item": "2 Pão Francês"}
    assert _unchanged(order)


def test_authorized_nfce_on_a_preorder_refuses_and_offers_the_team(ctx, customer):
    order = _order("NB-ADD-4", customer.ref, offset=3, nfce_access_key="4126" + "0" * 40)

    refused = order_addition.propose(ctx.conversation, order_ref=order.ref, additions=[{"sku": SKU, "qty": 2}])

    assert refused.code == "refused" and refused.handoff and refused.pending is None
    assert refused.text == (
        "A nota fiscal desse pedido já foi emitida, e aí não dá mais para acrescentar itens nele. "
        "Já chamei a equipe para ver isso com você."
    )
    assert "NB-ADD-4" in refused.handoff_reason and "2 Pão Francês" in refused.handoff_reason
    assert _unchanged(order)


def test_unread_payment_refuses_with_the_true_reason(ctx, customer, monkeypatch):
    order = _order("NB-ADD-LER", customer.ref, offset=3)
    monkeypatch.setattr(payment, "captured_balance_q", lambda *_args, **_kwargs: None)

    refused = order_addition.propose(ctx.conversation, order_ref=order.ref, additions=[{"sku": SKU, "qty": 2}])

    assert refused.code == "refused" and refused.handoff
    assert refused.text == (
        "Não consegui conferir o pagamento do pedido NB-ADD-LER agora. Já chamei a equipe para ver isso com você."
    )
    assert _unchanged(order)


def test_ifood_order_is_changed_on_ifood(ctx, customer):
    order = _order("NB-ADD-5", customer.ref, channel="ifood")

    refused = order_addition.propose(ctx.conversation, order_ref=order.ref, additions=[{"sku": SKU, "qty": 2}])

    assert refused.code == "refused" and "pelo próprio iFood" in refused.text
    assert _unchanged(order)


def test_out_of_stock_refuses_on_the_question(ctx, customer):
    order = _order("NB-ADD-6", customer.ref)  # 10 em estoque, 2 reservados por este pedido

    refused = order_addition.propose(ctx.conversation, order_ref=order.ref, additions=[{"sku": SKU, "qty": 50}])

    assert refused.code == "refused" and refused.text.startswith("50 Pão Francês está indisponível")
    assert _unchanged(order)


def test_stock_gone_between_question_and_yes_refuses_and_nothing_changes(ctx, customer):
    order = _order("NB-ADD-7", customer.ref)
    asked = order_addition.propose(ctx.conversation, order_ref=order.ref, additions=[{"sku": SKU, "qty": 8}])
    assert asked.code == "asked"
    # Outro pedido levou o resto antes do "sim".
    _order("NB-OTHER-7", "outro-cliente", qty=8)

    refused = order_addition.apply(ctx.conversation, asked.pending)

    assert refused.code == "refused" and "indisponível" in refused.text
    assert _unchanged(order)
    assert not _notices(order).exists()


def test_someone_elses_order_is_not_found(ctx, customer):
    order = _order("NB-ADD-8", "outro-cliente")

    refused = order_addition.propose(ctx.conversation, order_ref=order.ref, additions=[{"sku": SKU, "qty": 1}])

    assert refused.code == "refused" and refused.text.startswith("Não achei esse pedido entre os seus pedidos.")
    assert "NB-ADD-8" not in refused.text.split("?")[0].replace("Não achei esse pedido", "")
    assert _unchanged(order)
    # Nem com o "sim" forjado na memória.
    forged = {"kind": "confirm_add", "order_ref": order.ref, "add": [{"sku": SKU, "qty": 1}], "total_q": 270}
    assert order_addition.apply(ctx.conversation, forged).code == "refused"
    assert _unchanged(order)


def test_without_commercial_authority_nothing_changes(ctx, customer):
    order = _order("NB-ADD-9", customer.ref)
    ctx.conversation._commercial_authority = False

    refused = order_addition.propose(ctx.conversation, order_ref=order.ref, additions=[{"sku": SKU, "qty": 1}])

    assert refused.code == "refused" and refused.handoff
    assert _unchanged(order)
