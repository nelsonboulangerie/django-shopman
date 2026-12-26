"""Os dois cadastros de um SKU: o de compra e o de venda.

Um SKU é uma coisa só. Ele pode ter:

- **cadastro de compra** (``buyman.Material``) — é o que o torna *comprável*:
  fornecedor, custo, conversão, mínimo, pedido de compra;
- **cadastro de venda** (``offerman.Product``) — é o que o torna *vendável*,
  e vender é decisão estratégica explícita, nunca inferida.

A coisa comprada que também se vende (o pote de geleia, o queijo, o chá em
lata) tem os dois, com o mesmo SKU e a mesma unidade, e por isso o mesmo
estoque (ver ``shopman/shop/services/sku_namespace.py``).

Cores não se importam (ADR-001): criar um cadastro a partir do outro é
composição, e mora no orquestrador.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.core.exceptions import ValidationError
from shopman.utils.units import normalize


def purchase_unit_for(unit: str | None) -> str:
    """A unidade do cadastro de compra para a unidade de venda ``unit``.

    O cadastro de compra fala só a tabela fechada de ``Material.Unit``; unidade
    fora dela (``dz``, texto livre) é recusada em vez de adivinhada.
    """
    from shopman.buyman.models import Material

    canonical = normalize(unit)
    if canonical not in Material.Unit.values:
        known = ", ".join(Material.Unit.values)
        raise ValidationError({
            "unit": (
                f"A unidade '{unit}' não serve para o cadastro de compra ({known}). "
                "Acerte a unidade do produto antes de torná-lo comprável."
            )
        })
    return canonical


def is_produced_here(sku: str) -> bool:
    """Existe ficha ATIVA que produz este SKU?"""
    from shopman.craftsman.models import Recipe

    return Recipe.objects.filter(output_sku__iexact=sku, is_active=True).exists()


def refuse_buying_what_the_house_makes(sku: str) -> None:
    """O que a casa faz não se compra: a mesma peça pelas duas portas dobraria o estoque.

    As portas em que gente cria, religa ou renomeia um cadastro de compra perguntam aqui,
    e o recebimento também. A frase é uma só, com o motivo e a saída.
    """
    if is_produced_here(sku):
        raise ValidationError({"sku": "A casa faz este item. Registre a produção dele, não a compra."})


def _invoice_links(metadata: dict, sku: str) -> list[tuple[dict, str]]:
    """As ligações de nota que citam o SKU no cadastro de um fornecedor: (mapa, código do item)."""
    from shopman.shop.adapters.purchase_invoice_nfe import INVOICE_PRODUCT_MAP_KEYS, _mapping_material_sku

    scopes = [scope for scope in (metadata.get("purchase"), metadata) if isinstance(scope, dict)]
    maps = [scope[key] for scope in scopes for key in INVOICE_PRODUCT_MAP_KEYS if isinstance(scope.get(key), dict)]
    return [(links, code) for links in maps for code, link in links.items() if _mapping_material_sku(link) == sku]


def invoice_links_of(sku: str) -> list[str]:
    """Os itens de nota já ligados a este SKU, ditos como a pessoa lê: "COP5LT de embramex-food"."""
    from shopman.buyman.models import Supplier

    return [
        f"{code} de {supplier.ref}"
        for supplier in Supplier.objects.order_by("ref")
        for _links, code in _invoice_links(supplier.metadata or {}, sku)
    ]


def carry_purchase_links(old_sku: str, new_sku: str) -> int:
    """O que cita o SKU dentro de JSON e o ``RefBulk.cascade_rename`` não alcança segue o código novo.

    São a ligação da nota (``Supplier.metadata``) e o "Quando aberto, vira" (``Material.metadata.opens_into``).
    Quem renomeia SKU chama dentro da mesma transação. Devolve quantas ligações mudaram.
    """
    from shopman.buyman.models import Material, Supplier

    changed = 0
    for supplier in Supplier.objects.select_for_update().exclude(metadata={}):
        links = _invoice_links(supplier.metadata, old_sku)
        for mapping, code in links:
            link = mapping[code]
            mapping[code] = {**link, "materialSku": new_sku} if isinstance(link, dict) else new_sku
        if links:
            supplier.save(update_fields=["metadata", "updated_at"])
            changed += len(links)
    for package in Material.objects.select_for_update().filter(metadata__opens_into__sku=old_sku):
        package.metadata["opens_into"]["sku"] = new_sku
        package.save(update_fields=["metadata", "updated_at"])
        changed += 1
    return changed


def ensure_purchase_record(product, *, refuse_if_produced: bool = True):
    """Garante o cadastro de compra do SKU de ``product``. Devolve ``(material, mudou)``.

    Cria o ``Material`` com o mesmo SKU, nome, unidade e validade do produto,
    ou reativa o que existia inativo. O que já existe ativo não é tocado: o
    cadastro de compra tem dono próprio (nome da nota, validade do fornecedor).

    Com ``refuse_if_produced`` (padrão), recusa o SKU que tem ficha ativa: o
    estoque dele entra pela Produção, e a mesma peça pelas duas portas
    dobraria o estoque sem ninguém perceber.
    """
    from shopman.buyman.models import Material

    if refuse_if_produced:
        refuse_buying_what_the_house_makes(product.sku)

    material = Material.objects.filter(sku=product.sku).first()
    if material is None:
        material = Material(
            sku=product.sku,
            name=product.name,
            unit=purchase_unit_for(product.unit),
            shelf_life_days=product.shelf_life_days,
        )
        material.full_clean()
        material.save()
        return material, True
    if not material.is_active:
        material.is_active = True
        material.save(update_fields=["is_active", "updated_at"])
        return material, True
    return material, False


def stop_buying(sku: str):
    """Desliga a compra: o cadastro de compra fica inativo, não some.

    Custo, conversão e histórico de recebimento continuam lá; religar é
    ``ensure_purchase_record`` de novo.
    """
    from shopman.buyman.models import Material

    material = Material.objects.filter(sku=sku).first()
    if material is None or not material.is_active:
        return material
    material.is_active = False
    material.save(update_fields=["is_active", "updated_at"])
    return material


# ── Os papéis do SKU (selos derivados) ─────────────────────────────────────


@dataclass(frozen=True)
class SkuRoles:
    """O que um SKU é, derivado do que existe — nunca guardado à parte.

    - ``purchasable`` (Comprável): tem cadastro de compra ativo;
    - ``sellable`` (Vendável): tem cadastro de venda com a venda ligada;
    - ``produced`` (Produzido): tem ficha ativa que o produz;
    - ``used_in_recipe`` (Usado em receita): alguma ficha ativa o consome.
    """

    purchasable: bool = False
    sellable: bool = False
    produced: bool = False
    used_in_recipe: bool = False


def sku_roles_map(skus) -> dict[str, SkuRoles]:
    """Papéis de vários SKUs em quatro consultas, para listas."""
    from shopman.buyman.models import Material
    from shopman.craftsman.models import Recipe, RecipeItem
    from shopman.offerman.models import Product

    skus = [sku for sku in dict.fromkeys(skus) if sku]
    if not skus:
        return {}
    purchasable = set(Material.objects.filter(sku__in=skus, is_active=True).values_list("sku", flat=True))
    sellable = set(Product.objects.filter(sku__in=skus, is_sellable=True).values_list("sku", flat=True))
    produced = set(Recipe.objects.filter(output_sku__in=skus, is_active=True).values_list("output_sku", flat=True))
    used = set(
        RecipeItem.objects.filter(input_sku__in=skus, recipe__is_active=True).values_list("input_sku", flat=True)
    )
    return {
        sku: SkuRoles(
            purchasable=sku in purchasable,
            sellable=sku in sellable,
            produced=sku in produced,
            used_in_recipe=sku in used,
        )
        for sku in skus
    }


def sku_roles(sku: str) -> SkuRoles:
    return sku_roles_map([sku]).get(sku, SkuRoles())


# ── Onde a coisa vendida aparece ───────────────────────────────────────────

#: A listagem do balcão: todo vendável entra aqui.
POS_LISTING = "pdv"


def remote_listing_refs() -> tuple[str, ...]:
    """Canais onde o cliente compra de longe — só com foto (regra do #1056)."""
    from django.conf import settings

    return (settings.SHOPMAN_STOREFRONT_CHANNEL_REF, "whatsapp", "ifood")


def sells_remotely(product) -> bool:
    """O cliente pode comprar isto de longe? Só com foto, e nunca por peso.

    Sem foto ele não decide; por peso, o preço final só existe na balança do
    balcão — cobrar "o quilo" de quem não viu a peça é prometer o que não se sabe.
    """
    from shopman.shop.services.weighed_sale import is_sold_by_weight

    return bool(product.image_url) and not is_sold_by_weight(product.unit)


#: Os canais remotos que a regra (peso ou falta de foto) pausou, e que voltam
#: quando a regra deixa de valer. Chave de ``Product.metadata``.
REMOTE_PAUSE_KEY = "remote_paused_by_rule"


def withdraw_from_remote_channels(product) -> list[str]:
    """Pausa o item nos canais remotos. Devolve de quais saiu.

    PAUSA, não apaga (beta 05/11, GES-02): o preço de cada canal e a decisão de
    publicar são da gerente, e apagar a listagem tirava o item da Loja, do iFood
    e do WhatsApp para sempre: desmarcar "Vendido por peso" não trazia nada de
    volta. Os canais que estavam vendendo ficam anotados em
    ``Product.metadata[REMOTE_PAUSE_KEY]``, e ``restore_remote_channels`` os
    religa quando a regra deixa de valer. O que já estava pausado à mão não entra
    na nota: continua pausado.
    """
    from shopman.offerman.models import ListingItem

    live = ListingItem.objects.filter(
        product=product, listing__ref__in=remote_listing_refs(), is_published=True, is_sellable=True,
    )
    items = list(live.select_related("listing"))
    refs = sorted({item.listing.ref for item in items})
    if not refs:
        return []
    # Um ``save()`` por item: é ele que dispara ``availability_changed`` e o
    # iFood/Meta ficam sabendo que o item saiu.
    for item in items:
        item.is_published = False
        item.is_sellable = False
        item.save()
    metadata = dict(product.metadata or {})
    metadata[REMOTE_PAUSE_KEY] = sorted(set(metadata.get(REMOTE_PAUSE_KEY) or []) | set(refs))
    type(product).objects.filter(pk=product.pk).update(metadata=metadata)
    product.metadata = metadata
    return refs


def restore_remote_channels(product) -> list[str]:
    """Religa os canais remotos que a regra pausou. Devolve quais voltaram.

    Só volta o que ``withdraw_from_remote_channels`` anotou, e só quando o item
    vende de longe de novo (``sells_remotely``). Sem a regra, nada muda.
    """
    from shopman.offerman.models import ListingItem

    metadata = dict(product.metadata or {})
    refs = list(metadata.get(REMOTE_PAUSE_KEY) or [])
    if not refs or not sells_remotely(product):
        return []
    for item in ListingItem.objects.filter(product=product, listing__ref__in=refs):
        item.is_published = True
        item.is_sellable = True
        item.save()
    metadata.pop(REMOTE_PAUSE_KEY, None)
    type(product).objects.filter(pk=product.pk).update(metadata=metadata)
    product.metadata = metadata
    return refs


def sync_sale_listings(
    product, price_q: int, *, reactivate: bool = False, remote_paused: bool = False,
) -> tuple[list[str], list[str]]:
    """PDV sempre; canal remoto só com foto e nunca por peso. Devolve ``(listados, deslistados)``.

    Fora da regra (``sells_remotely``), o item sai do canal remoto em que
    estiver. Com ``reactivate``, o item que já estava listado mas pausado volta
    a vender, com o preço dado — é o gesto de quem ligou a venda.

    Com ``remote_paused``, o vínculo remoto nasce PAUSADO (com o preço já
    posto) e o ``reactivate`` não o religa: o item vende só no balcão até a
    gerente ligar o canal no Catálogo. É como se vende só no balcão desde a
    decisão do dono de 05/11/2026 ("Ocultar no catálogo" tira de TODOS os
    canais, PDV incluído; para vender só no balcão, pausam-se os remotos).
    """
    from shopman.offerman.models import Listing, ListingItem

    remote = remote_listing_refs()
    listings = {lst.ref: lst for lst in Listing.objects.filter(ref__in=(POS_LISTING, *remote))}
    if POS_LISTING not in listings:
        raise ValidationError("A listagem do PDV (`pdv`) não existe neste banco: onde a casa venderia?")
    wanted = [POS_LISTING] + ([ref for ref in remote if ref in listings] if sells_remotely(product) else [])
    listed: list[str] = []
    for ref in wanted:
        live = not (remote_paused and ref != POS_LISTING)
        item, created = ListingItem.objects.get_or_create(
            listing=listings[ref], product=product,
            defaults={"price_q": price_q, "is_published": live, "is_sellable": live},
        )
        if created:
            if live:
                listed.append(ref)
        elif reactivate and live and (not item.is_published or not item.is_sellable or item.price_q != price_q):
            item.is_published = True
            item.is_sellable = True
            item.price_q = price_q
            item.save()
            listed.append(ref)
    unlisted = [] if sells_remotely(product) else withdraw_from_remote_channels(product)
    return listed, unlisted


# ── Ligar e desligar a venda ────────────────────────────────────────────────


def _sale_metadata(material) -> dict:
    """O que o cadastro de compra já sabe e o de venda precisa: marca, GTIN, NCM."""
    from shopman.offerman import ProductSocialAttributes, set_social_attributes

    source = material.metadata if isinstance(material.metadata, dict) else {}
    metadata: dict = {}
    brand = str(source.get("brand") or "").strip()
    gtin = str(source.get("gtin") or "").strip()
    if brand or gtin:
        metadata = set_social_attributes(metadata, ProductSocialAttributes(brand=brand, gtin=gtin))
    ncm = str(source.get("ncm") or "").strip()
    if ncm:
        metadata["fiscal"] = {"profile": "standard", "ncm": ncm, "unit": "UN"}
    return metadata


def start_selling(material, *, price_q: int | None):
    """Liga a venda do SKU de ``material`` — 1 gesto, que pede só o preço.

    Cria o cadastro de venda com o mesmo SKU, copiando nome, unidade, validade,
    marca, GTIN, NCM e foto de referência do cadastro de compra — ou religa o
    que existia com a venda pausada. Entra no PDV; nos canais remotos só com
    foto, e PAUSADO: alérgenos, ingredientes e tabela nutricional são dado da
    embalagem, e ligar a loja online, o iFood e o WhatsApp é passo do gestor
    depois dela. O produto nasce publicado: "Ocultar no catálogo" tira o item
    de TODOS os canais, PDV incluído (decisão do dono, beta 05/11/2026, GES-10
    e CMP-08), e vender só no balcão é pausar os remotos.

    Recusa o SKU com ficha ativa: o que é produzido aqui se vende pelo
    catálogo, não nasce do Compras.

    Recusa também o que é contado em g, mg ou ml: o preço de venda é centavo
    inteiro por unidade do produto, e por grama ele perde os centavos (R$ 0,055
    virava R$ 0,06; beta 05/11, CMP-07). Vender a granel é por quilo
    (``Product.unit == "kg"``, "Preço por kg"), como o custo do insumo.
    """
    from shopman.buyman.models.cost import reading_unit
    from shopman.offerman.models import AvailabilityPolicy, Collection, CollectionItem, Product

    scale, reading = reading_unit(material.unit)
    if scale != 1:
        raise ValidationError({
            "unit": (
                f"{material.name}: item contado em {material.unit} não se vende, porque o preço "
                f"por {material.unit} perde os centavos. Para vender, cadastre o item em {reading} "
                "ou por unidade."
            )
        })
    if price_q is None or price_q <= 0:
        raise ValidationError({"price_q": "Informe o preço de venda para ligar a venda."})
    if is_produced_here(material.sku):
        raise ValidationError({
            "sku": f"{material.name} é produzido aqui: a venda dele é do catálogo, não do Compras."
        })

    product = Product.objects.filter(sku=material.sku).first()
    if product is None:
        source = material.metadata if isinstance(material.metadata, dict) else {}
        product = Product(
            sku=material.sku,
            name=material.name,
            unit=material.unit,
            shelf_life_days=material.shelf_life_days,
            base_price_q=price_q,
            is_published=True,
            is_sellable=True,
            availability_policy=AvailabilityPolicy.PLANNED_OK,
            image_url=str(source.get("image_url") or "").strip(),
            metadata=_sale_metadata(material),
        )
        product.full_clean()
        product.save()
        collection = Collection.objects.filter(ref="mercearia").first()
        if collection is not None and not CollectionItem.objects.filter(product=product).exists():
            last = CollectionItem.objects.filter(collection=collection).order_by("-sort_order").first()
            CollectionItem.objects.create(
                collection=collection, product=product, is_primary=True,
                sort_order=(last.sort_order + 1) if last else 0,
            )
    else:
        product.is_sellable = True
        product.base_price_q = price_q
        product.save()
    # O gesto liga o BALCÃO, nunca o remoto: nem no item novo, nem no religar
    # (desligar pausou tudo; religar não pode publicar na Loja, no iFood e no
    # WhatsApp sem a gerente passar pelo Catálogo). O remoto que já vendia segue.
    sync_sale_listings(product, price_q, reactivate=True, remote_paused=True)
    return product


def stop_selling(sku: str):
    """Desliga a venda: pausa e deslista. Não apaga — o histórico de venda fica."""
    from shopman.offerman.models import ListingItem, Product

    product = Product.objects.filter(sku=sku).first()
    if product is None:
        return None
    ListingItem.objects.filter(product=product).update(is_published=False, is_sellable=False)
    product.is_sellable = False
    product.save()
    return product

