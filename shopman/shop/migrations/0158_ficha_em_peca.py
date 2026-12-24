"""A ficha que pede grama de um pão contado em peça passa a pedir a fração da peça (DEV-2026-1620).

Um croque vendido baixava 60 Campagnes: a linha dizia 60 g, e o estoque conta pães. Só
estas seis linhas, e só enquanto ainda têm o valor antigo. A fração é fixa: o peso do
cadastro muda noutra migração, e a ordem entre as duas não pode mudar a ficha. O
estoque já baixado não muda. O reverse é inerte.
"""

from decimal import Decimal

from django.db import migrations

#: (produto, pão, gramas de hoje, peças, peso do pão de que a fração saiu). O Jambon-Beurre leva o pão
#: inteiro, pese quanto pesar: a ponte dele até grama é o peso que o cadastro tiver.
LINES = (
    ("CQMO", "CPG", 60, "0.2", 300),
    ("CQMA", "CPG", 60, "0.2", 300),
    ("CQCOM", "CPG", 60, "0.2", 300),
    ("QJQT", "FORMA", 110, "0.314", 350),
    ("PERDU", "BRNT", 26, "0.124", 210),
    ("JB", "BGL", 230, "1", None),
)


def forwards(apps, schema_editor):
    Product = apps.get_model("offerman", "Product")
    RecipeItem = apps.get_model("craftsman", "RecipeItem")

    by_piece = dict(Product.objects.filter(unit="un").values_list("sku", "unit_weight_g"))
    for output_sku, input_sku, grams, pieces, weight in LINES:
        if input_sku not in by_piece:
            continue
        for item in RecipeItem.objects.filter(
            recipe__output_sku=output_sku, input_sku=input_sku, unit="g", quantity=grams
        ):
            item.quantity, item.unit = Decimal(pieces), "un"
            note = f"{grams} g do pão de {weight} g" if weight else f"o pão inteiro; antes a ficha dizia {grams} g"
            item.meta = {"note": note, **(item.meta or {})}
            if bridge := weight or by_piece[input_sku]:
                item.meta |= {"unit_weight_g": bridge, "grams_per_unit": bridge}
            item.save(update_fields=["quantity", "unit", "meta"])


class Migration(migrations.Migration):
    dependencies = [
        ("shop", "0157_shop_operator_pin_forced_change"),
        ("craftsman", "0024_alter_recipeitem_usable_factor"),
        ("offerman", "0007_historicallisting"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
