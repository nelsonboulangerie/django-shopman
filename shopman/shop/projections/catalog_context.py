"""Canonical catalog read context for Shopman surfaces.

This module is the shop-level boundary for catalog, listing, price, and basic
availability reads. Storefront projections/services should depend on this file
instead of importing Offerman or Stockman directly.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from django.db import models

from shopman.shop.request_memo import remember_products, rows_by_sku

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class BasicAvailability:
    """Small availability shape shared by catalog UI and neutral exports."""

    status: str
    available_qty: int | None
    can_add_to_cart: bool


@dataclass(frozen=True)
class CommercialIdentity:
    """Quem fabrica o produto e como ele se identifica no comércio.

    É o mesmo dado que o feed do Google/Meta publica (``Product.metadata['social']``,
    editado no Catálogo do Gestor). Vazio quer dizer "não informado" — não é licença
    para supor que a marca é a da loja: a loja também revende produto de terceiro.
    """

    brand: str
    gtin: str
    mpn: str
    condition: str


CHOICE_GROUP_KEY = "choice_group"


def choice_group(product) -> str:
    """Nome do cartão de escolha que reúne este produto a outros (ou ``""``).

    Dado, não código: ``Product.metadata["choice_group"]`` é o NOME que o
    cliente e o balcão leem no cartão ("Chás da casa"), escrito no Admin. Os
    produtos com o mesmo nome viram um cartão só, que abre a escolha entre eles;
    cada escolha continua sendo o próprio SKU (preço, estoque, ficha, nota e KDS
    não mudam). O nome é a identidade do grupo: espaços repetidos não separam
    dois grupos. Ausente, vazio ou malformado = o produto aparece sozinho.
    """
    metadata = getattr(product, "metadata", None)
    if not isinstance(metadata, dict):
        return ""
    raw = metadata.get(CHOICE_GROUP_KEY)
    if not isinstance(raw, str):
        return ""
    return " ".join(raw.split())


def choice_group_label(product) -> str:
    """O que se escolhe no cartão de escolha ("Sabor"), ou ``""``.

    ``Product.metadata["choice_group_label"]``, escrito na aba Escolhas do Admin.
    """
    from shopman.shop import product_options

    return product_options.choice_group_label(product)


def option_groups(product) -> list[dict]:
    """Escolhas do produto no formato público (sem o insumo que cada opção gasta).

    ``[{ref, label, min, max, options: [{ref, label, price_q, available}]}]``;
    ``[]`` quando o produto não tem escolha. Fonte: ``shopman.shop.product_options``.
    """
    from shopman.shop import product_options

    return product_options.public_groups(product)


def option_labels(products) -> dict[tuple[str, str, str], tuple[dict, str]]:
    """``{(sku, grupo, opção): (rótulo, dieta)}`` do que cada escolha do cadastro acrescenta ao produto, pelo insumo que ela gasta."""
    from shopman.shop.services import dietary_from_recipe

    return dietary_from_recipe.labels_from_ingredients(_option_ingredients(products))


def _option_ingredients(products) -> dict[tuple[str, str, str], list[str]]:
    from shopman.shop import product_options

    return {
        (product.sku, group.ref, option.ref): [entry["sku"] for entry in option.consumes]
        for product in products for group in product_options.parse(product) for option in group.options
    }


def _line_option_labels(lines, products) -> dict[tuple[Any, int], tuple[dict, str]]:
    """``{(chave da linha, posição da escolha): (rótulo, dieta)}``: o insumo que a linha gravou ao ser posta na sacola.

    É dele que a escolha é feita, mesmo que o cadastro mude ou o produto saia. A escolha gravada sem insumo
    pergunta ao cadastro de agora.
    """
    from shopman.shop.services import dietary_from_recipe

    current = _option_ingredients(products)
    return dietary_from_recipe.labels_from_ingredients({
        (key, at): [str(entry.get("sku")) for entry in option.get("consumes") or ()]
        or current.get((sku, str(option.get("group") or ""), str(option["ref"])), [])
        for key, sku, options in lines for at, option in enumerate(options)
    })


def line_labels(lines, *, with_diet: bool = True, whole: bool = False) -> dict[Any, list[tuple[dict, str | None]]]:
    """``{chave: [(rótulo, dieta), ...]}`` de cada linha ``(chave, sku, opções)``: o que ``policies.dietary`` lê do item.

    O produto e cada escolha da linha. ``whole`` conta também o que vem no combo e o nome dos insumos da ficha: pede mais
    consultas, por isso só quem responde a uma alergia. O produto arquivado segue na sacola, e o rótulo dele também;
    fica de fora só a linha cujo produto não existe.
    """
    from shopman.offerman.models import Product

    lines = list(lines)
    skus = {sku for _key, sku, _options in lines}
    inside = bundle_components_for_skus(list(skus)) if whole else {}
    every = {*skus, *bundle_component_skus(inside)}
    products = list(Product.objects.filter(sku__in=every))
    labels = label_attributes_by_sku(products, with_recipe=whole)
    diets = recipe_diets(every) if with_diet else {}
    chosen = _line_option_labels(lines, products)
    return {
        key: [
            *((labels[part], diets.get(part)) for part in (sku, *(entry["sku"] for entry in inside.get(sku, ())))),
            *(chosen[key, at] for at in range(len(options))),
        ]
        for key, sku, options in lines if sku in labels
    }


def commercial_identity(product) -> CommercialIdentity:
    from shopman.offerman import get_social_attributes

    attrs = get_social_attributes(product)
    return CommercialIdentity(
        brand=attrs.brand.strip(),
        gtin=attrs.gtin.strip(),
        mpn=attrs.mpn.strip(),
        condition=attrs.condition,
    )


def products_queryset():
    from shopman.offerman.models import Product

    return Product.objects.active()


def active_collections_queryset():
    from shopman.offerman.models import Collection

    return Collection.objects.filter(is_active=True)


def active_collections() -> list[Any]:
    return list(active_collections_queryset().order_by("sort_order", "name"))


def get_active_collection(collection_ref: str):
    return active_collections_queryset().filter(ref=collection_ref).first()


def listing_exists(listing_ref: str) -> bool:
    from shopman.offerman.models import Listing

    return Listing.objects.filter(ref=listing_ref, is_active=True).exists()


def get_product(sku: str):
    return products_queryset().filter(sku=sku).first()


def product_exists(sku: str) -> bool:
    return products_queryset().filter(sku=sku).exists()


def get_published_product(sku: str):
    product = products_queryset().filter(sku=sku, is_published=True).first()
    if product is not None:
        remember_products([product])
    return product


def get_sellable_published_product(sku: str):
    return products_queryset().filter(sku=sku, is_published=True, is_sellable=True).first()


def comes_out_of_the_oven(sku: str) -> bool:
    """Este SKU nasce de um lote, ou chega pronto na prateleira?

    A resposta é o modo de produção da ficha vigente (``Recipe.production_mode``,
    ADR-040), lido pelo adapter de produção: só a ficha "Em lote" tem lote que
    fica pronto. É também exatamente o conjunto de SKUs que dispara
    ``production_changed`` (só ficha em lote vira ordem de produção), o evento
    por trás do aviso de fornada pronta (``production_ready``). Ficha "Na hora"
    é feita quando vende e revenda não tem ficha: as
    duas ficam no eixo de prateleira (chegada de estoque).

    Falha para ``False``: na dúvida o produto é de prateleira, e o eixo de
    prateleira tem mais caminhos de chegada.
    """
    from shopman.shop.adapters import get_adapter

    try:
        production = get_adapter("production")
        return bool(production) and sku in production.get_batch_produced_skus([sku])
    except Exception:
        logger.warning("catalog_context.comes_out_of_the_oven_failed sku=%s", sku, exc_info=True)
        return False


def products_by_sku(skus: list[str], *, only_published: bool = True) -> dict[str, Any]:
    # Carrega de uma vez o que o card lê de cada produto (as tags, por
    # ``product_tags``; os componentes, por ``is_bundle``) para listas avulsas de
    # SKU (substitutos e cross-sell da PDP, trilhos da home) não caírem em N+1.
    qs = products_queryset().filter(sku__in=skus).prefetch_related("components")
    if only_published:
        qs = qs.filter(is_published=True)
    products = list(qs)
    attach_tag_names(products)
    return {product.sku: product for product in products}


def pack_sizes(skus: list[str]) -> dict[str, int]:
    """Quantos vêm em cada um dos ``skus`` que é pacote de um produto só ("pc. 4un."). Combo de coisas diferentes não é pacote."""
    sizes = {}
    for sku, product in products_by_sku(skus, only_published=False).items():
        parts = product.components.all()
        if len(parts) == 1 and parts[0].qty > 1 and parts[0].qty % 1 == 0:
            sizes[sku] = int(parts[0].qty)
    return sizes


# Atributo onde ``attach_tag_names`` deixa os nomes das tags de cada produto,
# já ordenados, para ``product_tags`` não ir ao banco por produto.
_TAG_NAMES_ATTR = "_catalog_tag_names"


def attach_tag_names(products: list[Any]) -> None:
    """Lê as tags (``keywords``) de todos os ``products`` numa consulta só.

    O ``prefetch_related("keywords")`` fazia o mesmo número de consultas, mas
    materializava um ``Tag`` por vínculo (≈200 no cardápio) para o card ler
    só o ``name``. Aqui sai o par ``(produto, nome)`` direto do banco.
    """
    if not products:
        return
    from django.contrib.contenttypes.models import ContentType

    model = type(products[0])
    names_by_pk: dict[Any, list[str]] = {}
    for object_id, name in model.keywords.through.objects.filter(
        content_type=ContentType.objects.get_for_model(model),
        object_id__in=[product.pk for product in products],
    ).values_list("object_id", "tag__name"):
        names_by_pk.setdefault(object_id, []).append(name)
    for product in products:
        setattr(product, _TAG_NAMES_ATTR, tuple(sorted(names_by_pk.get(product.pk, ()))))


def published_products(listing_ref: str | None = None):
    qs = products_queryset().filter(is_published=True)
    if listing_ref:
        qs = qs.filter(
            listing_items__listing__ref=listing_ref,
            listing_items__listing__is_active=True,
            listing_items__is_published=True,
        )
    return qs


def active_collections_with_counts() -> list[dict]:
    from shopman.offerman.models import CollectionItem

    data = []
    for collection in active_collections():
        count = CollectionItem.objects.filter(
            collection=collection,
            product__is_published=True,
        ).count()
        data.append({
            "ref": collection.ref,
            "name": collection.name,
            "description": getattr(collection, "description", None) or "",
            "product_count": count,
        })
    return data


def related_products(product, *, limit: int = 6) -> list[Any]:
    """Products for lateral discovery ("Você também pode gostar"), keyword-scored.

    This is **cross-sell**, NOT substitution: it does not restrict to the same
    collection (lateral = across categories) and is shown regardless of the
    reference's availability. Ranking = number of shared keywords (descending);
    ties keep the catalog's natural order. Returns ``[]`` when the product has
    no keywords to relate on.
    """
    from shopman.offerman.service import CatalogService

    own_keywords = {str(name) for name in product.keywords.names()}
    if not own_keywords:
        return []

    candidates = CatalogService.search(keywords=list(own_keywords), limit=limit * 4)
    attach_tag_names(candidates)
    scored: list[tuple[int, Any]] = []
    for candidate in candidates:
        if candidate.sku == product.sku:
            continue
        shared = len(own_keywords & {str(name) for name in product_tags(candidate)})
        if shared:
            scored.append((shared, candidate))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    selected = [candidate for _, candidate in scored[:limit]]
    # Os cards reutilizam os produtos e as tags desta seleção. Só os escolhidos
    # carregam componentes; não há uma segunda busca do mesmo cadastro por SKU.
    models.prefetch_related_objects(selected, "components")
    remember_products(selected)
    return selected


def image_urls_by_sku(skus) -> dict[str, str | None]:
    sku_list = [sku for sku in skus if sku]
    if not sku_list:
        return {}
    return {
        product.sku: (product.image_url or None)
        for product in products_queryset().filter(sku__in=sku_list).only("sku", "image_url")
    }


def collection_refs_by_sku(skus: list[str]) -> dict[str, list[str]]:
    from shopman.offerman.models import CollectionItem

    result: dict[str, list[str]] = {}
    if not skus:
        return result
    for sku, collection_ref in CollectionItem.objects.filter(product__sku__in=skus).values_list(
        "product__sku", "collection__ref",
    ):
        result.setdefault(sku, []).append(collection_ref)
    return result


@dataclass(frozen=True)
class ProductCollections:
    """As coleções de um produto; ``primary`` e ``breadcrumb`` são o ``Collection`` inteiro."""

    refs: list[str] = field(default_factory=list)
    primary: Any | None = None
    #: A primeira coleção ativa, na ordem em que as coleções aparecem na loja.
    breadcrumb: Any | None = None


def collections_by_sku(skus: list[str]) -> dict[str, ProductCollections]:
    """O que a página e o card dizem das coleções de cada SKU, numa leitura só.

    Quem só precisa dos refs usa :func:`collection_refs_by_sku`, que não monta coleção.
    """
    from shopman.offerman.models import CollectionItem

    if not skus:
        return {}
    links: dict[str, list[Any]] = {sku: [] for sku in skus}
    # Só o SKU do produto: anotado, sem materializar o ``Product`` inteiro.
    for item in (
        CollectionItem.objects.filter(product__sku__in=skus)
        .select_related("collection")
        .annotate(product_sku=models.F("product__sku"))
        .order_by("collection__sort_order", "collection__name")
    ):
        links[item.product_sku].append(item)
    return {
        sku: ProductCollections(
            refs=[item.collection.ref for item in sorted(items, key=lambda item: item.sort_order)],
            primary=next((item.collection for item in items if item.is_primary), None),
            breadcrumb=next((item.collection for item in items if item.collection.is_active), None),
        )
        for sku, items in links.items()
    }


def filter_by_collection(qs, collection_ref: str):
    """Filtra um queryset de Product por ref de coleção.

    Smart collections (com ``rule``) resolvem por regra; manuais usam
    ``CollectionItem``. Coleção inexistente/inativa → queryset vazio.
    """
    from shopman.offerman.models import Collection

    coll = Collection.objects.filter(ref=collection_ref, is_active=True).first()
    if coll is None:
        return qs.none()
    if coll.is_smart:
        return qs.filter(pk__in=coll.product_queryset().values("pk"))
    return qs.filter(collection_items__collection=coll)


def published_products_by_collection(
    *,
    listing_ref: str,
    active_collection: Any | None = None,
) -> list[tuple[str | None, list[Any]]]:
    """Return ordered (collection_ref | None, products) groups for a listing."""
    # O que o montador do cardápio lê de cada produto no laço vem junto, para não
    # virar N+1: ``components`` (lido por ``is_bundle`` → ``components.exists()``,
    # que usa o cache do prefetch) e as tags (``attach_tag_names``, lidas por
    # ``product_tags``).
    base = published_products(listing_ref).prefetch_related("components")

    if active_collection is not None:
        products = list(
            base.filter(collection_items__collection=active_collection)
            .order_by("collection_items__sort_order", "name")
            .distinct()
        )
        attach_tag_names(products)
        return [(active_collection.ref, products)]

    # Visão completa: UMA leitura de produtos e UMA de vínculos com coleção, e o
    # agrupamento em Python. Eram três consultas por coleção ativa (produto +
    # dois prefetches), 27 no cardápio de nove coleções, relendo os mesmos
    # produtos a cada volta. A ordem continua sendo a do banco: a posição de cada
    # produto em ``order_by("name")`` desempata o ``sort_order`` do vínculo, com a
    # collation do banco, e não com a comparação de string do Python.
    from shopman.offerman.models import CollectionItem

    products = list(base.order_by("name").distinct())
    if not products:
        return []
    attach_tag_names(products)
    name_rank = {p.pk: index for index, p in enumerate(products)}
    by_pk = {p.pk: p for p in products}

    links_by_collection: dict[Any, list[tuple[int, int, Any]]] = {}
    has_any_collection: set[Any] = set()
    for collection_id, product_id, sort_order in CollectionItem.objects.filter(
        product_id__in=list(by_pk),
    ).values_list("collection_id", "product_id", "sort_order"):
        has_any_collection.add(product_id)
        links_by_collection.setdefault(collection_id, []).append(
            (sort_order, name_rank[product_id], product_id),
        )

    groups: list[tuple[str | None, list[Any]]] = []
    for collection in active_collections():
        links = sorted(links_by_collection.get(collection.pk, ()))
        if links:
            groups.append((collection.ref, [by_pk[product_id] for _, _, product_id in links]))

    # Sem coleção nenhuma (nem inativa): mesmo critério do antigo
    # ``exclude(collection_items__isnull=False)``.
    uncategorized = [p for p in products if p.pk not in has_any_collection]
    if uncategorized:
        groups.append((None, uncategorized))
    return groups


def listing_price_map(
    skus: list[str],
    listing_ref: str,
    *,
    only_published: bool = True,
    only_sellable: bool = True,
) -> dict[str, int]:
    from shopman.offerman.service import CatalogService

    if not skus or not listing_ref:
        return {}

    # Offerman resolves membership, temporal validity, item eligibility and the
    # qualifying tier in the same canonical batch. ``None`` means the SKU does
    # not belong to this listing under the requested publication/sellability
    # filters; a listed SKU with no applicable tier keeps its base fallback.
    lines = [(sku, Decimal("1")) for sku in skus]
    prices = CatalogService.unit_prices(
        lines,
        listings=(listing_ref,),
        sellable_only=only_sellable,
        published_only=only_published,
        require_listing_match=True,
    )
    return {sku: price_q for (sku, _qty), price_q in zip(lines, prices, strict=True) if price_q is not None}


def listing_price_for_product(product, listing_ref: str) -> int | None:
    return listing_price_map([product.sku], listing_ref, only_published=True, only_sellable=False).get(product.sku)


def _published_listing_rows(skus: list[str], listing_ref: str) -> dict[str, list[bool]]:
    """``is_sellable`` de cada linha publicada do SKU na listing ativa, sem reler no mesmo request."""

    def read(missing: list[str]) -> dict[str, list[bool]]:
        from shopman.offerman.models import ListingItem

        found: dict[str, list[bool]] = {}
        for sku, sellable in ListingItem.objects.filter(
            listing__ref=listing_ref, listing__is_active=True, product__sku__in=missing, is_published=True,
        ).values_list("product__sku", "is_sellable"):
            found.setdefault(sku, []).append(sellable)
        return found

    return {sku: rows or [] for sku, rows in rows_by_sku(("listing_rows", listing_ref), skus, read).items()}


def listing_sellable_map(skus: list[str], listing_ref: str) -> dict[str, bool]:
    """Channel-level sellability by SKU for an active listing.

    Product-level ``is_sellable`` is not enough for storefront cards: a SKU can
    stay published in a channel while the operator pauses only that surface.
    Missing rows are intentionally omitted so ad-hoc callers can preserve their
    existing fallback behavior.
    """
    if not skus or not listing_ref:
        return {}
    return {sku: any(rows) for sku, rows in _published_listing_rows(skus, listing_ref).items() if rows}


def visible_skus_in_channel(skus: list[str], channel_ref: str) -> set[str] | None:
    """Quais destes SKUs APARECEM no canal, em lote. ``None`` = canal sem listing.

    Mesmo eixo de :func:`visible_in_channel` (só ``is_published``), na forma que
    as listas ad-hoc precisam: favoritos, cross-sell e trilhos da home montam
    cards a partir de um conjunto explícito de SKUs, sem passar pelo filtro de
    listing que o cardápio usa. Sem esta leitura, um SKU que nunca foi para a
    vitrine nascia com card, preço e botão "Adicionar" ativo — e o toque caía
    em 404. ``None`` (canal sem ``Listing``) mantém canais internos funcionando.
    """
    if not skus or not channel_ref:
        return None
    visible = {sku for sku, rows in _published_listing_rows(skus, channel_ref).items() if rows}
    return visible if visible or listing_exists(channel_ref) else None


def price_q_for_product(product, *, listing_ref: str | None) -> int | None:
    """List price (``_q`` cents) for a product on a channel listing.

    Surface-agnostic read facade: the caller supplies ``listing_ref`` (the
    storefront passes its channel ref). Falls back to ``base_price_q`` when the
    listing has no entry — keeps callers from re-implementing the fallback.
    """
    if listing_ref:
        price_q = listing_price_for_product(product, listing_ref)
        if price_q is not None:
            return price_q
    return product.base_price_q


def visible_in_channel(product, channel_ref: str, *, fallback_when_listing_missing: bool = True) -> bool:
    """O produto APARECE neste canal?

    ⚠️ Só ``is_published``. Ocultar (o antigo "despublicar") é o eixo do sumiço:
    item oculto não é listado, não é buscado e a URL direta devolve 404. Pausar
    (``is_sellable=False``) é outro eixo — o item continua na vitrine, dizendo
    "Indisponível". Misturar os dois fazia o card aparecer no cardápio e a PDP
    do mesmo item devolver 404 no toque.

    Canal sem ``Listing`` configurado cai em ``True``, para canais internos/de
    fallback (ex.: PDV) seguirem funcionando.
    """
    if _published_listing_rows([product.sku], channel_ref)[product.sku]:
        return True
    return fallback_when_listing_missing and not listing_exists(channel_ref)


def last_finished_by_sku(skus: list[str], *, window_minutes: int = 60) -> dict[str, Any]:
    """A hora da fornada mais recente de cada SKU, dentro da janela — leitura em lote.

    O selo "Fornada pronta há 12 min" no card do cardápio (#2807) com uma query para
    o cardápio inteiro, em vez das ~6 por SKU do ``fomo.context_for_sku``. A janela
    espelha ``presentation.fomo.FRESH_WINDOW_MINUTES``: fornada mais velha nunca vira
    selo.
    """
    if not skus:
        return {}
    from datetime import timedelta

    from django.db.models import Max
    from django.utils import timezone
    from shopman.craftsman.models import WorkOrder

    cutoff = timezone.now() - timedelta(minutes=window_minutes)
    rows = (
        WorkOrder.objects.filter(
            output_sku__in=list(skus),
            status=WorkOrder.Status.FINISHED,
            finished_at__gte=cutoff,
        )
        .values("output_sku")
        .annotate(last=Max("finished_at"))
    )
    return {row["output_sku"]: row["last"] for row in rows}


def active_promotions(channel_ref: str) -> list[Any]:
    """Promoções automáticas ativas que alcançam ``channel_ref`` — leitura.

    Existe para a projeção do cardápio pré-carregar o conjunto uma vez (uma query
    para o menu inteiro em vez de uma por SKU) **sem montar a própria consulta**: a
    régua de escopo de canal tem um dono só, ``services.promotions``, o mesmo que o
    ``DiscountModifier`` usa para DECIDIR o desconto. Quando a vitrine tinha a sua
    query e o carrinho a dele, a loja anunciava promoção de outro canal e a sacola
    cobrava o preço cheio.

    A presentation não pode importar ``shop.services`` (fronteira read/write, ver
    ``test_import_boundaries``), então a leitura passa por aqui — que é read-side.
    """
    from django.utils import timezone

    from shopman.shop.services import promotions as promotion_service

    return promotion_service.get_active_promotions(timezone.now(), channel_ref=channel_ref)


def contextual_price(
    sku: str,
    *,
    qty: Decimal | int = 1,
    listing_ref: str | None = None,
    context: dict | None = None,
    list_unit_price_q: int | None = None,
):
    from shopman.offerman.service import CatalogService

    from shopman.shop.projections.pricing_quote import project_price_quote

    return project_price_quote(
        CatalogService.get_price(
            sku,
            qty=Decimal(str(qty)),
            listing=listing_ref,
            context=context,
            list_unit_price_q=list_unit_price_q,
        )
    )


def expand_bundle(sku: str, qty: Decimal = Decimal("1")) -> list[dict]:
    from shopman.offerman.service import CatalogService

    return CatalogService.expand(sku, qty)


def _componentes_do_bundle(sku: str) -> list[dict]:
    """Componentes do bundle, ou lista vazia se o SKU for produto simples."""
    from shopman.offerman.exceptions import CatalogError
    from shopman.offerman.service import CatalogService

    try:
        return CatalogService.expand(sku, Decimal("1"))
    except CatalogError:  # silêncio-deliberado: produto simples (NOT_A_BUNDLE) ou fora do catálogo não tem componente
        return []


def session_line_promise(
    sku: str,
    qty,
    reading: dict,
) -> tuple[bool, Decimal | None]:
    """A decisão do Stockman para uma linha da sacola, sobre uma leitura já feita.

    ``reading`` é a de :func:`orderable_for_skus`: a reserva da própria sacola já
    voltou para ela, e ``qty`` é o total da linha. A regra (``demand_ok``, pausa,
    SKU sem ledger, teto finito) não é refeita aqui: é ``decision_from_availability``.

    Devolve ``(approved, ceiling)``: ``ceiling`` é o máximo que esta sessão
    pode ter, ``None`` sem teto finito (sem ledger, ``demand_ok``) e ``0``
    quando pausado (pausa é decisão do operador: nem a reserva própria reabre).
    """
    from shopman.stockman.services.availability import decision_from_availability

    decision = decision_from_availability(sku, max(Decimal(str(qty)), Decimal("0")), reading)
    if decision.is_paused:
        return False, Decimal("0")
    ceiling = decision.orderable_ceiling
    from shopman.shop.services.weighed_sale import sellable_qty

    return decision.approved, (None if ceiling is None else max(Decimal("0"), sellable_qty(sku, ceiling)))


def availability_for_sku(
    sku: str,
    *,
    channel_ref: str,
    target_date: date | None = None,
) -> dict | None:
    try:
        from shopman.stockman.services.availability import availability_for_sku as _availability_for_sku

        from shopman.shop.adapters import stock as stock_adapter
        from shopman.shop.policies.promise_expiry_margin import expiry_margin_for_target
        from shopman.shop.services import waitlist

        scope = stock_adapter.get_channel_scope(channel_ref)
        explicit_target = target_date

        def leitura(um_sku: str, on_date: date) -> dict | None:
            return _availability_for_sku(
                um_sku,
                target_date=on_date,
                safety_margin=scope["safety_margin"],
                allowed_positions=scope["allowed_positions"],
                excluded_positions=scope.get("excluded_positions"),
                # A margem é a da DATA lida, como em toda leitura e reserva.
                expiry_margin_days=expiry_margin_for_target(scope.get("expiry_margin_days", 0), on_date),
                include_nonconforming=scope.get("sells_nonconforming", True),
                allowed_quality_grade_refs=scope.get("allowed_quality_grade_refs"),
            )

        def promessa(um_sku: str) -> dict | None:
            if explicit_target is not None:
                from shopman.shop.services.stock import with_open_day

                found = leitura(um_sku, explicit_target)
                return with_open_day({um_sku: found}, explicit_target, channel_ref=channel_ref)[um_sku]

            # O cardápio faz duas perguntas distintas: o que pode ser reservado
            # hoje e qual é a capacidade da PRIMEIRA fornada elegível. Somar o
            # horizonte inteiro produziria um teto que nenhum hold de data única
            # consegue honrar.
            from django.utils import timezone

            today = timezone.localdate()
            current = leitura(um_sku, today)
            if current is None:
                return current
            next_batch = waitlist.next_batch_availability(
                um_sku,
                channel_ref=channel_ref,
            )
            if next_batch is None:
                return current
            _target_date, future = next_batch
            return _merge_waitlist_availability(
                current,
                future,
            )

        # ⚠️ O stockman não sabe o que é bundle — ele conta quant por SKU, e
        # bundle não tem quant. Sem expandir aqui, TODO bundle lia zero: o combo
        # só não parecia quebrado porque a política `demand_ok` deixa pedir sem
        # estoque, o que mascarava o número. Pacote de pão não pode se apoiar
        # nisso: ele é limitado pelo pão que o compõe, e pão acaba todo dia.
        componentes = _componentes_do_bundle(sku)
        if not componentes:
            return promessa(sku)

        propria = promessa(sku) or {}
        possiveis: list[Decimal] = []
        prontos: list[Decimal] = []
        prontos_fisicos: list[Decimal] = []
        from django.utils import timezone

        component_target = explicit_target or timezone.localdate()
        limitado = False
        for componente in componentes:
            # Bundle não tem Quant/fornada própria para ancorar um hold futuro.
            # Até existir uma promessa multi-componente de data comum, ele falha
            # fechado para o pronto da data pedida (hoje no catálogo sem target).
            parte = leitura(componente["sku"], component_target)
            if parte is None:
                return None
            if parte.get("is_paused"):
                propria["is_paused"] = True
            if not parte.get("is_tracked"):
                # Sem ledger não é saldo zero (mesma regra de
                # ``bundle_availability_from_components``): não limita o pacote.
                continue
            limitado = True
            por_pacote = Decimal(str(componente["qty"])) or Decimal("1")
            possiveis.append(
                Decimal(str(parte.get("total_promisable", 0))) // por_pacote
            )
            prontos.append(
                Decimal(str(parte.get("available", 0))) // por_pacote
            )
            prontos_fisicos.append(
                Decimal(str(parte.get("ready_physical", 0))) // por_pacote
            )
            propria.setdefault("availability_policy", parte.get("availability_policy"))
            if parte.get("is_planned"):
                propria["is_planned"] = True
        # O pacote é tão rastreado quanto os componentes que o limitam: sem
        # nenhum, a promessa não tem teto a dar (e não inventa zero).
        propria["is_tracked"] = limitado or bool(propria.get("is_tracked"))
        propria["total_promisable"] = min(possiveis) if possiveis else Decimal("0")
        propria["available"] = min(prontos) if prontos else Decimal("0")
        propria["ready_physical"] = (
            min(prontos_fisicos) if prontos_fisicos else Decimal("0")
        )
        return propria
    except Exception as exc:
        logger.warning("availability_lookup_failed sku=%s channel=%s: %s", sku, channel_ref, exc, exc_info=True)
        return None


def availability_for_skus(
    skus: list[str],
    *,
    channel_ref: str,
    target_date: date | None = None,
) -> dict[str, dict | None]:
    if not skus:
        return {}
    if target_date is not None:
        try:
            from shopman.shop.services.availability import stock_on_dates
            from shopman.shop.services.stock import with_open_day

            readings = stock_on_dates(
                skus,
                [target_date],
                **_channel_scope_kwargs(channel_ref),
            )[target_date]
            return with_open_day(readings, target_date, channel_ref=channel_ref)
        except Exception as exc:
            logger.warning("batch_availability_failed channel=%s: %s", channel_ref, exc, exc_info=True)
            return {}
    return availability_and_today_for_skus(skus, channel_ref=channel_ref)[0]


def warm_availability_for_skus(skus: list[str], *, channel_ref: str) -> None:
    """Lê de uma vez, para o memo do request, o que vários chamadores vão pedir.

    A sacola lê as linhas dela e o trilho de sugestão lê os candidatos: dois
    conjuntos que não se cruzam, e cada leitura do Stockman tem um custo fixo
    de ~10 consultas. Quem já sabe os dois conjuntos chama isto com a união
    ANTES; depois cada chamador faz a própria pergunta, do jeito de sempre
    (:func:`availability_for_skus` com os seus SKUs, as suas datas candidatas
    da fila), e encontra tudo no memo.

    Nada é devolvido nem decidido aqui: é só leitura antecipada. Sem memo ativo
    (fora de GET, ou depois de uma escrita no request) não faz nada, para não
    pagar uma leitura que ninguém vai reaproveitar.
    """
    from shopman.shop import request_memo

    unique = list(dict.fromkeys(sku for sku in skus if sku))
    if not unique or not request_memo.stock_reads_active():
        return
    availability_and_today_for_skus(unique, channel_ref=channel_ref)


def _channel_scope_kwargs(channel_ref: str) -> dict:
    from shopman.shop.adapters import stock as stock_adapter

    scope = stock_adapter.get_channel_scope(channel_ref)
    return {
        "safety_margin": scope["safety_margin"],
        "allowed_positions": scope["allowed_positions"],
        "excluded_positions": scope.get("excluded_positions"),
        "expiry_margin_days": scope.get("expiry_margin_days", 0),
        "include_nonconforming": scope.get("sells_nonconforming", True),
        "allowed_quality_grade_refs": scope.get("allowed_quality_grade_refs"),
    }


def _same_scope_kwargs(left: dict, right: dict) -> bool:
    """Iguais em valor E em tipo: ``0`` e ``0.0`` somam diferente com ``Decimal``."""
    if left.keys() != right.keys():
        return False
    return all(
        type(left[key]) is type(right[key]) and left[key] == right[key]
        for key in left
    )


def availability_and_today_for_skus(
    skus: list[str],
    *,
    channel_ref: str,
    also_today: list[str] | tuple[str, ...] = (),
    room: Any = None,
) -> tuple[dict[str, dict | None], dict[str, dict]]:
    """Disponibilidade do cardápio (hoje + fila de espera) e o pronto de HOJE cru.

    Devolve ``(disponibilidade, hoje)``:

    - ``disponibilidade`` é o que :func:`availability_for_skus` sem data
      devolve: a leitura de hoje, com a próxima fornada da fila de espera
      mesclada quando a fila está ligada;
    - ``hoje`` é a leitura crua do Stockman para hoje, de ``skus`` e de
      ``also_today`` — o que o bundle precisa dos componentes, sem pedir ao
      Stockman uma segunda vez.

    Hoje e as datas candidatas da fila saem de UMA leitura do Stockman
    (:func:`availability_for_skus_on_dates`), em vez de uma leitura inteira
    por data. As datas candidatas continuam sendo as dos ``skus`` do
    cardápio: ``also_today`` só pega carona na leitura de hoje.

    ``room``: a sacola de quem pergunta. A disponibilidade sai como ela pode pedir; ``hoje`` segue cru.
    """
    if not skus:
        return {}, {}
    try:
        from django.utils import timezone

        from shopman.shop.services import waitlist
        from shopman.shop.services.availability import stock_on_dates

        kwargs = _channel_scope_kwargs(channel_ref)
        today = timezone.localdate()
        read_skus = list(dict.fromkeys([*skus, *(sku for sku in also_today if sku), *(room.skus if room else ())]))

        combined = _read_today_and_next_batches(
            skus,
            read_skus,
            channel_ref=channel_ref,
            today=today,
            kwargs=kwargs,
            room=room,
        )
        if combined is not None:
            current, next_batches = combined
        else:
            current = stock_on_dates(read_skus, [today], **kwargs)[today]
            next_batches = waitlist.next_batch_availability_for_skus(
                skus,
                channel_ref=channel_ref,
            )
        today_raw = {sku: current[sku] for sku in read_skus}
        if room is not None:
            current = {sku: room.reading(today_raw, sku=sku, on=today, keep=True) for sku in skus}
        if not next_batches:
            return {sku: current[sku] for sku in skus}, today_raw
        return (
            {
                sku: _merge_waitlist_availability(
                    current.get(sku),
                    next_batches.get(sku, (None, None))[1],
                )
                for sku in skus
            },
            today_raw,
        )
    except Exception as exc:
        logger.warning("batch_availability_failed channel=%s: %s", channel_ref, exc, exc_info=True)
        return {}, {}


def _read_today_and_next_batches(
    skus: list[str],
    read_skus: list[str],
    *,
    channel_ref: str,
    today: date,
    kwargs: dict,
    room: Any = None,
) -> tuple[dict[str, dict], dict[str, tuple[date, dict]]] | None:
    """Hoje e as fornadas candidatas da fila numa leitura só do Stockman.

    ``None`` manda o chamador pelo caminho de duas leituras (hoje e, à parte,
    ``waitlist.next_batch_availability_for_skus``), que é o comportamento de
    referência. Isso acontece quando a leitura única não é garantidamente a
    mesma pergunta: sem canal, com o recorte do canal diferente tipo a tipo do
    que a fila lê (ela normaliza para ``int``/``bool``), ou se a leitura das
    datas futuras falhar — a fila degrada sozinha para vazio, e o pronto de
    hoje não pode cair junto com ela.
    """
    from shopman.shop.services import waitlist
    from shopman.shop.services.availability import stock_on_dates

    if not channel_ref:
        return None
    candidates = waitlist.candidate_batch_dates(skus, channel_ref=channel_ref)
    if not candidates:
        # Fila desligada, ou nenhuma fornada no horizonte: não há o que mesclar.
        return stock_on_dates(read_skus, [today], **kwargs)[today], {}
    try:
        if not _same_scope_kwargs(waitlist.scope_kwargs(channel_ref), kwargs):
            return None
        by_date = stock_on_dates(read_skus, [today, *candidates], **kwargs)
        ahead = by_date if room is None else {
            on: {sku: room.reading(by_date[on], sku=sku, on=on) for sku in skus} for on in candidates
        }
        next_batches = waitlist.first_batch_with_planned(skus, candidates, ahead)
    except Exception:
        logger.warning("catalog_availability.single_read_failed; reading separately", exc_info=True)
        return None
    return by_date[today], next_batches


def _merge_waitlist_availability(
    current: dict | None,
    future: dict | None,
) -> dict | None:
    """Escolhe o maior teto integralmente reservável hoje ou na próxima fornada."""
    if current is None:
        return future
    if future is None:
        return current

    merged = dict(current)
    planned = Decimal(str(future.get("planned") or 0))
    current_promisable = Decimal(str(current.get("total_promisable") or 0))
    future_promisable = Decimal(str(future.get("total_promisable") or 0))
    merged["planned"] = planned
    merged["is_planned"] = bool(future.get("is_planned"))
    merged["is_tracked"] = bool(
        current.get("is_tracked") or future.get("is_tracked")
    )
    # Cada leitura já vem com a política aplicada pelo Stockman (``stock_only``
    # não conta fornada em nenhuma das duas). Cada hold carrega uma única
    # target_date: o maior destes dois tetos é reservável inteiro em uma data;
    # a soma não é (pronto que vence hoje e fornadas de dias diferentes não
    # podem sustentar o mesmo hold).
    merged["total_promisable"] = max(current_promisable, future_promisable)
    breakdown = dict(current.get("breakdown") or {})
    breakdown["planned"] = planned
    merged["breakdown"] = breakdown
    return merged


def bundle_availability_from_components(
    component_entries: list[tuple[Decimal, dict | None]],
) -> dict | None:
    """Synthesize a bundle's raw availability from its components.

    Um bundle so pode ser montado tantas vezes quanto o seu componente MAIS
    escasso permite: ``min(floor(component_promisable / qty_por_bundle))``.
    Cada entrada e ``(qty_por_bundle, component_raw_avail)``.

    Regras (espelham ``basic_availability`` no nivel do componente):
    - componente sem ledger (``None`` ou ``is_tracked=false``) ou
      ``demand_ok`` → nao limita;
    - qualquer componente pausado → bundle pausado (nao ha como montar);
    - senao, o componente que rende menos bundles vira o gargalo, e seus flags
      (``is_planned``) definem se o zero-fisico e PLANNED_OK ou UNAVAILABLE.

    Retorna um dict no mesmo shape do stockman (para ``basic_availability`` /
    ``_resolve_availability`` resolverem sem caso especial), ou ``None`` quando
    nenhum componente limita o bundle (→ confia no flag do produto → available).
    """
    binding: tuple[int, dict] | None = None
    ready_limits: list[int] = []
    physical_limits: list[int] = []
    is_planned = False
    for qty_per_bundle, raw in component_entries:
        if qty_per_bundle is None or qty_per_bundle <= 0:
            continue
        if raw is None:
            continue  # componente sem tracking de estoque: nao e gargalo
        # Pausa, ledger e política são da promessa do Stockman, não daqui.
        # O teto cru: o kit que leva meia peça se monta com 0,8 dela.
        ceiling = _stock_ceiling(raw)
        if raw.get("is_paused", False):
            return {
                "is_paused": True,
                "is_tracked": True,
                "total_promisable": Decimal("0"),
                "available": Decimal("0"),
                "ready_physical": Decimal("0"),
            }
        if ceiling is None:
            continue  # sem ledger ou ``demand_ok``: sem teto, nao e gargalo
        is_planned = is_planned or bool(raw.get("is_planned", False))
        bundles = int(ceiling // qty_per_bundle)
        ready_limits.append(
            int(Decimal(str(raw.get("available") or 0)) // qty_per_bundle)
        )
        physical_limits.append(
            int(Decimal(str(raw.get("ready_physical") or 0)) // qty_per_bundle)
        )
        if binding is None or bundles < binding[0]:
            binding = (bundles, raw)

    if binding is None:
        return None
    bundles, raw = binding
    return {
        "total_promisable": Decimal(bundles),
        "availability_policy": "planned_ok",
        "is_planned": is_planned,
        "is_paused": False,
        # Só chega aqui com um componente de ledger limitando o pacote.
        "is_tracked": True,
        "available": Decimal(min(ready_limits)) if ready_limits else Decimal("0"),
        "ready_physical": (
            Decimal(min(physical_limits)) if physical_limits else Decimal("0")
        ),
    }


def bundle_components_for_skus(bundle_skus: list[str]) -> dict[str, list[dict]]:
    """Componentes de cada pacote, numa consulta; produto simples e falha de leitura viram lista vazia."""
    from shopman.offerman.models import ProductComponent

    expanded: dict[str, list[dict]] = {sku: [] for sku in bundle_skus}
    try:
        for row in ProductComponent.objects.filter(parent__sku__in=expanded).select_related("parent", "component"):
            expanded[row.parent.sku].append(
                {"sku": row.component.sku, "name": row.component.name, "qty": row.qty}
            )
    except Exception:
        logger.warning("bundle_expand_failed skus=%s", bundle_skus, exc_info=True)
    return expanded


def bundle_component_skus(expanded: dict[str, list[dict]]) -> list[str]:
    """SKUs de componente de um ``bundle_components_for_skus``, ordenados e sem repetição."""
    return sorted(
        {
            str(c.get("sku") or "")
            for components in expanded.values()
            for c in components
            if c.get("sku")
        }
    )


def bundle_availability_for_skus(
    bundle_skus: list[str],
    *,
    channel_ref: str,
    expanded: dict[str, list[dict]] | None = None,
    today_availability: dict[str, dict] | None = None,
    target_date: date | None = None,
) -> dict[str, dict | None]:
    """Availability for bundle SKUs, derived from their components' stock.

    Um bundle nao tem quant proprio — sem isto o card resolveria para AVAILABLE
    (``raw_avail is None`` → "confia no flag"), mostrando "Disponivel" mesmo com
    um componente esgotado. Expande cada bundle, faz batch da disponibilidade dos
    componentes e sintetiza o raw via ``bundle_availability_from_components``.

    ``expanded`` (de :func:`bundle_components_for_skus`) e ``today_availability``
    (o pronto de hoje cru, de :func:`availability_and_today_for_skus`) deixam o
    cardápio reaproveitar o que já leu: componente que já está em
    ``today_availability`` não é lido de novo, e só o que falta vai ao Stockman.

    ``target_date`` é o dia que a cliente escolheu no cardápio (OC-33 B1): os
    componentes são lidos naquele dia, com a margem de validade dele. Sem ele, hoje.
    ``today_availability`` é, então, a leitura já feita DAQUELE dia.
    """
    if not bundle_skus:
        return {}
    if expanded is None:
        expanded = bundle_components_for_skus(bundle_skus)
    component_skus = bundle_component_skus(expanded)

    from django.utils import timezone

    known = today_availability or {}
    comp_avail: dict[str, dict | None] = {sku: known[sku] for sku in component_skus if sku in known}
    missing = [sku for sku in component_skus if sku not in known]
    if missing:
        comp_avail.update(
            availability_for_skus(
                missing,
                channel_ref=channel_ref,
                target_date=target_date or timezone.localdate(),
            )
        )

    result: dict[str, dict | None] = {}
    for sku, components in expanded.items():
        if not components:
            result[sku] = None
            continue
        entries = [
            (Decimal(str(c.get("qty") or 0)), comp_avail.get(str(c.get("sku") or "")))
            for c in components
        ]
        result[sku] = bundle_availability_from_components(entries)
    return result


def orderable_for_skus(
    skus: list[str], *, channel_ref: str, session_key: str = "", target_date: date | None = None,
    bundle_skus: list[str] | tuple[str, ...] = (),
) -> dict[str, dict | None]:
    """O que ESTA sacola pode pedir de cada SKU: o total que a linha pode TER, não o que falta somar.

    A disponibilidade do canal com o que a sacola já reservou voltando para ela
    (``services.session_room``). ``bundle_skus``: quais destes são pacotes, que valem o
    componente mais escasso. Com ``target_date``, é a leitura DAQUELE dia e só dele; sem
    ela, é hoje (com a fila), e o que a sacola já segura para outro dia segue dela.
    """
    from django.utils import timezone

    from shopman.shop.services.session_room import session_room

    room = session_room(session_key, channel_ref=channel_ref) if session_key else None
    components = bundle_components_for_skus(list(bundle_skus)) if bundle_skus else {}
    parts = bundle_component_skus(components)
    day = target_date or timezone.localdate()
    if target_date is not None:
        raw = availability_for_skus(
            list(dict.fromkeys([*skus, *parts, *(room.skus if room else ())])), channel_ref=channel_ref, target_date=target_date,
        )
        # Dia sem plano: a conta já ignora sacolas (a desta também), não há o que devolver.
        opened = {sku for sku, info in raw.items() if (info or {}).get("without_plan")}
        found = {
            sku: room.reading(raw, sku=sku, on=day) if room and sku not in opened else raw.get(sku) for sku in skus
        }
    else:
        opened = set()
        found, raw = availability_and_today_for_skus(skus, channel_ref=channel_ref, also_today=parts, room=room)
    for sku, parts_of in components.items():
        if (found.get(sku) or {}).get("is_paused"):
            continue  # o próprio pacote está pausado: nenhum componente o reabre
        known = {
            part: room.reading(raw, sku=part, on=day, line=sku, keep=target_date is None)
            if room and part not in opened else raw.get(part)
            for part in bundle_component_skus({sku: parts_of})
        }
        found.update(bundle_availability_for_skus(
            [sku], channel_ref=channel_ref, expanded={sku: parts_of}, target_date=target_date,
            today_availability={part: info for part, info in known.items() if info is not None},
        ))
    return found


def planned_supply_for_skus(skus: list[str], *, horizon_days: int = 2) -> dict[str, int]:
    """Suprimento planejado (fornadas futuras) por SKU até ``horizon_days`` dias.

    Produção planejada vira **quant com ``target_date`` futura** (o que ``craft.plan``
    materializa). Isto é uma consulta SEPARADA da disponibilidade-agora: aqui só o que
    está a caminho pela produção — sem contaminar ``sold_out`` com o que ainda não chegou.
    Batch, silencioso sem Stockman.
    """
    if not skus:
        return {}
    try:
        from datetime import timedelta

        from django.db.models import Sum
        from django.utils import timezone
        from shopman.stockman.models import Quant

        today = timezone.localdate()
        rows = (
            Quant.objects.filter(
                sku__in=skus,
                target_date__gt=today,
                target_date__lte=today + timedelta(days=max(horizon_days, 1)),
                _quantity__gt=0,
            )
            .values("sku")
            .annotate(total=Sum("_quantity"))
        )
        return {r["sku"]: int(r["total"] or 0) for r in rows}
    except Exception as exc:
        logger.warning("planned_supply_failed: %s", exc, exc_info=True)
        return {}


def _stock_ceiling(raw_avail: dict) -> Decimal | None:
    """O teto que a promessa do Stockman dá a esta leitura; ``None`` é sem teto."""
    from shopman.stockman.services.availability import decision_from_availability

    return decision_from_availability(
        str(raw_avail.get("sku") or ""), Decimal("1"), raw_avail
    ).orderable_ceiling


def promised_ceiling(raw_avail: dict) -> tuple[bool, Decimal | None]:
    """A promessa do Stockman sobre uma leitura já feita: dá para pedir algo, e até quanto.

    Quem pergunta "pode pedir?" sem uma quantidade (selo, botão, falta na
    prateleira, anúncio) lê o teto da própria ``decision_from_availability``:
    ``None`` é sem teto (sem ledger, ``demand_ok``), ``0`` é fechado (pausado, sem
    oferta, ou menos de 1 do que se vende por unidade). A regra (política, pausa,
    ledger) não é refeita aqui.
    """
    from shopman.shop.services.weighed_sale import covers_a_sale

    ceiling = _stock_ceiling(raw_avail)
    if ceiling is None or covers_a_sale(str(raw_avail.get("sku") or ""), ceiling):
        return True, ceiling
    return False, Decimal("0")


def running_low_thresholds(skus) -> dict[str, int]:
    """O limiar de "Últimas unidades" de cada SKU, em unidades (a régua única, #3376).

    A % do SKU sobre a referência do dia do SKU (``running_low.day_thresholds``).
    O que se compara com ele é o teto do canal; ``0`` = nunca avisa.
    """
    from shopman.shop.services.running_low import day_thresholds

    return day_thresholds(skus)


def basic_availability(
    raw_avail: dict | None,
    *,
    is_sellable: bool,
    low_stock_threshold: int | Decimal,
) -> BasicAvailability:
    """Estado público do SKU no canal; ``low_stock_threshold`` é o limiar do SKU (0 = nunca "Últimas")."""
    if not is_sellable:
        return BasicAvailability("unavailable", 0, False)
    if raw_avail is None:
        return BasicAvailability("available", None, True)

    from shopman.shop.services.weighed_sale import covers_a_sale

    can_order, ceiling = promised_ceiling(raw_avail)
    if not can_order:
        return BasicAvailability("unavailable", 0, False)
    if ceiling is None:
        return BasicAvailability("available", None, True)

    available_qty = int(ceiling)
    ready_available = Decimal(
        str(raw_avail.get("available", raw_avail.get("ready_physical")) or 0)
    )
    if raw_avail.get("is_planned", False) and not covers_a_sale(str(raw_avail.get("sku") or ""), ready_available):
        # Selo, não decisão: a promessa já abriu (teto > 0, limitado pela
        # quantidade planejada). Sem pronto na prateleira, o que se promete é a
        # fornada futura, e a apresentação diz isso.
        return BasicAvailability("planned_ok", available_qty, True)

    if ceiling <= low_stock_threshold:
        return BasicAvailability("low_stock", available_qty, True)

    return BasicAvailability("available", available_qty, True)


def storefront_availability(raw_avail: dict | None, *, is_sellable: bool) -> dict | None:
    if raw_avail is None:
        return None

    is_paused = raw_avail.get("is_paused", False) or not is_sellable
    policy = raw_avail.get("availability_policy", "planned_ok")
    total_promisable = raw_avail.get("total_promisable", Decimal("0"))
    can_order = promised_ceiling(raw_avail)[0] and not is_paused
    had_stock = can_order or raw_avail.get("is_planned", False) or total_promisable > 0
    if can_order:
        state = "available"
    elif had_stock and not is_paused:
        state = "sold_out"
    else:
        state = "unavailable"
    return {
        "available_qty": total_promisable,
        "can_order": can_order,
        "is_paused": is_paused,
        "had_stock": had_stock,
        "state": state,
        "availability_policy": policy,
    }


def promisable_int(raw_avail: dict | None) -> int | None:
    if raw_avail is None:
        return None
    total = raw_avail.get("total_promisable")
    if total is None:
        return None
    try:
        return int(Decimal(str(total)))
    except (ValueError, ArithmeticError):  # silêncio-deliberado: total ilegível vale como ausente, sem teto
        return None


def orderable_ceiling(raw_avail: dict | None, *, can_add: bool) -> int | None:
    """Teto do stepper: quantas unidades ainda cabem, ou ``None`` (sem teto).

    ``None`` é "sem teto conhecido", e é a resposta certa para ``demand_ok`` (a
    promessa não é prateleira) e para pausado (a porta já fechou por outro eixo).
    Uma fornada planejada tem teto conhecido e deve expô-lo: é justamente quantas
    unidades ainda cabem na fila.

    Projetar ``0`` num item que PODE ser adicionado é o pior dos dois mundos: o
    "+" morre no primeiro toque com "Só temos 0 disponíveis" enquanto o selo ao
    lado promete a fornada. É a mesma armadilha que a sacola já corrigiu em
    ``cart._line_availability`` (WP-P2E F1); aqui ela sobrevivia no card e na
    PDP, que ainda liam ``total_promisable`` cru.
    """
    if raw_avail is None or raw_avail.get("is_paused", False):
        return None
    _can_order, ceiling = promised_ceiling(raw_avail)
    return None if ceiling is None else int(ceiling)


def product_tags(product) -> tuple[str, ...]:
    # Sorted for a deterministic order: tags are a search-only index (never a
    # price or badge), and taggit's default ``.all()`` order is the through-table
    # PK — which flips depending on whether ``keywords`` was prefetched and on the
    # order tags were first created. Sorting pins the output regardless.
    names = getattr(product, _TAG_NAMES_ATTR, None)
    if names is not None:
        return names
    try:
        return tuple(sorted(tag.name for tag in product.keywords.all()))
    except Exception:
        logger.warning("catalog_context.product_tags_failed", exc_info=True)
        return ()


def nutrition_facts(product):
    from shopman.offerman.nutrition import NutritionFacts

    return NutritionFacts.from_dict(product.nutrition_facts or {})


def nutrient_label(field_name: str) -> str:
    from shopman.offerman.nutrition import NUTRIENT_LABELS_PT

    return NUTRIENT_LABELS_PT[field_name]


def visible_listing_items(listing_ref: str):
    from shopman.offerman.models import ListingItem

    return (
        ListingItem.objects.filter(
            listing__ref=listing_ref,
            listing__is_active=True,
        )
        .select_related("listing", "product")
        .prefetch_related("product__keywords", "product__collection_items__collection")
        .order_by("product__sku", "min_qty")
    )


def listing_validity_q(prefix: str = "listing_items__listing__") -> models.Q:
    from django.utils import timezone

    today = timezone.localdate()
    return (
        models.Q(**{f"{prefix}valid_from__isnull": True}) | models.Q(**{f"{prefix}valid_from__lte": today})
    ) & (
        models.Q(**{f"{prefix}valid_until__isnull": True}) | models.Q(**{f"{prefix}valid_until__gte": today})
    )


def label_attributes_by_sku(products, *, with_recipe: bool = False) -> dict[str, dict]:
    """Rotulagem de compra remota por SKU: alérgenos (e o quanto a lista responde), dieta e porção.

    Existe aqui, e não no service, porque **presentation lê projection, nunca
    service** (é o contrato que `test_import_boundaries` guarda). O registro de
    atributos é escrita e política; o que a vitrine precisa é o lado de leitura.

    As chaves do retorno seguem em inglês — convenção da casa para contrato de
    projection. O ``ref`` do atributo é dado do tenant, em português.

    ``allergens_status`` é o quanto a lista responde por si (#5851). ``informed``: alguém conferiu, e a lista vazia
    quer dizer "nenhum". ``partial``: gravada e não revisada, vale o que diz e nada além. ``unknown``: nunca
    informada; a lista vazia que ninguém revisou também não diz nada.

    ``allergens_may_contain`` é o contato na produção, fora o que a lista já diz que contém.

    ``ingredients`` é o texto do produto; com ``with_recipe``, também o nome dos insumos da ficha (o texto do sanduíche
    diz "pão", e é a ficha que diz de que farinha). Pede três consultas, por isso só quem pergunta por um alérgeno.
    """
    from shopman.shop.services import attributes, dietary_from_recipe

    recipe = dietary_from_recipe.recipe_ingredients([p.sku for p in products]) if with_recipe else {}

    allergens = attributes.get_many(products, "alergenos")

    def allergens_status(product) -> str:
        if product.sku not in allergens:
            return "unknown"
        if attributes.is_reviewed(product, "alergenos"):
            return "informed"
        return "partial" if allergens[product.sku] else "unknown"

    dietary = attributes.get_many(products, "dieta")
    serves = attributes.get_many(products, "porcoes")

    return {
        p.sku: {
            "allergens": tuple(str(a) for a in (allergens.get(p.sku) or []) if a),
            "allergens_status": allergens_status(p),
            "allergens_may_contain": attributes.may_contain(p, allergens.get(p.sku)),
            "dietary_info": tuple(str(d) for d in (dietary.get(p.sku) or []) if d),
            "ingredients": ", ".join(filter(None, (p.ingredients_text, *recipe.get(p.sku, ())))),
            "serves": str(serves.get(p.sku) or "") or None,
        }
        for p in products
    }


def recipe_diets(skus) -> dict[str, str]:
    """A dieta que a ficha de cada produto prova; ausente = não prova (ver ``dietary_from_recipe.recipe_diets``)."""
    from shopman.shop.services import dietary_from_recipe

    return dietary_from_recipe.recipe_diets(skus)


def label_attributes(product) -> dict:
    """A rotulagem de UM produto — a forma singular de :func:`label_attributes_by_sku`."""
    return label_attributes_by_sku([product])[product.sku]


def is_beverage(product) -> bool:
    """O produto é bebida (atributo ``natureza``)? Lado de leitura para a vitrine.

    Bebida não tem peça: o peso que a ficha deriva serve à nutrição e ao
    substituto, não ao rótulo de quem pede um café (beta 05/11).
    """
    from shopman.shop.services import attributes

    if attributes.definition("natureza") is None:
        return False
    return attributes.get(product, "natureza") == "bebida"
