"""CatalogProjection — immutable UI projection for the storefront menu/catalog.

Phase 1 pilot of the PROJECTION-UI-PLAN. The builder orchestrates shop
services for catalog/price/availability plus ``services.storefront_context``
for session/happy-hour/popularity, and emits a frozen, immutable shape the
templates consume without ever touching Django model instances.

The projection never imports from ``shopman.storefront.views.*`` — everything it
needs lives under ``services`` or in sibling projection modules. The
"Últimas unidades" threshold is the SKU's running-low percent (#3376), the
same rule as the POS, the Kitchen and Marketing.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.utils import timezone
from shopman.utils.monetary import format_money

from shopman.shop.discount_spread import SPLIT_OF
from shopman.shop.observability import catalog_stage
from shopman.shop.policies.exclusive_collections import CollectionAccess
from shopman.shop.projections import catalog_context
from shopman.shop.projections.copy import build_copy
from shopman.shop.projections.pricing_quote import PriceQuoteProjection
from shopman.shop.projections.ready_promise import opening_slot, read_promise_facts
from shopman.shop.projections.storefront_context import (
    popular_skus,
    session_pricing_hints,
)
from shopman.shop.projections.types import (
    Availability,
    CategoryProjection,
)
from shopman.storefront.identity import customer_pricing_hints
from shopman.storefront.presentation.dietary import (
    asks_diet,
    choice_notices,
    diet_unknown,
    has_restriction,
    may_contain_conflicts,
    missing_information,
    product_notices,
)
from shopman.storefront.presentation.dietary import dietary_warnings as _dietary_warnings
from shopman.storefront.presentation.fomo import FomoBadge, showcase_badges
from shopman.storefront.presentation.icons import collection_icon
from shopman.storefront.presentation.promise import (
    KIND_READY,
    ORDERING_NONE,
    OrderingProjection,
    PromiseProjection,
    availability_with_promise,
    day_label,
    ordering_from_promises,
    promise_for,
    promise_on_day,
)
from shopman.storefront.presentation.status import availability_label

if TYPE_CHECKING:
    from django.http import HttpRequest  # noqa: F401

logger = logging.getLogger(__name__)


#: Disponibilidades em que o botão Adicionar acende.
ORDERABLE_AVAILABILITY = (
    Availability.AVAILABLE,
    Availability.LOW_STOCK,
    Availability.PLANNED_OK,
)


def get_channel_listing_ref() -> str | None:
    """Ref of the storefront channel's listing — by convention, the channel ref.

    Storefront-bound resolver: callers feed the result to the surface-agnostic
    ``catalog_context`` facades (``price_q_for_product``, listing filters).
    """
    from shopman.shop.models import Channel

    from ..constants import STOREFRONT_CHANNEL_REF

    try:
        channel = Channel.objects.filter(ref=STOREFRONT_CHANNEL_REF).first()
        return channel.ref if channel else None
    except Exception as exc:
        logger.warning("channel_listing_ref_failed: %s", exc, exc_info=True)
        return None


@dataclass(frozen=True)
class CatalogItemProjection:
    """A single catalog line as rendered by the storefront."""

    sku: str
    slug: str
    name: str
    short_description: str
    image_url: str | None
    category: str | None
    tags: tuple[str, ...]
    search_terms: tuple[str, ...]

    quote: PriceQuoteProjection
    unit_weight_label: str | None

    # Availability (canonical enum + pt-BR label)
    availability: Availability
    availability_label: str
    can_add_to_cart: bool

    # Dietary / attributes
    dietary_info: tuple[str, ...]
    is_new: bool
    is_featured: bool

    # Cart state (populated when the builder receives a request)
    qty_in_cart: int = 0

    # Disponibilidade — distingue, dentro de UNAVAILABLE, "pausado pelo operador"
    # de "esgotado de verdade". `is_notifiable` = esgotado honesto (vendável, não
    # pausado, sem plano) → habilita o CTA "Me avise quando disponível" (WP-3).
    # Pausado NÃO é notificável (decisão do operador, não falta de estoque).
    is_paused: bool = False
    is_notifiable: bool = False

    # "Me avise" já assinado por este viewer (cliente logado por customer_ref, ou
    # anônimo via sessão). PERSISTE o estado do sino entre reloads. Só faz sentido
    # quando is_notifiable; False caso contrário.
    is_notify_subscribed: bool = False

    # Estado do coração (favorito do cliente logado). Populado quando o builder
    # recebe um request autenticado; False p/ anônimo.
    is_favorite: bool = False

    # Avisos de preferência alimentar (ex.: "Contém glúten") quando o produto
    # conflita com uma preferência ATIVA do cliente logado. Vazio p/ anônimo ou
    # sem conflito (omotenashi: avisar, nunca esconder).
    dietary_warnings: tuple[str, ...] = field(default_factory=tuple)

    # Available quantity for stock-aware UX. None = demand-based/untracked
    # (sem teto). Integer = exato. Permite o menu abrir o modal de estoque
    # client-side quando requested > available, sem esperar o POST falhar.
    available_qty: int | None = None

    # Alérgenos vêm do atributo `alergenos` do registro — dado de busca/índice.
    allergens: tuple[str, ...] = field(default_factory=tuple)
    # O quanto a lista responde: ``informed`` (conferida), ``partial`` (gravada, não revisada) ou ``unknown``.
    # Só ``informed`` sem aviso é compatível com uma preferência (#5851).
    allergens_status: str = "unknown"
    # O que o item pode conter e o cliente evita ("soja"), quando a composição não conflita: sai do filtro com
    # contagem própria. O aviso no card ("Pode conter soja") vem em ``dietary_warnings``, com os outros.
    dietary_may_contain: tuple[str, ...] = field(default_factory=tuple)
    # As restrições do cliente não foram lidas (falha): ninguém sabe se o item serve, e ele não é compatível (#5957).
    # O aviso no card vem em ``dietary_warnings``.
    dietary_unread: bool = False
    # O cliente marcou Vegetariano ou Vegano, e nem a ficha nem a etiqueta de dieta respondem: não é compatível (#5861).
    dietary_unknown: bool = False
    # O que ninguém informou sobre o item, para quem marcou restrição ("Alérgenos não informados"): vai no card, com os
    # avisos, porque o silêncio quer dizer "conferido e sem conflito" (#5868).
    dietary_missing: tuple[str, ...] = field(default_factory=tuple)

    # Apresentação da coleção PRIMÁRIA (Collection.metadata): cor hex da paleta
    # NB e nome de ícone Lucide. Vestem o card-fallback de produto sem foto
    # (fundo tintado + ícone + SKU). None quando o produto não tem coleção
    # primária ou a coleção não define a chave.
    category_color: str | None = None
    category_icon: str | None = None

    # Cartão de escolha (``Product.metadata["choice_group"]``): itens com o mesmo
    # nome aqui viram UM cartão na tela, que abre a escolha entre eles. O item
    # continua inteiro em ``items`` e nas seções; quem agrupa é a superfície, para
    # cada opção manter o próprio preço e a própria disponibilidade. None = sozinho.
    choice_group: str | None = None
    # O que se escolhe no cartão ("Sabor"), escrito na aba Escolhas. None = sem rótulo.
    choice_group_label: str | None = None

    # Escolhas no produto (``Product.metadata["option_groups"]``): sabor
    # obrigatório, adicionais com preço. Formato público, sem o insumo:
    # ``[{ref, label, min, max, options: [{ref, label, price_q, available}]}]``.
    # Vazio = o item entra na sacola direto, como sempre.
    option_groups: tuple[dict, ...] = field(default_factory=tuple)

    # Quando fica pronto, já escrito pelo servidor (``presentation/promise``):
    # pronto, fornada ou encomenda, o dia, a hora e a frase. ``None`` quando não
    # há promessa (indisponível, pausado, ou sem dado para afirmar um dia).
    promise: PromiseProjection | None = None

    # Selos de urgência real (#2807, ``presentation/fomo``): fornada pronta há
    # pouco, últimas unidades, promoção acabando; até dois, do mais urgente. O
    # rótulo de tempo ("há 12 min", "acaba em 2h") a tela refaz pelo relógio dela
    # a partir de ``meta.finished_at`` e ``expires_at``: o cardápio passa por cache
    # de borda, e o selo some sozinho quando o prazo passa.
    fomo_badges: tuple[FomoBadge, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class CatalogSectionProjection:
    """A grouping of items under a category or a dynamic collection.

    - ``category`` populated = seção vinda de Collection (estática).
    - ``dynamic_ref`` populado = seção vinda de resolver dinâmico
      (``Destaques``, ``Acabaram de ficar prontos``, etc.).
    - ``ref`` (sempre presente) identifica a seção no scroll-spy e na pill.
    - ``skus`` diz quais cards a seção mostra, na ordem da seção. O card mora uma
      vez só, em ``CatalogProjection.items``; a superfície resolve o SKU pelo
      índice de ``items``. Repetir o card inteiro em cada seção era 62% do corpo
      do cardápio (P5, relatório 13 de 29/09/2026). Todo SKU de seção está em
      ``items`` por construção: a estática é fatia de ``items`` e a dinâmica só
      aceita SKU que já tem card.
    """

    category: CategoryProjection | None
    skus: tuple[str, ...]
    ref: str = ""
    label: str = ""
    icon: str = ""
    description: str = ""
    is_dynamic: bool = False
    dynamic_ref: str | None = None


@dataclass(frozen=True)
class EmptyStateProjection:
    """A configurable empty-state block: title + message + optional CTA.

    Resolved from ``OmotenashiCopy`` so operators retune it in the Admin. The
    surface renders it when a list is empty instead of a bare 'vazio'.
    """

    title: str
    message: str
    cta_label: str = ""
    cta_href: str = ""


@dataclass(frozen=True)
class CatalogDayProjection:
    """O dia que a cliente escolheu no "Para quando?" (OC-33 B1).

    ``label`` é o dia como a loja o diz ("amanhã, quarta", "quinta, 26/11"), o
    mesmo da sacola; ``opens_at`` (``"HH:MM"``) é o primeiro horário do dia: o
    item disponível desde ele não tem frase, o que fica depois diz "A partir das 11h".
    """

    date: str
    label: str
    opens_at: str


@dataclass(frozen=True)
class CatalogDaysProjection:
    """Os dias que o "Para quando?" pode oferecer, e o escolhido.

    ``today_open`` = hoje ainda tem horário (falso: encerrado ou casa fechada).
    ``next_days`` são os próximos dias em que a casa opera, depois de hoje (ISO).
    ``max_date`` é o teto do "Outro dia"; ``closed_weekdays`` (0 = segunda) os
    dias da semana sem expediente. ``selected`` é o dia do cardápio (``None`` = hoje).
    """

    today: str
    today_open: bool
    next_days: tuple[str, ...]
    max_date: str
    closed_weekdays: tuple[int, ...]
    selected: CatalogDayProjection | None = None


@dataclass(frozen=True)
class CatalogProjection:
    """Top-level projection for the storefront menu."""

    items: tuple[CatalogItemProjection, ...]
    categories: tuple[CategoryProjection, ...]
    sections: tuple[CatalogSectionProjection, ...]
    active_category_ref: str | None
    favorite_category_ref: str | None = None
    # Copy configurável para os dois vazios da tela: catálogo sem itens no canal
    # (``empty_state``) e busca client-side sem resultado (``search_empty_state``).
    empty_state: EmptyStateProjection | None = None
    search_empty_state: EmptyStateProjection | None = None
    # O "Para quando?" (OC-33 B1): os dias que dá para escolher e o escolhido.
    # ``None`` quando o calendário não pôde ser lido.
    days: CatalogDaysProjection | None = None
    # O aviso geral da casa (``Shop.food_safety_notice``): acompanha o resultado do filtro de
    # preferências, que lê a composição do item e não o contato com alérgeno na produção.
    food_safety_notice: str = ""
    # O cliente marcou restrição alimentar: a chave "Só compatível com minhas preferências" aparece por isso, e não
    # por algum item conflitar (#5866). Sem conflito nenhum, ainda pode haver item sem lista conferida a esconder.
    has_food_restrictions: bool = False
    has_items: bool = field(init=False)

    def __post_init__(self) -> None:
        # Dataclass is frozen; use object.__setattr__ for the derived flag.
        object.__setattr__(self, "has_items", bool(self.items))


def _catalog_empty_state() -> EmptyStateProjection:
    from shopman.shop.omotenashi import resolve_copy

    entry = resolve_copy("CATALOG_EMPTY", moment="*", audience="*")
    return EmptyStateProjection(
        title=entry.title or "Cardápio em preparo",
        message=entry.message or "Estamos preparando as novidades. Volte em breve!",
    )


def _search_empty_state() -> EmptyStateProjection:
    from shopman.shop.omotenashi import resolve_copy

    entry = resolve_copy("SEARCH_EMPTY", moment="*", audience="*")
    cta = resolve_copy("SEARCH_EMPTY_CTA", moment="*", audience="*")
    return EmptyStateProjection(
        title=entry.title or "Nada por aqui",
        message=entry.message or "Não encontramos esse item. Tente outro termo ou veja o cardápio completo.",
        cta_label=cta.title or "Ver cardápio completo",
        cta_href="/menu",
    )


# ──────────────────────────────────────────────────────────────────────
# Builder
# ──────────────────────────────────────────────────────────────────────


def build_catalog(
    *,
    channel_ref: str,
    collection_ref: str | None = None,
    request: HttpRequest | None = None,
    target_date: date | None = None,
    session: Any | None = None,
) -> CatalogProjection:
    """Build a ``CatalogProjection`` for the given channel.

    - ``channel_ref`` is the listing ref AND the availability scope (storefront
      convention: Channel.ref == Listing.ref). No silent fallback: if the
      channel has no active listing, products filtered by listing simply
      won't appear, and tests must seed a Listing via fixture.
    - ``collection_ref`` filters to a single collection (category page).
    - ``request`` is optional; when provided, it derives session pricing
      hints (fulfillment type + subtotal) so prices shown on the menu match
      what the checkout will apply.
    - ``target_date`` é o dia que a cliente escolheu no "Para quando?" (OC-33
      B1), sempre depois de hoje (hoje é ``None``, X13). Disponibilidade e
      promessa respondem para ESSE dia, pela régua da reserva: só a fornada e o
      estoque válidos no dia, nunca a sobra de hoje (a margem de validade é a
      do dia). Só lê.
    - ``session`` é a sacola aberta de quem pergunta, de qualquer canal: a porta
      para quem não tem request do site (a conversa). Quantidade na sacola, teto de
      cada item e base de preço saem dela. Sem ela, vale a sacola do ``request``. O
      que é da PESSOA (favoritos, grupo, restrições) segue vindo só do ``request``.
    """
    from shopman.shop.omotenashi.context import OmotenashiContext

    with catalog_stage("personalization"):
        favorite_category_ref: str | None = OmotenashiContext.from_request(request).favorite_category

    with catalog_stage("personalization"):
        access = viewer_collection_access(request)
    categories = tuple(c for c in _build_categories() if not access.is_hidden(c.ref))

    active_collection: Any | None = None
    if collection_ref:
        active_collection = catalog_context.get_active_collection(collection_ref)

    products_by_collection = _fetch_products_by_collection(
        listing_ref=channel_ref,
        active_collection=active_collection,
        access=access,
    )

    popular = popular_skus(limit=5)
    with catalog_stage("personalization"):
        ft_hint, sub_hint = session_pricing_hints(request, session)
        tier_hint, segment_hint = customer_pricing_hints(request)
        qty_in_cart_by_sku = _cart_qty_by_sku(request, session)
        favorite_skus = _favorite_skus(request)
        subscribed_skus = notify_subscribed_skus(request)
        session_key = _session_key(request, session)
        active_food_prefs = _active_food_prefs(request)
        has_food_restrictions = has_restriction(active_food_prefs)

    # Flatten once for batching; remember grouping for sections.
    all_products: list[Any] = []
    group_index: list[tuple[str | None, int, int]] = []  # (collection_ref, start, end)
    for col_ref, products in products_by_collection:
        start = len(all_products)
        all_products.extend(products)
        group_index.append((col_ref, start, len(all_products)))

    days = _catalog_days(target_date)

    if not all_products:
        return CatalogProjection(
            items=(),
            categories=categories,
            sections=(),
            active_category_ref=collection_ref if active_collection else None,
            favorite_category_ref=favorite_category_ref,
            empty_state=_catalog_empty_state(),
            search_empty_state=_search_empty_state(),
            days=days,
            food_safety_notice=_food_safety_notice(),
            has_food_restrictions=has_food_restrictions,
        )

    items_flat = _build_items(
        all_products,
        channel_ref=channel_ref,
        popular=popular,
        session_total_q=sub_hint,
        fulfillment_type=ft_hint,
        price_tier=tier_hint,
        customer_segment=segment_hint,
        qty_in_cart_by_sku=qty_in_cart_by_sku,
        favorite_skus=favorite_skus,
        subscribed_skus=subscribed_skus,
        session_key=session_key,
        active_food_prefs=active_food_prefs,
        target_date=target_date,
    )

    static_sections = _build_sections(items_flat, group_index, categories)
    # Dinâmicas só em visão full (sem filtro de coleção específica)
    if active_collection is None:
        dynamic_sections = _build_dynamic_sections(
            channel_ref, {item.sku for item in items_flat}, target_date=target_date,
        )
        sections = dynamic_sections + static_sections
    else:
        sections = static_sections

    return CatalogProjection(
        items=tuple(items_flat),
        categories=categories,
        sections=sections,
        active_category_ref=collection_ref if active_collection else None,
        favorite_category_ref=favorite_category_ref,
        # Copy do "nada encontrado" da busca client-side viaja sempre; o vazio do
        # catálogo (empty_state) só faz sentido quando não há itens, mas incluí-lo
        # aqui é inócuo e mantém o contrato estável.
        empty_state=_catalog_empty_state(),
        search_empty_state=_search_empty_state(),
        days=days,
        food_safety_notice=_food_safety_notice(),
        has_food_restrictions=has_food_restrictions,
    )


# ──────────────────────────────────────────────────────────────────────
# Internals — kept private; contract lives in build_catalog.
# ──────────────────────────────────────────────────────────────────────


def _catalog_days(target_date: date | None) -> CatalogDaysProjection | None:
    """O "Para quando?": os dias que a casa atende, lidos do mesmo calendário do checkout."""
    from shopman.shop.projections import checkout as checkout_projection
    from shopman.shop.projections import checkout_context

    max_preorder_days, _closed = checkout_context.preorder_config()
    days = checkout_projection.menu_days(max_preorder_days)
    if days is None:
        return None
    selected = None
    if target_date is not None:
        opens = opening_slot(target_date)
        selected = CatalogDayProjection(
            date=target_date.isoformat(),
            label=day_label(target_date, today=days.today),
            opens_at=opens.strftime("%H:%M") if opens else "",  # hora-ok: contrato HH:MM
        )
    return CatalogDaysProjection(
        today=days.today.isoformat(),
        today_open=days.today_open,
        next_days=tuple(day.isoformat() for day in days.next_days),
        max_date=days.max_date.isoformat(),
        closed_weekdays=days.closed_weekdays,
        selected=selected,
    )


def _build_categories() -> tuple[CategoryProjection, ...]:
    result: list[CategoryProjection] = []
    for col in catalog_context.active_collections():
        result.append(
            CategoryProjection(
                ref=col.ref,
                name=col.name,
                icon=collection_icon(col),
                url=_menu_anchor_url(col.ref),
            ),
        )
    return tuple(result)


def _fetch_products_by_collection(
    *,
    listing_ref: str,
    active_collection: Any | None,
    access: CollectionAccess,
) -> list[tuple[str | None, list[Any]]]:
    """Return an ordered list of (collection_ref | None, products).

    Products MUST have an active ``ListingItem`` on the channel's listing.
    No fallback: missing Listing → empty result (caller's problem to seed it).

    A coleção exclusiva de um grupo que o visitante não integra sai inteira; o
    produto que só existe nela sai junto, e o que também está numa coleção comum
    continua por ela.
    """
    groups = catalog_context.published_products_by_collection(
        listing_ref=listing_ref,
        active_collection=active_collection,
    )
    if not access.hidden:
        return groups
    return [(ref, products) for ref, products in groups if not access.is_hidden(ref)]


def viewer_collection_access(request: HttpRequest | None) -> CollectionAccess:
    """As coleções exclusivas que o visitante enxerga: UMA leitura das vantagens.

    Anônimo (e ``request=None``, o snapshot público) enxerga só as comuns. Sem
    ``try``: se a tabela de vantagens não responde, o cardápio falha em vez de
    abrir a coleção do grupo para todo mundo. Guardado no request: a página da
    coleção pergunta duas vezes (o 404 e o cardápio) e paga uma.
    """
    from shopman.shop.projections.exclusive_collections import access_for_customer
    from shopman.storefront.identity import get_authenticated_customer

    if request is None:
        return access_for_customer(None)
    cache_attr = "_shopman_collection_access"
    state = vars(request)
    if cache_attr not in state:
        setattr(request, cache_attr, access_for_customer(get_authenticated_customer(request)))
    return state[cache_attr]


def build_catalog_items_for_skus(
    skus: list[str],
    *,
    channel_ref: str,
    request: HttpRequest | None = None,
    session: Any | None = None,
) -> tuple[CatalogItemProjection, ...]:
    """Build ``CatalogItemProjection``s for an ad-hoc list of SKUs.

    Consumed by sibling surfaces (PDP substitutes / cross-sell cards, the home
    "Direto do Forno" rail) that need the same card shape as the menu but for an
    explicit SKU set rather than a collection section. Preserves the caller's
    SKU order, silently drops SKUs whose ``Product`` is missing or unpublished.
    ``session``: a sacola de quem pergunta, como em :func:`build_catalog`.
    """
    if not skus:
        return ()

    products_by_sku = catalog_context.products_by_sku(skus, only_published=True)
    return build_catalog_items_for_products(
        [products_by_sku[sku] for sku in skus if sku in products_by_sku],
        channel_ref=channel_ref, request=request, session=session,
    )


def build_catalog_items_for_products(
    products: list[Any],
    *,
    channel_ref: str,
    request: HttpRequest | None = None,
    session: Any | None = None,
    limit: int | None = None,
) -> tuple[CatalogItemProjection, ...]:
    """Cards de produtos já lidos, na ordem da seleção, pelo portão do canal.

    O chamador usa os leitores de catálogo, que trazem tags e componentes em
    lote. Recomendações não descartam esses objetos para relê-los por SKU.
    Preços, disponibilidade e estado do visitante continuam lidos neste request.
    """
    if not products:
        return ()
    visible = catalog_context.visible_skus_in_channel([p.sku for p in products], channel_ref)
    ordered = [p for p in products if visible is None or p.sku in visible]
    if limit is not None:
        ordered = ordered[:limit]
    if not ordered:
        return ()
    return _build_cards(ordered, channel_ref=channel_ref, request=request, session=session)


def fresh_from_oven_skus(channel_ref: str) -> tuple[str, ...]:
    """SKUs da dinâmica "Acabaram de ficar prontos" (fornadas finalizadas há pouco)."""
    from shopman.shop import dynamic_collections as dyn

    section = dyn.resolve("fresh_from_oven", channel_ref=channel_ref)
    return section.skus if section is not None else ()


def build_featured_items(
    *,
    channel_ref: str,
    request: HttpRequest | None = None,
    limit: int = 3,
    prefer_skus: tuple[str, ...] = (),
    orderable_skus: frozenset[str] | None = None,
) -> tuple[CatalogItemProjection, ...]:
    """O rail da home: até ``limit`` cards, sem repetir produto.

    O rail guarda três cards; montar o cardápio inteiro (preço, disponibilidade,
    seções, dinâmicas de todos os produtos) para descartar o resto custava o
    mesmo request do ``menu/``. A ordem da escolha: ``prefer_skus`` (o que saiu
    do forno agora), depois os mais pedidos (``popular_skus``), depois a ordem do
    cardápio (coleções ativas, depois sem coleção). Era só "mais pedidos ou, sem
    nenhum, os primeiros": um mais-vendido visível bastava para o rail ficar com
    um card só, um Frappé sob "Direto do forno" (beta 05/11, LOJA-05).

    ``orderable_skus`` (os que dá para pedir, de :func:`build_ordering`) passam
    na frente, mantida a ordem acima entre eles: a vitrine abria com três
    "Indisponível" enquanto havia o que pedir mais abaixo (laudo da Etapa II, U6).
    """
    all_products = [
        product
        for _col_ref, products in _fetch_products_by_collection(
            listing_ref=channel_ref,
            active_collection=None,
            access=viewer_collection_access(request),
        )
        for product in products
    ]
    if not all_products:
        return ()
    popular = popular_skus(limit=5)
    by_sku: dict[str, Any] = {}
    for product in all_products:
        by_sku.setdefault(product.sku, product)
    ordered_skus = [
        *(sku for sku in prefer_skus if sku in by_sku),
        *(p.sku for p in all_products if p.sku in popular),
        *(p.sku for p in all_products),
    ]
    if orderable_skus:
        ordered_skus.sort(key=lambda sku: sku not in orderable_skus)
    chosen: list[Any] = []
    for sku in ordered_skus:
        if len(chosen) >= limit:
            break
        if all(c.sku != sku for c in chosen):
            chosen.append(by_sku[sku])
    return _build_cards(chosen, channel_ref=channel_ref, request=request, popular=popular)


@dataclass(frozen=True)
class CatalogOrdering:
    """O resumo "dá para pedir?" do cardápio, e quais itens dão."""

    ordering: OrderingProjection
    orderable_skus: frozenset[str]


def build_ordering(*, channel_ref: str, request: HttpRequest | None = None) -> CatalogOrdering:
    """Se dá para pedir algo agora, e para quando: a pergunta da home e da sacola.

    Lê o cardápio que ESTE visitante vê (mesmo portão de coleções do rail), com a
    mesma disponibilidade do card (:func:`_availability_states`) e a mesma
    promessa (:func:`promise_for`). Só lê: o botão Adicionar de cada card e esta
    resposta saem dos mesmos fatos, então a frase nunca oferece o que nenhum
    card oferece.

    A resposta da home traz a home e a sacola; com a sacola vazia as duas
    perguntam isto no mesmo request, e o memo de leituras de estoque (só GET,
    desligado na primeira escrita) responde a segunda sem reler o cardápio.
    """
    from shopman.shop import request_memo

    bucket = request_memo.stock_bucket("storefront.catalog_ordering")
    if bucket is not None and channel_ref in bucket:
        return bucket[channel_ref]
    result = _read_ordering(channel_ref=channel_ref, request=request)
    if bucket is not None:
        bucket[channel_ref] = result
    return result


def _read_ordering(*, channel_ref: str, request: HttpRequest | None) -> CatalogOrdering:
    products = [
        product
        for _col_ref, products in _fetch_products_by_collection(
            listing_ref=channel_ref,
            active_collection=None,
            access=viewer_collection_access(request),
        )
        for product in products
    ]
    by_sku: dict[str, Any] = {}
    for product in products:
        by_sku.setdefault(product.sku, product)
    if not by_sku:
        # Cardápio vazio: nada a pedir, sem ler estoque nem a configuração do canal.
        return CatalogOrdering(ordering=OrderingProjection(ORDERING_NONE), orderable_skus=frozenset())
    unique = list(by_sku.values())
    skus = list(by_sku)
    session_key = _session_key(request)
    states = _availability_states(unique, channel_ref=channel_ref, session_key=session_key)
    facts = read_promise_facts(skus, channel_ref=channel_ref, session_key=session_key)
    promises: dict[str, PromiseProjection | None] = {
        sku: promise_for(sku, facts, orderable=states[sku].availability in ORDERABLE_AVAILABILITY)
        for sku in skus
    }
    return CatalogOrdering(
        ordering=ordering_from_promises(promises.values(), today=facts.today),
        orderable_skus=frozenset(sku for sku, promise in promises.items() if promise is not None),
    )


def _build_cards(
    products: list[Any],
    *,
    channel_ref: str,
    request: HttpRequest | None,
    popular: set[str] | None = None,
    session: Any | None = None,
) -> tuple[CatalogItemProjection, ...]:
    """Cards de uma lista explícita de produtos, com o contexto do request."""
    if popular is None:
        popular = popular_skus(limit=5)
    ft_hint, sub_hint = session_pricing_hints(request, session)
    tier_hint, segment_hint = customer_pricing_hints(request)
    qty_in_cart_by_sku = _cart_qty_by_sku(request, session)

    return tuple(
        _build_items(
            products,
            channel_ref=channel_ref,
            popular=popular,
            session_total_q=sub_hint,
            fulfillment_type=ft_hint,
            price_tier=tier_hint,
            customer_segment=segment_hint,
            qty_in_cart_by_sku=qty_in_cart_by_sku,
            favorite_skus=_favorite_skus(request),
            subscribed_skus=notify_subscribed_skus(request),
            session_key=_session_key(request, session),
            active_food_prefs=_active_food_prefs(request),
        )
    )


def _build_items(
    products: list[Any],
    *,
    channel_ref: str,
    popular: set[str],
    session_total_q: int,
    fulfillment_type: str,
    price_tier: str = "",
    customer_segment: str = "",
    qty_in_cart_by_sku: dict[str, int] | None = None,
    favorite_skus: set[str] | None = None,
    subscribed_skus: set[str] | None = None,
    session_key: str = "",
    active_food_prefs=frozenset(),
    target_date: date | None = None,
) -> list[CatalogItemProjection]:
    qty_in_cart_by_sku = qty_in_cart_by_sku or {}
    favorite_skus = favorite_skus or set()
    subscribed_skus = subscribed_skus or set()
    skus = [p.sku for p in products]

    # Batch: collections per SKU (`category`, pricing context) and the primary one
    # (category_color/category_icon).
    collections_by_sku = catalog_context.collections_by_sku(skus)

    # Batch: rotulagem do registro de atributos, pela projection (presentation
    # não alcança `shop.services`). Uma leitura de definição para N produtos.
    label_by_sku = catalog_context.label_attributes_by_sku(products)
    recipe_diets = catalog_context.recipe_diets(skus) if asks_diet(active_food_prefs) else {}
    option_groups_by_sku = option_groups_with_notices(products, active_food_prefs)

    # Batch: listing prices.
    price_map = catalog_context.listing_price_map(skus, channel_ref)

    # Batch: disponibilidade + pausa comercial + "esgotado honesto", pela mesma
    # régua que `notifiable_skus` usa ao favoritar.
    with catalog_stage("availability"):
        states = _availability_states(
            products,
            channel_ref=channel_ref,
            session_key=session_key,
            target_date=target_date,
        )

    # Batch: active automatic promotions once, evaluated per SKU in memory by the
    # pricing backend (via the ``active_promotions`` context key) instead of one
    # Promotion query per SKU.
    active_promotions = _active_storefront_promotions(channel_ref)

    # O rótulo de disponibilidade sai do mesmo catálogo de copy para todos os
    # cards: resolvido uma vez, e não uma vez por card.
    availability_copy = build_copy("AVAILABILITY")

    # A promessa de quando: os fatos em lote, a mesma leitura de estoque (memo
    # do request) e a mesma grade que o checkout usa. No dia escolhido o dia é
    # sabido (``day_known``): só a prontidão e a grade.
    with catalog_stage("availability"):
        promise_facts = read_promise_facts(
            skus, channel_ref=channel_ref, session_key=session_key, day_known=target_date is not None,
        )

    # Selos de urgência (#2807): a fornada de cada SKU numa query só; estoque e
    # promoções já estão em mão. "Fornada pronta há 12 min" é de agora: no dia
    # escolhido não há selo de fornada.
    fresh_by_sku = catalog_context.last_finished_by_sku(skus) if target_date is None else {}

    result: list[CatalogItemProjection] = []
    for p in products:
        base_q = price_map[p.sku] if p.sku in price_map else p.base_price_q

        cols = collections_by_sku[p.sku].refs
        price = catalog_context.contextual_price(
            p.sku,
            qty=1,
            listing_ref=channel_ref,
            context={
                "sku_collections": cols,
                "session_total_q": session_total_q,
                "fulfillment_type": fulfillment_type,
                "price_tier": price_tier,
                "customer_segment": customer_segment,
                "active_promotions": active_promotions,
            },
            list_unit_price_q=base_q,
        )

        state = states[p.sku]
        raw_avail = state.raw
        availability = state.availability
        is_paused = state.is_paused
        is_notifiable = state.is_notifiable
        meta = p.metadata if isinstance(p.metadata, dict) else {}
        if target_date is None:
            can_add = availability in ORDERABLE_AVAILABILITY
            promise = promise_for(
                p.sku,
                promise_facts,
                orderable=can_add,
                made_to_order=bool(meta.get("made_to_order")),
            )
            availability = availability_with_promise(availability, promise, today=promise_facts.today)
        else:
            availability, promise = _on_day(p.sku, availability, promise_facts, day=target_date)
            can_add = promise is not None
            # "Me avise quando disponível" é do estoque de agora, não de um dia escolhido.
            is_notifiable = False
        avail_label = availability_label(availability, copy=availability_copy)
        available_qty = catalog_context.orderable_ceiling(raw_avail, can_add=can_add)

        primary = collections_by_sku[p.sku].primary
        primary_meta = primary.metadata if primary and isinstance(primary.metadata, dict) else {}

        rotulo = label_by_sku.get(p.sku) or {}
        dietary = list(rotulo.get("dietary_info") or ())
        allergens = tuple(rotulo.get("allergens") or ())
        tags = _product_tags(p)
        recipe_diet = recipe_diets.get(p.sku)
        conflicts = _dietary_warnings(
            active_food_prefs, dietary_info=dietary, allergens=allergens, recipe_diet=recipe_diet
        )
        may_contain = may_contain_conflicts(active_food_prefs, rotulo.get("allergens_may_contain") or ())

        result.append(
            CatalogItemProjection(
                sku=p.sku,
                slug=p.sku,  # storefront URL keys on SKU today
                name=p.name,
                short_description=p.short_description or "",
                image_url=p.image_url or None,
                category=cols[0] if cols else None,
                tags=tags,
                search_terms=_search_terms(
                    p,
                    tags=tags,
                    allergens=allergens,
                    dietary=tuple(str(d) for d in dietary),
                ),
                quote=price,
                unit_weight_label=unit_weight_label(p),
                availability=availability,
                availability_label=avail_label,
                can_add_to_cart=can_add,
                is_paused=is_paused,
                is_notifiable=is_notifiable,
                is_notify_subscribed=is_notifiable and p.sku in subscribed_skus,
                available_qty=available_qty,
                dietary_info=tuple(str(d) for d in dietary),
                is_new=bool(meta.get("is_new", False)),
                is_featured=p.sku in popular,
                qty_in_cart=int(qty_in_cart_by_sku.get(p.sku, 0)),
                is_favorite=p.sku in favorite_skus,
                dietary_warnings=(*conflicts, *(f"Pode conter {name}" for name in may_contain)),
                dietary_may_contain=() if conflicts else may_contain,
                dietary_unread=active_food_prefs is None,
                dietary_unknown=diet_unknown(active_food_prefs, dietary_info=dietary, recipe_diet=recipe_diet),
                dietary_missing=missing_information(
                    active_food_prefs, allergens_status=rotulo.get("allergens_status") or "unknown",
                    dietary_info=dietary, recipe_diet=recipe_diet,
                ),
                allergens=allergens,
                allergens_status=rotulo.get("allergens_status") or "unknown",
                category_color=str(primary_meta.get("color") or "") or None,
                category_icon=str(primary_meta.get("icon") or "") or None,
                choice_group=catalog_context.choice_group(p) or None,
                choice_group_label=catalog_context.choice_group_label(p) or None,
                option_groups=option_groups_by_sku[p.sku],
                promise=promise,
                fomo_badges=showcase_badges(
                    p.sku,
                    available_qty=available_qty,
                    finished_at=fresh_by_sku.get(p.sku),
                    promotions=active_promotions,
                    sku_collections=cols,
                    low_stock_threshold=state.low_stock_threshold,
                    ready_now=ready_now(availability, promise),
                ),
            ),
        )
    return result


def _on_day(
    sku: str,
    availability: Availability,
    facts,
    *,
    day: date,
) -> tuple[Availability, PromiseProjection | None]:
    """Disponibilidade e promessa de ``sku`` no dia escolhido (OC-33 B1).

    A leitura já é a do dia: a fornada planejada para ele É o que ele tem, então
    "lista de espera" vira disponível. O item só se oferece com um horário NO dia
    (:func:`promise_on_day`); sem ele, fica indisponível naquele dia, sem motivo.
    """
    if availability == Availability.PLANNED_OK:
        availability = Availability.AVAILABLE
    if availability not in ORDERABLE_AVAILABILITY:
        return availability, None
    promise = promise_on_day(sku, facts, day=day, orderable=True)
    if promise is None:
        return Availability.UNAVAILABLE, None
    return availability, promise


def ready_now(availability, promise: PromiseProjection | None) -> bool:
    """O produto está pronto agora: disponível (ou acabando) e com a promessa de agora (``ready``).

    É a régua dos selos de fornada pronta e de últimas unidades (#2807). "Fornada
    pronta há 12 min" ao lado de "Encomendar para amanhã" (a fornada que acabou, o
    corte do dia que passou) ou de "Disponível a partir das 15h" é promessa que a loja
    não cumpre agora.
    """
    if availability not in (Availability.AVAILABLE, Availability.LOW_STOCK):
        return False
    return promise is not None and promise.kind == KIND_READY


@dataclass(frozen=True)
class _AvailabilityState:
    raw: dict | None
    availability: Availability
    is_paused: bool
    is_notifiable: bool
    low_stock_threshold: int = 0  # o limiar de "Últimas" do SKU, em unidades (#3376)


def pause_and_notifiability(
    availability: Availability,
    *,
    effective_is_sellable: bool,
    raw_avail: dict | None,
) -> tuple[bool, bool]:
    """``(is_paused, is_notifiable)`` — a régua ÚNICA do "esgotado honesto".

    Pausado = decisão do operador: produto publicado (aparece no cardápio) mas
    não vendável — global ou só nesta vitrine —, ou estoque marcado como
    pausado. Notificável = indisponível, vendável e não pausado: é o que
    habilita "Me avise" no card e na PDP, e é o que faz o favorito anotar o
    aviso. Espelha catalog_context (`or not is_sellable`).
    """
    is_paused = (not effective_is_sellable) or bool(raw_avail and raw_avail.get("is_paused"))
    is_notifiable = (
        availability == Availability.UNAVAILABLE and effective_is_sellable and not is_paused
    )
    return is_paused, is_notifiable


def _availability_states(
    products: list[Any],
    *,
    channel_ref: str,
    session_key: str = "",
    target_date: date | None = None,
) -> dict[str, _AvailabilityState]:
    """Disponibilidade resolvida por SKU, em lote — card do cardápio e favorito.

    ``target_date``: a leitura do dia escolhido no cardápio, e não a de hoje.
    """
    skus = [p.sku for p in products]

    # Channel-level commercial state. Product.is_sellable is global; a
    # ListingItem can pause only the web surface while keeping the card visible.
    listing_sellable = catalog_context.listing_sellable_map(skus, channel_ref)

    # Availability for the storefront scope (bundles já resolvidos).
    bundle_skus = [p.sku for p in products if getattr(p, "is_bundle", False)]
    # Quem pôs as duas últimas na sacola segue vendo o stepper com "2", e não um "Indisponível" do que já é dele.
    avail_map = _batch_availability(
        skus, channel_ref, bundle_skus=bundle_skus, target_date=target_date, session_key=session_key,
    )
    # "Últimas unidades": o limiar é do SKU (a % sobre o dia dele), o teto é do canal.
    # O selo é fato de AGORA (#4718): num dia escolhido, o teto é o daquele dia e o
    # limiar seria o de hoje, dois dias no mesmo selo. Sem régua própria do dia
    # futuro, o cardápio dele responde a disponibilidade e a promessa, sem "Últimas".
    thresholds = (
        catalog_context.running_low_thresholds(skus)
        if target_date is None or target_date == timezone.localdate()
        else {}
    )

    states: dict[str, _AvailabilityState] = {}
    for p in products:
        raw_avail = avail_map.get(p.sku)
        effective_is_sellable = p.is_sellable and listing_sellable.get(p.sku, True)
        threshold = thresholds.get(p.sku, 0)
        availability = _resolve_availability(
            raw_avail,
            is_sellable=effective_is_sellable,
            low_stock_threshold=threshold,
        )
        is_paused, is_notifiable = pause_and_notifiability(
            availability,
            effective_is_sellable=effective_is_sellable,
            raw_avail=raw_avail,
        )
        states[p.sku] = _AvailabilityState(
            raw=raw_avail,
            availability=availability,
            is_paused=is_paused,
            is_notifiable=is_notifiable,
            low_stock_threshold=threshold,
        )
    return states


def notifiable_skus(skus: list[str], *, channel_ref: str, session_key: str = "") -> set[str]:
    """SKUs que o card desta vitrine mostraria com "Me avise" (esgotado honesto).

    Mesmo portão e mesma régua de :func:`build_catalog_items_for_skus` — publicado,
    visível no canal, disponibilidade com o hold da própria sessão, pausa global
    e da vitrine — sem montar preço nem card. É a pergunta que o favorito faz
    antes de anotar o aviso: se o card não ofereceria o sino, o favorito também
    não promete aviso.
    """
    if not skus:
        return set()
    products_by_sku = catalog_context.products_by_sku(skus, only_published=True)
    visible = catalog_context.visible_skus_in_channel(skus, channel_ref)
    products = [
        products_by_sku[sku]
        for sku in skus
        if sku in products_by_sku and (visible is None or sku in visible)
    ]
    if not products:
        return set()
    states = _availability_states(products, channel_ref=channel_ref, session_key=session_key)
    return {sku for sku, state in states.items() if state.is_notifiable}


def _active_storefront_promotions(channel_ref: str) -> list[Any]:
    """Load the channel's active automatic promotions once, for the whole batch.

    Same set the CART resolves (``promotion_service.get_active_promotions``):
    ativa, na janela de validade, sem cupom **e alcançando este canal**. Carregar
    uma vez aqui e passar pelo contexto de preço colapsa uma query de
    ``Promotion`` por SKU numa só para o cardápio inteiro; a avaliação por SKU
    continua no backend, em memória, sobre estas linhas pré-carregadas.

    ⚠️ Esta função montava a própria query e **nunca chamava ``applies_to_channel``**,
    enquanto o ``DiscountModifier`` (quem decide o desconto) filtrava por canal.
    Resultado: promoção restrita ao PDV aparecia com selo −30% na loja online e a
    sacola cobrava o preço cheio — o preço anunciado não era o cobrado, e a guarda
    de ``expected_total_q`` não pega porque o carrinho está internamente coerente:
    a mentira acontece uma tela antes. A regra de escopo agora tem **um dono só**
    (``services.promotions``); duplicar a query aqui é o defeito, não a otimização.
    """
    return catalog_context.active_promotions(channel_ref)


def _batch_availability(
    skus: list[str],
    channel_ref: str,
    *,
    bundle_skus: list[str] | tuple[str, ...] = (),
    target_date: date | None = None,
    session_key: str = "",
) -> dict[str, dict | None]:
    """O que esta sacola pode pedir de cada card (``catalog_context.orderable_for_skus``)."""
    return catalog_context.orderable_for_skus(
        skus, channel_ref=channel_ref, session_key=session_key, target_date=target_date, bundle_skus=bundle_skus,
    )


def _build_sections(
    items_flat: list[CatalogItemProjection],
    group_index: list[tuple[str | None, int, int]],
    categories: tuple[CategoryProjection, ...],
) -> tuple[CatalogSectionProjection, ...]:
    category_by_ref = {c.ref: c for c in categories}
    sections: list[CatalogSectionProjection] = []
    for col_ref, start, end in group_index:
        slice_skus = tuple(item.sku for item in items_flat[start:end])
        if not slice_skus:
            continue
        category = category_by_ref.get(col_ref) if col_ref else None
        sections.append(
            CatalogSectionProjection(
                category=category,
                skus=slice_skus,
                ref=category.ref if category else "outros",
                label=category.name if category else "Outros",
                icon=category.icon if category else "",
            )
        )
    return tuple(sections)


#: Dinâmicas que falam de AGORA ("Acabaram de ficar prontos"): fora do cardápio de outro dia.
_DYNAMIC_REFS_OF_NOW = frozenset({"fresh_from_oven"})


def _build_dynamic_sections(
    channel_ref: str,
    known_skus: set[str],
    *,
    target_date: date | None = None,
) -> tuple[CatalogSectionProjection, ...]:
    """Resolve dinâmicas configuradas em Shop.defaults['menu']['dynamic_collections'].

    No dia escolhido (``target_date``), a dinâmica que fala de agora sai: o que
    ficou pronto há 12 minutos não diz nada sobre quinta. As outras ficam, e os
    cards delas já são os do dia.
    """
    from shopman.shop import dynamic_collections as dyn
    from shopman.shop.models import Shop

    shop = Shop.load()
    menu_cfg = (shop.defaults or {}).get("menu", {}) if shop else {}
    dyn_refs = menu_cfg.get("dynamic_collections") or []
    if not isinstance(dyn_refs, list) or not dyn_refs:
        return ()

    sections: list[CatalogSectionProjection] = []
    for ref in dyn_refs:
        if target_date is not None and ref in _DYNAMIC_REFS_OF_NOW:
            continue
        section = dyn.resolve(ref, channel_ref=channel_ref)
        if section is None:
            continue
        # Só SKU que já tem card em ``items`` (mesmo pricing/availability): a
        # seção dinâmica nunca aponta para um card que a superfície não acha.
        section_skus = tuple(sku for sku in section.skus if sku in known_skus)
        if not section_skus:
            continue
        sections.append(
            CatalogSectionProjection(
                category=None,
                skus=section_skus,
                ref=section.meta.ref,
                label=section.meta.label,
                icon=section.meta.icon,
                description=section.meta.description,
                is_dynamic=True,
                dynamic_ref=section.meta.ref,
            )
        )
    return tuple(sections)


def _resolve_availability(
    raw_avail: dict | None,
    *,
    is_sellable: bool,
    low_stock_threshold: int,
) -> Availability:
    """Map raw stock breakdown + product flags to the canonical enum.

    Precedence:
    1. Product not sellable → UNAVAILABLE
    2. No stockman data → AVAILABLE (trust product flag)
    3. Paused → UNAVAILABLE
    4. ``demand_ok`` policy → AVAILABLE
    5. No physical stock + ``planned_ok`` + is_planned → PLANNED_OK
    6. No physical stock otherwise → UNAVAILABLE
    7. 0 < teto do canal ≤ limiar do SKU → LOW_STOCK
    8. Otherwise → AVAILABLE
    """
    resolved = catalog_context.basic_availability(
        raw_avail,
        is_sellable=is_sellable,
        low_stock_threshold=low_stock_threshold,
    )
    return Availability(resolved.status)


def _product_tags(product: Any) -> tuple[str, ...]:
    """Read keywords (django-taggit) defensively — tests often skip tagging."""
    return catalog_context.product_tags(product)


#: Medida já escrita no nome ("Água Mineral 310ml", "Camembert 125g").
_MEASURE_IN_NAME = re.compile(r"\d+(?:[.,]\d+)?\s*(?:g|kg|ml|l)\b", re.IGNORECASE)


def unit_weight_label(product: Any) -> str | None:
    """O peso aproximado da peça, quando ele acrescenta algo ao nome.

    Ao lado do preço, dois números sem conector admitem "R$ 18,00 POR 500 g".
    O rótulo diz de quem é o peso; o "~" fica, porque pão não pesa exato, e
    peso anunciado nunca mente para menos. Quando o nome já traz a medida, o
    peso aproximado repetia o número com um "~" que o rótulo não tem: "Camembert
    125g ~125 g/un." (beta 05/11, LOJA-11).

    Bebida não tem peça: o peso que a ficha deriva (40 g do espresso, 400 g
    do bule de chá) serve à nutrição e ao substituto, não a quem pede um café
    (beta 05/11). Quem diz que é bebida é o atributo ``natureza``.
    """
    weight = getattr(product, "unit_weight_g", None)
    if not weight:
        return None
    if _MEASURE_IN_NAME.search(str(getattr(product, "name", "") or "")):
        return None
    if catalog_context.is_beverage(product):
        return None
    return f"peça de ~{weight} g"


def _search_terms(
    product: Any,
    *,
    tags: tuple[str, ...],
    allergens: tuple[str, ...],
    dietary: tuple[str, ...],
) -> tuple[str, ...]:
    """Build canonical menu-search terms from product PIM data."""
    values = [
        product.sku,
        product.name,
        product.short_description or "",
        product.long_description or "",
        product.ingredients_text or "",
        *tags,
        *allergens,
        *dietary,
    ]
    return tuple(str(value).strip() for value in values if str(value).strip())


def _money(value_q: int | None) -> str:
    if not value_q:
        return "R$ 0,00"
    return f"R$ {format_money(int(value_q))}"


def _menu_anchor_url(ref: str) -> str:
    return f"/menu#{ref}" if ref else "/menu"


def _favorite_skus(request: HttpRequest | None) -> set[str]:
    """SKUs the logged-in customer has favorited (empty for anonymous)."""
    if request is None:
        return set()
    try:
        from shopman.storefront.identity import get_authenticated_customer
        from shopman.storefront.services import favorites

        customer = get_authenticated_customer(request)
        if customer is None:
            return set()
        return favorites.favorite_sku_set(customer.ref)
    except Exception:
        # O cardápio some com os favoritos do cliente.
        logger.warning("catalog.favorite_skus_failed", exc_info=True)
        return set()


def notify_subscribed_skus(request: HttpRequest | None) -> set[str]:
    """SKUs com 'Me avise' já pedido por este viewer — persiste o estado do sino.

    Logado: por customer_ref/telefone da conta. Anônimo: contato + SKU gravados
    na sessão, sempre revalidados contra assinaturas pendentes.
    """
    if request is None:
        return set()
    try:
        from shopman.storefront.identity import get_authenticated_customer
        from shopman.storefront.services import stock_alerts

        skus: set[str] = set()
        customer = get_authenticated_customer(request)
        if customer is not None:
            skus |= stock_alerts.subscribed_skus(customer=customer)
        session = getattr(request, "session", None)
        session_marks = session.get("stock_alert_subscriptions") if session is not None else None
        if isinstance(session_marks, (list, tuple)):
            for mark in session_marks:
                if not isinstance(mark, dict):
                    continue
                sku = str(mark.get("sku") or "").strip()
                phone = str(mark.get("contact_phone") or "").strip()
                alert_type = str(mark.get("alert_type") or "").strip()
                if stock_alerts.has_pending_for(sku=sku, phone=phone, alert_type=alert_type):
                    skus.add(sku)
        return skus
    except Exception:
        # O cardápio oferece de novo o aviso que o cliente já pediu.
        logger.warning("catalog.notify_subscribed_skus_failed", exc_info=True)
        return set()


def _active_food_prefs(request: HttpRequest | None) -> frozenset[str] | None:
    """Active food-preference keys for the logged-in customer: empty when none is marked, ``None`` when unread."""
    if request is None:
        return frozenset()
    try:
        from shopman.shop.projections import customer_context
        from shopman.storefront.identity import get_authenticated_customer

        customer = get_authenticated_customer(request)
        if customer is None:
            return frozenset()
        return customer_context.active_preference_keys(customer.ref, "alimentar")
    except Exception:
        # O cardápio e a página do produto dizem que não leram as restrições (``dietary.PREFERENCES_UNREAD``).
        logger.warning("catalog.active_food_prefs_failed", exc_info=True)
        return None


def restriction_notices(request: HttpRequest | None, lines) -> dict[Any, tuple[tuple[str, ...], tuple[str, ...]]]:
    """``{key: (warnings, missing)}`` of each ``(key, sku, options of the line)``, for the customer looking
    (``dietary.choice_notices``); empty when nothing is marked."""
    prefs, lines = _active_food_prefs(request), list(lines)
    if not lines or not (prefs is None or has_restriction(prefs)):
        return {}
    skus = {sku for _key, sku, _options in lines}
    products = list(catalog_context.products_by_sku(skus, only_published=False).values())
    labels = catalog_context.label_attributes_by_sku(products)
    diets = catalog_context.recipe_diets(skus) if asks_diet(prefs) else {}
    chosen = catalog_context.option_labels(products, [(sku, option) for _key, sku, options in lines for option in options])
    return {
        key: choice_notices(prefs, [
            (labels[sku], diets.get(sku)), *(chosen[sku, str(option.get("group") or ""), str(option["ref"])] for option in options),
        ])
        for key, sku, options in lines if sku in labels
    }


def option_groups_with_notices(products, active_prefs) -> dict[str, tuple[dict, ...]]:
    """``{sku: option_groups}``; for who marked a restriction, each option says what IT brings, before the choice (#6339)."""
    groups_by_sku = {product.sku: tuple(catalog_context.option_groups(product)) for product in products}
    if not any(groups_by_sku.values()) or not (active_prefs is None or has_restriction(active_prefs)):
        return groups_by_sku
    labels = catalog_context.option_labels(products)
    for sku, groups in groups_by_sku.items():
        for group in groups:
            for option in group["options"]:
                option["dietary_warnings"], option["dietary_missing"] = product_notices(
                    active_prefs, *labels[sku, group["ref"], option["ref"]])
    return groups_by_sku


def _food_safety_notice() -> str:
    """O aviso geral da casa ("pode conter traços de..."), o mesmo na página do produto e no filtro do cardápio."""
    try:
        from shopman.storefront.presentation.public_information import food_safety_notice

        return food_safety_notice()
    except Exception:
        logger.exception("catalog.food_safety_notice_failed")
        return ""


def _session_key(request: HttpRequest | None, session: Any | None = None) -> str:
    """Chave de sessão do carrinho, ou string vazia (navegação anônima)."""
    if session is not None:
        return session.session_key
    if request is None:
        return ""
    try:
        return request.session.get("cart_session_key") or ""
    except Exception:
        # O cardápio trata o cliente como sem sacola.
        logger.warning("catalog_projection_session_key_failed", exc_info=True)
        return ""


def _cart_qty_by_sku(request: HttpRequest | None, session: Any | None = None) -> dict[str, int]:
    """Map ``sku → current qty`` for the visitor's open cart.

    Returns an empty dict when there is no request or no active session —
    the stepper then falls back to the "Adicionar" state.
    """
    if request is None and session is None:
        return {}
    from shopman.storefront.cart import CartService

    try:
        # Only sku→qty is needed here; the cheap summary avoids paying for
        # full availability/discount resolution on every menu render.
        cart = (
            CartService.summary_from_session(session, include_items=True)
            if session is not None
            else CartService.get_cart_summary(request, include_items=True)
        )
    except Exception:
        logger.warning("cart_qty_lookup_failed", exc_info=True)
        return {}
    result: dict[str, int] = {}
    for item in cart.get("items") or []:
        sku = item.get("sku")
        if not sku:
            continue
        try:
            qty = int(Decimal(str(item.get("qty", 0) or 0)))
        except (ValueError, ArithmeticError):  # silêncio-deliberado: linha com quantidade ilegível volta o passo a "Adicionar"
            continue
        # A parte que o rateio do desconto partiu da linha (#3240) soma na dela.
        result[sku] = result.get(sku, 0) + qty if (item.get("meta") or {}).get(SPLIT_OF) else qty
    return result


