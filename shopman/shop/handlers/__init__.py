"""
Directive handlers, modifiers, validators registered at app boot.

ALL_HANDLERS is the authoritative flat list of every component this framework
registers — no separation between "core" and "optional". Optional components
have their own guard (missing setting → skip silently; present but broken → raise).

register_all() is called once by ShopmanConfig.ready().

Boot rules:
  - Required component fails  → raise (visible, never silent)
  - Optional, not configured  → skip silently
  - Optional, configured-but-wrong → raise (operator made a mistake)
"""

from __future__ import annotations

import importlib
import logging

from django.conf import settings
from shopman.orderman import registry

logger = logging.getLogger(__name__)

# ── ALL_HANDLERS — single source of truth ──

ALL_HANDLERS = [
    "shopman.shop.handlers.checkout.CheckoutConvenienceHandler",
    # Lifecycle
    "shopman.shop.handlers.lifecycle_phase.LifecyclePhaseHandler",
    "shopman.shop.handlers.confirmation.ConfirmationTimeoutHandler",
    "shopman.shop.handlers.confirmation.StaleNewOrderAlertHandler",
    "shopman.shop.handlers.payment_timeout.PaymentTimeoutHandler",
    "shopman.shop.handlers.card_authorization.CardAuthorizationWatchHandler",
    # ManyChat: o cliente pendente volta a tentar o WhatsApp (DEV-2026-1712)
    "shopman.shop.handlers.manychat_retry.ManychatContactRetryHandler",
    # Vitrine: a reserva que vence avisa no próprio prazo (#2785)
    "shopman.shop.handlers.shelf_recheck.ShelfRecheckHandler",
    # Production
    "shopman.shop.handlers.production_alerts.ProductionLateCheckHandler",
    "shopman.shop.handlers._stock_receivers.ProductionShortLotHandler",  # o lote curto com repescagem (#5649)
    "shopman.shop.handlers._stock_receivers.CartArrivalNoticeHandler",
    # Vigia do fluxo que parou: o maintenance_worker sem ciclo vira aviso (DEV-2026-265)
    "shopman.shop.handlers.flow_watch.MaintenanceWorkerWatchHandler",
    # Cozinha (avisos no bolso: pedido novo e atraso)
    "shopman.shop.handlers.kds_alerts.KDSTicketLateHandler",
    # Campanha (marketing operacional)
    "shopman.shop.handlers.campaign.AnnouncementHandler",
    "shopman.shop.handlers.campaign.AnnouncementNotifyHandler",
    "shopman.shop.handlers.campaign.CampaignOccurrenceHandler",
    # Mock PIX (dev/test only; only fires when payment_mock scheduled a directive)
    "shopman.shop.handlers.mock_pix.MockPixConfirmHandler",
    # Piloto automático de staging (nunca em produção — o handler se recusa a agir)
    "shopman.shop.handlers.staging_autopilot.StagingAutopilotHandler",
    # Fulfillment
    "shopman.shop.handlers.fulfillment.FulfillmentCreateHandler",
    "shopman.shop.handlers.fulfillment.FulfillmentUpdateHandler",
    "shopman.shop.handlers.delivery_auto_complete.DeliveryAutoCompleteHandler",
    "shopman.shop.handlers.handoff_commit.HandoffCommitHandler",
    # Courier (logística externa — no-op sem adapter "courier" resolvido)
    "shopman.shop.handlers.courier_dispatch.CourierDispatchHandler",
    "shopman.shop.handlers.courier_cancel.CourierCancelHandler",
    "shopman.shop.handlers.courier_sync.CourierSyncHandler",
    # Notification
    "shopman.shop.handlers.notification.NotificationSendHandler",
    "shopman.shop.handlers.notification_push.NotificationPushHandler",
    # Returns
    "shopman.shop.handlers.returns.ReturnHandler",
    # Loyalty
    "shopman.shop.handlers.loyalty.LoyaltyEarnHandler",
    "shopman.shop.handlers.loyalty.LoyaltyRedeemHandler",
    "shopman.shop.handlers.loyalty.LoyaltyRevokeHandler",
    "shopman.shop.handlers.loyalty.LoyaltyRestoreHandler",
    # Fiscal (requires SHOPMAN_FISCAL_ADAPTER)
    "shopman.shop.handlers.fiscal.NFCeEmitHandler",
    "shopman.shop.handlers.fiscal.NFCeCancelHandler",
    "shopman.shop.handlers.fiscal.NFCeContingencyCheckHandler",
    # Accounting (requires SHOPMAN_ACCOUNTING_BACKEND)
    "shopman.shop.handlers.accounting.PurchaseToPayableHandler",
    # Pricing modifiers
    "shopman.shop.handlers.pricing.ItemPricingModifier",
    "shopman.shop.handlers.pricing.OffermanPricingBackend",
    "shopman.shop.handlers.pricing.SessionTotalModifier",
    # Validators
    "shopman.shop.rules.validation.DeliveryZoneRule",
    # Pricing modifiers (via shopman.modifiers)
    "shopman.shop.modifiers.DeliveryFeeModifier",
    "shopman.shop.modifiers.DiscountModifier",
    "shopman.shop.modifiers.LotDiscountModifier",
    "shopman.shop.modifiers.LoyaltyRedeemModifier",
    "shopman.shop.modifiers.ManualDiscountModifier",
    "shopman.shop.modifiers.TimeWindowDiscountModifier",
]


# ── register_all ──


def register_all() -> None:
    """Register all directive handlers, modifiers, validators, and signals."""
    from shopman.shop.handlers.checkout import CheckoutConvenienceHandler
    registry.register_directive_handler(CheckoutConvenienceHandler())
    _register_notification_handlers()
    _register_confirmation_handler()
    from shopman.shop.handlers.lifecycle_phase import LifecyclePhaseHandler

    registry.register_directive_handler(LifecyclePhaseHandler())
    _register_payment_timeout_handler()
    _register_payment_refund_handler()
    _register_mock_pix_handler()
    _register_staging_autopilot_handler()
    _register_customer_strategies()
    _register_fiscal_handlers()
    _register_fiscal_publication_gate()
    _register_accounting_handler()
    _register_return_handler()
    _register_fulfillment_handler()
    _register_preorder_handler()
    _register_made_to_order_handlers()
    _register_delivery_auto_complete_handler()
    _register_courier_handlers()
    _register_loyalty_handler()
    _register_pricing_modifiers()
    _register_validators()
    _register_stock_signals()
    _register_production_alerts()
    from shopman.shop.handlers.flow_watch import MaintenanceWorkerWatchHandler

    registry.register_directive_handler(MaintenanceWorkerWatchHandler())
    _register_demand_anchor()
    _register_production_cost()
    _register_kds_alerts()
    _register_production_order_sync()
    _register_alert_resolution()
    _register_sse_emitters()
    from shopman.shop.handlers.manychat_retry import ManychatContactRetryHandler

    registry.register_directive_handler(ManychatContactRetryHandler())
    from shopman.shop.handlers.shelf_recheck import ShelfRecheckHandler

    registry.register_directive_handler(ShelfRecheckHandler())
    _register_catalog_projection_handler()
    _register_catalog_signals()
    _register_ifood_status_callbacks()
    _register_ifood_merchant()
    from shopman.shop.handlers.ifood_handshake import IFoodHandshakeResponseHandler

    registry.register_directive_handler(IFoodHandshakeResponseHandler())
    _register_campaign()
    from shopman.shop import fact_context

    fact_context.follow_directives()


# ── Individual registrations ──


def _register_alert_resolution() -> None:
    from shopman.shop.handlers import alert_resolution

    alert_resolution.connect()
    # Rascunho de pergunta frequente vindo de conversa: aviso no topo do Gestor (WP-15).
    from shopman.shop.services import faq_drafts

    faq_drafts.connect()


def _register_notification_handlers() -> None:
    from shopman.shop.adapters import notification_email, notification_manychat
    from shopman.shop.handlers.notification import NotificationSendHandler
    from shopman.shop.handlers.notification_push import NotificationPushHandler
    from shopman.shop.notifications import register_backend

    registry.register_directive_handler(NotificationSendHandler())
    registry.register_directive_handler(NotificationPushHandler())
    register_backend("email", notification_email)
    register_backend("manychat", notification_manychat)
    if "console" in (getattr(settings, "SHOPMAN_NOTIFICATION_ADAPTERS", {}) or {}):
        from shopman.shop.adapters import notification_console

        register_backend("console", notification_console)

    # SMS de notificação = Comtele (mesma conta/config do OTP, SHOPMAN_SMS).
    # O adapter é inerte (is_available False) sem api_key+route.
    from shopman.shop.adapters import notification_sms

    register_backend("sms", notification_sms)


def _register_confirmation_handler() -> None:
    from shopman.shop.handlers.confirmation import (
        ConfirmationTimeoutHandler,
        StaleNewOrderAlertHandler,
    )
    registry.register_directive_handler(ConfirmationTimeoutHandler())
    registry.register_directive_handler(StaleNewOrderAlertHandler())


def _register_made_to_order_handlers() -> None:
    from shopman.shop.handlers.made_to_order import (
        MadeToOrderCancellationHandler,
        MadeToOrderConsumeHandler,
    )
    registry.register_directive_handler(MadeToOrderConsumeHandler())
    registry.register_directive_handler(MadeToOrderCancellationHandler())


def _register_preorder_handler() -> None:
    from shopman.shop.handlers.preorder import PreorderActivateHandler
    registry.register_directive_handler(PreorderActivateHandler())


def _register_payment_timeout_handler() -> None:
    from shopman.shop.handlers.card_authorization import CardAuthorizationWatchHandler
    from shopman.shop.handlers.payment_timeout import PaymentTimeoutHandler
    registry.register_directive_handler(PaymentTimeoutHandler())
    registry.register_directive_handler(CardAuthorizationWatchHandler())


def _register_payment_refund_handler() -> None:
    from shopman.shop.handlers.payment_refund import PaymentRefundHandler
    registry.register_directive_handler(PaymentRefundHandler())


def _register_mock_pix_handler() -> None:
    """Register the mock PIX confirmation handler whenever the PIX payment
    adapter resolves to ``shopman.shop.adapters.payment_mock``.

    The handler is harmless if no directive ever fires (mock mode off), but
    gating registration on the adapter choice keeps production environments
    free of a handler whose topic nothing ever publishes.
    """
    pix_adapter = getattr(settings, "SHOPMAN_PAYMENT_ADAPTERS", {}).get("pix", "")
    if pix_adapter != "shopman.shop.adapters.payment_mock":
        return
    from shopman.shop.handlers.mock_pix import MockPixConfirmHandler
    registry.register_directive_handler(MockPixConfirmHandler())


def _register_staging_autopilot_handler() -> None:
    """Registra o piloto automático só onde ele pode agir (staging/dev).

    Mesma lógica do mock PIX: nada publica esse tópico em produção, então o
    handler nem precisa existir lá. Se uma directive órfã sobrar de um staging
    antigo, o próprio handler recusa como falha terminal.
    """
    from shopman.shop.services import staging_autopilot

    if not staging_autopilot.is_enabled():
        return
    from shopman.shop.handlers.staging_autopilot import StagingAutopilotHandler
    registry.register_directive_handler(StagingAutopilotHandler())


def _register_customer_strategies() -> None:
    """Import instance-specific customer strategy modules from SHOPMAN_CUSTOMER_STRATEGY_MODULES.

    Each module is expected to call register_strategy() at module level.
    If the setting is present, a missing or broken module is fatal (configured-but-wrong).
    """
    strategy_modules = getattr(settings, "SHOPMAN_CUSTOMER_STRATEGY_MODULES", [])
    for module_path in strategy_modules:
        importlib.import_module(module_path)
        logger.info("shopman.handlers: loaded customer strategies from %s", module_path)


def _register_fiscal_handlers() -> None:
    backend = _load_optional_backend("SHOPMAN_FISCAL_ADAPTER", "fiscal")
    if not backend:
        return
    from shopman.shop.handlers.fiscal import NFCeCancelHandler, NFCeContingencyCheckHandler, NFCeEmitHandler
    registry.register_directive_handler(NFCeEmitHandler(backend=backend))
    registry.register_directive_handler(NFCeCancelHandler(backend=backend))
    registry.register_directive_handler(NFCeContingencyCheckHandler(backend=backend))


def _register_fiscal_publication_gate() -> None:
    """Liga o porteiro fiscal do catálogo (pre_save em Product/ListingItem).

    Os receivers são ligados sempre; quem decide agir é a chave
    ``SHOPMAN_FISCAL_REQUIRE_CLASSIFICATION_ON_PUBLISH``, lida a cada save. Ligar
    a conexão pelo settings faria a chave só valer no boot — e o deployment liga
    a chave junto com o adapter fiscal, não antes.
    """
    from shopman.shop.handlers import fiscal_gate

    fiscal_gate.connect()

    # Depois do porteiro fiscal: o espelho grava pelo mesmo save() e passa por ele.
    from shopman.shop.handlers import listing_mirror as listing_mirror_handler
    listing_mirror_handler.connect()

    from shopman.shop.handlers import access_link as access_link_handler
    access_link_handler.connect()


def _register_accounting_handler() -> None:
    backend = _load_optional_backend("SHOPMAN_ACCOUNTING_BACKEND", "accounting")
    if not backend:
        return
    from shopman.shop.handlers.accounting import PurchaseToPayableHandler
    registry.register_directive_handler(PurchaseToPayableHandler(backend=backend))


def _register_return_handler() -> None:
    from shopman.shop.handlers.returns import ReturnHandler
    registry.register_directive_handler(ReturnHandler())


def _register_fulfillment_handler() -> None:
    from shopman.shop.handlers.fulfillment import FulfillmentCreateHandler, FulfillmentUpdateHandler
    registry.register_directive_handler(FulfillmentCreateHandler())
    registry.register_directive_handler(FulfillmentUpdateHandler())


def _register_delivery_auto_complete_handler() -> None:
    from shopman.shop.handlers.delivery_auto_complete import DeliveryAutoCompleteHandler
    registry.register_directive_handler(DeliveryAutoCompleteHandler())
    from shopman.shop.handlers.handoff_commit import HandoffCommitHandler

    registry.register_directive_handler(HandoffCommitHandler())


def _register_courier_handlers() -> None:
    # Sempre registrados: os directives só entram na fila quando um adapter
    # "courier" resolve (request_dispatch checa), e os handlers revalidam. O
    # adapter pode vir de Shop.integrations (DB), invisível no boot — gate por
    # settings deixaria directives órfãos com handler_not_found.
    from shopman.shop.handlers.courier_cancel import CourierCancelHandler
    from shopman.shop.handlers.courier_dispatch import CourierDispatchHandler
    from shopman.shop.handlers.courier_sync import CourierSyncHandler
    registry.register_directive_handler(CourierDispatchHandler())
    registry.register_directive_handler(CourierCancelHandler())
    registry.register_directive_handler(CourierSyncHandler())


def _register_loyalty_handler() -> None:
    from shopman.shop.handlers.loyalty import (
        LoyaltyEarnHandler,
        LoyaltyRedeemHandler,
        LoyaltyRestoreHandler,
        LoyaltyRevokeHandler,
    )
    registry.register_directive_handler(LoyaltyEarnHandler())
    registry.register_directive_handler(LoyaltyRedeemHandler())
    registry.register_directive_handler(LoyaltyRevokeHandler())
    registry.register_directive_handler(LoyaltyRestoreHandler())


def _register_pricing_modifiers() -> None:
    from shopman.shop.discount_spread import SplitLineMergeModifier
    from shopman.shop.handlers.pricing import ItemPricingModifier, OffermanPricingBackend, SessionTotalModifier
    from shopman.shop.modifiers import (
        CustomerPricingModifier,
        DeliveryFeeModifier,
        DiscountModifier,
        LotDiscountModifier,
        LoyaltyRedeemModifier,
        ManualDiscountModifier,
        TimeWindowDiscountModifier,
    )

    backend = OffermanPricingBackend()
    for modifier in [
        # O cliente vira contexto ANTES do preço: a cascata "faixa do cliente ->
        # listing" do ItemPricingModifier depende dele (ordem 5 < 10).
        CustomerPricingModifier(),
        # A linha que o rateio partiu volta inteira antes do preço (ordem 8 < 10).
        SplitLineMergeModifier(),
        ItemPricingModifier(backend=backend),
        LotDiscountModifier(),
        DiscountModifier(),
        SessionTotalModifier(),
        DeliveryFeeModifier(),
        LoyaltyRedeemModifier(),
        ManualDiscountModifier(),
        TimeWindowDiscountModifier(),
    ]:
        registry.register_modifier(modifier)


def _register_validators() -> None:
    from shopman.shop.policies.order_payment import PaymentMethodRule
    from shopman.shop.rules.validation import DeliveryFiscalIdentityRule, DeliveryZoneRule, PricedItemsRule
    registry.register_validator(DeliveryZoneRule())
    registry.register_validator(PricedItemsRule())
    registry.register_validator(PaymentMethodRule())
    registry.register_validator(DeliveryFiscalIdentityRule())


def _register_sse_emitters() -> None:
    """Wire SSE push emitters (WP-AV-10).

    Signals fire on Hold/Move/Product/ListingItem changes and publish to the
    per-channel SSE stream so storefront and POS clients refresh their badges
    without polling.
    """
    from shopman.shop.handlers._sse_emitters import _connect

    _connect()


def _register_stock_signals() -> None:
    from shopman.stockman.signals import holds_materialized

    from shopman.shop.handlers._stock_receivers import CartArrivalNoticeHandler, on_holds_materialized
    holds_materialized.connect(on_holds_materialized, weak=False)
    registry.register_directive_handler(CartArrivalNoticeHandler())
    logger.info("shopman.handlers: connected holds_materialized receiver.")

    # Sem guarda de ImportError: o Craftsman é dependência do orquestrador (os alertas e a
    # campanha importam o mesmo sinal direto), e a guarda só escondia um receptor quebrado,
    # deixando as reservas sem acompanhar a produção sem que ninguém soubesse (K2, #3918).
    from shopman.craftsman.signals import production_changed

    from shopman.shop.handlers._stock_receivers import (
        ProductionShortLotHandler,
        on_production_adjusted,
        on_production_finished,
        on_production_voided,
    )
    production_changed.connect(on_production_voided, weak=False)
    production_changed.connect(on_production_adjusted, weak=False)
    production_changed.connect(on_production_finished, weak=False)
    registry.register_directive_handler(ProductionShortLotHandler())  # quem avisa o lote curto (#5649)


def _register_demand_anchor() -> None:
    """Plano que cresce prende primeiro a demanda sem fornada da data (#2701)."""
    from shopman.shop.services import demand_anchor

    demand_anchor.connect()
    logger.info("shopman.handlers: connected demand anchor receiver.")


def _register_production_alerts() -> None:
    from shopman.shop.handlers import production_alerts

    production_alerts.connect()
    registry.register_directive_handler(production_alerts.ProductionLateCheckHandler())
    logger.info("shopman.handlers: connected production alert receivers.")


def _register_kds_alerts() -> None:
    from shopman.shop.handlers import kds_alerts

    kds_alerts.connect()
    registry.register_directive_handler(kds_alerts.KDSTicketLateHandler())
    logger.info("shopman.handlers: connected kitchen alert receivers.")


def _register_production_cost() -> None:
    """Custo congelado da fornada no ``finish`` (ADR-023 §3)."""
    from shopman.shop.handlers import production_cost

    production_cost.connect()


def _register_production_order_sync() -> None:
    from shopman.shop.handlers import production_order_sync

    production_order_sync.connect()


def _register_catalog_projection_handler() -> None:
    """Register CatalogProjectHandler for each configured projection backend.

    Backends resolve through Offerman's canonical registry
    (OFFERMAN["PROJECTION_BACKENDS"]) via get_projection_backend() — the same
    registry the manual sync command reconciles through.
    """
    from shopman.offerman.conf import get_projection_backend_channels

    from shopman.shop.handlers.catalog_projection import CatalogProjectHandler

    channels = get_projection_backend_channels()
    if not channels:
        return
    # Single handler dispatches to all backends (topic is unique per registry);
    # the handler reads listing_ref from the directive payload and resolves the
    # backend at handle-time via get_projection_backend().
    registry.register_directive_handler(CatalogProjectHandler(backend=None))
    logger.info(
        "shopman.handlers: registered CatalogProjectHandler for %s",
        ", ".join(channels),
    )


def _register_ifood_status_callbacks() -> None:
    """Register the iFood status callback handler + order_changed receiver.

    Gated on iFood *direct* being configured (OAuth client_id present). Without
    it, iFood runs in simulation-only mode and no callbacks should fire.
    """
    cfg = getattr(settings, "SHOPMAN_IFOOD", {}) or {}
    if not str(cfg.get("client_id") or "").strip():
        return
    from shopman.orderman.signals import order_changed

    from shopman.shop.handlers.ifood_status import (
        IFoodStatusCallbackHandler,
        on_order_status_changed,
    )
    registry.register_directive_handler(IFoodStatusCallbackHandler())
    order_changed.connect(on_order_status_changed, weak=False)
    logger.info("shopman.handlers: registered iFood status callbacks.")


def _register_ifood_merchant() -> None:
    """Loja aberta no iFood: horário/calendário → iFood e a pausa do gestor.

    Atrás de ``SHOPMAN_IFOOD["merchant_sync_enabled"]`` (env ``IFOOD_MERCHANT_SYNC``),
    desligado por padrão: desligado, o horário do iFood segue sendo o do Portal.
    """
    from shopman.shop.services import ifood_merchant

    if not ifood_merchant.enabled():
        return
    from django.db.models.signals import post_save

    from shopman.shop.handlers.ifood_merchant import (
        IFoodMerchantInterruptionHandler,
        IFoodMerchantSyncHandler,
        on_shop_saved,
    )
    from shopman.shop.models import Shop

    registry.register_directive_handler(IFoodMerchantSyncHandler())
    registry.register_directive_handler(IFoodMerchantInterruptionHandler())
    post_save.connect(on_shop_saved, sender=Shop, weak=False, dispatch_uid="shopman.ifood_merchant.shop_saved")
    logger.info("shopman.handlers: registered iFood merchant sync.")


def _register_campaign() -> None:
    """Wire campaign receivers (produção, disponibilidade, produto novo).

    Sempre registrados: sem ``Campaign`` ativa o ``evaluate()`` é um
    SELECT vazio, e gatear por config deixaria a loja muda até alguém
    lembrar de religar.
    """
    from shopman.shop.handlers import campaign

    campaign.connect()
    registry.register_directive_handler(campaign.AnnouncementHandler())
    registry.register_directive_handler(campaign.AnnouncementNotifyHandler())
    registry.register_directive_handler(campaign.CampaignOccurrenceHandler())
    logger.info("shopman.handlers: connected campaign receivers.")



def _register_catalog_signals() -> None:
    """Wire Offerman product_created / price_changed → catalog projection directives."""
    # Sem guarda de ImportError: o Offerman é dependência do orquestrador, e a guarda só
    # escondia um receptor quebrado, deixando os canais externos sem as mudanças do catálogo
    # sem que ninguém soubesse (K2, #3918).
    from shopman.offerman.signals import (
        availability_changed,
        price_changed,
        product_created,
        product_updated,
    )

    from shopman.shop.handlers.catalog_projection import (
        on_availability_changed,
        on_price_changed,
        on_product_created,
        on_product_updated,
    )
    product_created.connect(on_product_created, weak=False)
    product_updated.connect(on_product_updated, weak=False)
    price_changed.connect(on_price_changed, weak=False)
    availability_changed.connect(on_availability_changed, weak=False)
    # A coleção primária é a categoria no canal: trocar reenvia o item.
    from django.db.models.signals import post_delete, post_save
    from shopman.offerman.models import CollectionItem

    from shopman.shop.handlers.catalog_projection import on_collection_membership_changed

    post_save.connect(on_collection_membership_changed, sender=CollectionItem, weak=False,
                      dispatch_uid="shop.catalog.collection_membership.save")
    post_delete.connect(on_collection_membership_changed, sender=CollectionItem, weak=False,
                        dispatch_uid="shop.catalog.collection_membership.delete")
    logger.info("shopman.handlers: connected offerman catalog projection signals.")


# ── Backend loader ──


def _load_optional_backend(setting_key: str, label: str):
    """Load an optional backend class from a dotted path in settings.

    Returns None if the setting is absent (not configured → silent).
    Raises if the setting is present but the class cannot be loaded (configured-but-wrong → fatal).
    """
    dotted_path = getattr(settings, setting_key, None)
    if not dotted_path:
        return None
    module_path, class_name = dotted_path.rsplit(".", 1)
    module = importlib.import_module(module_path)
    return getattr(module, class_name)()
