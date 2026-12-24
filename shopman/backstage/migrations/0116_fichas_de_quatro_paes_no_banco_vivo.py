"""Quatro pães ganham no banco vivo a ficha em lote que o seed tem desde 21/11.

O seed só roda em banco novo, e estes quatro seguiram sem ficha: a Produção não os
sugere, e a encomenda para um dia sem lote entra sem limite. Os valores são os do seed
(palavra do dono, #2925). Só cria onde o SKU não tem ficha nenhuma, nem arquivada.

O Melon Iced Sando passa a descrever o que é: melonpan com sorvete de creme (dono, 21/11).
A ficha dele espera os números do dono. O reverse é inerte: apagar ficha perderia edição.
"""

from decimal import Decimal

from django.db import migrations

#: ref, nome, SKU, massa, gramas de massa por peça, etapas (as do seed).
RECIPES = (
    ("brioche-burger-bun", "Brioche Burger Bun", "BRBB", "MASSA-BRIOCHE", 60, ("Mistura", "Descanso", "Forno")),
    ("fendu", "Fendu", "FENDU", "MASSA-TRADICAO", 130, ()),
    ("tabatiere", "Tabatière", "TABAT", "MASSA-TRADICAO", 130, ()),
    ("pao-hot-dog", "Pão para Hot Dog", "HOL", "MASSA-BUTTER", 60, ()),
)

#: Capacidade provisória do seed para as peças sem número do dono.
CAPACITY_PER_DAY = 36

MELSA = {
    "short_description": (
        "Sanduíche gelado de frutas com chantilly, no shokupan",
        "Melonpan com uma bola de sorvete de creme",
    ),
    "ingredients_text": (
        "Shokupan da casa, chantilly e frutas frescas. CONTÉM: glúten, leite e ovos.",
        "Melonpan da casa e sorvete de creme. CONTÉM: glúten, leite e ovos.",
    ),
}


def forwards(apps, schema_editor):
    Product = apps.get_model("offerman", "Product")
    Recipe = apps.get_model("craftsman", "Recipe")
    RecipeItem = apps.get_model("craftsman", "RecipeItem")

    for ref, name, sku, dough, grams, steps in RECIPES:
        product = Product.objects.filter(sku=sku, unit="un").first()
        if product is None or not Recipe.objects.filter(output_sku=dough, is_active=True).exists():
            continue
        if Recipe.objects.filter(output_sku=sku).exists() or Recipe.objects.filter(ref=ref).exists():
            continue
        recipe = Recipe.objects.create(
            ref=ref, name=name, output_sku=sku, batch_size=Decimal("1"),
            production_mode="batch", is_active=True,
            steps=[{"name": step} for step in steps],
            meta={
                "capacity_per_day": CAPACITY_PER_DAY,
                "max_started_minutes": 120,
                "requires_batch_tracking": product.shelf_life_days is not None,
                "shelf_life_days": product.shelf_life_days,
            },
        )
        RecipeItem.objects.create(recipe=recipe, input_sku=dough, quantity=Decimal(grams), unit="g", meta={})

    for field, (old, new) in MELSA.items():
        Product.objects.filter(sku="MELSA", **{field: old}).update(**{field: new})


class Migration(migrations.Migration):
    dependencies = [
        ("backstage", "0115_alergenos_que_a_ficha_comprova"),
        ("craftsman", "0024_alter_recipeitem_usable_factor"),
        ("offerman", "0007_historicallisting"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
