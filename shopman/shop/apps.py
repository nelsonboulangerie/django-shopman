"""
Django AppConfig for the Shopman orchestrator.

Wiring:
  1. Handler/modifier/validator registration via shopman.handlers.register_all()
  2. Rules engine boot + cache invalidation signal
  3. Core signal order_changed → lifecycle.dispatch()
  4. Core signal production_changed → production_lifecycle.dispatch_production()
  5. Django signal got_request_exception → OperatorAlert (erro 500 vira aviso)
"""

from __future__ import annotations

import logging

from django.apps import AppConfig

logger = logging.getLogger(__name__)


def bootstrap_rules_on_connection(sender, connection, **kwargs):
    """Run DB-backed rule bootstrap only on the app's default database."""
    from django.db import DEFAULT_DB_ALIAS

    if connection.alias != DEFAULT_DB_ALIAS:
        logger.debug("ShopmanConfig: skipping rules bootstrap for database alias=%s.", connection.alias)
        return

    from shopman.shop.rules.engine import bootstrap_active_rules

    bootstrap_active_rules()


class ShopmanConfig(AppConfig):
    name = "shopman.shop"
    label = "shop"
    verbose_name = "Loja"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        # 0. Register system checks
        import shopman.shop.checks  # noqa: F401

        # 0a. Conexão de banco cuja thread morreu volta ao pool (request cancelado
        #     no meio sob ASGI; ver shop/orphan_connections.py).
        from shopman.shop import orphan_connections

        orphan_connections.connect()

        # 0a'. Gravação feita por proxy (as páginas de Loja do Admin) é anunciada
        #      também como gravação do modelo dele (ver shop/proxy_signals.py).
        from shopman.shop import proxy_signals

        proxy_signals.connect()

        # 0a''. Pedido, estoque, produção, fila e pagamento nascem carimbados com quem,
        #       de onde e por causa de quê (ver shop/fact_context.py).
        from shopman.shop import fact_context

        fact_context.connect()

        # 0a'''. Publicar evento de tela não prende o gesto de quem vende quando o Redis
        #        não responde (ver shop/eventstream.py, ``_Publisher``).
        from shopman.shop import eventstream

        eventstream.connect_publisher()

        # 0b. Dashboard do Admin: template próprio, registrado explicitamente.
        #     "admin/index.html" de app é sombreado pelo do Unfold (que vem
        #     antes em INSTALLED_APPS), então o nome precisa ser exclusivo.
        self._register_admin_dashboard()

        # 1. Register handlers, modifiers, validators
        self._register_handlers()

        # 2. Boot rules engine + connect cache invalidation
        self._register_rules()

        # 3. Connect order_changed → lifecycle.dispatch
        self._connect_lifecycle_signal()

        # 4. Connect production_changed → production_lifecycle.dispatch_production
        self._connect_production_lifecycle_signal()

        # 5. Connect Recipe post_save → materialize Product ingredients,
        #    nutrition and dietary (allergens/diet) from the BOM
        self._connect_recipe_derivation_signal()

        # 6. Register CHANNEL RefType
        self._register_ref_types()

        # 7. Inject store-driven loyalty config into the guestman Core
        self._register_loyalty_resolvers()

        # 8. Inject store-driven stock-alert cooldown into the stockman Core
        self._register_stock_alert_resolvers()

        # 9. Guard the single SKU namespace shared by Product (Offerman) and
        #    Material (Buyman) — neither core can see the other (ADR-001)
        self._connect_sku_namespace_guard()

        # 10. Any RBAC membership edit invalidates open Marketing transaction
        #     authorizations and recent-auth evidence.
        import shopman.shop.marketing_security_signals  # noqa: F401

        # 11. Announcement truth closes/refreshes every personal alert sibling.
        import shopman.shop.user_notification_signals  # noqa: F401

        # 11a. Conexão de IA parada (sem saldo, chave, fora do ar) que sai de uso fecha o aviso dela (#5155).
        self._connect_ai_provider_alerts_closing()

        # 11b. Apagar campanha exclusiva de grupo: antes da FK do anúncio virar
        #      nula, os anúncios dela herdam os grupos (nunca viram envio para todos).
        self._connect_campaign_exclusivity_inheritance()

        # 12. Register curated-data backup resources (shop + Core packages)
        self._register_backup_resources()

        # 13. Connect got_request_exception → OperatorAlert (o 500 deixa de
        #     morrer no log). Ver shopman/shop/services/unhandled_errors.py.
        self._connect_unhandled_exception_alert()

        # 14. Login de cliente vira aviso pessoal e linha gerenciável em
        #     Segurança e dados. Só as portas marcadas do Storefront entram.
        self._connect_customer_sign_in_alerts()

    def _connect_customer_sign_in_alerts(self):
        from django.contrib.auth.signals import user_logged_in

        from shopman.shop.services.customer_sign_in import on_user_logged_in

        user_logged_in.connect(
            on_user_logged_in,
            dispatch_uid="shop.customer_sign_in.on_logged_in",
            weak=False,
        )

        # Experimento de versão (R4, OC-20): a aderência nasce no login, que é
        # comando, e nunca no GET do shell (a leitura não grava a sessão).
        from shopman.shop.services import experience

        user_logged_in.connect(
            experience.on_user_logged_in,
            dispatch_uid="shop.experience.remember_on_login",
            weak=False,
        )

    def _connect_unhandled_exception_alert(self):
        """Exceção não tratada vira alerta operacional.

        Um ponto só, e o mais abrangente: ``got_request_exception`` cobre DRF,
        Admin, webhooks e views simples, e não tem como alterar a resposta. O
        porquê da escolha (e por que não o ``EXCEPTION_HANDLER`` do DRF nem um
        middleware) está no topo de ``shop/services/unhandled_errors.py``.
        """
        from shopman.shop.services import unhandled_errors

        unhandled_errors.connect()
        logger.info("ShopmanConfig: unhandled exception alert connected.")

    def _register_admin_dashboard(self):
        from django.contrib import admin

        admin.site.index_template = "admin/dashboard.html"

    def _register_ref_types(self):
        try:
            from shopman.refs import register_ref_type
            from shopman.refs.types import RefType

            channel = RefType(
                slug="CHANNEL",
                label="Canal",
                allowed_targets=("shop.Channel",),
                unique_scope="all",
                normalizer="upper_strip",
            )
            try:
                register_ref_type(channel)
            except ValueError:  # silêncio-deliberado: registro é idempotente — o CHANNEL já está no registro
                pass
        except ImportError:  # silêncio-deliberado: shopman.refs é opcional; sem ele não há registro a alimentar
            pass

    def _register_loyalty_resolvers(self):
        """Drive guestman loyalty thresholds/stamps from Shop.defaults.

        The orchestrator owns store policy (Shop.defaults["loyalty"]); guestman
        stays decoupled. We push resolvers into the guestman conf so the Core
        reads live store config without importing the shop. Optional — silent if
        the loyalty contrib is not installed.
        """
        try:
            from shopman.guestman.contrib.loyalty import conf as loyalty_conf
        except ImportError:  # silêncio-deliberado: contrib opcional; sem ele não há resolver a registrar
            return

        from shopman.shop.loyalty_config import resolve_loyalty_config

        loyalty_conf.set_tier_thresholds_resolver(lambda: resolve_loyalty_config().tier_thresholds())
        loyalty_conf.set_default_stamps_target_resolver(lambda: resolve_loyalty_config().stamps_target)
        logger.info("ShopmanConfig: loyalty resolvers registered.")

    def _register_stock_alert_resolvers(self):
        """Drive the stockman alert cooldown from Shop.defaults["stock_alerts"].

        Same decoupling as loyalty: the orchestrator owns the policy, stockman
        stays agnostic. Optional — silent if the alerts contrib is absent.
        """
        try:
            from shopman.stockman import set_alert_cooldown_resolver
        except (ImportError, AttributeError):  # silêncio-deliberado: contrib opcional; sem ele não há resolver a registrar
            return

        def resolve_cooldown_minutes():
            from shopman.shop.models import Shop

            shop = Shop.load()
            cfg = (shop.defaults.get("stock_alerts") or {}) if shop and shop.defaults else {}
            raw = cfg.get("cooldown_minutes")
            if raw is None:
                return None
            try:
                return max(0, int(raw))
            except (TypeError, ValueError):
                logger.warning("stock_alerts.cooldown_unreadable value=%r", raw)
                return None

        set_alert_cooldown_resolver(resolve_cooldown_minutes)
        logger.info("ShopmanConfig: stock alert resolvers registered.")

    def _connect_sku_namespace_guard(self):
        """Mesmo SKU nos dois cadastros → mesma unidade, em toda porta.

        Product (cadastro de venda) e Material (cadastro de compra) podem
        dividir um SKU — é a coisa comprada que também se vende — e aí contam o
        mesmo estoque. Cores não se importam, então o porteiro da coerência é do
        orquestrador (ver ``shopman/shop/services/sku_namespace.py``).
        """
        from django.db.models.signals import pre_save
        from shopman.buyman.models import Material
        from shopman.offerman.models import Product

        from shopman.shop.services.sku_namespace import (
            refuse_material_unit_incoherent_with_product,
            refuse_product_unit_incoherent_with_material,
        )

        pre_save.connect(
            refuse_material_unit_incoherent_with_product,
            sender=Material,
            dispatch_uid="shopman.shop.sku_namespace.material",
            weak=False,
        )
        pre_save.connect(
            refuse_product_unit_incoherent_with_material,
            sender=Product,
            dispatch_uid="shopman.shop.sku_namespace.product",
            weak=False,
        )
        logger.info("ShopmanConfig: SKU coherence guard connected.")

    def _register_backup_resources(self):
        from shopman.shop.backup.resources import register_shop_resources
        from shopman.shop.backup.transactional import register_transactional_resources

        register_shop_resources()
        register_transactional_resources()
        logger.info("ShopmanConfig: backup resources registered.")

    def _register_handlers(self):
        """Register all directive handlers, modifiers, validators, and stock signals.

        Required components raise on failure.
        Optional components are silent when not configured; fatal when configured-but-wrong.
        See shopman.handlers.ALL_HANDLERS for the complete list.
        """
        from shopman.shop.handlers import register_all

        register_all()
        logger.info("ShopmanConfig: handlers registered.")

    def _connect_ai_provider_alerts_closing(self):
        """Rota de IA trocada, conexão desativada ou apagada: o aviso de conexão parada confere se ainda vale.

        A página Loja → Inteligência artificial grava pelo proxy ``ShopIntegrations``;
        o ouvinte liga em ``Shop`` e ouve essa gravação pelo repasse de
        ``shop/proxy_signals.py``.
        """
        from django.db.models.signals import post_delete, post_save

        from shopman.shop.ai_governor import close_provider_alerts_out_of_use
        from shopman.shop.models import AIConnection, Shop

        for model in (Shop, AIConnection):
            for signal in (post_save, post_delete):
                signal.connect(
                    close_provider_alerts_out_of_use,
                    sender=model,
                    dispatch_uid=f"shopman.shop.ai_provider_alerts.{model._meta.label_lower}.{signal is post_save}",
                )

    def _register_rules(self):
        """Wire rule cache invalidation and defer DB-backed bootstrap until DB is ready."""
        from django.db.backends.signals import connection_created
        from django.db.models.signals import post_save

        from shopman.shop.models import RuleConfig
        from shopman.shop.rules.engine import invalidate_rules_cache

        connection_created.connect(
            bootstrap_rules_on_connection,
            dispatch_uid="shopman.shop.rules.bootstrap_on_connection",
            weak=False,
        )

        post_save.connect(
            invalidate_rules_cache,
            sender=RuleConfig,
            dispatch_uid="shopman.shop.rules.invalidate_cache",
        )
        # Os canais da regra moram num M2M, gravado DEPOIS do post_save: sem
        # isto, tirar a Xepa de um canal no Admin só valia quando o cache vencesse.
        from django.db.models.signals import m2m_changed

        m2m_changed.connect(
            invalidate_rules_cache,
            sender=RuleConfig.channels.through,
            dispatch_uid="shopman.shop.rules.invalidate_cache_channels",
        )

        # O registro de atributos é lido a cada sugestão e a cada leitura de
        # produto; cadastrar um atributo no Admin precisa valer na hora, e não
        # daqui a uma hora.
        from django.db.models.signals import post_delete

        from shopman.shop.models import AttributeDefinition
        from shopman.shop.services.attributes import invalidate_cache

        for signal in (post_save, post_delete):
            signal.connect(
                invalidate_cache,
                sender=AttributeDefinition,
                dispatch_uid=f"shopman.shop.attributes.invalidate_cache.{signal is post_save}",
            )
        logger.info("ShopmanConfig: rules engine wired.")

    def _connect_lifecycle_signal(self):
        """Connect Core signal order_changed → lifecycle.dispatch().

        This replaces the old channels.hooks.on_order_lifecycle signal handler.
        The old handler is NOT connected — channels app is not in INSTALLED_APPS.
        """
        from shopman.orderman.signals import order_changed

        from shopman.shop.lifecycle import QUEUED_PHASES, dispatch, enqueue_phase, secure_stock

        def on_order_changed(sender, order, event_type, actor, **kwargs):
            from django.db import transaction as _tx
            from shopman.orderman.models import Order

            if event_type == "created":
                # Gate duro de estoque: roda SÍNCRONO, dentro da transação do
                # CommitService — falha de reserva desfaz o pedido inteiro
                # (nenhuma linha órfã). O resto do lifecycle continua adiado
                # para depois do COMMIT.
                secure_stock(order)
                if (kwargs.get("commit_context") or {}).get("checkout_finalize"):
                    from shopman.shop.services.checkout import queue_post_commit_effects

                    queue_post_commit_effects(order)
                phase = "on_commit"
            elif event_type == "status_changed":
                phase = f"on_{order.status}"
            else:
                return

            if phase in QUEUED_PHASES:
                enqueue_phase(order, phase)
                return

            order_pk = order.pk

            def dispatch_fresh_order() -> None:
                # Other on-commit receivers may have merged operational
                # lineage into Order.data before lifecycle runs.  Capturing
                # the signal instance here would later save a stale JSON
                # snapshot and silently erase those writes.
                dispatch(Order.objects.get(pk=order_pk), phase)

            _tx.on_commit(dispatch_fresh_order)

        order_changed.connect(
            on_order_changed,
            dispatch_uid="shopman.shop.lifecycle.on_order_changed",
            weak=False,
        )
        logger.info("ShopmanConfig: lifecycle signal connected.")

        self._connect_staging_autopilot_signal(order_changed)

    def _connect_staging_autopilot_signal(self, order_changed):
        """Liga o operador de mentira do staging — só onde ele pode agir.

        Fora de staging/dev (ou com a flag desligada) o receiver nem é
        conectado: em produção nenhum pedido de cliente real anda sozinho.
        """
        from shopman.shop.services import staging_autopilot

        if not staging_autopilot.is_enabled():
            return

        order_changed.connect(
            staging_autopilot.on_order_changed,
            dispatch_uid="shopman.shop.staging_autopilot.on_order_changed",
            weak=False,
        )
        logger.warning(
            "ShopmanConfig: piloto automático de STAGING ligado — pedidos avançam sozinhos a cada %ds, sem operador.",
            staging_autopilot.delay_seconds(),
        )

    def _connect_production_lifecycle_signal(self):
        """Connect Core signal production_changed → production_lifecycle.dispatch_production()."""
        from shopman.craftsman.signals import production_changed

        from shopman.shop.production_lifecycle import on_production_changed_receiver

        production_changed.connect(
            on_production_changed_receiver,
            dispatch_uid="shopman.shop.production_lifecycle.on_production_changed",
            weak=False,
        )
        logger.info("ShopmanConfig: production lifecycle signal connected.")

    def _connect_campaign_exclusivity_inheritance(self):
        """``pre_delete`` de ``Campaign`` → ``campaign_exclusivity.forget_campaign``.

        A API do Marketing já chama ``forget_campaign`` ao apagar; este gancho cobre
        qualquer outro caminho de exclusão (shell, comando, cascata), porque é antes
        do ``delete`` que ``campaign_refs`` ainda diz quais grupos herdar.
        """
        from django.db.models.signals import pre_delete

        from shopman.shop.models import Campaign
        from shopman.shop.services.campaign_exclusivity import forget_campaign

        def _forget(sender, instance, **kwargs):
            forget_campaign(instance.pk)

        pre_delete.connect(
            _forget,
            sender=Campaign,
            weak=False,
            dispatch_uid="shopman.shop.campaign_exclusivity.forget_campaign",
        )

    def _connect_recipe_derivation_signal(self):
        """Materialize Product weight, ingredients, nutrition and dietary on Recipe save.

        Three derivations share the BOM and the same idempotency contract,
        cada uma recusando sobrescrever o próprio override manual:
        - peso da peça (carimbo ``metadata["derived_from"]["unit_weight"]``);
        - nutrition + ingredients (``nutrition_facts["auto_filled"]=False``);
        - alérgenos + dieta (proveniência ``source="manual"`` bloqueia).
        See ``docs/decisions/adr-008-pdp-nutrition.md``.

        **A ordem importa.** O peso vem primeiro porque a porção do rótulo
        nutricional é calculada a partir de ``unit_weight_g``: derivar a
        nutrição antes do peso a deixaria descrevendo a peça anterior até o
        próximo save da ficha.

        Toda derivação carimba de qual versão da ficha ela veio
        (``shop.services.derived_provenance``), e é esse carimbo que a leitura
        da promessa compara para dizer o que envelheceu.
        """
        from functools import partial

        from django.db import transaction
        from django.db.models.signals import post_save
        from shopman.craftsman.models import Recipe
        from shopman.offerman.models import Product

        from shopman.shop.services.dietary_from_recipe import (
            aggregate_dietary_from_recipe,
        )
        from shopman.shop.services.nutrition_from_recipe import (
            fill_nutrition_from_recipe,
            refresh_products_made_with,
            remember_recipe_beside_new_text,
        )
        from shopman.shop.services.unit_weight_from_recipe import (
            fill_unit_weight_from_recipe,
        )

        def on_recipe_saved(sender, instance: Recipe, created: bool, **kwargs):
            if not instance.is_active:
                return
            # Uma massa muda todo produto que a leva, e as linhas podem ser gravadas depois da ficha.
            transaction.on_commit(partial(refresh_products_made_with, instance.output_sku))
            product = Product.objects.filter(sku=instance.output_sku).first()
            if product is None:
                return
            try:
                fill_unit_weight_from_recipe(product)
            except Exception:
                logger.exception(
                    "unit_weight_from_recipe: failed for product=%s recipe=%s",
                    instance.output_sku, instance.ref,
                )
            try:
                fill_nutrition_from_recipe(product)
            except Exception:
                logger.exception(
                    "nutrition_from_recipe: failed for product=%s recipe=%s",
                    instance.output_sku,
                    instance.ref,
                )
            try:
                aggregate_dietary_from_recipe(product)
            except Exception:
                logger.exception(
                    "dietary_from_recipe: failed for product=%s recipe=%s",
                    instance.output_sku,
                    instance.ref,
                )

        post_save.connect(
            on_recipe_saved,
            sender=Recipe,
            dispatch_uid="shopman.shop.services.recipe_derivation.on_recipe_saved",
            weak=False,
        )

        def on_product_saved(sender, instance: Product, raw: bool = False, **kwargs):
            if raw:
                return
            try:
                remember_recipe_beside_new_text(instance)
            except Exception:
                logger.exception("nutrition_from_recipe: não guardei a ficha ao lado do texto de %s", instance.sku)

        post_save.connect(
            on_product_saved,
            sender=Product,
            dispatch_uid="shopman.shop.services.recipe_derivation.on_product_saved",
            weak=False,
        )
        logger.info("ShopmanConfig: recipe derivation signal connected.")
