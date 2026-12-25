"""Mostarda, queijo, manteiga e tapenade de revenda dizem o alérgeno, sem dizer que foi conferido (DEV-2026-1648)."""

from importlib import import_module
from importlib.util import find_spec

import pytest
from django.apps import apps
from shopman.offerman.models import Product

from shopman.shop.services import attributes

pytestmark = pytest.mark.django_db
NAME = "shopman.backstage.migrations.0129_alergeno_da_revenda_a_conferir"
#: Escrita aqui à mão: é ela que julga a tabela da migração e a do banco novo.
SAYS = {
    "TPND": ("sulfitos",),
    "MOSTARDA-ANCIENNE-MAILLE-210": ("mostarda",),
    "MOSTARDA-DIJON-MAILLE-215": ("mostarda",),
    "MOSTARDA-MEL-MAILLE-215": ("mostarda",),
    "CREME-BRIE-POMERODE-90": ("leite",),
    "CREME-GORGONZOLA-POMERODE-90": ("leite",),
    "CREME-PARMESAO-POMERODE-90": ("leite",),
    "QUEIJO-VALEDOTESTO-POMERODE": ("leite",),
    "QUEIJO-BRIE-ILEDEFRANCE-25": ("leite",),
    "MANTEIGA-SAL-PRESIDENT-200": ("leite",),
}


def _migration():
    assert find_spec(NAME) is not None, "falta a migração que declara o alérgeno da revenda"
    return import_module(NAME)


def _live():
    for sku in SAYS:
        Product.objects.create(sku=sku, name=sku, base_price_q=1000)
    attributes.set(Product.objects.get(sku="TPND"), "alergenos", [])


def _says(sku):
    product = Product.objects.get(sku=sku)
    return attributes.get(product, "alergenos"), attributes.is_reviewed(product, "alergenos")


def test_cada_um_diz_o_seu_e_nenhum_se_diz_conferido():
    migration = _migration()
    _live()
    assert _says("TPND") == ([], True)

    migration.forwards(apps, None)
    migration.forwards(apps, None)

    assert {sku: _says(sku) for sku in SAYS} == {sku: (list(allergens), False) for sku, allergens in SAYS.items()}


def test_a_lista_que_a_casa_escreveu_fica():
    migration = _migration()
    _live()
    attributes.set(Product.objects.get(sku="MOSTARDA-DIJON-MAILLE-215"), "alergenos", ["mostarda", "sulfitos"])
    attributes.set(Product.objects.get(sku="CREME-BRIE-POMERODE-90"), "alergenos", [])

    migration.forwards(apps, None)

    assert _says("MOSTARDA-DIJON-MAILLE-215") == (["mostarda", "sulfitos"], True)
    assert _says("CREME-BRIE-POMERODE-90") == ([], True)


def test_o_banco_novo_nasce_com_a_mesma_tabela():
    """O seed inteiro, com a Tapenade, é conferido em ``test_massa_de_cada_peca``."""
    from config.management.commands import apply_grocery_catalog as grocery

    assert _migration().UNREAD_LABEL == getattr(grocery, "UNREAD_LABEL_ALLERGENS", None) == SAYS
    for sku in SAYS:
        Product.objects.create(sku=sku, name=sku, base_price_q=1000)
    grocery._declare_unread_labels()
    assert {sku: _says(sku) for sku in SAYS} == {sku: (list(allergens), False) for sku, allergens in SAYS.items()}
