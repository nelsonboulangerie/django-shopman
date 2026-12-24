"""A migração só acrescenta alérgeno, e o valor curado fica (DEV-2026-1615)."""

from importlib import import_module

from django.apps import apps
from shopman.offerman.models import Product

from shopman.shop.services import attributes

migration = import_module("shopman.backstage.migrations.0115_alergenos_que_a_ficha_comprova")


def product(sku: str, allergens, text: str = "") -> None:
    record = {} if allergens is None else {
        "alergenos": {"value": list(allergens), "source": "manual", "reviewed": True},
        "dieta": {"value": [], "source": "manual", "reviewed": True},
    }
    Product.objects.create(
        sku=sku, name=f"Produto {sku}", base_price_q=1800, ingredients_text=text,
        metadata={"fiscal": {"ncm": "19059090"}, **({"attributes": record} if record else {})},
    )


def rows() -> dict[str, dict]:
    return {row["sku"]: row for row in Product.objects.values()}


def test_acrescenta_o_que_falta_na_lista_e_na_linha_e_nada_mais(db):
    assert len(migration.ALLERGENS) == 16
    for sku, (before, _added) in migration.ALLERGENS.items():
        product(sku, before, f"Pão da casa. {migration.LINES[sku][0]}" if sku in migration.LINES else "")
    product("PCHOC", ("glúten", "leite"), "Massa. CONTÉM: glúten e leite.")
    before = rows()

    migration.forwards(apps, None)

    after = rows()
    for sku, (old, added) in migration.ALLERGENS.items():
        item = Product.objects.get(sku=sku)
        assert attributes.get(item, "alergenos") == [*(old or ()), *added], sku
        assert attributes.source(item, "alergenos") == ("recipe" if old is None else "manual"), sku
        if sku in migration.LINES:
            assert item.ingredients_text == f"Pão da casa. {migration.LINES[sku][1]}"
            assert all(name in item.ingredients_text for name in added), sku
        before[sku]["ingredients_text"] = after[sku]["ingredients_text"]
        before[sku]["metadata"].setdefault("attributes", {})["alergenos"] = (
            after[sku]["metadata"]["attributes"]["alergenos"]
        )
    assert after == before
    migration.forwards(apps, None)
    assert rows() == after


def test_ratatouille_deixa_de_se_dizer_vegetal(db):
    product("RTAT", (), "Tomate, cebola, azeite e ervas.")
    product("TPND", (), "Azeitonas pretas, azeite extra virgem e ervas.")
    for item in Product.objects.all():
        attributes.set(item, "dieta", migration.VEGAN, source="manual")
        item.short_description = migration.RTAT_TEXT[0]
        item.save()
        item.keywords.add("vegetal", "pate")

    migration.forwards(apps, None)

    rtat, other = Product.objects.get(sku="RTAT"), Product.objects.get(sku="TPND")
    assert attributes.get(rtat, "alergenos") == ["leite"]
    assert attributes.get(rtat, "dieta") == []
    assert rtat.short_description == "Patê de ratatouille da casa"
    assert rtat.ingredients_text == "Tomate, cebola, nata, azeite e ervas. CONTÉM: leite."
    assert list(rtat.keywords.names()) == ["pate"]
    assert attributes.get(other, "dieta") == migration.VEGAN
    assert sorted(other.keywords.names()) == ["pate", "vegetal"]


def test_lista_e_texto_ja_curados_ficam(db):
    product("HOD", ("glúten", "leite", "soja"), "Salsicha. CONTÉM: glúten, leite e soja.")
    product("CAFL", (), "Café e leite.")
    before = rows()

    migration.forwards(apps, None)

    assert rows() == before
