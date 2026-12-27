"""ProductDetailProjection — immutable UI projection for the storefront PDP.

Phase 1 / step 2 of the PROJECTION-UI-PLAN. Mirrors the discipline of
``build_catalog``: the builder reads the orchestrator's read-side
(``shop.projections``) for pricing, bundle expansion, availability, and
session pricing, then emits a frozen, immutable shape the PDP template
consumes without ever touching Django model instances.

Substitutos NÃO pertencem à PDP (AVAILABILITY-PLAN §5) — só aparecem no
modal de erro de estoque. Por isso este projection não os carrega.

Never imports from ``shopman.storefront.views.*``.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from shopman.utils.monetary import format_money

from shopman.shop.projections import catalog_context
from shopman.shop.projections.pricing_quote import PriceQuoteProjection
from shopman.shop.projections.ready_promise import read_promise_facts
from shopman.shop.projections.storefront_context import session_pricing_hints
from shopman.shop.projections.types import (
    Availability,
    CategoryProjection,
)
from shopman.storefront.identity import customer_pricing_hints
from shopman.storefront.presentation.catalog import ready_now, unit_weight_label, viewer_collection_access
from shopman.storefront.presentation.fomo import FomoBadge, showcase_badges
from shopman.storefront.presentation.promise import PromiseProjection, availability_with_promise, promise_for
from shopman.storefront.presentation.status import availability_label as resolve_availability_label
from shopman.storefront.presentation.types import ComponentProjection

from .catalog import (
    CatalogItemProjection,
    _active_food_prefs,
    _cart_qty_by_sku,
    _favorite_skus,
    _food_safety_notice,
    _resolve_availability,
    build_catalog_items_for_products,
    notify_subscribed_skus,
    pause_and_notifiability,
)
from .dietary import allergens_notice as _allergens_notice
from .dietary import asks_diet, may_contain_conflicts, may_contain_notice
from .dietary import dietary_warnings as _dietary_warnings

if TYPE_CHECKING:
    from django.http import HttpRequest  # noqa: F401

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AllergenInfoProjection:
    """Allergen / dietary panel for a PDP.

    Every field is a display-ready string (or tuple) so the template can
    render without further formatting. ``None``/empty tuples mean the
    section should be hidden.
    """

    allergens: tuple[str, ...]
    dietary_info: tuple[str, ...]
    serves: str | None

    @property
    def has_any(self) -> bool:
        return bool(self.allergens or self.dietary_info or self.serves)


@dataclass(frozen=True)
class NutritionRowProjection:
    """One displayable row of the nutrition table.

    ``value_display`` is already formatted (``"12,5"``). ``unit`` is a
    short unit string (``"g"``, ``"mg"``, ``"kcal"``).
    ``percent_daily_value`` is the rounded %VD or ``None`` when the
    nutrient has no ANVISA reference value or the amount is zero.
    """

    field: str
    label: str
    value_display: str
    unit: str
    percent_daily_value: int | None


@dataclass(frozen=True)
class NutritionFactsProjection:
    """PDP-facing, pre-formatted nutrition table."""

    serving_size_display: str
    servings_per_container: int
    energy_kcal_display: str | None
    energy_pdv: int | None
    rows: tuple[NutritionRowProjection, ...]

    @property
    def has_any(self) -> bool:
        return bool(self.rows) or bool(self.energy_kcal_display)


@dataclass(frozen=True)
class ConservationInfoProjection:
    """Shelf life / storage guidance panel for a PDP.

    ``storage_tip`` is either the author's per-SKU override or the
    shop-wide default (resolved by ``_conservation``).
    """

    shelf_life_label: str | None
    storage_tip: str | None

    @property
    def has_any(self) -> bool:
        return bool(self.shelf_life_label or self.storage_tip)


@dataclass(frozen=True)
class PickupStoreProjection:
    """A loja onde a cliente retira: o nome que ela reconhece e o endereço."""

    name: str
    address: str


@dataclass(frozen=True)
class ProductDetailProjection:
    """Full projection for the storefront PDP."""

    sku: str
    slug: str
    name: str
    short_description: str
    long_description: str
    image_url: str | None
    gallery: tuple[str, ...]

    quote: PriceQuoteProjection

    # Availability
    availability: Availability
    availability_label: str
    can_add_to_cart: bool
    available_qty: int | None
    # "Pausado pelo operador" vs "esgotado de verdade" dentro de UNAVAILABLE.
    # `is_notifiable` (esgotado honesto: vendável, não pausado) habilita o CTA
    # "Me avise quando disponível" na PDP (WP-3).
    is_paused: bool
    is_notifiable: bool
    # "Me avise" já assinado por este viewer — persiste o estado do sino na PDP.
    is_notify_subscribed: bool
    is_favorite: bool
    dietary_warnings: tuple[str, ...]
    max_qty: int

    # Cart state
    qty_in_cart: int

    # Bundle composition
    is_bundle: bool
    components: tuple[ComponentProjection, ...]

    # Unit weight (spec próxima ao preço — "peça de ~250 g")
    unit_weight_label: str | None
    approx_dimensions_label: str | None

    # Preparado na hora: promessa DECLARADA da casa
    # (``Product.metadata["made_to_order"]``) — finalizado no momento de servir.
    #
    # Mora aqui, no bloco de atributos, e NÃO no selo de disponibilidade do card
    # do cardápio, de propósito. O selo do card só acende quando algo foge do
    # normal ("Últimas unidades", "Lista de espera", "Pausado") — é slot de
    # exceção, e a regra está escrita em `menu.ts`: *"Badge só quando informa:
    # disponível é o estado default e não ganha selo."* Esta frase é constante e
    # vale para ~1 em cada 4 produtos da casa; pô-la lá poria selo permanente em
    # um quarto dos cards e ensinaria o cliente a parar de ler o slot — custo que
    # recai sobre "Últimas unidades", que é o que de fato faz alguém agir.
    #
    # Na ficha ela é o oposto de ruído: é onde se decide, e onde os atributos
    # constantes já moram (alérgenos, restrições, peso, medidas).
    is_made_to_order: bool
    made_to_order_label: str

    # Dietary / allergen
    allergen: AllergenInfoProjection | None
    # O que falta na lista de alérgenos ("Alérgenos: não informado. Pergunte à equipe."); vazio com ela conferida.
    allergens_notice: str
    # O contato na produção ("Pode conter: soja."), que não é o que o produto contém; vazio sem a informação.
    may_contain_notice: str

    # Conservation / freshness
    conservation: ConservationInfoProjection | None

    # Ingredients (human text, pt-BR) + nutritional table
    ingredients_text: str | None
    trace_notice: str
    nutrition: NutritionFactsProjection | None

    # SEO/search-facing product facts
    seo_description: str
    seo_keywords: tuple[str, ...]
    # Identidade comercial do Catálogo do Gestor — a mesma do feed Google/Meta.
    # Vazio = não informado; a PDP não completa com a marca da loja.
    brand: str
    gtin: str
    mpn: str
    item_condition: str

    # Breadcrumb
    breadcrumb_category: CategoryProjection | None

    # Apresentação da coleção PRIMÁRIA (Collection.metadata): cor hex da paleta
    # NB e nome de ícone Lucide, para o hero-fallback da PDP sem foto (fundo
    # tintado + ícone + SKU). None sem coleção primária ou sem a chave.
    category_color: str | None = None
    category_icon: str | None = None

    # Escolhas no produto (sabor obrigatório, adicionais com preço), no formato
    # público de ``catalog_context.option_groups``. Vazio = adiciona direto.
    option_groups: tuple[dict, ...] = ()

    # Quando fica pronto: a MESMA promessa do card do cardápio
    # (``presentation/promise``), nunca uma frase montada no aparelho a partir
    # do estado da loja em cache. ``None`` = nada a prometer.
    promise: PromiseProjection | None = None

    # Onde retirar: a loja (nome e endereço) que a linha de retirada nomeia e que
    # o JSON-LD de Offer declara como local (``availableAtOrFrom``). O Google só
    # libera "retirada no mesmo dia" e "disponibilidade na loja" quando a página
    # do produto diz, no HTML do servidor, em qual loja o item está e quando fica
    # pronto (#2652). Vem da ``Shop``, nunca fixo no código. ``None`` quando a
    # casa não tem endereço cadastrado: sem endereço, a página não nomeia loja.
    pickup_store: PickupStoreProjection | None = None

    # Os selos de urgência do card do cardápio (#2807), a mesma derivação
    # (``presentation/fomo.showcase_badges``): fornada pronta há pouco, últimas
    # unidades, promoção acabando.
    fomo_badges: tuple[FomoBadge, ...] = ()


# ──────────────────────────────────────────────────────────────────────
# Builder
# ──────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class _LiveOffer:
    """O que a ficha diz da venda, com os MESMOS nomes do card do cardápio."""

    quote: PriceQuoteProjection
    availability: Availability
    availability_label: str
    can_add_to_cart: bool
    available_qty: int | None
    is_paused: bool
    is_notifiable: bool
    promise: PromiseProjection | None
    fomo_badges: tuple[FomoBadge, ...]


def _live_offer(product: Any, *, channel_ref: str, request: HttpRequest | None) -> _LiveOffer | None:
    """Preço, estoque e promessa lidos agora, para este visitante; ``None`` se ele não vê o produto."""
    if not _sku_visible_in_channel(product, channel_ref):
        return None

    # "Últimas unidades": o limiar é do SKU (a % sobre o dia dele), o teto é do canal.
    low_stock_threshold = catalog_context.running_low_thresholds([product.sku]).get(product.sku, 0)

    listed_q = catalog_context.listing_price_for_product(product, channel_ref)
    base_q = listed_q if listed_q is not None else product.base_price_q

    sku_collections = catalog_context.collection_refs_by_sku([product.sku]).get(product.sku, [])
    # Produto que só existe em coleção exclusiva de grupo: para quem não é do grupo
    # (anônimo incluído) ele não existe, como a página da coleção (404). A regra é a
    # do cardápio; o link direto não abre o que o cardápio esconde.
    if viewer_collection_access(request).hides_product(sku_collections):
        return None

    ft_hint, sub_hint = session_pricing_hints(request)
    tier_hint, segment_hint = customer_pricing_hints(request)
    price = catalog_context.contextual_price(
        product.sku,
        qty=1,
        listing_ref=channel_ref,
        context={
            "sku_collections": sku_collections,
            "session_total_q": sub_hint,
            "fulfillment_type": ft_hint,
            "price_tier": tier_hint,
            "customer_segment": segment_hint,
        },
        list_unit_price_q=base_q,
    )

    # Availability — read raw once, resolve to canonical enum.
    # Session-aware: add the session's own hold back to the promisable qty
    # so the PDP matches the cart's view for the shopper themselves
    # (AVAILABILITY-PLAN §3 max_orderable formula).
    # Bundle: disponibilidade = min() dos componentes (o mais escasso limita),
    # nao o quant proprio (que nao existe). Espelha o card do cardapio.
    if product.is_bundle:
        raw_avail = catalog_context.bundle_availability_for_skus(
            [product.sku], channel_ref=channel_ref
        ).get(product.sku)
    else:
        raw_avail = _availability(product.sku, channel_ref)
    session_key = _session_key(request)
    own_hold = int(
        catalog_context.own_holds_by_sku(session_key, [product.sku]).get(product.sku, 0)
    ) if session_key else 0
    raw_avail_session = catalog_context.availability_with_own_hold(raw_avail, own_hold)
    # Pausa comercial tem dois níveis, e a PDP só enxergava um: `Product.is_sellable`
    # é global, o `ListingItem.is_sellable` pausa só esta vitrine. O card já lia os
    # dois — sem isto, a PDP diria "Disponível" no item que o cardápio ao lado marca
    # "Indisponível". Espelha `presentation/catalog._build_items`.
    effective_is_sellable = product.is_sellable and catalog_context.listing_sellable_map(
        [product.sku], channel_ref,
    ).get(product.sku, True)
    availability = _resolve_availability(
        raw_avail_session,
        is_sellable=effective_is_sellable,
        low_stock_threshold=low_stock_threshold,
    )
    can_add_to_cart = availability in (
        Availability.AVAILABLE,
        Availability.LOW_STOCK,
        Availability.PLANNED_OK,
    )
    available_qty = catalog_context.orderable_ceiling(
        raw_avail_session, can_add=can_add_to_cart
    )
    # Pausado = decisão do operador (publicado mas não vendável, ou stock pausado);
    # distingue-se do esgotado honesto que habilita "Me avise". Régua única com o
    # card do cardápio e com o favorito que anota o aviso.
    is_paused, is_notifiable = pause_and_notifiability(
        availability,
        effective_is_sellable=effective_is_sellable,
        raw_avail=raw_avail_session,
    )

    promise_facts = read_promise_facts([product.sku], channel_ref=channel_ref, session_key=session_key)
    promise = promise_for(
        product.sku,
        promise_facts,
        orderable=can_add_to_cart,
        made_to_order=_is_made_to_order(product),
    )
    # O selo e a linha da loja dizem o mesmo dia: o da promessa (DEV-2026-1235).
    availability = availability_with_promise(availability, promise, today=promise_facts.today)
    return _LiveOffer(
        quote=price,
        availability=availability,
        availability_label=resolve_availability_label(availability),
        can_add_to_cart=can_add_to_cart,
        available_qty=available_qty,
        is_paused=is_paused,
        is_notifiable=is_notifiable,
        promise=promise,
        fomo_badges=showcase_badges(
            product.sku,
            available_qty=available_qty,
            finished_at=catalog_context.last_finished_by_sku([product.sku]).get(product.sku),
            promotions=catalog_context.active_promotions(channel_ref),
            sku_collections=sku_collections,
            low_stock_threshold=low_stock_threshold,
            ready_now=ready_now(availability, promise),
        ),
    )


def build_product_detail(
    *,
    sku: str,
    channel_ref: str,
    request: HttpRequest | None = None,
    card: CatalogItemProjection | None = None,
) -> ProductDetailProjection | None:
    """Build a ``ProductDetailProjection`` for ``sku``.

    Returns ``None`` when:
    - the product does not exist or is unpublished, OR
    - the product está OCULTO neste canal (sem ``ListingItem`` ou com o item
      não publicado). AVAILABILITY-PLAN §5: ocultar é o eixo do sumiço —
      search não mostra, menu não lista, URL direta devolve 404.

    ⚠️ Pausar NÃO é ocultar. Item pausado (no produto, no estoque ou só neste
    canal) continua na vitrine e continua tendo PDP: ela renderiza com o selo
    "Indisponível", como o card. Enquanto o portão exigia ``is_sellable``, o
    card do cardápio linkava para uma PDP que devolvia 404 no toque.

    ``card``: o card deste SKU no cardápio do visitante sem sessão. Com ele, preço,
    disponibilidade, promessa e selos saem do card, sem nova leitura; estar no
    cardápio anônimo já é a prova de que o produto aparece para ele. Só a gêmea
    pública passa ``card``.

    Callers convert ``None`` into a 404.
    """
    product = catalog_context.get_published_product(sku)
    if product is None:
        return None
    offer = card or _live_offer(product, channel_ref=channel_ref, request=request)
    if offer is None:
        return None

    # Bundle components — expand only if the product declares itself a bundle.
    components = _components(product)

    allergen = _allergen(product)
    label = catalog_context.label_attributes(product)
    allergens_notice = _allergens_notice(label["allergens_status"])
    may_contain = label["allergens_may_contain"]
    conservation = _conservation(product)
    ingredients_text = (product.ingredients_text or "").strip() or None
    nutrition = _nutrition(product)
    breadcrumb_category = _breadcrumb_category(product)
    primary = catalog_context.primary_collection_by_sku([product.sku]).get(product.sku)
    primary_meta = primary.metadata if primary and isinstance(primary.metadata, dict) else {}
    seo_description = _seo_description(
        product,
        allergen=allergen,
        allergens_notice=allergens_notice,
        may_contain=may_contain,
        conservation=conservation,
    )
    seo_keywords = _seo_keywords(product, allergen=allergen)
    identity = catalog_context.commercial_identity(product)

    gallery = _gallery(product)

    qty_in_cart = int(_cart_qty_by_sku(request).get(product.sku, 0))
    is_favorite = product.sku in _favorite_skus(request)
    is_notify_subscribed = offer.is_notifiable and product.sku in notify_subscribed_skus(request)
    # O aviso de preferência alimentar lê os mesmos valores do rótulo — e o
    # `allergen` acima já os resolveu pelo registro. Reaproveitar evita duas
    # leituras que poderiam divergir na mesma tela.
    food_prefs = _active_food_prefs(request)
    dietary_warns = _dietary_warnings(
        food_prefs,
        dietary_info=allergen.dietary_info if allergen else (),
        allergens=allergen.allergens if allergen else (),
        recipe_diet=catalog_context.recipe_diets([product.sku]).get(product.sku) if asks_diet(food_prefs) else None,
    ) + tuple(f"Pode conter {name}" for name in may_contain_conflicts(food_prefs, may_contain))

    is_made_to_order = _is_made_to_order(product)
    return ProductDetailProjection(
        sku=product.sku,
        slug=product.sku,
        name=product.name,
        short_description=product.short_description or "",
        long_description=product.long_description or "",
        image_url=product.image_url or None,
        gallery=gallery,
        quote=offer.quote,
        availability=offer.availability,
        availability_label=offer.availability_label,
        can_add_to_cart=offer.can_add_to_cart,
        available_qty=offer.available_qty,
        is_paused=offer.is_paused,
        is_notifiable=offer.is_notifiable,
        is_notify_subscribed=is_notify_subscribed,
        is_favorite=is_favorite,
        dietary_warnings=dietary_warns,
        max_qty=99,  # storefront cap; matches v1 <input max="99">
        qty_in_cart=qty_in_cart,
        is_bundle=product.is_bundle,
        components=components,
        unit_weight_label=unit_weight_label(product),
        approx_dimensions_label=_approx_dimensions_label(product),
        is_made_to_order=is_made_to_order,
        made_to_order_label=_made_to_order_label() if is_made_to_order else "",
        allergen=allergen,
        allergens_notice=allergens_notice,
        may_contain_notice=may_contain_notice(may_contain),
        conservation=conservation,
        ingredients_text=ingredients_text,
        trace_notice=_food_safety_notice(),
        nutrition=nutrition,
        seo_description=seo_description,
        seo_keywords=seo_keywords,
        brand=identity.brand,
        gtin=identity.gtin,
        mpn=identity.mpn,
        item_condition=identity.condition,
        breadcrumb_category=breadcrumb_category,
        category_color=str(primary_meta.get("color") or "") or None,
        category_icon=str(primary_meta.get("icon") or "") or None,
        option_groups=tuple(catalog_context.option_groups(product)),
        promise=offer.promise,
        pickup_store=_pickup_store(),
        fomo_badges=offer.fomo_badges,
    )


def _pickup_store() -> PickupStoreProjection | None:
    from shopman.shop.models import Shop

    shop = Shop.load()
    if shop is None:
        return None
    address = str(shop.full_address or "").replace("\n", ", ").strip()
    name = str(shop.brand_name or shop.name or "").strip()
    if not address or not name:
        return None
    return PickupStoreProjection(name=name, address=address)


# ──────────────────────────────────────────────────────────────────────
# Internals
# ──────────────────────────────────────────────────────────────────────


def _availability(sku: str, channel_ref: str) -> dict | None:
    # Produto simples já identificado acima: usa a mesma leitura em lote do
    # cardápio. A leitura individual consultava holds uma vez por saldo e
    # repetia o estoque para as datas futuras da fila de espera.
    return catalog_context.availability_for_skus([sku], channel_ref=channel_ref).get(sku)


def _sku_visible_in_channel(product: Any, channel_ref: str) -> bool:
    """O SKU aparece neste canal? (só ``is_published``, nunca ``is_sellable``)

    Canais sem ``Listing`` configurado caem em ``True``, para internos/fallback
    (ex.: PDV) seguirem funcionando.
    """
    return catalog_context.visible_in_channel(
        product,
        channel_ref,
        fallback_when_listing_missing=True,
    )


def _session_key(request) -> str:
    """Return the cart session key from the request, or empty string."""
    if request is None:
        return ""
    try:
        return request.session.get("cart_session_key") or ""
    except Exception:
        # A página do produto trata o cliente como sem sacola.
        logger.warning("product_detail_projection_session_key_failed", exc_info=True)
        return ""


def _components(product: Any) -> tuple[ComponentProjection, ...]:
    if not product.is_bundle:
        return ()
    try:
        raw = catalog_context.expand_bundle(product.sku)
    except Exception:
        logger.exception("pdp_bundle_expand_failed sku=%s", product.sku)
        return ()
    return tuple(
        ComponentProjection(
            sku=str(entry.get("sku") or ""),
            name=str(entry.get("name") or ""),
            qty_display=_format_component_qty(entry.get("qty")),
        )
        for entry in raw
    )


def _format_component_qty(qty) -> str:
    if qty is None:
        return ""
    try:
        value = Decimal(str(qty))
    except (ValueError, ArithmeticError):
        return str(qty)
    if value == value.to_integral_value():
        return f"{int(value)}x"
    return f"{value.normalize()}x"


def _allergen(product: Any) -> AllergenInfoProjection | None:
    # Vem do registro de atributos, pela PROJECTION — presentation não alcança
    # `shop.services` (ver test_import_boundaries).
    rotulo = catalog_context.label_attributes(product)
    allergens = rotulo["allergens"]
    dietary = rotulo["dietary_info"]
    serves = rotulo["serves"]

    if not (allergens or dietary or serves):
        return None
    return AllergenInfoProjection(
        allergens=allergens,
        dietary_info=dietary,
        serves=serves,
    )


def _seo_description(
    product: Any,
    *,
    allergen: AllergenInfoProjection | None,
    allergens_notice: str,
    conservation: ConservationInfoProjection | None,
    may_contain: tuple[str, ...] = (),
) -> str:
    # A descrição do catálogo raramente termina em ponto ("fermentação natural
    # (levain)"), e sem ele o Google lia "(levain) Atenção a alergias" como uma frase só.
    lead = " ".join(str(product.short_description or product.long_description or product.name or "").split())
    if lead and lead[-1] not in ".!?…":
        lead = f"{lead}."
    parts = [lead]
    if allergen and allergen.allergens:
        parts.append(f"Atenção a alergias: {', '.join(allergen.allergens)}.")
    if may_contain:
        parts.append(may_contain_notice(may_contain))
    if allergens_notice:
        parts.append(allergens_notice)
    if allergen and allergen.dietary_info:
        parts.append(f"Preferências: {', '.join(allergen.dietary_info)}.")
    if conservation and conservation.shelf_life_label:
        parts.append(conservation.shelf_life_label + ".")
    return " ".join(str(part).strip() for part in parts if str(part).strip())


def _seo_keywords(
    product: Any,
    *,
    allergen: AllergenInfoProjection | None,
) -> tuple[str, ...]:
    values = [
        product.name,
        product.sku,
        *catalog_context.product_tags(product),
    ]
    if allergen:
        values.extend(allergen.allergens)
        values.extend(allergen.dietary_info)
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        text = str(value).strip()
        key = text.lower()
        if text and key not in seen:
            seen.add(key)
            result.append(text)
    return tuple(result)


def _conservation(product: Any) -> ConservationInfoProjection | None:
    """Resolve conservation panel with per-SKU override → shop-wide default fallback."""
    shelf_life_label = _shelf_life_label(product.shelf_life_days)
    storage_tip = product.storage_tip.strip() if product.storage_tip else None
    if not storage_tip:
        try:
            from shopman.shop.models import Shop
            shop = Shop.load()
            default_tip = (shop.conservation_tips_default or "").strip() if shop else ""
            storage_tip = default_tip or None
        except Exception:
            # A PDP abre sem a dica padrão da casa, mas a falha de ler o Shop
            # é relatada: é a mesma leitura que alimenta o resto da loja.
            logger.warning(
                "product_detail_projection_conservation_tip_failed sku=%s",
                product.sku,
                exc_info=True,
            )
    if not (shelf_life_label or storage_tip):
        return None
    return ConservationInfoProjection(
        shelf_life_label=shelf_life_label,
        storage_tip=storage_tip,
    )


def _cross_sell_heading() -> str:
    from shopman.shop.omotenashi import resolve_copy

    return (
        resolve_copy("PRODUCT_CROSS_SELL_HEADING", moment="*", audience="*").title
        or "Você também pode gostar"
    ).strip()


def _is_made_to_order(product: Any) -> bool:
    """A casa DECLAROU que este item é finalizado na hora de servir?

    Lê só o que foi declarado. Deduzir de ``availability_policy`` foi o desenho
    anterior e ele quebrava nos dois sentidos: um pão marcado ``demand_ok`` por
    razão de estoque ganhava a promessa, e apertar o croque para ``stock_only``
    — o natural quando se passa a controlar o estoque dele — apagava a promessa,
    calado. Política de estoque e promessa ao cliente são duas perguntas.
    """
    meta = product.metadata if isinstance(product.metadata, dict) else {}
    return bool(meta.get("made_to_order"))


def _made_to_order_label() -> str:
    from shopman.shop.omotenashi import resolve_copy

    return (
        resolve_copy("PRODUCT_MADE_TO_ORDER", moment="*", audience="*").title or ""
    ).strip()


def _approx_dimensions_label(product: Any) -> str | None:
    meta = product.metadata if isinstance(product.metadata, dict) else {}
    raw = meta.get("approx_dimensions") or meta.get("dimensions")
    return str(raw).strip() if raw else None


# Units shown next to each nutrient in the PDP table.
_NUTRIENT_UNITS: dict[str, str] = {
    "carbohydrates_g": "g",
    "sugars_g": "g",
    "proteins_g": "g",
    "total_fat_g": "g",
    "saturated_fat_g": "g",
    "trans_fat_g": "g",
    "fiber_g": "g",
    "sodium_mg": "mg",
}

# Order in which rows are rendered on the PDP.
_NUTRIENT_ORDER: tuple[str, ...] = (
    "carbohydrates_g",
    "sugars_g",
    "proteins_g",
    "total_fat_g",
    "saturated_fat_g",
    "trans_fat_g",
    "fiber_g",
    "sodium_mg",
)


def _nutrient_pdp_label(field_name: str) -> str:
    """Return a PDP label without unit suffix; the value column owns units."""
    label = catalog_context.nutrient_label(field_name)
    return label.rsplit(" (", maxsplit=1)[0]


def _nutrition(product: Any) -> NutritionFactsProjection | None:
    """Build the PDP-facing nutrition projection from ``product.nutrition_facts``.

    Returns ``None`` when there's nothing to show.
    """
    facts = catalog_context.nutrition_facts(product)
    if facts is None or not facts.has_any_nutrient:
        return None

    rows: list[NutritionRowProjection] = []
    for field_name in _NUTRIENT_ORDER:
        value = getattr(facts, field_name)
        if value is None:
            continue
        rows.append(
            NutritionRowProjection(
                field=field_name,
                label=_nutrient_pdp_label(field_name),
                value_display=_format_number(value),
                unit=_NUTRIENT_UNITS[field_name],
                percent_daily_value=facts.percent_daily_value(field_name),
            )
        )

    serving_label = _format_serving(facts.serving_size_g)
    energy_display = (
        f"{int(round(facts.energy_kcal))}"
        if facts.energy_kcal is not None
        else None
    )
    energy_pdv = facts.percent_daily_value("energy_kcal")

    return NutritionFactsProjection(
        serving_size_display=serving_label,
        servings_per_container=facts.servings_per_container,
        energy_kcal_display=energy_display,
        energy_pdv=energy_pdv,
        rows=tuple(rows),
    )


def _format_number(value: float) -> str:
    """Render a nutrient amount with at most 1 decimal, comma as separator."""
    rounded = round(float(value), 1)
    if rounded == int(rounded):
        return str(int(rounded))
    return f"{rounded:.1f}".replace(".", ",")


def _format_serving(serving_size_g: int) -> str:
    if serving_size_g <= 0:
        return ""
    return f"{serving_size_g} g"


def _shelf_life_label(shelf_life_days: int | None) -> str | None:
    if shelf_life_days is None:
        return None
    if shelf_life_days == 0:
        return "Melhor consumido no mesmo dia"
    if shelf_life_days == 1:
        return "Melhor consumido em até 1 dia"
    return f"Conserva bem por {shelf_life_days} dias"


def _breadcrumb_category(product: Any) -> CategoryProjection | None:
    from shopman.storefront.presentation.icons import collection_icon

    col = catalog_context.breadcrumb_collection(product)
    if col is None:
        return None
    return CategoryProjection(
        ref=col.ref,
        name=col.name,
        icon=collection_icon(col),
        url=f"/menu#{col.ref}",
    )


def _gallery(product: Any) -> tuple[str, ...]:
    """Pull extra gallery URLs from ``metadata.gallery`` when present.

    Today ``Product`` has a single ``image_url``; authors can stash extras
    under ``metadata["gallery"]`` until we grow a proper M2M table. The PDP
    template renders whatever is returned — empty tuple = hide carousel.
    """
    meta = product.metadata if isinstance(product.metadata, dict) else {}
    raw = meta.get("gallery") or []
    if not isinstance(raw, list):
        return ()
    return tuple(str(url) for url in raw if url)


def _money(value_q: int | None) -> str:
    if not value_q:
        return "R$ 0,00"
    return f"R$ {format_money(int(value_q))}"


@dataclass(frozen=True)
class ProductRecommendationsProjection:
    sku: str
    items: tuple[CatalogItemProjection, ...]
    heading: str


def build_product_recommendations(
    *,
    sku: str,
    channel_ref: str,
    request: HttpRequest | None = None,
    cards: Mapping[str, CatalogItemProjection] = MappingProxyType({}),
) -> ProductRecommendationsProjection | None:
    """Sugestões lidas ao chegar à seção, com o mesmo portão de acesso da PDP.

    ``cards``: os cards do cardápio sem sessão, como em :func:`build_product_detail`.
    A escolha das sugestões é a mesma; só os cards já vêm prontos. Vazio: lidos agora.
    """
    product = catalog_context.get_published_product(sku)
    if product is not None and sku in cards:
        related = catalog_context.related_products(product, limit=6)
        items = tuple(cards[p.sku] for p in related if p.sku in cards)[:4]
        return ProductRecommendationsProjection(sku=sku, items=items, heading=_cross_sell_heading())
    if product is None or not _sku_visible_in_channel(product, channel_ref):
        return None
    collections = catalog_context.collection_refs_by_sku([sku]).get(sku, [])
    if viewer_collection_access(request).hides_product(collections):
        return None
    return ProductRecommendationsProjection(
        sku=sku,
        items=build_catalog_items_for_products(
            catalog_context.related_products(product, limit=6),
            # A loja exibe quatro cards. O corte vem DEPOIS da seleção dos seis
            # e do portão do canal, exatamente como a apresentação no cliente.
            channel_ref=channel_ref, request=request, limit=4,
        ),
        heading=_cross_sell_heading(),
    )
