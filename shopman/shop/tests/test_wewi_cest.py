"""Os quatro refrigerantes Wewi 255ml saem na NFC-e com o CEST do vidro descartável (DEV-2026-1602).

No alpha os quatro tinham o 03.011.00, que exclui o que cabe no 03.010.00, e nenhum
comando os criava: um reseed os tirava do balcão.
"""

import pytest
from shopman.buyman.models import Material
from shopman.fiscalman.classification import from_metadata
from shopman.offerman.models import Collection, CollectionItem, Listing, ListingItem, Product

from config.management.commands.apply_grocery_catalog import apply_grocery

#: sku → (nome, GTIN, etiquetas), como lidos no alpha em 24/12/2026.
WEWI = {
    "REFRI-GUARANA-WEWI-255": (
        "Refrigerante Guaraná Wewi Orgânico 255ml", "7898950338396",
        ("bebida", "gelado", "guaraná", "orgânico", "refrigerante"),
    ),
    "REFRI-LARANJA-WEWI-255": (
        "Refrigerante de Laranja Wewi Orgânico 255ml", "7898950338419",
        ("bebida", "gelado", "laranja", "orgânico", "refrigerante"),
    ),
    "REFRI-LEMONSOUR-WEWI-255": (
        "Refrigerante Lemon Sour Wewi Orgânico 255ml", "7898950338471",
        ("bebida", "gelado", "lemon sour", "limão", "orgânico", "refrigerante"),
    ),
    "TONICA-GINGER-WEWI-255": (
        "Água Tônica Ginger Wewi Orgânica 255ml", "7898950338365",
        ("bebida", "drink", "gelado", "gengibre", "ginger", "orgânica", "tônica"),
    ),
}


@pytest.fixture
def shelves(db):
    Collection.objects.create(ref="mercearia", name="Mercearia", is_active=True)
    Collection.objects.create(ref="bebidas-geladas", name="Bebidas geladas", is_active=True)
    for ref in ("pdv", "web", "whatsapp", "ifood"):
        Listing.objects.create(ref=ref, name=ref, is_active=True)


def as_in_alpha(sku: str) -> Product:
    name, gtin, tags = WEWI[sku]
    product = Product.objects.create(
        sku=sku, name=name, base_price_q=1500, unit="un", unit_weight_g=255,
        is_published=True, is_sellable=True, image_url=f"https://img.example.com/{sku}.webp",
        metadata={
            "fiscal": {"ncm": "22021000", "cest": "0301100", "unit": "UN", "profile": "tax_substitution"},
            "social": {"gtin": gtin, "brand": "Wewi"},
            "choice_group": "Wewi",
            "choice_group_label": "Sabor",
        },
    )
    product.keywords.add(*tags)
    CollectionItem.objects.create(
        collection=Collection.objects.get(ref="bebidas-geladas"), product=product, is_primary=True,
    )
    for listing in Listing.objects.all():
        ListingItem.objects.create(listing=listing, product=product, price_q=1500)
    Material.objects.create(sku=sku, name=name, unit="un")
    return product


def snapshot(sku: str) -> tuple:
    product = Product.objects.get(sku=sku)
    return (
        Product.objects.filter(sku=sku).values(
            "name", "base_price_q", "unit", "unit_weight_g", "is_published", "is_sellable", "image_url", "metadata",
        ).get(),
        sorted(product.keywords.names()),
        sorted(product.collection_items.values_list("collection__ref", "is_primary")),
        sorted(ListingItem.objects.filter(product=product).values_list(
            "listing__ref", "price_q", "is_published", "is_sellable",
        )),
        Material.objects.filter(sku=sku).values("name", "unit", "is_active").get(),
    )


def test_banco_novo_nasce_com_os_quatro_so_no_balcao(shelves):
    apply_grocery(apply=True)

    assert Product.objects.filter(sku__in=WEWI).count() == 4
    for sku, (name, gtin, tags) in WEWI.items():
        product = Product.objects.get(sku=sku)
        assert (product.name, product.base_price_q, product.unit_weight_g) == (name, 1500, 255), sku
        assert product.metadata["fiscal"] == {
            "profile": "tax_substitution", "ncm": "22021000", "unit": "UN", "cest": "0301000",
        }, sku
        assert product.metadata["social"]["gtin"] == gtin, sku
        assert from_metadata(product.metadata).warnings() == [], sku
        assert product.collection_items.get().collection.ref == "bebidas-geladas", sku
        assert set(product.keywords.names()) == set(tags), sku
        assert set(ListingItem.objects.filter(product=product).values_list("listing__ref", flat=True)) == {"pdv"}


def test_as_duas_tonicas_tambem_nascem_so_no_balcao_sem_aviso_fiscal(shelves):
    """TONICA-ORIGINAL e TONICA-ROSE só existiam no alpha (#5818); com quinino, são refrigerante (#5838)."""
    apply_grocery(apply=True)

    for sku, name, gtin in (
        ("TONICA-ORIGINAL-WEWI-255", "Água Tônica Wewi Orgânica 255ml", "7898950338457"),
        ("TONICA-ROSE-WEWI-255", "Água Tônica Rosé Wewi Orgânica 255ml", "7898950338464"),
    ):
        product = Product.objects.filter(sku=sku).first()
        assert product is not None, sku
        assert (product.name, product.base_price_q, product.unit_weight_g) == (name, 1500, 255)
        assert product.metadata["fiscal"] == {
            "profile": "tax_substitution", "ncm": "22021000", "unit": "UN", "cest": "0301000",
        }
        assert product.metadata["social"]["gtin"] == gtin
        assert from_metadata(product.metadata).warnings() == []
        assert set(ListingItem.objects.filter(product=product).values_list("listing__ref", flat=True)) == {"pdv"}


def test_item_vivo_de_outra_colecao_nao_ganha_a_etiqueta_mercearia(shelves):
    product = Product.objects.create(
        sku="MOSTARDA-DIJON-MAILLE-215", name="Mostarda Dijon Maille 215g", base_price_q=3500, unit="un",
    )
    CollectionItem.objects.create(
        collection=Collection.objects.create(ref="frios", name="Frios", is_active=True),
        product=product, is_primary=True,
    )

    apply_grocery(apply=True)

    assert "mercearia" not in set(product.keywords.names())
