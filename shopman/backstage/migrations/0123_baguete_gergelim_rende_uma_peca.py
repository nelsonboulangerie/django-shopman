"""A ficha da Baguete Gergelim volta a render 1 peça, com capacidade de 36 por dia.

Publicada pela tela em 10/11/2026 com rendimento de 280 g num pão vendido por peça:
planejar 1 pão pedia 1 g de massa. As quantidades (280 g de massa e 20 g de gergelim)
já são as de uma peça. Só muda a ficha medida em 24/12/2026 (rendimento e quantidades); o
reverse é inerte.
"""

from decimal import Decimal

from django.db import migrations

CAPACITY_PER_DAY = 36
ONE_PIECE = {"MASSA-CIABATTA": (Decimal("280"), "g"), "GERGELIM": (Decimal("20"), "g")}
REASON = (
    "Correção de 24/12/2026: o rendimento dizia 280 g, e este pão é vendido por peça. "
    "Passou a 1 peça, que é o que leva 280 g de massa. As quantidades não mudaram."
)


def forwards(apps, schema_editor):
    Recipe = apps.get_model("craftsman", "Recipe")

    recipe = Recipe.objects.filter(
        output_sku="BGG", is_active=True, batch_size=Decimal("280"), meta__output_unit="g",
    ).first()
    if recipe is None or {i.input_sku: (i.quantity, i.unit) for i in recipe.items.all()} != ONE_PIECE:
        return
    from shopman.backstage.services.recipe_book import version_from_sheet

    recipe.batch_size = Decimal("1")
    recipe.meta = {"capacity_per_day": CAPACITY_PER_DAY, **recipe.meta, "output_unit": "un"}
    recipe.save(update_fields=["batch_size", "meta"])
    version_from_sheet(recipe, reason=REASON)


class Migration(migrations.Migration):
    dependencies = [
        ("backstage", "0122_oleo_de_girassol_no_recheio"),
        ("craftsman", "0024_alter_recipeitem_usable_factor"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
