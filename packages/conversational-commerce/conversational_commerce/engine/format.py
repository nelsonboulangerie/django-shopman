"""Formatação neutra dos valores de lastro. A casa troca pela dela (moeda, data, língua)."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Any


def money_text(value: Any) -> str:
    """``{"price_minor": 450, "currency": "XTS"}`` → ``XTS 4.50`` (duas casas, neutro)."""
    if not isinstance(value, Mapping) or "price_minor" not in value or "currency" not in value:
        raise ValueError("valor sem price_minor e currency")
    amount = (Decimal(value["price_minor"]) / 100).quantize(Decimal("0.01"))
    return f"{value['currency']} {amount}"


def done_text(value: Any) -> str:
    """O estado do recibo dito como efeito: ``success`` → ``Done.`` (a casa diz na língua dela)."""
    return {"success": "Done."}.get(str(value), str(value))


def items_text(value: Any) -> str:
    """As linhas dos termos: ``2 × Item A: XTS 9.00``, uma por linha. O nome vem do fato do item."""
    if not isinstance(value, (list, tuple)):
        raise ValueError("itens sem lista")
    return "\n".join(f"{line['quantity']} × {line.get('name') or line['ref']}: {money_text(line['line_total'])}"
                     for line in value)


def listed_items_text(value: Any) -> str:
    """As linhas numa frase, sem preço: ``2 × Item A, 1 × Item B`` (o pedido que se cancela, o que se acrescenta)."""
    if not isinstance(value, (list, tuple)):
        raise ValueError("itens sem lista")
    return ", ".join(f"{line['quantity']} × {line.get('name') or line['ref']}" for line in value)


def money_facts_text(value: Any) -> str:
    """O dinheiro que o recibo diz em fatos (``total=1500,…``): ``New total: XTS 15.00.`` (a casa diz na dela)."""
    facts = dict(part.split("=", 1) for part in str(value).split(",") if "=" in part)
    if "total" not in facts:
        raise ValueError("dinheiro sem total")
    return f"New total: {money_text({'price_minor': int(facts['total']), 'currency': facts.get('currency', 'XTS')})}."


def fulfillment_text(value: Any) -> str:
    """O recebimento dos termos: o modo e, quando há, o começo da janela (instante canônico)."""
    if not isinstance(value, Mapping) or "mode" not in value:
        raise ValueError("recebimento sem modo")
    start = value.get("window_start")
    return f"{value['mode']} from {start}" if start else str(value["mode"])


def conditions_text(value: Any) -> str:
    """As condições dos termos, ``código: valor``; nenhuma vira texto vazio."""
    if not isinstance(value, Mapping):
        raise ValueError("condições sem mapa")
    return "; ".join(f"{code}: {item}" for code, item in value.items())


def options_text(value: Any) -> str:
    """Uma lista de opções (forma de pagamento, condição que falta), em texto neutro."""
    if not isinstance(value, (list, tuple)):
        raise ValueError("opções sem lista")
    return ", ".join(str(option) for option in value)


def reading_text(value: Any) -> str:
    """A leitura que o agente repete para confirmar, em texto neutro: ``choose_fulfillment date=…, time=…``.
    A casa troca pelas palavras dela (as do recibo do mesmo ato)."""
    acts = value.get("acts") if isinstance(value, Mapping) else None
    if not acts:
        raise ValueError("leitura sem ato")
    return "; ".join(" ".join([str(act["act"]), *(f"{key}={item}" for key, item in sorted(dict(act.get("fields") or {})
                                                                                           .items()))])
                     for act in acts)


def orders_text(value: Any) -> str:
    """A situação do pedido em texto neutro: ``Order R1: status``, um por linha; nenhum, ``No orders found.``."""
    orders = value.get("orders") if isinstance(value, Mapping) else None
    if not isinstance(orders, (list, tuple)):
        raise ValueError("situação sem a lista de pedidos")
    if not orders:
        return f"No order {value['asked']} found." if value.get("asked") else "No orders found."
    return "\n".join(f"Order {order['ref']}: {order.get('status', '')}" for order in orders)


def elsewhere_text(value: Any) -> str:
    """O outro canal onde a sacola está: ``web`` → ``on web`` (a casa diz o nome do canal na língua dela)."""
    return f"on {value}"


def count_text(value: Any) -> str:
    """Quanto há na sacola do outro canal: ``{"items": 3}`` → ``3 items``; com item de peso, as linhas."""
    if not isinstance(value, Mapping) or "lines" not in value:
        raise ValueError("contagem sem linhas")
    items = value.get("items")
    if isinstance(items, int):
        return f"{items} item" if items == 1 else f"{items} items"
    return f"{value['lines']} product" if value["lines"] == 1 else f"{value['lines']} products"


def arrived_text(value: Any) -> str:
    """A sacola do outro canal chegou: ``1`` agora, ``again`` já tinha chegado (a casa diz na língua dela)."""
    return "The items are already here." if str(value) == "again" else "I brought the items here."


DEFAULT_FORMATTERS = {"price": money_text, "price_a": money_text, "price_b": money_text, "total": money_text,
                      "done": done_text, "noted": done_text, "items": items_text, "fulfillment": fulfillment_text,
                      "conditions": conditions_text, "reading": reading_text, "payment_method": options_text, "missing": options_text,
                      "delivery_address_details": options_text, "orders": orders_text, "order_items": listed_items_text,
                      "added_items": listed_items_text, "balance": money_text, "before": money_text,
                      "after": money_text, "money": money_facts_text,
                      "elsewhere": elsewhere_text, "count": count_text, "subtotal": money_text,
                      "arrived": arrived_text}
