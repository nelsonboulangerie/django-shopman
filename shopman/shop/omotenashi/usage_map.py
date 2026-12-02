"""GERADO por `manage.py omotenashi_usage_map` — não edite à mão.

Snapshot do mapa chave↔tela (ver usage.py). O teste de deriva compara
este arquivo com o scan real e falha quando o consumo de copy muda.
"""

USAGE: dict[str, tuple[tuple[str, str, str], ...]] = {
    "ACCOUNT_DELETE_WARNING": (
        ("shopman/storefront/api/account.py", "Loja", "Conta do cliente"),
    ),
    "ACCOUNT_GREETING_PREFIX": (
        ("shopman/storefront/api/account.py", "Loja", "Conta do cliente"),
    ),
    "ACCOUNT_PAGE_TITLE": (
        ("shopman/storefront/api/account.py", "Loja", "Conta do cliente"),
    ),
    "ACCOUNT_TRUSTED_DEVICES_MESSAGE": (
        ("shopman/storefront/api/account.py", "Loja", "Conta do cliente"),
    ),
    "ADDRESSES_EMPTY": (
        ("shopman/storefront/api/account.py", "Loja", "Conta do cliente"),
    ),
    "AVAILABILITY_AVAILABLE": (
        ("shopman/storefront/presentation/status.py", "Loja", "Rótulos de status"),
    ),
    "AVAILABILITY_LOW_STOCK": (
        ("shopman/storefront/presentation/status.py", "Loja", "Rótulos de status"),
    ),
    "AVAILABILITY_PLANNED_OK": (
        ("shopman/storefront/presentation/status.py", "Loja", "Rótulos de status"),
    ),
    "AVAILABILITY_UNAVAILABLE": (
        ("shopman/storefront/presentation/status.py", "Loja", "Rótulos de status"),
    ),
    "BIRTHDAY_HERO_HEADING": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "BIRTHDAY_HERO_SUB": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "CART_CHECKOUT_BLOCK_CHANNEL": (
        ("shopman/storefront/presentation/checkout.py", "Loja", "Checkout"),
    ),
    "CART_CHECKOUT_BLOCK_EMPTY": (
        ("shopman/storefront/presentation/cart.py", "Loja", "Sacola"),
        ("shopman/storefront/presentation/checkout.py", "Loja", "Checkout"),
    ),
    "CART_CHECKOUT_BLOCK_MIN_ORDER": (
        ("shopman/storefront/presentation/cart.py", "Loja", "Sacola"),
    ),
    "CART_CHECKOUT_BLOCK_UNAVAILABLE": (
        ("shopman/storefront/presentation/cart.py", "Loja", "Sacola"),
    ),
    "CART_DISCOUNT_LABEL_TIME_WINDOW": (
        ("shopman/shop/modifiers.py", "Loja", "Preços e promoções"),
    ),
    "CART_EMPTY": (
        ("shopman/storefront/presentation/cart.py", "Loja", "Sacola"),
    ),
    "CART_UNAVAILABLE_BANNER": (
        ("shopman/storefront/presentation/cart.py", "Loja", "Sacola"),
    ),
    "CART_WAITLIST_NOTICE": (
        ("shopman/storefront/presentation/cart.py", "Loja", "Sacola"),
    ),
    "CART_WAITLIST_PLANNED_DATE": (
        ("shopman/storefront/presentation/cart.py", "Loja", "Sacola"),
    ),
    "CATALOG_EMPTY": (
        ("shopman/storefront/presentation/catalog.py", "Loja", "Cardápio"),
    ),
    "CHECKOUT_CLOSED_PREORDER_HINT": (
        ("shopman/storefront/api/views.py", "Loja", "Superfície geral"),
    ),
    "CHECKOUT_CONFIRM_CTA": (
        ("shopman/storefront/presentation/checkout.py", "Loja", "Checkout"),
    ),
    "CHECKOUT_GROUP_SAVINGS": (
        ("shopman/shop/modifiers.py", "Loja", "Preços e promoções"),
    ),
    "CHECKOUT_LOYALTY_SAVINGS_PREFIX": (
        ("shopman/storefront/presentation/checkout.py", "Loja", "Checkout"),
    ),
    "CHECKOUT_SWITCH_ACCOUNT_CONFIRM_CTA": (
        ("shopman/storefront/presentation/checkout.py", "Loja", "Checkout"),
    ),
    "CHECKOUT_SWITCH_ACCOUNT_KEEP_CTA": (
        ("shopman/storefront/presentation/checkout.py", "Loja", "Checkout"),
    ),
    "CHECKOUT_SWITCH_ACCOUNT_MESSAGE": (
        ("shopman/storefront/presentation/checkout.py", "Loja", "Checkout"),
    ),
    "CHECKOUT_SWITCH_ACCOUNT_TITLE": (
        ("shopman/storefront/presentation/checkout.py", "Loja", "Checkout"),
    ),
    "CHECKOUT_WHEN_REQUIRED": (
        ("shopman/storefront/presentation/checkout.py", "Loja", "Checkout"),
    ),
    "CONCIERGE_ADD_CONFIRM": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/order_addition.py", "WhatsApp", "Concierge: acrescentar a pedido já feito"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ADD_DONE": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/order_addition.py", "WhatsApp", "Concierge: acrescentar a pedido já feito"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ADD_REFUSED_NEW": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/order_addition.py", "WhatsApp", "Concierge: acrescentar a pedido já feito"),
    ),
    "CONCIERGE_ADD_REFUSED_TEAM": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/order_addition.py", "WhatsApp", "Concierge: acrescentar a pedido já feito"),
    ),
    "CONCIERGE_ALLERGY_ASK_WHICH": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/allergens.py", "WhatsApp", "Concierge: alergia e alérgenos"),
    ),
    "CONCIERGE_ALLERGY_PRODUCT_DECLARED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/allergens.py", "WhatsApp", "Concierge: alergia e alérgenos"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ALLERGY_PRODUCT_UNDECLARED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/allergens.py", "WhatsApp", "Concierge: alergia e alérgenos"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ALLERGY_TEAM_OFFER": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/allergens.py", "WhatsApp", "Concierge: alergia e alérgenos"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ALTERNATIVES": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/intents.py", "WhatsApp", "Concierge: várias perguntas numa mensagem"),
    ),
    "CONCIERGE_ASKED_UNAVAILABLE": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/intents.py", "WhatsApp", "Concierge: várias perguntas numa mensagem"),
    ),
    "CONCIERGE_CANCEL_CONFIRM": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/cancellation.py", "WhatsApp", "Concierge: cancelamento a pedido do cliente"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_CANCEL_DONE": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/cancellation.py", "WhatsApp", "Concierge: cancelamento a pedido do cliente"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_CANCEL_KEPT": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/cancellation.py", "WhatsApp", "Concierge: cancelamento a pedido do cliente"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_CART_ASK_QTY": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/intents.py", "WhatsApp", "Concierge: várias perguntas numa mensagem"),
    ),
    "CONCIERGE_CART_FULFILLMENT_NOTED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/order_closing.py", "WhatsApp", "Concierge: fechar o pedido na conversa"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_CART_NEXT": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/intents.py", "WhatsApp", "Concierge: várias perguntas numa mensagem"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_CART_NEXT_BATCH": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/intents.py", "WhatsApp", "Concierge: várias perguntas numa mensagem"),
    ),
    "CONCIERGE_CART_NOW": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/intents.py", "WhatsApp", "Concierge: várias perguntas numa mensagem"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_CART_NO_BATCH_ON_DAY": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/intents.py", "WhatsApp", "Concierge: várias perguntas numa mensagem"),
    ),
    "CONCIERGE_CART_REMOVED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/intents.py", "WhatsApp", "Concierge: várias perguntas numa mensagem"),
    ),
    "CONCIERGE_CART_UNAVAILABLE": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/intents.py", "WhatsApp", "Concierge: várias perguntas numa mensagem"),
    ),
    "CONCIERGE_CART_UPDATED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/intents.py", "WhatsApp", "Concierge: várias perguntas numa mensagem"),
    ),
    "CONCIERGE_CLOSE_ASK_ADDRESS": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/order_closing.py", "WhatsApp", "Concierge: fechar o pedido na conversa"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_CLOSE_ASK_DATE": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/order_closing.py", "WhatsApp", "Concierge: fechar o pedido na conversa"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_CLOSE_ASK_FULFILLMENT": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/order_closing.py", "WhatsApp", "Concierge: fechar o pedido na conversa"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_CLOSE_ASK_PAYMENT": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/order_closing.py", "WhatsApp", "Concierge: fechar o pedido na conversa"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_CLOSE_ASK_SLOT": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/order_closing.py", "WhatsApp", "Concierge: fechar o pedido na conversa"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_CLOSE_CONFIRM_CODE": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/order_closing.py", "WhatsApp", "Concierge: fechar o pedido na conversa"),
    ),
    "CONCIERGE_CLOSE_GAVE_UP": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/order_closing.py", "WhatsApp", "Concierge: fechar o pedido na conversa"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_CLOSE_NO_CASH": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/order_closing.py", "WhatsApp", "Concierge: fechar o pedido na conversa"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_CLOSE_NO_DELIVERY_AT": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/order_closing.py", "WhatsApp", "Concierge: fechar o pedido na conversa"),
    ),
    "CONCIERGE_CLOSE_NO_PICKUP_AT": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/order_closing.py", "WhatsApp", "Concierge: fechar o pedido na conversa"),
    ),
    "CONCIERGE_CLOSE_NO_SLOTS": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/order_closing.py", "WhatsApp", "Concierge: fechar o pedido na conversa"),
    ),
    "CONCIERGE_CLOSE_SLOT_REFUSED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/order_closing.py", "WhatsApp", "Concierge: fechar o pedido na conversa"),
    ),
    "CONCIERGE_COMPLAINT_HEARD": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/intents.py", "WhatsApp", "Concierge: várias perguntas numa mensagem"),
    ),
    "CONCIERGE_DELIVERY_FEE_ASK_ADDRESS": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/intents.py", "WhatsApp", "Concierge: várias perguntas numa mensagem"),
    ),
    "CONCIERGE_DISCOUNT_ABOVE_CAP": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/discount.py", "WhatsApp", "Concierge: desconto da casa"),
    ),
    "CONCIERGE_DISCOUNT_ALREADY_GIVEN": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/discount.py", "WhatsApp", "Concierge: desconto da casa"),
    ),
    "CONCIERGE_DISCOUNT_APPLIED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_DISCOUNT_COUPON_IN_USE": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/discount.py", "WhatsApp", "Concierge: desconto da casa"),
    ),
    "CONCIERGE_DISCOUNT_GRANTED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/discount.py", "WhatsApp", "Concierge: desconto da casa"),
    ),
    "CONCIERGE_DISCOUNT_NO_CART": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/discount.py", "WhatsApp", "Concierge: desconto da casa"),
    ),
    "CONCIERGE_DISCOUNT_OFFER": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_ADDRESS_COMPLEMENT": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_ADDRESS_DETAILS": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_ADDRESS_NOT_DELIVERED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_ADDRESS_NOT_LOCATED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_ADDRESS_SET": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_ASK_DELIVERY_WINDOW": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_ASK_MORE": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_ASK_WHICH": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_ASK_WHICH_OF_THREE": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_CART_ALREADY_HERE": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_CART_BROUGHT": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_CART_BROUGHT_CHANGED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_CART_BROUGHT_SHORT": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_CART_ELSEWHERE": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_CART_ELSEWHERE_OFFER": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_CART_UPDATED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_CART_UPDATED_SHORT": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_CART_UPDATED_TOTAL": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_CONFIRM_READING": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_COPY_TEXT": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_EFFECT_FAILED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_EFFECT_HELD": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_EFFECT_PENDING": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_FAQ": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_FULFILLMENT_UPDATED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_HANDOFF_NOT_ACCEPTED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_HANDOFF_ROUTED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_HANDOFF_ROUTED_NO_DEADLINE": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_HOURS_CLOSED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_HOURS_CLOSED_FOR": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_HOURS_CLOSED_UNTIL": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_HOURS_OPEN": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_HOURS_OPEN_CLOSURE": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_ITEM_AVAILABLE": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_ITEM_AVAILABLE_ASK": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_ITEM_AVAILABLE_FROM": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_ITEM_AVAILABLE_FROM_ASK": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_ITEM_NOT_FOR_SALE": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_ITEM_UNAVAILABLE": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_NO_SITE_CART": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_OFFER_TEAM": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_ORDERS": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_ORDER_PLACED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_ORDER_PLACED_SHORT": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_PAYMENT_SET": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_REPAY_ALREADY_PAID": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_REPAY_AUTHORIZED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_REPAY_CANCELLED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_REPAY_EXPIRED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_REPAY_EXPIRED_CANCELLED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_REPAY_EXPIRED_CANCELLED_OLD_CODE": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_REPAY_EXPIRED_OLD_CODE": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_REPAY_METHOD_NOT_ACCEPTED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_REPAY_NOT_AWAITING": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_REPAY_RETRIED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_REPAY_STILL_FAILING": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_REPAY_SWITCHED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_REPAY_SWITCH_NEEDS_DECLINE": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_REPAY_SWITCH_REFUSED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_REPAY_UNCHANGED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_REPEAT_DONE": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_REPEAT_DONE_SHORT": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_REPEAT_DONE_SKIPPED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_REPEAT_NOTHING": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_SAVED_ADDRESS_LIST": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_SAVED_ADDRESS_OFFER": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_SAVED_ADDRESS_OFFER_MANY": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_SITE_LINK": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_SITE_LINK_CART_STAYS": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_SITE_LINK_CART_THERE": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_SITE_LINK_WITH_CART": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_STAY_HERE_ASK": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_STAY_HERE_CART": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_STAY_HERE_CART_ELSEWHERE": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_STAY_HERE_CART_ELSEWHERE_OFFER": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_SUBSTITUTE": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_SUBSTITUTE_FROM": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_TERMS_CONFIRM": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_TOTAL_CHANGED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_WAIT_OVERDUE": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_ENGINE_WAIT_OVERDUE_NO_DEADLINE": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_HANDOFF_ACK": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/service.py", "WhatsApp", "Concierge: respostas da casa"),
    ),
    "CONCIERGE_IDENTITY": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/house_rules.py", "WhatsApp", "Concierge: regras da casa"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_LATE_REPLY": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/service.py", "WhatsApp", "Concierge: respostas da casa"),
    ),
    "CONCIERGE_MEDIA_UNSUPPORTED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/service.py", "WhatsApp", "Concierge: respostas da casa"),
    ),
    "CONCIERGE_MEMORY_ARRIVED_THANKS": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/dialogue.py", "WhatsApp", "Concierge: memória da conversa"),
    ),
    "CONCIERGE_MEMORY_ASK_NEW_AFTER_CLOSED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/dialogue.py", "WhatsApp", "Concierge: memória da conversa"),
    ),
    "CONCIERGE_MEMORY_ASK_ORDER_OR_NEW": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/dialogue.py", "WhatsApp", "Concierge: memória da conversa"),
    ),
    "CONCIERGE_MEMORY_ASK_PRODUCT": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/dialogue.py", "WhatsApp", "Concierge: memória da conversa"),
    ),
    "CONCIERGE_MEMORY_ASK_QTY_PRODUCT": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/dialogue.py", "WhatsApp", "Concierge: memória da conversa"),
    ),
    "CONCIERGE_MEMORY_ASK_WHAT": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/dialogue.py", "WhatsApp", "Concierge: memória da conversa"),
    ),
    "CONCIERGE_MEMORY_ASK_WHICH": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/dialogue.py", "WhatsApp", "Concierge: memória da conversa"),
    ),
    "CONCIERGE_MEMORY_ASK_WHICH_EACH": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/dialogue.py", "WhatsApp", "Concierge: memória da conversa"),
    ),
    "CONCIERGE_MEMORY_DECLINED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/dialogue.py", "WhatsApp", "Concierge: memória da conversa"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_MEMORY_ORDER_THANKS": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/dialogue.py", "WhatsApp", "Concierge: memória da conversa"),
    ),
    "CONCIERGE_MEMORY_STILL_HERE": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/dialogue.py", "WhatsApp", "Concierge: memória da conversa"),
    ),
    "CONCIERGE_MEMORY_STILL_HERE_HELP": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/dialogue.py", "WhatsApp", "Concierge: memória da conversa"),
    ),
    "CONCIERGE_NOT_FOR_SALE": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/intents.py", "WhatsApp", "Concierge: várias perguntas numa mensagem"),
    ),
    "CONCIERGE_NOT_IN_MENU": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/intents.py", "WhatsApp", "Concierge: várias perguntas numa mensagem"),
    ),
    "CONCIERGE_NO_PHONE": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
    ),
    "CONCIERGE_PARTS_NOT_FOUND": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/intents.py", "WhatsApp", "Concierge: várias perguntas numa mensagem"),
    ),
    "CONCIERGE_PARTS_OFFER_TEAM": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/intents.py", "WhatsApp", "Concierge: várias perguntas numa mensagem"),
    ),
    "CONCIERGE_PARTS_ORDER_WITH_TEAM": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/intents.py", "WhatsApp", "Concierge: várias perguntas numa mensagem"),
    ),
    "CONCIERGE_PARTS_REPEAT_ASK": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/intents.py", "WhatsApp", "Concierge: várias perguntas numa mensagem"),
    ),
    "CONCIERGE_PARTS_REPEAT_LEAD": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/intents.py", "WhatsApp", "Concierge: várias perguntas numa mensagem"),
    ),
    "CONCIERGE_PARTS_TEAM": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/intents.py", "WhatsApp", "Concierge: várias perguntas numa mensagem"),
    ),
    "CONCIERGE_PARTS_UNCLEAR": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/intents.py", "WhatsApp", "Concierge: várias perguntas numa mensagem"),
    ),
    "CONCIERGE_PRICE_NEGOTIATION": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/house_rules.py", "WhatsApp", "Concierge: regras da casa"),
    ),
    "CONCIERGE_SMALL_TALK_FAREWELL": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/small_talk.py", "WhatsApp", "Concierge: cumprimento e agradecimento"),
    ),
    "CONCIERGE_SMALL_TALK_HOW_ARE_YOU": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/small_talk.py", "WhatsApp", "Concierge: cumprimento e agradecimento"),
    ),
    "CONCIERGE_SMALL_TALK_INTRO": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/small_talk.py", "WhatsApp", "Concierge: cumprimento e agradecimento"),
    ),
    "CONCIERGE_SMALL_TALK_OFFER": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/small_talk.py", "WhatsApp", "Concierge: cumprimento e agradecimento"),
    ),
    "CONCIERGE_SMALL_TALK_THANKS": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/small_talk.py", "WhatsApp", "Concierge: cumprimento e agradecimento"),
        ("shopman/storefront/concierge/turn_framework.py", "WhatsApp", "Concierge: o turno pelo motor do framework"),
    ),
    "CONCIERGE_TURN_LIMIT": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/service.py", "WhatsApp", "Concierge: respostas da casa"),
    ),
    "CONCIERGE_UNAVAILABLE": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/service.py", "WhatsApp", "Concierge: respostas da casa"),
    ),
    "CONCIERGE_VERIFY_ANSWER": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/verification.py", "WhatsApp", "Concierge: vou verificar com a equipe"),
    ),
    "CONCIERGE_VERIFY_ASKED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/verification.py", "WhatsApp", "Concierge: vou verificar com a equipe"),
    ),
    "CONCIERGE_VERIFY_ASKED_LATER": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/verification.py", "WhatsApp", "Concierge: vou verificar com a equipe"),
    ),
    "CONCIERGE_VERIFY_HANDOFF": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/verification.py", "WhatsApp", "Concierge: vou verificar com a equipe"),
    ),
    "CONCIERGE_VERIFY_JOINED": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/verification.py", "WhatsApp", "Concierge: vou verificar com a equipe"),
    ),
    "CONCIERGE_VERIFY_NO_PROMISE": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/verification.py", "WhatsApp", "Concierge: vou verificar com a equipe"),
    ),
    "CONCIERGE_VERIFY_NO_PROMISE_UNKNOWN": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/verification.py", "WhatsApp", "Concierge: vou verificar com a equipe"),
    ),
    "CONCIERGE_VERIFY_NUDGE": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/verification.py", "WhatsApp", "Concierge: vou verificar com a equipe"),
    ),
    "CONCIERGE_VERIFY_WAITING": (
        ("shopman/storefront/admin/concierge.py", "Admin", "Conversas do concierge"),
        ("shopman/storefront/concierge/verification.py", "WhatsApp", "Concierge: vou verificar com a equipe"),
    ),
    "CONFIRMATION_SHARE_CTA": (
        ("shopman/storefront/api/tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "DEVICE_LIST_CURRENT": (
        ("shopman/storefront/api/account.py", "Loja", "Conta do cliente"),
    ),
    "DEVICE_LIST_EMPTY": (
        ("shopman/storefront/api/account.py", "Loja", "Conta do cliente"),
    ),
    "DEVICE_LIST_LAST_USED_PREFIX": (
        ("shopman/storefront/api/account.py", "Loja", "Conta do cliente"),
    ),
    "DEVICE_LIST_NEAR_PREFIX": (
        ("shopman/storefront/api/account.py", "Loja", "Conta do cliente"),
    ),
    "DEVICE_LIST_REGISTERED_PREFIX": (
        ("shopman/storefront/api/account.py", "Loja", "Conta do cliente"),
    ),
    "DEVICE_LIST_UNKNOWN": (
        ("shopman/storefront/api/account.py", "Loja", "Conta do cliente"),
    ),
    "DEVICE_REVOKE_ALL_CONFIRM": (
        ("shopman/storefront/api/account.py", "Loja", "Conta do cliente"),
    ),
    "DEVICE_REVOKE_ALL_CTA": (
        ("shopman/storefront/api/account.py", "Loja", "Conta do cliente"),
    ),
    "DEVICE_REVOKE_CONFIRM": (
        ("shopman/storefront/api/account.py", "Loja", "Conta do cliente"),
    ),
    "DEVICE_REVOKE_CTA": (
        ("shopman/storefront/api/account.py", "Loja", "Conta do cliente"),
    ),
    "DEVICE_TRUST_CTA": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "DEVICE_TRUST_PROMPT": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "DEVICE_TRUST_REDIRECTING": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "DEVICE_TRUST_SAVED": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "DEVICE_TRUST_SKIP_CTA": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "FAVORITES_EMPTY": (
        ("shopman/storefront/api/account.py", "Loja", "Conta do cliente"),
    ),
    "FAVORITES_EMPTY_CTA": (
        ("shopman/storefront/api/account.py", "Loja", "Conta do cliente"),
    ),
    "FOOTER_COPYRIGHT": (
        ("shopman/storefront/presentation/shop.py", "Loja", "Institucional"),
    ),
    "HISTORY_EMPTY": (
        ("shopman/storefront/api/account.py", "Loja", "Conta do cliente"),
    ),
    "HOME_AVAILABILITY_HEADING": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOME_BIRTHDAY_CTA": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOME_FAQ_HEADING": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOME_FEATURED_HEADING": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOME_FULL_MENU_CTA": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOME_HERO_HANDMADE_SUBTITLE": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOME_HERO_HANDMADE_TITLE_PREFIX": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOME_HERO_HANDMADE_TITLE_SUFFIX": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOME_HERO_ORDER_SUBTITLE": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOME_HERO_ORDER_TITLE_PREFIX": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOME_HERO_ORDER_TITLE_SUFFIX": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOME_HERO_REORDER_SUBTITLE": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOME_HERO_REORDER_TITLE_PREFIX": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOME_HERO_REORDER_TITLE_SUFFIX": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOME_HOW_COUNTER_LABEL": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOME_HOW_HOURS_EMPTY": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOME_HOW_HOURS_LABEL": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOME_HOW_IT_WORKS_HEADING": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOME_HOW_ONLINE_HEADING": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOME_HOW_SELF_SERVICE_LABEL": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOME_HOW_STEP_CHOOSE": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOME_HOW_STEP_FULFILL": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOME_HOW_STEP_PAY": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOME_HOW_STORE_HEADING": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOME_MENU_CTA": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOME_MENU_RAIL_HEADING": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOME_TOMORROW_LABEL": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOME_WHATSAPP_CTA": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOME_WHATSAPP_CTA_CONCIERGE": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOME_WHATSAPP_CTA_LABEL": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOW_DELIVERY_PREFIX": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOW_DELIVERY_SUFFIX": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOW_IT_WORKS_INTRO": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOW_IT_WORKS_META_DESCRIPTION": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOW_ONLINE_CHOOSE_MESSAGE": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOW_ONLINE_PAY_MESSAGE": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOW_ONLINE_TRACK_MESSAGE": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOW_PREORDER_MESSAGE": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOW_QUALITY_MESSAGE": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOW_STORE_COUNTER_MESSAGE": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOW_STORE_SELF_SERVICE_MESSAGE": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "HOW_TRACKING_MESSAGE": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "KINTSUGI_CANCEL_REFUSED": (
        ("shopman/storefront/api/tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "KINTSUGI_PLANNED_OFFER": (
        ("shopman/storefront/api/surface.py", "Loja", "Disponibilidade e avisos"),
    ),
    "KINTSUGI_SHORTAGE_GENERIC": (
        ("shopman/storefront/api/surface.py", "Loja", "Disponibilidade e avisos"),
    ),
    "KINTSUGI_SHORTAGE_SUBSTITUTES_INTRO": (
        ("shopman/storefront/api/surface.py", "Loja", "Disponibilidade e avisos"),
    ),
    "LOGIN_AUTH_CONFIRMED": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "LOGIN_CHANGE_PHONE_CTA": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "LOGIN_CODE_HEADING": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "LOGIN_CODE_HELP": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "LOGIN_HANDOFF_EXPIRED": (
        ("shopman/storefront/api/auth.py", "Loja", "Entrar"),
    ),
    "LOGIN_NAME_CTA": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "LOGIN_NAME_HEADING": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "LOGIN_NAME_SUBTITLE": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "LOGIN_PHONE_CTA_SMS": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "LOGIN_PHONE_CTA_WA": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "LOGIN_PHONE_HEADING": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "LOGIN_PHONE_SUBTITLE": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "LOGIN_TERMS_NOTE": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "LOGIN_TRUSTED_DEVICE_CTA": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "LOGIN_TRUSTED_DEVICE_MESSAGE": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "LOGIN_TRUSTED_OTHER_PHONE": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "LOGIN_WA_CART_KEPT": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "LOGIN_WA_MANUAL_INTRO": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "LOGIN_WA_MANUAL_TITLE": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "LOGIN_WA_STEPS": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "LOGIN_WA_STEPS_PHONE": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "LOGIN_WA_WAITING": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "LOGIN_WA_WAITING_PHONE": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "LOGIN_WA_WHY": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "LOGOUT_FAREWELL": (
        ("shopman/storefront/api/account.py", "Loja", "Conta do cliente"),
    ),
    "MIN_ORDER_WARNING": (
        ("shopman/storefront/presentation/cart.py", "Loja", "Sacola"),
    ),
    "MIN_ORDER_WARNING_MIDDLE": (
        ("shopman/storefront/presentation/cart.py", "Loja", "Sacola"),
    ),
    "MIN_ORDER_WARNING_PREFIX": (
        ("shopman/storefront/presentation/cart.py", "Loja", "Sacola"),
    ),
    "ORDER_STATUS_ACCEPTED": (
        ("shopman/backstage/presentation/status.py", "Operador", "Rótulos de status"),
        ("shopman/storefront/presentation/status.py", "Loja", "Rótulos de status"),
    ),
    "ORDER_STATUS_CANCELLED": (
        ("shopman/backstage/presentation/status.py", "Operador", "Rótulos de status"),
        ("shopman/storefront/presentation/status.py", "Loja", "Rótulos de status"),
    ),
    "ORDER_STATUS_COMPLETED": (
        ("shopman/backstage/presentation/status.py", "Operador", "Rótulos de status"),
        ("shopman/storefront/presentation/status.py", "Loja", "Rótulos de status"),
    ),
    "ORDER_STATUS_DELIVERED": (
        ("shopman/backstage/presentation/status.py", "Operador", "Rótulos de status"),
        ("shopman/storefront/presentation/status.py", "Loja", "Rótulos de status"),
    ),
    "ORDER_STATUS_DISPATCHED": (
        ("shopman/backstage/presentation/status.py", "Operador", "Rótulos de status"),
        ("shopman/storefront/presentation/status.py", "Loja", "Rótulos de status"),
    ),
    "ORDER_STATUS_NEW": (
        ("shopman/backstage/presentation/status.py", "Operador", "Rótulos de status"),
        ("shopman/storefront/presentation/status.py", "Loja", "Rótulos de status"),
    ),
    "ORDER_STATUS_PREPARING": (
        ("shopman/backstage/presentation/status.py", "Operador", "Rótulos de status"),
        ("shopman/storefront/presentation/status.py", "Loja", "Rótulos de status"),
    ),
    "ORDER_STATUS_READY": (
        ("shopman/backstage/presentation/status.py", "Operador", "Rótulos de status"),
        ("shopman/storefront/presentation/status.py", "Loja", "Rótulos de status"),
    ),
    "ORDER_STATUS_RETURNED": (
        ("shopman/backstage/presentation/status.py", "Operador", "Rótulos de status"),
        ("shopman/storefront/presentation/status.py", "Loja", "Rótulos de status"),
    ),
    "PAYMENT_METHOD_ACCOUNT": (
        ("shopman/backstage/presentation/status.py", "Operador", "Rótulos de status"),
        ("shopman/storefront/presentation/status.py", "Loja", "Rótulos de status"),
    ),
    "PAYMENT_METHOD_CARD": (
        ("shopman/backstage/presentation/status.py", "Operador", "Rótulos de status"),
        ("shopman/storefront/presentation/status.py", "Loja", "Rótulos de status"),
    ),
    "PAYMENT_METHOD_CASH": (
        ("shopman/backstage/presentation/status.py", "Operador", "Rótulos de status"),
        ("shopman/storefront/presentation/status.py", "Loja", "Rótulos de status"),
    ),
    "PAYMENT_METHOD_CREDIT": (
        ("shopman/backstage/presentation/status.py", "Operador", "Rótulos de status"),
        ("shopman/storefront/presentation/status.py", "Loja", "Rótulos de status"),
    ),
    "PAYMENT_METHOD_DEBIT": (
        ("shopman/backstage/presentation/status.py", "Operador", "Rótulos de status"),
        ("shopman/storefront/presentation/status.py", "Loja", "Rótulos de status"),
    ),
    "PAYMENT_METHOD_EXTERNAL": (
        ("shopman/backstage/presentation/status.py", "Operador", "Rótulos de status"),
        ("shopman/storefront/presentation/status.py", "Loja", "Rótulos de status"),
    ),
    "PAYMENT_METHOD_LINK": (
        ("shopman/backstage/presentation/status.py", "Operador", "Rótulos de status"),
        ("shopman/storefront/presentation/status.py", "Loja", "Rótulos de status"),
    ),
    "PAYMENT_METHOD_MIXED": (
        ("shopman/backstage/presentation/status.py", "Operador", "Rótulos de status"),
        ("shopman/storefront/presentation/status.py", "Loja", "Rótulos de status"),
    ),
    "PAYMENT_METHOD_PIX": (
        ("shopman/backstage/presentation/status.py", "Operador", "Rótulos de status"),
        ("shopman/storefront/presentation/status.py", "Loja", "Rótulos de status"),
    ),
    "PRODUCT_CROSS_SELL_HEADING": (
        ("shopman/storefront/presentation/product_detail.py", "Loja", "Página do produto"),
    ),
    "PRODUCT_MADE_TO_ORDER": (
        ("shopman/storefront/presentation/cart.py", "Loja", "Sacola"),
        ("shopman/storefront/presentation/product_detail.py", "Loja", "Página do produto"),
    ),
    "PROFILE_BIRTHDAY_FIELD": (
        ("shopman/storefront/api/account.py", "Loja", "Conta do cliente"),
    ),
    "PROFILE_EDIT_CTA": (
        ("shopman/storefront/api/account.py", "Loja", "Conta do cliente"),
    ),
    "PROFILE_EMAIL_FIELD": (
        ("shopman/storefront/api/account.py", "Loja", "Conta do cliente"),
    ),
    "PROFILE_FIRST_NAME_FIELD": (
        ("shopman/storefront/api/account.py", "Loja", "Conta do cliente"),
    ),
    "PROFILE_LAST_NAME_FIELD": (
        ("shopman/storefront/api/account.py", "Loja", "Conta do cliente"),
    ),
    "PROFILE_MISSING_VALUE": (
        ("shopman/storefront/api/account.py", "Loja", "Conta do cliente"),
    ),
    "PROFILE_NAME_FIELD": (
        ("shopman/storefront/api/account.py", "Loja", "Conta do cliente"),
    ),
    "PROFILE_NAME_LABEL": (
        ("shopman/storefront/api/account.py", "Loja", "Conta do cliente"),
    ),
    "PROFILE_PHONE_FIELD": (
        ("shopman/storefront/api/account.py", "Loja", "Conta do cliente"),
    ),
    "PROFILE_SECTION_TITLE": (
        ("shopman/storefront/api/account.py", "Loja", "Conta do cliente"),
    ),
    "PWA_INSTALL_CTA": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "PWA_INSTALL_DISMISS_CTA": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "PWA_INSTALL_MESSAGE": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "PWA_INSTALL_TITLE": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "PWA_MANUAL_DONE_CTA": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "PWA_MANUAL_TITLE": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "PWA_OFFLINE_MESSAGE": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "PWA_OFFLINE_RETRY_CTA": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "PWA_OFFLINE_TITLE": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "PWA_UPDATE_CTA": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "PWA_UPDATE_TITLE": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "REORDER_CONFLICT_APPEND_HELP": (
        ("shopman/storefront/presentation/reorder.py", "Loja", "Pedir de novo"),
    ),
    "REORDER_CONFLICT_APPEND_LABEL": (
        ("shopman/storefront/presentation/reorder.py", "Loja", "Pedir de novo"),
    ),
    "REORDER_CONFLICT_CANCEL_LABEL": (
        ("shopman/storefront/presentation/reorder.py", "Loja", "Pedir de novo"),
    ),
    "REORDER_CONFLICT_CURRENT_CART_LABEL": (
        ("shopman/storefront/presentation/reorder.py", "Loja", "Pedir de novo"),
    ),
    "REORDER_CONFLICT_MESSAGE": (
        ("shopman/storefront/presentation/reorder.py", "Loja", "Pedir de novo"),
    ),
    "REORDER_CONFLICT_PREVIOUS_ORDER_LABEL": (
        ("shopman/storefront/presentation/reorder.py", "Loja", "Pedir de novo"),
    ),
    "REORDER_CONFLICT_REPLACE_ACK_LABEL": (
        ("shopman/storefront/presentation/reorder.py", "Loja", "Pedir de novo"),
    ),
    "REORDER_CONFLICT_REPLACE_HELP": (
        ("shopman/storefront/presentation/reorder.py", "Loja", "Pedir de novo"),
    ),
    "REORDER_CONFLICT_REPLACE_LABEL": (
        ("shopman/storefront/presentation/reorder.py", "Loja", "Pedir de novo"),
    ),
    "REORDER_CONFLICT_TITLE": (
        ("shopman/storefront/presentation/reorder.py", "Loja", "Pedir de novo"),
    ),
    "SEARCH_EMPTY": (
        ("shopman/storefront/presentation/catalog.py", "Loja", "Cardápio"),
    ),
    "SEARCH_EMPTY_CTA": (
        ("shopman/storefront/presentation/catalog.py", "Loja", "Cardápio"),
    ),
    "SHOP_STATUS_CLOSED": (
        ("shopman/storefront/presentation/shop_status.py", "Loja", "Status da loja"),
    ),
    "SHOP_STATUS_CLOSED_OPENS_AT": (
        ("shopman/storefront/presentation/shop_status.py", "Loja", "Status da loja"),
    ),
    "SHOP_STATUS_OPEN": (
        ("shopman/storefront/presentation/shop_status.py", "Loja", "Status da loja"),
    ),
    "SHOP_STATUS_OPEN_CLOSING_SOON": (
        ("shopman/storefront/presentation/shop_status.py", "Loja", "Status da loja"),
    ),
    "SHOP_STATUS_OPEN_UNTIL": (
        ("shopman/storefront/presentation/shop_status.py", "Loja", "Status da loja"),
    ),
    "SOLDOUT_NOTIFY_CTA": (
        ("shopman/storefront/api/surface.py", "Loja", "Disponibilidade e avisos"),
    ),
    "TRACKING_ACTION_CANCEL_ORDER": (
        ("shopman/shop/projections/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_ACTION_CONFIRM_RECEIVED": (
        ("shopman/shop/projections/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_ACTION_MOCK_CONFIRM_PAYMENT": (
        ("shopman/shop/projections/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_ACTION_RATE_ORDER": (
        ("shopman/shop/projections/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_ACTION_TRACK_COURIER": (
        ("shopman/shop/projections/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_AUTO_CONFIRM_LABEL": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_CANCELLATION_CONTACT_CTA": (
        ("shopman/shop/projections/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_CANCELLATION_CONTACT_DONE_TITLE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_CANCELLATION_CONTACT_MESSAGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_CANCELLATION_CONTACT_TITLE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_CANCELLED_REASON_TITLE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_CANCEL_BACK": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_CANCEL_CONFIRM": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_CANCEL_CTA": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_CANCEL_FAILED_MESSAGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_CANCEL_HEADING": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_CANCEL_MONEY_CARD_HOLD": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_CANCEL_MONEY_NOTHING_CHARGED": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_CANCEL_MONEY_REFUND_CARD": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_CANCEL_MONEY_REFUND_PIX": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_CANCEL_SUCCESS_MESSAGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_CANCEL_SUCCESS_TITLE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_CANCEL_YES": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_CARD_AUTHORIZED": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_CARD_AUTHORIZED_MESSAGE_CONFIRMED": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_CARD_AUTHORIZED_MESSAGE_NEW": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_CARD_AUTHORIZED_WAITLIST_MESSAGE_ACCEPTED": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_CARD_AUTHORIZED_WAITLIST_MESSAGE_ACCEPTED_NO_DATE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_CARD_AUTHORIZED_WAITLIST_MESSAGE_NO_DATE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_CARD_AUTHORIZED_WAITLIST_MESSAGE_NO_UNTIL": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_CARD_AUTHORIZED_WAITLIST_MESSAGE_UNTIL": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_CARD_CAPTURE_FAILED": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_DELIVERED_YOIN": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_DELIVERY_COURIER_AT_STORE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_DELIVERY_COURIER_CALLED": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_DELIVERY_COURIER_COMING": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_DELIVERY_COURIER_COMING_NO_ETA": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_DELIVERY_COURIER_LATE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_DELIVERY_COURIER_REPLACED": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_DELIVERY_FEE_LABEL": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_DELIVERY_HEADING": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_DELIVERY_WAITING_COURIER": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_FINISHED_BADGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_ITEMS_HEADING": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_LIVE_BADGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_LOGIN_INVITE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_MENU_CTA": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_MOCK_PAYMENT_FAILED_MESSAGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_MOCK_PAYMENT_FAILED_TITLE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_MOCK_PAYMENT_SUCCESS_MESSAGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_MOCK_PAYMENT_SUCCESS_TITLE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_MONEY_CARD_HOLD_RELEASED": (
        ("shopman/backstage/projections/order_pending.py", "Operador", "Detalhe do pedido: o que o cliente lê sobre o dinheiro"),
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_MONEY_LATE_PIX_REFUNDED": (
        ("shopman/backstage/projections/order_pending.py", "Operador", "Detalhe do pedido: o que o cliente lê sobre o dinheiro"),
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_MONEY_LATE_PIX_REFUNDING": (
        ("shopman/backstage/projections/order_pending.py", "Operador", "Detalhe do pedido: o que o cliente lê sobre o dinheiro"),
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_MONEY_NOTHING_CHARGED": (
        ("shopman/backstage/projections/order_pending.py", "Operador", "Detalhe do pedido: o que o cliente lê sobre o dinheiro"),
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_MONEY_REFUNDED_CARD": (
        ("shopman/backstage/projections/order_pending.py", "Operador", "Detalhe do pedido: o que o cliente lê sobre o dinheiro"),
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_MONEY_REFUNDED_PIX": (
        ("shopman/backstage/projections/order_pending.py", "Operador", "Detalhe do pedido: o que o cliente lê sobre o dinheiro"),
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_MONEY_REFUNDING_CARD": (
        ("shopman/backstage/projections/order_pending.py", "Operador", "Detalhe do pedido: o que o cliente lê sobre o dinheiro"),
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_MONEY_REFUNDING_PIX": (
        ("shopman/backstage/projections/order_pending.py", "Operador", "Detalhe do pedido: o que o cliente lê sobre o dinheiro"),
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_NOT_FOUND_MESSAGE": (
        ("shopman/storefront/api/tracking.py", "Loja", "Acompanhamento do pedido"),
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_NOT_FOUND_TITLE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_ORDER_REF_LABEL": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PAGE_KICKER": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PAGE_META_DESCRIPTION": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PAYMENT_CARD_INTRO": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PAYMENT_CARD_SECURITY_NOTE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PAYMENT_EXPIRED": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PAYMENT_PIX_AUTO_UPDATE_NOTE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PAYMENT_PIX_COPIED": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PAYMENT_PIX_COPY_BTN": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PAYMENT_PIX_COPY_LABEL": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PAYMENT_PIX_EXPIRES_LABEL": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PAYMENT_PIX_INSTRUCTION": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PAYMENT_PIX_PENDING_NOTE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PAYMENT_PIX_PREORDER_MESSAGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PAYMENT_PIX_PREORDER_MESSAGE_NO_DATE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PAYMENT_PIX_READY_MESSAGE_ACCEPTED": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PAYMENT_PIX_READY_MESSAGE_NEW": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PAYMENT_REQUESTED": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PAYMENT_TIME_LEFT": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PICKUP_DIRECTIONS_CTA": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PICKUP_HEADING": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PIX_SWITCH_REFUSED": (
        ("shopman/storefront/api/tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_POLLING_BADGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROGRESS_HEADING": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_AVAILABILITY_MESSAGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_AVAILABILITY_MESSAGE_PAID": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_CARD_ACTION": (
        ("shopman/shop/projections/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_CARD_DEADLINE_FOOTNOTE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_CARD_DECLINED": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_CARD_DECLINED_PIX": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_CARD_MESSAGE_ACCEPTED": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_CARD_MESSAGE_DEADLINE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_CARD_MESSAGE_NEW": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_CARD_PREORDER_MESSAGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_CARD_PREORDER_MESSAGE_NO_DATE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_CARD_REPAYMENT_MESSAGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_CARD_REPAYMENT_PIX_MESSAGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_CARD_REPAYMENT_TITLE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_CARD_TITLE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_CLOSED_HOURS_MESSAGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_CLOSED_HOURS_MESSAGE_NEXT": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_CLOSED_HOURS_MESSAGE_PAID": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_CLOSED_HOURS_MESSAGE_PAID_NEXT": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_COMPLETED_MESSAGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_CONFIRMED_WAITING": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_DISPATCHED_MESSAGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_DISPATCHED_MESSAGE_DRIVER": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_DISPATCHED_MESSAGE_DRIVER_ETA": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_DISPATCHED_MESSAGE_DRIVER_NEAR": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_DISPATCHED_MESSAGE_ETA": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_DISPATCHED_POSITION_AGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_DISPATCHED_TITLE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_EXPIRED_FOOTNOTE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_FALLBACK_MESSAGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_FALLBACK_TITLE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_LABEL_DEADLINE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_LINK_FOOTNOTE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_LINK_MESSAGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_LINK_MESSAGE_DEADLINE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_LINK_TITLE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_ORDER_IS_FOR": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_PAYMENT_CONFIRMED_MESSAGE_CONFIRMED": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_PAYMENT_CONFIRMED_MESSAGE_NEW": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_PAYMENT_FOOTNOTE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_PAYMENT_TITLE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_PIX_ACTION": (
        ("shopman/shop/projections/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_PIX_PREPARING_MESSAGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_PIX_PREPARING_PREORDER_MESSAGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_PIX_PREPARING_TITLE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_PIX_PREPARING_WAITLIST_MESSAGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_PIX_SWITCH_ACTION": (
        ("shopman/shop/projections/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_PREORDER_AWAITING_STORE_MESSAGE_NO_DATE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_PREORDER_AWAITING_STORE_MESSAGE_NO_UNTIL": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_PREORDER_AWAITING_STORE_MESSAGE_PAID_NO_DATE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_PREORDER_AWAITING_STORE_MESSAGE_PAID_NO_UNTIL": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_PREORDER_AWAITING_STORE_MESSAGE_PAID_UNTIL": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_PREORDER_AWAITING_STORE_MESSAGE_UNTIL": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_PREORDER_IS_FOR": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_PREORDER_MESSAGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_PREORDER_MESSAGE_NO_DATE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_PREORDER_TITLE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_PREORDER_WAIT_MESSAGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_PREORDER_WAIT_MESSAGE_NO_DATE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_PREORDER_WAIT_MESSAGE_PAID_NO_DATE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_PREORDER_WAIT_MESSAGE_PAID_NO_UNTIL": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_PREORDER_WAIT_MESSAGE_PAID_UNTIL": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_PREPARING_MESSAGE_DELIVERY": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_PREPARING_MESSAGE_DELIVERY_ETA": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_PREPARING_MESSAGE_DELIVERY_WINDOW": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_PREPARING_MESSAGE_PICKUP": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_PREPARING_MESSAGE_PICKUP_ETA": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_PREPARING_TITLE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_READY_PICKUP_MESSAGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_READY_PICKUP_MESSAGE_FROM": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_READY_PICKUP_TITLE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_RECEIVED_TITLE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_REPAYMENT_PIX_ACTION": (
        ("shopman/shop/projections/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_RETRY_ACTION": (
        ("shopman/shop/projections/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_RETRY_MESSAGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_RETRY_TITLE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_RETURNED_MESSAGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_STALE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_UPDATED_NOW": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_WAITLIST_MESSAGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_WAITLIST_MESSAGE_NO_DATE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_WAITLIST_MESSAGE_PAID": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_WAITLIST_MESSAGE_PAID_NO_DATE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_WAITLIST_MESSAGE_QUEUED": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_PROMISE_WAITLIST_MESSAGE_QUEUED_NO_DATE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_RATE_LIMIT_TITLE": (
        ("shopman/storefront/api/tracking.py", "Loja", "Acompanhamento do pedido"),
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_RATE_THANKS": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_RATING_COMMENT_ARIA_LABEL": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_RATING_COMMENT_PLACEHOLDER": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_RATING_CONTACT_CTA": (
        ("shopman/shop/projections/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_RATING_CONTACT_DONE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_RATING_CONTACT_MESSAGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_RATING_CONTACT_TITLE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_RATING_FAILED_MESSAGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_RATING_GOOGLE_COPIED": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_RATING_GOOGLE_CTA": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_RATING_GOOGLE_MESSAGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_RATING_GOOGLE_SHARE_TITLE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_RATING_GOOGLE_TITLE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_RATING_SUBMIT_CTA": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_RATING_SUCCESS_TITLE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_RATING_THANKS_CELEBRATE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_REORDER_CTA": (
        ("shopman/shop/projections/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_RETRY_CTA": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_STATUS_CARD_AUTHORIZED": (
        ("shopman/storefront/presentation/status.py", "Loja", "Rótulos de status"),
    ),
    "TRACKING_STATUS_CARD_CAPTURE_FAILED": (
        ("shopman/storefront/presentation/status.py", "Loja", "Rótulos de status"),
    ),
    "TRACKING_STATUS_PAYMENT_EXPIRED": (
        ("shopman/storefront/presentation/status.py", "Loja", "Rótulos de status"),
    ),
    "TRACKING_STATUS_PAYMENT_PENDING": (
        ("shopman/storefront/presentation/status.py", "Loja", "Rótulos de status"),
    ),
    "TRACKING_STATUS_PREORDER_SCHEDULED": (
        ("shopman/storefront/presentation/status.py", "Loja", "Rótulos de status"),
    ),
    "TRACKING_STATUS_READY_DELIVERY": (
        ("shopman/storefront/presentation/status.py", "Loja", "Rótulos de status"),
    ),
    "TRACKING_STATUS_READY_PICKUP": (
        ("shopman/storefront/presentation/status.py", "Loja", "Rótulos de status"),
    ),
    "TRACKING_STATUS_REFUNDED": (
        ("shopman/storefront/presentation/status.py", "Loja", "Rótulos de status"),
    ),
    "TRACKING_STATUS_REFUND_IN_PROGRESS": (
        ("shopman/storefront/presentation/status.py", "Loja", "Rótulos de status"),
    ),
    "TRACKING_STATUS_WAITING_STORE_CONFIRMATION": (
        ("shopman/storefront/presentation/status.py", "Loja", "Rótulos de status"),
    ),
    "TRACKING_STEP_AVAILABILITY_CONFIRMED": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_STEP_CANCELLED": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_STEP_COMPLETED": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_STEP_DELIVERED": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_STEP_DISPATCHED": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_STEP_PAYMENT_CONFIRMED": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_STEP_PREPARING": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_STEP_READY_DELIVERY": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_STEP_READY_GENERIC": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_STEP_READY_PICKUP": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_STEP_RECEIVED": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_STEP_REFUNDED": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_STEP_RETURNED": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_SUPPORT_CTA": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_SUPPORT_WHATSAPP_MESSAGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_TOMORROW_HOOK": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
    "TRACKING_TOTAL_LABEL": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_TRACK_SHIPMENT": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_TRACK_SHIPMENT_WITH_CARRIER": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_WAITLIST_CONFIRMED_TITLE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_WAITLIST_CONFIRM_CTA": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_WAITLIST_CONFIRM_MESSAGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_WAITLIST_CONFIRM_MESSAGE_NO_DEADLINE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_WAITLIST_CONFIRM_TITLE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_WAITLIST_RELEASED_MESSAGE": (
        ("shopman/storefront/api/tracking.py", "Loja", "Acompanhamento do pedido"),
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_WAITLIST_RELEASED_TITLE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_WAITLIST_WAITING_MESSAGE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "TRACKING_WAITLIST_WAITING_TITLE": (
        ("shopman/storefront/presentation/order_tracking.py", "Loja", "Acompanhamento do pedido"),
    ),
    "URGENCY_BANNER_MESSAGE": (
        ("shopman/storefront/presentation/home.py", "Loja", "Início"),
    ),
}
