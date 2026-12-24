"""A ficha que pede grama de um pão contado em peça passa a pedir a fração da peça (DEV-2026-1620).

Um croque vendido baixava 60 Campagnes: a linha dizia 60 g, e o estoque conta pães. Só
estas seis linhas, e só enquanto ainda têm o valor antigo; a fração sai do peso do próprio
cadastro, e as gramas ficam na nota da linha. O estoque já baixado não muda. O reverse é inerte.
"""

from decimal import Decimal

from django.db import migrations

LINES = (
    ("CQMO", "CPG", 60),
    ("CQMA", "CPG", 60),
    ("CQCOM", "CPG", 60),
    ("QJQT", "FORMA", 110),
    ("PERDU", "BRNT", 26),
    ("JB", "BGL", 230),
)


def forwards(apps, schema_editor):
    Product = apps.get_model("offerman", "Product")
    RecipeItem = apps.get_model("craftsman", "RecipeItem")

    for output_sku, input_sku, grams in LINES:
        weight = Product.objects.filter(sku=input_sku, unit="un").values_list("unit_weight_g", flat=True).first()
        if not weight:
            continue
        for item in RecipeItem.objects.filter(
            recipe__output_sku=output_sku, input_sku=input_sku, unit="g", quantity=grams
        ):
            item.quantity = (Decimal(grams) / weight).quantize(Decimal("0.001"))
            item.unit = "un"
            item.meta = {
                "note": f"{grams} g do pão de {weight} g",
                **(item.meta or {}),
                "unit_weight_g": weight,
                "grams_per_unit": weight,
            }
            item.save(update_fields=["quantity", "unit", "meta"])


class Migration(migrations.Migration):
    dependencies = [
        ("shop", "0157_shop_operator_pin_forced_change"),
        ("craftsman", "0024_alter_recipeitem_usable_factor"),
        ("offerman", "0007_historicallisting"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
