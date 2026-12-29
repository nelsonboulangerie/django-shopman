"""
Internal catalog adapter — delegates to Offerman (Core).

Core: CatalogService (bundle expansion), Product, Listing, ListingItem, CollectionItem.
Preço não passa por aqui: lista e faixa são ``CatalogService.unit_prices``.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def expand_bundle(sku: str, qty) -> list[dict]:
    """O que ``qty`` do pacote consome: [{"sku", "name", "qty"}] até o item do fundo, somado entre os ramos.

    O Core diz se é pacote e abre o primeiro nível; daí para baixo é :func:`open_bundles`. Um círculo na
    composição levanta ``CIRCULAR_COMPONENT``: não há o que reservar.
    """
    from shopman.offerman.exceptions import CatalogError
    from shopman.offerman.service import CatalogService

    parts = CatalogService.expand(sku, 1)
    contents = _content(sku, {sku: parts, **_parts_below([part["sku"] for part in parts])}, {})
    if contents is None:
        raise CatalogError("CIRCULAR_COMPONENT", sku=sku)
    return [{**item, "qty": round(item["qty"] * qty, 3)} for item in contents]


def open_bundles(skus) -> dict[str, list[dict]]:
    """O que UMA unidade de cada pacote consome, como em ``expand_bundle``; produto simples e círculo vêm vazios."""
    parts, opened = _parts_below(skus), {}
    return {sku: _content(sku, parts, opened) or [] for sku in skus}


def _parts_below(skus) -> dict[str, list[dict]]:
    """O primeiro nível de cada item e de cada pacote dentro dele: uma consulta por nível."""
    from django.db.models import Exists, OuterRef
    from shopman.offerman.models import ProductComponent

    links, parts, level = ProductComponent.objects, {}, set(skus)
    while level := level - parts.keys():
        parts |= {sku: [] for sku in level}
        deep = Exists(links.filter(parent=OuterRef("component")))
        found = links.filter(parent__sku__in=level).annotate(deep=deep).order_by("pk")
        level = set()
        for parent, sku, name, qty, is_bundle in found.values_list("parent__sku", "component__sku", "component__name", "qty", "deep"):
            parts[parent].append({"sku": sku, "name": name, "qty": qty})
            level |= {sku} if is_bundle else set()
    return parts


def _content(sku: str, parts: dict, opened: dict) -> list[dict] | None:
    """Os itens do fundo de um ``sku``, multiplicados por nível e somados; ``None`` quando ele chega a um círculo."""
    if sku not in opened:
        opened[sku] = None  # ainda abrindo: quem volta a ele daqui fechou um círculo
        total: dict[str, dict] = {}
        for part in parts.get(sku, ()):
            if (inside := _content(part["sku"], parts, opened)) is None:
                return None
            for item in inside or [{**part, "qty": 1}]:
                total.setdefault(item["sku"], {**item, "qty": 0})["qty"] += item["qty"] * part["qty"]
        opened[sku] = list(total.values())
    return opened[sku]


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


def off_sale_skus(skus, channel_ref: str | None) -> dict[str, str]:
    """O que destes a casa não vende agora neste canal, e por quê (``paused`` ou ``not_in_listing``): a leitura única.

    O item pausado ou fora do ar no cadastro, pausado na vitrine ou ausente dela, e o pacote com um item pausado
    dentro, em qualquer nível (o que vai dentro pode não estar na vitrine). É uma consulta; pacote dentro de pacote
    pede mais uma por nível, até não aparecer pacote novo, e por isso um círculo também termina. Pacote em círculo
    conta como pausado, e a equipe é avisada: não há o que montar nem o que reservar.
    """
    from django.db.models import Exists, OuterRef, Q, Subquery
    from shopman.offerman.models import Listing, ListingItem, Product, ProductComponent

    window = Listing.objects.filter(ref=channel_ref, is_active=True)
    links = ProductComponent.objects
    with_bundle = Q(component__in=links.values("parent"))

    def on_sale_here(product: str) -> Subquery:
        return Subquery(ListingItem.objects.filter(listing__in=window, product=OuterRef(product)).values("is_sellable")[:1])

    def inside(bundle: str) -> dict[str, Exists]:
        parts = links.filter(parent=OuterRef(bundle)).annotate(here=on_sale_here("component"))
        paused = ~Q(component__is_active=True, component__is_published=True, component__is_sellable=True) | Q(here=False)
        return {"shut": Exists(parts.filter(paused)), "deep": Exists(parts.filter(with_bundle))}

    off = ~Q(is_active=True, is_published=True, is_sellable=True) | Q(window=True, here=False)
    absent = Q(window=True, here__isnull=True)
    items = Product.objects.filter(sku__in=skus).annotate(window=Exists(window), here=on_sale_here("pk"), **inside("pk"))
    items = list(items.annotate(off=off, absent=absent).values_list("pk", "sku", "off", "absent", "shut", "deep"))
    shut = {pk for pk, *_, is_shut, _ in items if is_shut}
    level, seen, below = {pk for pk, *_, deep in items if deep}, set(), []
    while level := level - seen:
        seen |= level
        found = links.filter(with_bundle, parent__in=level).annotate(**inside("component"))
        below += (found := list(found.values_list("parent", "component", "shut", "deep")))
        shut |= {bundle for _, bundle, is_shut, _ in found if is_shut}
        level = {bundle for _, bundle, _, deep in found if deep}
    looped = {parent for parent, *_ in below}  # sai quem não leva pacote que leva pacote; sobra quem chega ao círculo
    while ended := looped - {parent for parent, bundle, *_ in below if bundle in looped}:
        looped -= ended
    if looped:
        _warn_circle(looped)
    shut |= looped
    while higher := {parent for parent, bundle, *_ in below if bundle in shut} - shut:
        shut |= higher
    return {
        sku: "paused" if is_off or pk in shut else "not_in_listing"
        for pk, sku, is_off, is_absent, *_ in items if is_off or is_absent or pk in shut
    }


def _warn_circle(bundle_pks) -> None:
    """Um aviso por dia à equipe, com os pacotes: o cadastro recusa o círculo, então ele entrou por fora."""
    from shopman.offerman.models import Product

    from shopman.shop.services.observability import create_operator_alert

    names = ", ".join(Product.objects.filter(pk__in=bundle_pks).order_by("name").values_list("name", flat=True))
    create_operator_alert(
        type="catalog_bundle_circle", severity="error", dedupe_key="catalog-bundle-circle", debounce_minutes=24 * 60,
        message=f"Pacote que leva a si mesmo na composição: {names}. Ele está fora de venda. Corrija a composição no Catálogo.",
    )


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
