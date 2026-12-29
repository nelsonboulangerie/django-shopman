"""Storefront order read and customer-facing order mutation service."""

from __future__ import annotations

from shopman.shop.services import customer_orders
from shopman.storefront.identity import knows_only_the_number

ACCESS_FULL = customer_orders.ACCESS_FULL
ACCESS_CAPABILITY = customer_orders.ACCESS_CAPABILITY
ACCESS_NUMBER = customer_orders.ACCESS_NUMBER


def get_order(ref: str):
    return customer_orders.get_order(ref)


def get_accessible_order(request, ref: str):
    return customer_orders.get_accessible_order(request, ref)


def grant_order_access(request, order_ref: str) -> None:
    customer_orders.grant_order_access(request, order_ref)


def get_accessible_order_with_mode(request, ref: str):
    """O pedido e o modo de acesso, com a força da identidade desta sessão.

    A conta dona do pedido abre tudo quando a sessão confirmou quem é. Sabendo só o
    número, vale a mesma régua dos endereços salvos (D3a): vê o pedido, paga e compra de
    novo; endereço completo e cancelamento esperam o código. O pedido feito neste
    navegador segue inteiro: foi ele que digitou o endereço.
    """
    order, mode = customer_orders.get_accessible_order_with_mode(request, ref)
    if mode == ACCESS_FULL and knows_only_the_number(request):
        made_here = request.session.get(customer_orders.ORDER_ACCESS_SESSION_KEY) or []
        if str(ref) not in {str(item) for item in made_here}:
            return order, ACCESS_NUMBER
    return order, mode


def grant_order_capability(request, ref: str, cap: str) -> bool:
    return customer_orders.grant_order_capability(request, ref, cap)


def customer_can_access_order(customer_info, order) -> bool:
    return customer_orders.customer_can_access_order(customer_info, order)


def active_order_count_for_phone(phone: str) -> int:
    return customer_orders.active_order_count_for_phone(phone)


def active_order_count_for_customer(
    *,
    customer_ref: str | None = None,
    phone: str | None = None,
) -> int:
    return customer_orders.active_order_count_for_customer(
        customer_ref=customer_ref,
        phone=phone,
    )


def order_count_for_customer(
    *,
    customer_ref: str | None = None,
    phone: str | None = None,
) -> int:
    return customer_orders.order_count_for_customer(
        customer_ref=customer_ref,
        phone=phone,
    )


def order_history_for_phone(phone: str, *, limit: int = 20) -> list[dict]:
    from shopman.storefront.presentation import account as account_presentation

    return account_presentation.order_history_for_phone(phone, limit=limit)


def order_history_for_customer(
    *,
    customer_ref: str | None = None,
    phone: str | None = None,
    filter_param: str = "todos",
    limit: int = 20,
) -> list[dict]:
    from shopman.storefront.presentation import account as account_presentation

    return account_presentation.order_history_for_customer(
        customer_ref=customer_ref,
        phone=phone,
        filter_param=filter_param,
        limit=limit,
    )


def find_order(ref: str):
    return customer_orders.find_order(ref)


def last_reorder_context(*, customer_uuid, min_days: int) -> tuple[str | None, list[dict]]:
    """Return the last concluded order ref and its items for the reorder offer."""
    return customer_orders.last_reorder_context(customer_uuid=customer_uuid, min_days=min_days)


def payment_status(order) -> str:
    return customer_orders.get_payment_status(order)


def payment_is_sufficient(order) -> bool:
    from shopman.shop.services import payment as payment_service

    return payment_service.has_sufficient_captured_payment(order)


def resolve_payment_timeout_if_due(order) -> bool:
    return customer_orders.resolve_payment_timeout_if_due(order)


def resolve_confirmation_timeout_if_due(order) -> bool:
    return customer_orders.resolve_confirmation_timeout_if_due(order)


def resolve_delivery_auto_complete_if_due(order) -> bool:
    return customer_orders.resolve_delivery_auto_complete_if_due(order)


def reconcile_payment_with_gateway_if_due(order) -> bool:
    from shopman.shop.services import payment as payment_service

    return payment_service.reconcile_with_gateway_if_due(order)


def resolve_timeouts_if_due(order) -> bool:
    confirmation_resolved = customer_orders.resolve_confirmation_timeout_if_due(order)
    payment_resolved = customer_orders.resolve_payment_timeout_if_due(order)
    delivery_resolved = customer_orders.resolve_delivery_auto_complete_if_due(order)
    return confirmation_resolved or payment_resolved or delivery_resolved


def payment_is_due(order) -> bool:
    return customer_orders.payment_is_due(order)


def ensure_payment_intent(order) -> bool:
    return customer_orders.ensure_payment_intent(order)


def check_payment(order) -> None:
    """Comando do acompanhamento: conferir com o gateway e preparar a cobrança que falta."""
    reconcile_payment_with_gateway_if_due(order)
    ensure_payment_intent(order)


def switch_declined_card_to_pix(order) -> bool:
    return customer_orders.switch_declined_card_to_pix(order)


def mock_confirm_payment(order) -> bool:
    return customer_orders.mock_confirm_payment(order)


def is_cancelled(order) -> bool:
    return customer_orders.is_cancelled(order)


def can_cancel(order) -> bool:
    return customer_orders.can_cancel(order)


def cancel(order) -> bool:
    return customer_orders.cancel(order)


def confirm_received(order) -> bool:
    return customer_orders.confirm_received(order)



def add_reorder_items(request, order, *, cart_service=None) -> list[str]:
    if cart_service is None:
        from shopman.storefront.cart import CartService

        cart_service = CartService
    return customer_orders.add_reorder_items(request, order, cart_service=cart_service)
