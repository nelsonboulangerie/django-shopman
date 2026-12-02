"""OC-05: Pix e cartão como ações de conversa (Etapa III omnicanal, DEV-2026-085).

O laudo da Etapa II (T2) mediu o rótulo que mente: na consulta, "Copiar código Pix"
apontava para a página do pedido. X3: no status escrito pelo executor, página abre como link,
comando vira frase de conversa ou some, e nunca sai ``/api/``.
"""

from __future__ import annotations

from shopman.storefront.concierge import tools

CHECKOUT_URL = "https://checkout.stripe.com/c/pay/cs_test_oc05"


def _no_copy_link(text: str) -> None:
    """X3: nenhuma linha com o rótulo da cópia apontando para um link."""
    for line in text.splitlines():
        assert not ("Copiar" in line and "http" in line), line


def test_x3_command_actions_become_conversation_or_vanish_and_pages_stay_links():
    """Pela natureza do destino: página abre como link; comando (POST/API) vira a frase da
    conversa quando a Nice sabe fazer, e some quando não sabe. Nunca ``/api/`` na resposta."""
    def action(ref, kind, href="", method="", label="Rótulo"):
        return {"ref": ref, "kind": kind, "label": label, "href": href, "method": method, "enabled": True}

    result = {"ok": True, "orders": [{
        "order_ref": "ORD-1", "title": "Recebemos seu pedido", "message": "", "total": "R$ 10,00",
        "tracking_url": "https://loja.example/pedido/ORD-1/",
        "actions": [
            action("cancel_order", "mutation", "/api/v1/orders/ORD-1/cancel/", "POST", "Cancelar pedido"),
            action("rate_order", "mutation", "/api/v1/orders/ORD-1/rating/", "POST", "Avaliar pedido"),
            action("api_get", "link", "https://loja.example/api/v1/orders/ORD-1/", "GET", "Ver dados"),
            action("pay_card", "external", CHECKOUT_URL, "", "Pagar com cartão"),
            action("track_courier", "external", "https://entregas.example/r/abc", "", "Ver o entregador"),
            action("no_href", "link", "", "", "Sem destino"),
        ],
    }]}

    rendered = tools.render_result("order_status", result)
    lines = rendered.splitlines()

    assert "/api/" not in rendered, rendered
    assert tools.CONVERSATION_EQUIVALENTS["cancel_order"] in lines
    assert "Avaliar pedido" not in rendered and "Ver dados" not in rendered and "Sem destino" not in rendered
    assert f"Pagar com cartão: {CHECKOUT_URL}" in lines
    assert "Ver o entregador: https://entregas.example/r/abc" in lines
    assert lines[-1] == "Acompanhar: https://loja.example/pedido/ORD-1/"
