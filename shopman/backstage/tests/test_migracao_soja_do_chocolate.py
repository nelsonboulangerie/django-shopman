"""Soja nos chocolates por precaução, e a lista da massa em quatro pães (DEV-2026-1630)."""

from importlib import import_module
from importlib.util import find_spec

import pytest
from django.apps import apps
from shopman.buyman.models import Material
from shopman.offerman.models import Product

from shopman.shop.services import attributes

pytestmark = pytest.mark.django_db
NAME = "shopman.backstage.migrations.0125_soja_do_chocolate"


def _migration():
    assert find_spec(NAME) is not None, "falta a migração que leva a soja do chocolate ao banco vivo"
    return import_module(NAME)


def _warned(monkeypatch):
    """O que a migração disse no log, uma frase por aviso."""
    said = []
    monkeypatch.setattr(_migration().logger, "warning", lambda message, *args: said.append(message % args))
    return said


def product(sku, allergens, text=""):
    record = {} if allergens is None else {
        "attributes": {"alergenos": {"value": list(allergens), "source": "manual", "reviewed": True}},
    }
    return Product.objects.create(
        sku=sku, name=f"Produto {sku}", base_price_q=1000, ingredients_text=text,
        metadata={"fiscal": {"ncm": "19059090"}, **record},
    )


def listed(sku):
    return attributes.get(Product.objects.get(sku=sku), "alergenos")


def state():
    return [list(model.objects.order_by("sku").values("sku", "metadata")) for model in (Material, Product)]


def test_o_chocolate_diz_soja_e_quem_o_usa_tambem():
    migration = _migration()
    for sku in migration.CHOCOLATES:
        before = ["leite"] if sku.endswith("AOLEITE") else []
        Material.objects.create(sku=sku, name=sku, unit="g", metadata={"diet": "vegan", "allergens": before})
    for sku, before in migration.WITH_CHOCOLATE.items():
        product(sku, before, "Bebida da casa. CONTÉM: leite." if before == ("leite",) else "Farinha, chocolate.")
    product("CRO", migration.GLO)

    migration.forwards(apps, None)

    for material in Material.objects.all():
        assert material.metadata["allergens"][-1] == "soja"
        assert material.metadata["allergens_note"] == "Soja por precaução: rótulo não lido, a confirmar."
        assert material.metadata["diet"] == "vegan"
    assert Material.objects.get(sku="CHOCOLATE-GOTAS-AOLEITE").metadata["allergens"] == ["leite", "soja"]
    for sku, before in migration.WITH_CHOCOLATE.items():
        assert listed(sku) == [*before, "soja"], sku
        assert Product.objects.get(sku=sku).metadata["fiscal"] == {"ncm": "19059090"}
    assert Product.objects.get(sku="CAPMO").ingredients_text == "Bebida da casa. CONTÉM: leite e soja."
    assert Product.objects.get(sku="KUP").ingredients_text == "Farinha, chocolate."
    assert listed("CRO") == list(migration.GLO)
    after = state()
    migration.forwards(apps, None)
    assert state() == after


def test_o_que_a_casa_ja_mudou_fica_e_o_log_diz(monkeypatch):
    warned = _warned(monkeypatch)
    migration = _migration()
    Material.objects.create(
        sku="CHOCOLATE-BATON-MEIOAMARGO", name="Bâton", unit="g", metadata={"allergens": ["soja", "leite"]},
    )
    product("KUP", ("glúten",))
    product("BRCH", None)
    before = state()

    migration.forwards(apps, None)

    assert state() == before
    assert [line.split()[1] for line in warned] == ["BRCH", "KUP"]


def test_pao_sem_lista_recebe_a_do_irmao_de_mesma_massa():
    migration = _migration()
    for sku, (sibling, allergens) in migration.SAME_DOUGH.items():
        product(sku, None)
        if not Product.objects.filter(sku=sibling).exists():
            product(sibling, allergens)
    product("BIAM", None)

    migration.forwards(apps, None)

    assert {sku: listed(sku) for sku in migration.SAME_DOUGH} == {
        "CIP": ["glúten"], "CIQ": ["glúten"], "HOLP": ["glúten", "leite", "ovos"], "PIT4": ["glúten"],
    }
    assert attributes.source(Product.objects.get(sku="CIP"), "alergenos") == "recipe"
    assert listed("BIAM") is None


def test_sem_a_prova_do_irmao_o_pao_segue_sem_lista_e_o_log_diz(monkeypatch):
    warned = _warned(monkeypatch)
    migration = _migration()
    product("CIP", None)
    product("CIQ", ())
    product("CI", ("glúten", "gergelim"))
    product("HOLP", None)

    migration.forwards(apps, None)

    assert (listed("CIP"), listed("CIQ"), listed("HOLP")) == (None, [], None)
    assert [line.split()[1] for line in warned] == ["CIP", "HOLP"]


def test_biscoito_feito_aqui_diz_o_que_o_proprio_texto_ja_dizia(monkeypatch):
    warned = _warned(monkeypatch)
    migration = _migration()
    for sku, text in (("BIAM", "Biscoito da casa. Contém trigo, leite e ovo."), ("BIES", "Texto que a casa trocou.")):
        product(sku, None)
        Product.objects.filter(sku=sku).update(short_description=text)

    migration.forwards(apps, None)

    assert (listed("BIAM"), listed("BIES")) == (["glúten", "leite", "ovos"], None)
    assert warned == ["0125: BIES segue sem lista de alérgenos, porque o texto dele mudou"]
