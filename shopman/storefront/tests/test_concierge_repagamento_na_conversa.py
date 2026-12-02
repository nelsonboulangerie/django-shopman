"""OC-12: pagar de novo pela conversa (Etapa III omnicanal, DEV-2026-085).

O que sobra depois do corte O7: a regra da casa R6 ("registrado" só com pedido) aceita como
recibo o pedido que a consulta ou a cobrança refeita leram do domínio.
"""

from __future__ import annotations

from datetime import timedelta

from django.utils import timezone
from shopman.orderman.models import Order
from shopman.payman import PaymentService
from shopman.payman.models import PaymentIntent

from shopman.storefront.tests.test_concierge_pix_e_cartao_na_conversa import CHECKOUT_URL


def test_the_order_read_from_the_domain_is_a_receipt_for_registered():
    """"Seu pedido está registrado" (a frase da página na cobrança que não nasceu) é fato
    quando a consulta ou a cobrança refeita leram o pedido; sem pedido achado, não é (R6)."""
    from shopman.storefront.concierge import house_rules
    from shopman.storefront.concierge.turn_outcome import TurnOutcome

    def receipts(*events):
        return house_rules.receipts_for(TurnOutcome(reply_text="", tool_events=list(events)))

    assert receipts({"name": "order_status", "ok": True, "order_found": True}) == {house_rules.ORDER}
    assert receipts({"name": "repay_order", "ok": True, "order_found": True}) == {house_rules.ORDER}
    assert receipts({"name": "order_status", "ok": True, "order_found": False}) == frozenset()
    assert receipts({"name": "order_status", "ok": True}) == frozenset()


def _live_intents(order) -> list[PaymentIntent]:
    return list(PaymentIntent.objects.filter(order_ref=order.ref, status__in=["pending", "authorized"]))


def _card_order(order, *, declined: bool) -> PaymentIntent:
    """O pedido passa a ser de cartão, com o link aberto (e a última tentativa recusada)."""
    for intent in _live_intents(order):
        PaymentService.cancel(intent.ref, reason="test_card")
    card = PaymentService.create_intent(order_ref=order.ref, amount_q=order.total_q, method="card")
    payment = {
        "method": "card",
        "intent_ref": card.ref,
        "idempotency_key": "oc12-card",
        "checkout_url": CHECKOUT_URL,
        "expires_at": (timezone.now() + timedelta(minutes=30)).isoformat(),
    }
    if declined:
        payment["last_decline"] = {"code": "card_declined", "at": timezone.now().isoformat()}
    Order.objects.filter(pk=order.pk).update(data={**order.data, "payment": payment})
    return card
