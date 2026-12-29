"""
Internal catalog adapter — delegates to Offerman (Core).

Core: CatalogService (bundle expansion), Product, Listing, ListingItem, CollectionItem.
Preço não passa por aqui: lista e faixa são ``CatalogService.unit_prices``.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def expand_bundle(sku: str, qty) -> list[dict]:
    """Expande bundle em componentes. Retorna [{"sku": str, "qty": Decimal}]."""
    from shopman.offerman.service import CatalogService

    return CatalogService.expand(sku, qty)


def get_listing_item(sku: str, listing_ref: str) -> dict | None:
    """Retorna os flags canônicos do vínculo sku <-> listing, ou None se não houver vínculo estrutural."""
    from shopman.offerman.models import ListingItem

    try:
        item = ListingItem.objects.get(
            listing__ref=listing_ref,
            listing__is_active=True,
            product__sku=sku,
        )
    except ListingItem.DoesNotExist:  # silêncio-deliberado: fora da vitrine é sem item (None)
        return None
    except ListingItem.MultipleObjectsReturned:
        item = (
            ListingItem.objects.filter(
                listing__ref=listing_ref,
                listing__is_active=True,
                product__sku=sku,
            ).first()
        )
        if not item:
            return None

    return {
        "price_q": item.price_q,
        "min_qty": item.min_qty,
        "is_published": item.is_published,
        "is_sellable": item.is_sellable,
    }


def listing_exists(listing_ref: str) -> bool:
    """Verifica se um Listing ativo existe para o listing_ref."""
    from shopman.offerman.models import Listing

    return Listing.objects.filter(ref=listing_ref, is_active=True).exists()


def bulk_sku_to_collection_id(skus: list[str]) -> dict[str, int]:
    """Mapa sku → collection_id (primary) para múltiplos SKUs, numa consulta só.

    Lia ``ci.product.sku`` de cada linha sem trazer o produto junto: uma ida ao
    banco por SKU. A projeção do PDV pergunta pelo catálogo inteiro (o "vai à
    cozinha" de cada produto) e pagava ~120 consultas a cada leitura.
    """
    from shopman.offerman.models import CollectionItem

    return dict(
        CollectionItem.objects.filter(product__sku__in=skus, is_primary=True)
        .values_list("product__sku", "collection_id")
    )


def find_substitutes(sku: str, limit: int = 8) -> list:
    """Busca substitutos para o SKU via Offerman."""
    from shopman.offerman import find_substitutes as _find_substitutes

    return _find_substitutes(sku, limit=limit)


def bulk_bundle_skus(skus: list[str]) -> set[str]:
    """Os SKUs da lista que são bundle (têm componente), numa consulta só.

    É o mesmo critério de ``CatalogService.expand``: bundle é o produto que tem
    ``ProductComponent``. SKU inexistente não é bundle.
    """
    from shopman.offerman.models import ProductComponent

    if not skus:
        return set()
    return set(
        ProductComponent.objects.filter(parent__sku__in=skus)
        .values_list("parent__sku", flat=True)
        .distinct()
    )


def off_sale_skus(skus, channel_ref: str | None) -> set[str]:
    """Quais destes itens a casa não vende agora neste canal, numa consulta só.

    O item pausado ou fora do ar no cadastro, pausado na vitrine ou ausente dela, e o pacote que leva um item
    pausado (no cadastro ou na vitrine), até a profundidade de pacote que o catálogo aceita (``BUNDLE_MAX_DEPTH``).
    O que vai dentro do pacote pode não estar na vitrine.
    A troca de dia da sacola, o que ela desconta em outro dia e o cardápio perguntam todos aqui.
    """
    from django.db.models import Exists, OuterRef, Q, Subquery
    from shopman.offerman.conf import offerman_settings
    from shopman.offerman.models import Listing, ListingItem, Product, ProductComponent

    window = Listing.objects.filter(ref=channel_ref, is_active=True)

    def on_sale_here(product: str) -> Subquery:
        return Subquery(ListingItem.objects.filter(listing__in=window, product=OuterRef(product)).values("is_sellable")[:1])

    def paused_part(bundle: str, depth: int) -> Exists:
        parts = ProductComponent.objects.filter(parent=OuterRef(bundle)).annotate(here=on_sale_here("component"))
        paused = ~Q(component__is_active=True, component__is_published=True, component__is_sellable=True) | Q(here=False)
        return Exists(parts.filter(paused | paused_part("component", depth - 1) if depth > 1 else paused))

    items = Product.objects.filter(sku__in=skus).annotate(
        window=Exists(window), here=on_sale_here("pk"), paused_part=paused_part("pk", offerman_settings.BUNDLE_MAX_DEPTH),
    )
    refused = ~Q(is_active=True, is_published=True, is_sellable=True) | Q(paused_part=True)
    refused |= Q(window=True) & (Q(here=False) | Q(here__isnull=True))
    return set(items.filter(refused).values_list("sku", flat=True))


def bulk_listing_items(skus: list[str], listing_ref: str) -> dict[str, dict]:
    """``get_listing_item`` para vários SKUs numa consulta só.

    Mesmo filtro e mesma forma de ``get_listing_item``; SKU sem vínculo fica de
    fora do mapa. Com mais de um vínculo (faixas de quantidade) vale o primeiro
    na ordem do modelo, como o ``.first()`` de lá.
    """
    from shopman.offerman.models import ListingItem

    result: dict[str, dict] = {}
    if not skus:
        return result
    for item in ListingItem.objects.filter(
        listing__ref=listing_ref,
        listing__is_active=True,
        product__sku__in=skus,
    ).select_related("product"):
        result.setdefault(item.product.sku, {
            "price_q": item.price_q,
            "min_qty": item.min_qty,
            "is_published": item.is_published,
            "is_sellable": item.is_sellable,
        })
    return result
