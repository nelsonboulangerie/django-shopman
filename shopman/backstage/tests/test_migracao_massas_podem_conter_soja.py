"""O que a casa assa pode conter soja, pela forma untada (DEV-2026-1643)."""

from importlib import import_module
from importlib.util import find_spec

import pytest
from django.apps import apps
from shopman.offerman.models import Product

from shopman.shop.services import attributes

pytestmark = pytest.mark.django_db
NAME = "shopman.backstage.migrations.0121_massas_podem_conter_soja"


def _migration():
    assert find_spec(NAME) is not None, "falta a migração que diz ao cliente que as massas podem conter soja"
    return import_module(NAME)


def _product(sku, allergens):
    product = Product.objects.create(sku=sku, name=sku, base_price_q=1000)
    if allergens is not None:
        attributes.set(product, "alergenos", allergens, save=False)
        product.save()
    return product


def _says(sku):
    product = Product.objects.get(sku=sku)
    contains = attributes.get(product, "alergenos")
    return contains, attributes.may_contain(product, contains)


def test_o_assado_pode_conter_soja_e_o_que_ele_contem_nao_muda():
    migration = _migration()
    _product("TRADI", ["glúten"])
    _product("KUP", ["glúten", "leite", "soja"])
    _product("CIP", None)
    _product("ESPRESSO", [])
    ham = _product("JB", ["glúten", "leite"])
    attributes.set_may_contain(ham, ["mostarda"])

    migration.forwards(apps, None)
    migration.forwards(apps, None)

    assert _says("TRADI") == (["glúten"], ("soja",))
    assert _says("CIP") == (None, ("soja",))
    assert _says("ESPRESSO") == ([], ())
    # Chocolate: "contém" vence, e o contato fica guardado para quando o rótulo provar.
    assert _says("KUP") == (["glúten", "leite", "soja"], ())
    assert Product.objects.get(sku="KUP").metadata[attributes.MAY_CONTAIN_KEY] == ["soja"]
    assert _says("JB") == (["glúten", "leite"], ("mostarda", "soja"))


def test_o_banco_vivo_e_o_seed_tem_a_mesma_lista():
    live, only_live = set(_migration().BAKED), {"BIAM", "BIES", "CIP", "CIQ", "HOLP"}
    from config.management.commands.seed import BAKED_IN_GREASED_TINS

    assert live == {*BAKED_IN_GREASED_TINS, *only_live}


def test_o_seed_junta_a_soja_ao_que_a_casa_ja_declarou():
    """Trocar a lista inteira apagaria a mostarda que a casa escreveu à mão."""
    _migration()
    from pathlib import Path

    seed = Path(import_module("config.management.commands.seed").__file__).read_text()
    loop = seed.split("Product.objects.filter(sku__in=BAKED_IN_GREASED_TINS):")[1][:80]
    assert "attributes.add_may_contain" in loop

    ham = _product("JB", ["glúten", "leite"])
    attributes.set_may_contain(ham, ["mostarda"])
    attributes.add_may_contain(ham, "soja")
    attributes.add_may_contain(ham, "soja")
    assert _says("JB") == (["glúten", "leite"], ("mostarda", "soja"))
