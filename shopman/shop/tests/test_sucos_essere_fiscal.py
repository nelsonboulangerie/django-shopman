"""Os sucos Éssere 300ml saem na NFC-e com o NCM da fruta e o CEST (DEV-2026-1598).

No alpha os seis tinham o NCM 2009.89.19 e nenhum CEST (cadastro copiado da goiaba).
"""

import pytest
from shopman.offerman.models import Collection, CollectionItem, Listing, ListingItem, Product

from config.management.commands.apply_grocery_catalog import apply_grocery

NCM = {
    "ABACAXI": "20094100",
    "GOIABA": "20098990",
    "LARANJA": "20091200",
    "MACA": "20097100",
    "MARACUJA": "20098913",
    "UVA": "20096100",
}


def sku(flavor: str) -> str:
    return f"SUCO-{flavor}-ESSERE-300"


@pytest.fixture
def shelves(db):
    Collection.objects.create(ref="mercearia", name="Mercearia", is_active=True)
    Collection.objects.create(ref="bebidas-geladas", name="Bebidas geladas", is_active=True)
    for ref in ("pdv", "web", "whatsapp", "ifood"):
        Listing.objects.create(ref=ref, name=ref, is_active=True)


def as_in_alpha(flavor: str) -> Product:
    product = Product.objects.create(
        sku=sku(flavor), name=f"Suco {flavor} como no alpha", base_price_q=1600, unit="un",
        is_published=True, is_sellable=True,
        metadata={"fiscal": {"ncm": "20098919", "unit": "UN", "profile": "standard"}},
    )
    ListingItem.objects.create(
        listing=Listing.objects.get(ref="pdv"), product=product, price_q=1600,
        is_published=True, is_sellable=True,
    )
    return product


def test_o_suco_do_alpha_e_reclassificado_sem_mudar_nome_preco_nem_venda(shelves):
    for flavor in NCM:
        as_in_alpha(flavor)

    apply_grocery(apply=True)

    for flavor, ncm in NCM.items():
        product = Product.objects.get(sku=sku(flavor))
        assert product.metadata["fiscal"] == {
            "profile": "standard", "ncm": ncm, "unit": "UN", "cest": "1701000",
        }, flavor
        assert (product.name, product.base_price_q) == (f"Suco {flavor} como no alpha", 1600)
        item = ListingItem.objects.get(product=product, listing__ref="pdv")
        assert (item.price_q, item.is_published, item.is_sellable) == (1600, True, True)


def test_o_banco_novo_nasce_com_os_seis_sucos(shelves):
    apply_grocery(apply=True)

    born = {p.sku: p for p in Product.objects.filter(sku__in=[sku(f) for f in NCM])}
    assert set(born) == {sku(f) for f in NCM}
    for product in born.values():
        assert product.metadata["choice_group"] == "Sucos Éssere"
        assert CollectionItem.objects.filter(product=product, collection__ref="bebidas-geladas").exists()
