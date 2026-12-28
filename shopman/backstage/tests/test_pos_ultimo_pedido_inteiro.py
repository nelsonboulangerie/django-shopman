"""O "Último pedido" do cliente chega inteiro ao PDV: a lista parava no oitavo item, calada."""

from __future__ import annotations

from types import SimpleNamespace

from shopman.backstage.projections.pos import customer_history_summary


def test_o_ultimo_pedido_traz_todos_os_itens(monkeypatch):
    from shopman.orderman.services import CustomerOrderHistoryService

    items = [{"sku": f"P{n}", "name": f"Produto {n}", "qty": 1, "unit_price_q": 500} for n in range(12)]
    items.append({"sku": "__DELIVERY_FEE__", "name": "Taxa de entrega", "qty": 1, "unit_price_q": 700})
    monkeypatch.setattr(CustomerOrderHistoryService, "get_customer_stats", lambda ref: SimpleNamespace(
        total_orders=1, total_spent_q=6700, average_order_q=6700, last_order_at=None))
    monkeypatch.setattr(CustomerOrderHistoryService, "list_customer_orders", lambda ref, limit: [SimpleNamespace(items=items)])

    summary = customer_history_summary("CLI-ANA")

    assert [item["sku"] for item in summary["last_order_items"]] == [f"P{n}" for n in range(12)]
