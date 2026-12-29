"""Django AppConfig for the Shopman storefront (customer-facing surface)."""

from __future__ import annotations

from django.apps import AppConfig


class StorefrontConfig(AppConfig):
    name = "shopman.storefront"
    label = "storefront"
    verbose_name = "Loja online"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        # System check do Concierge (SHOPMAN_W022/W023): o que ele precisa para
        # responder, conferido na subida. Mora aqui porque o shop não importa
        # superfície.
        # Concierge de WhatsApp: o turno roda no worker de diretivas. O handler é
        # desta superfície (fala com o cliente), então é registrado daqui, não pelo
        # `shop.handlers` — o shop não importa superfície.
        from shopman.orderman import registry

        import shopman.storefront.checks  # noqa: F401
        from shopman.storefront.concierge.handler import ConciergeTurnHandler
        from shopman.storefront.concierge.intent_pilot import IntentPilotMeasureHandler
        from shopman.storefront.stock_alert_delivery import StockAlertDeliveryHandler

        registry.register_directive_handler(ConciergeTurnHandler())
        registry.register_directive_handler(StockAlertDeliveryHandler())
        # "Medir agora" do placar das intenções (Admin): a medição roda no worker.
        registry.register_directive_handler(IntentPilotMeasureHandler())
        # "Vou verificar" (WP-05): a equipe responde ou assume pelo cartão do sino, no
        # backstage, que não importa superfície; a Concierge se registra na porta do shop.
        from shopman.shop import concierge_verification
        from shopman.storefront.concierge import faq_promotion, verification
        from shopman.storefront.concierge.service import give_back_by_alert

        concierge_verification.register(
            answer=verification.answer, take_over=verification.take_over, promote_faq=faq_promotion.promote,
            give_back=give_back_by_alert,
        )
        # O B.I. mostra fala de cliente (a seção IA): só pelo redator da Concierge.
        from shopman.shop import concierge_reading
        from shopman.storefront.concierge.observation_privacy import redact_observation_text

        concierge_reading.register(redact=lambda text: redact_observation_text(text).text)
        # Número que muda de dono (D3): a conversa daquele número se desliga do
        # cadastro que o perdeu, na mesma transação que o tirou.
        from shopman.shop.services import auth as auth_service
        from shopman.storefront.concierge.service import detach_reassigned_number
        from shopman.storefront.services.stock_alerts import forget_left_number

        auth_service.on_number_left(detach_reassigned_number)
        auth_service.on_number_left(forget_left_number)
        # Loja viva (#2784): o canal da loja tem vitrine pública. O shop só calcula o
        # estado público do SKU (e publica ``shelf-<canal>``) para canal registrado aqui.
        from shopman.shop.services import public_shelf
        from shopman.storefront.constants import STOREFRONT_CHANNEL_REF

        public_shelf.register_public_channel(STOREFRONT_CHANNEL_REF)
        from shopman.shop import fact_context
        from shopman.storefront.continuum import CatalogStructureRefreshHandler

        registry.register_directive_handler(CatalogStructureRefreshHandler())
        fact_context.follow_directives()

        # Stock-back alerts: react to Stockman Move arrivals to notify waiters.
        from django.db.models.signals import post_save
        from shopman.stockman.models import Move

        from shopman.storefront.handlers import on_move_for_stock_alerts

        post_save.connect(
            on_move_for_stock_alerts,
            sender=Move,
            dispatch_uid="storefront.stock_alerts.on_move",
            weak=False,
        )

        # Entrar com a sacola cheia reprecifica a sacola (#3235): no login, que é
        # comando, e nunca no GET da sacola ou do checkout.
        from django.contrib.auth.signals import user_logged_in

        from shopman.storefront.cart import reprice_cart_on_login

        user_logged_in.connect(
            reprice_cart_on_login,
            dispatch_uid="storefront.cart.reprice_on_login",
            weak=False,
        )

        # Continuum 0.2: a escrita no catálogo marca a read model pública como
        # suja e põe a reconstrução na fila do worker (``build_catalog`` dentro
        # do ``CatalogStructureRefreshHandler``). O GET do snapshot e o shadow do
        # menu só leem; falha do cache nunca muda a resposta canônica do menu.
        from django.db.models.signals import m2m_changed, post_delete
        from shopman.guestman.models import PriceTierAdvantage
        from shopman.offerman.models import (
            Collection,
            CollectionItem,
            Listing,
            ListingItem,
            Product,
        )

        from shopman.shop.models import AttributeDefinition, OmotenashiCopy
        from shopman.storefront.continuum import schedule_catalog_structure_dirty

        for model in (
            # A coleção exclusiva de grupo sai do snapshot público quando nasce.
            PriceTierAdvantage,
            Product,
            Listing,
            ListingItem,
            Collection,
            CollectionItem,
            AttributeDefinition,
            OmotenashiCopy,
        ):
            for signal in (post_save, post_delete):
                signal.connect(
                    schedule_catalog_structure_dirty,
                    sender=model,
                    dispatch_uid=(
                        f"storefront.continuum.catalog_structure."
                        f"{model._meta.label_lower}.{signal is post_save}"
                    ),
                    weak=False,
                )
        m2m_changed.connect(
            schedule_catalog_structure_dirty,
            sender=Product.keywords.through,
            dispatch_uid="storefront.continuum.catalog_structure.product_keywords",
            weak=False,
        )

        # "Me avise quando sair do forno": o gatilho é a fornada, não a reposição.
        from shopman.craftsman.signals import production_changed

        from shopman.storefront.handlers import on_production_finished_for_stock_alerts

        production_changed.connect(
            on_production_finished_for_stock_alerts,
            dispatch_uid="storefront.stock_alerts.on_production_finished",
            weak=False,
        )

        # Exclusão de conta (LGPD art. 18): o shop anuncia, a loja apaga o que
        # é dela. Ver `shopman/shop/signals.py`.
        from shopman.shop.signals import customer_anonymized
        from shopman.storefront.handlers import on_customer_anonymized

        customer_anonymized.connect(
            on_customer_anonymized,
            dispatch_uid="storefront.privacy.on_customer_anonymized",
            weak=False,
        )
