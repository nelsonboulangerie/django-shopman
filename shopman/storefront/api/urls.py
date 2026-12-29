"""Shopman API URL configuration."""

from __future__ import annotations

from django.urls import path

from shopman.shop.eventstream import events as eventstream_view

from . import views
from .account import (
    AccountAccessDetailView,
    AccountAccessListView,
    AccountDeleteView,
    AccountDeviceDetailView,
    AccountDeviceListView,
    AccountExportView,
    AccountNotMeView,
    AccountPasskeyDetailView,
    AccountPasskeyListView,
    AccountStepUpView,
    AccountSummaryView,
    ActiveOrderCountView,
    AddressDetailView,
    AddressListView,
    FavoriteDetailView,
    FavoriteListView,
    FoodPreferenceToggleView,
    MarketingPromptView,
    NotificationPreferenceToggleView,
    OrderHistoryView,
    PhoneChangeConfirmView,
    PhoneChangeRequestView,
    ProfileView,
)
from .auth import (
    AccessLinkExchangeView,
    BrowserHandoffView,
    DeviceCheckView,
    LogoutView,
    PasskeyLoginOptionsView,
    PasskeyLoginView,
    PasskeyRegisterOptionsView,
    PasskeyRegisterView,
    RequestCodeView,
    SessionView,
    TrustDeviceView,
    VerifyCodeView,
)
from .availability import (
    AvailabilityView,
    StockAlertIntentView,
    StockAlertManagementView,
    StockAlertSubscribeView,
)
from .cart_transfer import CartBringView, CartContinueInConversationView
from .catalog import CollectionListView, ProductDetailView, ProductListView
from .continuum import CatalogStructureSnapshotView
from .conversation import OrderConversationView
from .fomo import FomoBadgesView
from .geocode import CepLookupView, ReverseGeocodeView
from .media import public_media_view
from .payment import OrderPaymentMockConfirmView
from .shelf_events import storefront_shelf_events_view
from .surface import (
    CartCouponView,
    CartDayView,
    CartLineNotesView,
    CartLineQtyView,
    CartLinesView,
    CartSkuQtyView,
    CheckoutDraftView,
    CheckoutLoyaltyView,
    OfferClaimView,
    OrderReorderView,
    StorefrontCartView,
    StorefrontCatalogView,
    StorefrontCheckoutView,
    StorefrontExperienceOptOutView,
    StorefrontHomeView,
    StorefrontLegalView,
    StorefrontMenuView,
    StorefrontProductRecommendationsView,
    StorefrontProductView,
    StorefrontPublicCatalogView,
    StorefrontPublicHomeView,
    StorefrontPublicProductRecommendationsView,
    StorefrontPublicProductView,
    StorefrontPublicShellView,
    StorefrontShellView,
    StorefrontSiteView,
)
from .telemetry import AddressEventView, ClientErrorView, ClientPwaUpdateView
from .tracking import (
    OrderCancelView,
    OrderCapabilityAccessView,
    OrderConfirmReceiptView,
    OrderContactRequestView,
    OrderPaymentCheckView,
    OrderPaymentSwitchToPixView,
    OrderRateView,
    OrderRepaymentPixView,
    OrderTrackingView,
    OrderWaitlistConfirmView,
    order_events_view,
)
from .whatsapp_verify import (
    WhatsAppVerifyClaimView,
    WhatsAppVerifyReleaseView,
    WhatsAppVerifyRevokeView,
    WhatsAppVerifyStartView,
    whatsapp_login_events_view,
)

urlpatterns = [
    path(
        "storefront/continuum/v0.2/catalog-structure/",
        CatalogStructureSnapshotView.as_view(),
        name="api-storefront-continuum-catalog-structure",
    ),
    # A foto que a equipe enviou, lida do balde fechado; a loja a mostra em `/media/<arquivo>`.
    path("storefront/media/<path:name>", public_media_view, name="api-storefront-media"),
    # Storefront projections for API-first clients
    path("storefront/home/", StorefrontHomeView.as_view(), name="api-storefront-home"),
    path("storefront/shell/", StorefrontShellView.as_view(), name="api-storefront-shell"),
    path(
        "storefront/experience/opt-out/",
        StorefrontExperienceOptOutView.as_view(),
        name="api-storefront-experience-opt-out",
    ),
    path("storefront/site/", StorefrontSiteView.as_view(), name="api-storefront-site"),
    path("storefront/legal/", StorefrontLegalView.as_view(), name="api-storefront-legal"),
    path("storefront/menu/", StorefrontMenuView.as_view(), name="api-storefront-menu"),
    path("storefront/menu/<slug:collection>/", StorefrontMenuView.as_view(), name="api-storefront-menu-collection"),
    path("storefront/catalog/", StorefrontCatalogView.as_view(), name="api-storefront-catalog"),
    path("storefront/catalog/<slug:collection>/", StorefrontCatalogView.as_view(), name="api-storefront-catalog-collection"),
    # Gêmeas públicas, cacheáveis na borda: recusam cookie e só o BFF as chama,
    # para quem chega sem sessão (shopman/storefront/api/public_cache.py).
    path("storefront/public/home/", StorefrontPublicHomeView.as_view(), name="api-storefront-public-home"),
    path("storefront/public/shell/", StorefrontPublicShellView.as_view(), name="api-storefront-public-shell"),
    path("storefront/public/catalog/", StorefrontPublicCatalogView.as_view(), name="api-storefront-public-catalog"),
    path(
        "storefront/public/catalog/<slug:collection>/",
        StorefrontPublicCatalogView.as_view(),
        name="api-storefront-public-catalog-collection",
    ),
    path(
        "storefront/public/products/<str:sku>/recommendations/",
        StorefrontPublicProductRecommendationsView.as_view(),
        name="api-storefront-public-product-recommendations",
    ),
    path("storefront/products/<str:sku>/recommendations/", StorefrontProductRecommendationsView.as_view(), name="api-storefront-product-recommendations"),
    path(
        "storefront/public/products/<str:sku>/",
        StorefrontPublicProductView.as_view(),
        name="api-storefront-public-product",
    ),
    path("storefront/products/<str:sku>/", StorefrontProductView.as_view(), name="api-storefront-product"),
    path("storefront/cart/", StorefrontCartView.as_view(), name="api-storefront-cart"),
    path("storefront/client-error/", ClientErrorView.as_view(), name="api-storefront-client-error"),
    # Telemetria — troca de versão da loja instalada (PWA), relatada no boot seguinte (#2379)
    path(
        "storefront/client-pwa-update/",
        ClientPwaUpdateView.as_view(),
        name="api-storefront-client-pwa-update",
    ),
    path("storefront/address-event/", AddressEventView.as_view(), name="api-storefront-address-event"),
    path("storefront/checkout/", StorefrontCheckoutView.as_view(), name="api-storefront-checkout"),
    # Auth
    path("auth/session/", SessionView.as_view(), name="api-auth-session"),
    path("auth/access/", AccessLinkExchangeView.as_view(), name="api-auth-access"),
    path("auth/device-check/", DeviceCheckView.as_view(), name="api-auth-device-check"),
    path("auth/request-code/", RequestCodeView.as_view(), name="api-auth-request-code"),
    path("auth/verify-code/", VerifyCodeView.as_view(), name="api-auth-verify-code"),
    path("auth/trust-device/", TrustDeviceView.as_view(), name="api-auth-trust-device"),
    path("auth/handoff/", BrowserHandoffView.as_view(), name="api-auth-handoff"),
    path("auth/passkey/register/options/", PasskeyRegisterOptionsView.as_view(), name="api-auth-passkey-register-options"),
    path("auth/passkey/register/", PasskeyRegisterView.as_view(), name="api-auth-passkey-register"),
    path("auth/passkey/login/options/", PasskeyLoginOptionsView.as_view(), name="api-auth-passkey-login-options"),
    path("auth/passkey/login/", PasskeyLoginView.as_view(), name="api-auth-passkey-login"),
    path("auth/whatsapp/start/", WhatsAppVerifyStartView.as_view(), name="api-auth-whatsapp-start"),
    path("auth/whatsapp/claim/", WhatsAppVerifyClaimView.as_view(), name="api-auth-whatsapp-claim"),
    path("auth/whatsapp/release/", WhatsAppVerifyReleaseView.as_view(), name="api-auth-whatsapp-release"),
    path("auth/whatsapp/revoke/", WhatsAppVerifyRevokeView.as_view(), name="api-auth-whatsapp-revoke"),
    # SSE da espera: o aviso de que a liberação desta aba mudou (#3810); a verdade é o claim.
    path("auth/whatsapp/events/", whatsapp_login_events_view, name="api-auth-whatsapp-events"),
    path("auth/logout/", LogoutView.as_view(), name="api-auth-logout"),
    # Cart
    path("cart/skus/<str:sku>/", CartSkuQtyView.as_view(), name="api-cart-sku-qty"),
    path("cart/lines/", CartLinesView.as_view(), name="api-cart-lines"),
    path("cart/day/", CartDayView.as_view(), name="api-cart-day"),
    path("cart/lines/<str:line_id>/", CartLineQtyView.as_view(), name="api-cart-line-qty"),
    path("cart/lines/<str:line_id>/notes/", CartLineNotesView.as_view(), name="api-cart-line-notes"),
    path("cart/coupon/", CartCouponView.as_view(), name="api-cart-coupon"),
    # A sacola entre a loja e a conversa com a Nice (OC-16)
    path(
        "cart/continue-in-conversation/",
        CartContinueInConversationView.as_view(),
        name="api-cart-continue-in-conversation",
    ),
    path("cart/bring/", CartBringView.as_view(), name="api-cart-bring"),
    # Checkout
    path("checkout/", views.CheckoutView.as_view(), name="api-checkout"),
    path("checkout/recover/", views.CheckoutRecoverView.as_view(), name="api-checkout-recover"),
    path("checkout/draft/", CheckoutDraftView.as_view(), name="api-checkout-draft"),
    path("checkout/loyalty/", CheckoutLoyaltyView.as_view(), name="api-checkout-loyalty"),
    # Availability
    path("availability/<str:sku>/", AvailabilityView.as_view(), name="api-availability"),
    path("availability/<str:sku>/notify/intent/", StockAlertIntentView.as_view(), name="api-availability-notify-intent"),
    path("availability/<str:sku>/notify/", StockAlertSubscribeView.as_view(), name="api-availability-notify"),
    path("stock-alert/manage/", StockAlertManagementView.as_view(), name="api-stock-alert-manage"),
    # FOMO — badges de urgência real (últimas unidades, saiu do forno…).
    # Fetch canônico do canal SSE ``fomo-<sku>``: o push só avisa que mudou.
    path("fomo/<str:sku>/", FomoBadgesView.as_view(), name="api-fomo"),
    # Stream público por SKU. Canal efêmero (sem histórico): o evento diz "mudou",
    # o cliente refaz o GET acima. O app Nuxt conecta via BFF (same-origin).
    path(
        "fomo/<str:sku>/events/",
        eventstream_view,
        {"format-channels": ["fomo-{sku}"]},
        name="api-fomo-events",
    ),
    # Loja viva (WP-L04, #2784): aviso público de que o estado público de um SKU
    # mudou, com o SKU. O canal cru de estoque não sai daqui (ADR-018 §5.1): a rota
    # entrega só ``shelf-update``, e a página refaz a leitura canônica (ADR-016).
    path("storefront/shelf/events/", storefront_shelf_events_view, name="api-storefront-shelf-events"),
    # Catalog
    path("catalog/products/", ProductListView.as_view(), name="api-catalog-products"),
    path("catalog/products/<str:sku>/", ProductDetailView.as_view(), name="api-catalog-product-detail"),
    path("catalog/collections/", CollectionListView.as_view(), name="api-catalog-collections"),
    # Tracking
    path("tracking/<str:ref>/", OrderTrackingView.as_view(), name="api-tracking"),
    # O link do aviso (``/pedido/<ref>~<selo>``): a página troca o selo aqui antes de
    # ler o pedido. Sem login e sem conta: só este pedido (DEV-2026-093).
    path("tracking/<str:ref>/access/", OrderCapabilityAccessView.as_view(), name="api-tracking-access"),
    # Realtime — push instantâneo do acompanhamento (canal ``order-<ref>``).
    # order_events_view autoriza só o dono/staff (mesmo gate do ShopmanChannelManager)
    # e devolve 404 aos demais, então o EventSource do convidado falha limpo e o
    # cliente Nuxt fica no poll. O app Nuxt conecta via BFF
    # (surfaces/storefront-nuxt/server/routes/sse), que faz streaming same-origin
    # deste endpoint — sem depender de CORS.
    path("tracking/<str:ref>/events/", order_events_view, name="api-tracking-events"),
    path("orders/<str:ref>/cancel/", OrderCancelView.as_view(), name="api-order-cancel"),
    path(
        "orders/<str:ref>/waitlist-confirm/",
        OrderWaitlistConfirmView.as_view(),
        name="api-order-waitlist-confirm",
    ),
    path("orders/<str:ref>/confirm-received/", OrderConfirmReceiptView.as_view(), name="api-order-confirm-received"),
    path("orders/<str:ref>/rate/", OrderRateView.as_view(), name="api-order-rate"),
    path(
        "orders/<str:ref>/contact-request/",
        OrderContactRequestView.as_view(),
        name="api-order-contact-request",
    ),
    path("orders/<str:ref>/payment/check/", OrderPaymentCheckView.as_view(), name="api-order-payment-check"),
    path(
        "orders/<str:ref>/payment/switch-to-pix/",
        OrderPaymentSwitchToPixView.as_view(),
        name="api-order-payment-switch-to-pix",
    ),
    path("orders/<str:ref>/payment/pix/", OrderRepaymentPixView.as_view(), name="api-order-repayment-pix"),
    path("orders/<str:ref>/conversation/", OrderConversationView.as_view(), name="api-order-conversation"),
    # A tela de pagamento sumiu (PAYMENT-TRACKING-MERGE): o GET/status foram
    # absorvidos por /tracking/{ref}/ + SSE. Só o gatilho de captura simulada fica.
    path("payment/<str:ref>/mock-confirm/", OrderPaymentMockConfirmView.as_view(), name="api-payment-mock-confirm"),
    path("orders/<str:ref>/reorder/", OrderReorderView.as_view(), name="api-order-reorder"),
    # Oferta anunciada → sacola montada. Sem login: o link do WhatsApp dorme horas.
    path("offers/<slug:ref>/claim/", OfferClaimView.as_view(), name="api-offer-claim"),
    # Account
    path("account/summary/", AccountSummaryView.as_view(), name="api-account-summary"),
    path("account/profile/", ProfileView.as_view(), name="api-account-profile"),
    path("account/addresses/", AddressListView.as_view(), name="api-account-addresses"),
    path("account/addresses/<int:pk>/", AddressDetailView.as_view(), name="api-account-address-detail"),
    path("account/favorites/", FavoriteListView.as_view(), name="api-account-favorites"),
    path("account/favorites/<str:sku>/", FavoriteDetailView.as_view(), name="api-account-favorite-detail"),
    path("account/orders/", OrderHistoryView.as_view(), name="api-account-orders"),
    path("account/orders/active/", ActiveOrderCountView.as_view(), name="api-account-active-orders"),
    path("account/preferences/food/", FoodPreferenceToggleView.as_view(), name="api-account-food-preferences"),
    path(
        "account/preferences/notifications/",
        NotificationPreferenceToggleView.as_view(),
        name="api-account-notification-preferences",
    ),
    # A pergunta de novidades, feita uma vez num sheet da loja depois de entrar
    # (carimbo em Customer.metadata). A chave continua em account/preferences/notifications/.
    path("account/marketing-prompt/", MarketingPromptView.as_view(), name="api-account-marketing-prompt"),
    path("account/passkeys/", AccountPasskeyListView.as_view(), name="api-account-passkeys"),
    path("account/passkeys/<str:credential_id>/", AccountPasskeyDetailView.as_view(), name="api-account-passkey-detail"),
    path("account/devices/", AccountDeviceListView.as_view(), name="api-account-devices"),
    path("account/devices/<uuid:device_id>/", AccountDeviceDetailView.as_view(), name="api-account-device-detail"),
    path("account/accesses/", AccountAccessListView.as_view(), name="api-account-accesses"),
    path("account/accesses/<str:access_ref>/", AccountAccessDetailView.as_view(), name="api-account-access-detail"),
    path("account/phone/request/", PhoneChangeRequestView.as_view(), name="api-account-phone-request"),
    path("account/phone/confirm/", PhoneChangeConfirmView.as_view(), name="api-account-phone-confirm"),
    path("account/step-up/", AccountStepUpView.as_view(), name="api-account-step-up"),
    path("account/not-me/", AccountNotMeView.as_view(), name="api-account-not-me"),
    path("account/export/", AccountExportView.as_view(), name="api-account-export"),
    path("account/delete/", AccountDeleteView.as_view(), name="api-account-delete"),
    # Geocoding (server-side — key stays on the server)
    path("geocode/cep/", CepLookupView.as_view(), name="api-geocode-cep"),
    path("geocode/reverse/", ReverseGeocodeView.as_view(), name="api-geocode-reverse"),
]
