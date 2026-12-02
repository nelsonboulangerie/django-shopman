"""OC-12: pagar de novo pela conversa (Etapa III omnicanal, DEV-2026-085).

O que sobra depois do corte O7: a regra da casa R6 ("registrado" só com pedido) aceita como
recibo o pedido que a consulta ou a cobrança refeita leram do domínio.
"""

from __future__ import annotations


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
