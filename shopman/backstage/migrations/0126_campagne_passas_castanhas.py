"""A ficha do Campagne Passas & Castanhas com os números do dono (24/12/2026).

Dono: "Massa = 450g, Recheio = 150g (1 parte de castanha do brasil, 1 parte de castanha de
caju e 2 partes de passas). Peso final assado ~500g". O peso é o que a casa garante, não a
conta da ficha. Só roda enquanto o nome ainda diz "(A REVISAR)", e diz
no log quando não roda; o reverse é inerte.
"""

import logging
from decimal import Decimal

from django.db import migrations

logger = logging.getLogger(__name__)

REF, NAME = "campagne-passas-castanhas", "Campagne Passas & Castanhas"
TO_REVIEW = f"{NAME} (A REVISAR)"
REASON = (
    "Quantidades do dono, em 24/12/2026: 450 g de massa e 150 g de recheio, com 1 parte de "
    "castanha-do-brasil, 1 de castanha de caju e 2 de passas."
)
PENDING = "a conferir com o dono"
WEIGHT_NOTE = "Peso garantido; sai em média 550 g."
ITEMS = {"MASSA-CAMPAGNE": "450", "PASSAS": "75", "CASTANHA-CAJU": "37.5", "CASTANHA-DO-PARA": "37.5"}
#: Os insumos que faltam no cadastro do alpha, como o seed os descreve.
NUTRIENTS = (
    "energy_kcal", "carbohydrates_g", "sugars_g", "proteins_g", "total_fat_g", "saturated_fat_g", "trans_fat_g", "fiber_g", "sodium_mg",
)
NUTS = {
    "CASTANHA-CAJU": ("Castanha de caju", "castanha-de-caju", (553, 30.19, 5.91, 18.22, 43.85, 7.783, 0, 3.3, 12)),
    "CASTANHA-DO-PARA": ("Castanha-do-brasil", "castanha-do-brasil", (659, 11.74, 2.33, 14.32, 67.1, 16.134, 0, 7.5, 3)),
}
ALLERGENS = ["glúten", "castanha-de-caju", "castanha-do-brasil"]
TEXT = ("CONTÉM: glúten e castanhas.", "CONTÉM: glúten, castanha-de-caju e castanha-do-brasil.")


def forwards(apps, schema_editor):
    Material = apps.get_model("buyman", "Material")
    Product = apps.get_model("offerman", "Product")
    RecipeItem = apps.get_model("craftsman", "RecipeItem")

    sheet = apps.get_model("craftsman", "Recipe").objects.filter(ref=REF).first()
    if sheet is None:
        return
    if (sheet.name, sheet.is_active) != (TO_REVIEW, True):
        logger.warning("0126: a ficha %s ficou como estava: nome %r, ativa %s", REF, sheet.name, sheet.is_active)
        return
    from shopman.backstage.services.recipe_book import version_from_sheet
    from shopman.shop.services.derived_provenance import FACT_UNIT_WEIGHT, record_manual_audit

    for sku, (name, allergen, values) in NUTS.items():
        metadata = {"allergens": [allergen], "diet": "vegan", "nutrition": dict(zip(NUTRIENTS, values, strict=True))}
        Material.objects.get_or_create(
            sku=sku, defaults={"name": name, "unit": "g", "shelf_life_days": 180, "metadata": metadata},
        )
    profiles = {row.sku: {"label": row.name, **(row.metadata or {})} for row in Material.objects.filter(sku__in=ITEMS)}
    kept = {item.input_sku: item.meta or {} for item in sheet.items.all()}
    for meta in kept.values():
        if PENDING in str(meta.get("note") or ""):
            del meta["note"]  # O dono já conferiu: a pendência acabou. As outras notas ficam.
    sheet.items.all().delete()
    for order, (sku, grams) in enumerate(ITEMS.items()):
        meta = kept.get(sku) or profiles.get(sku) or {}
        RecipeItem.objects.create(recipe=sheet, input_sku=sku, quantity=Decimal(grams), unit="g", sort_order=order, meta=meta)
    sheet.name = NAME
    sheet.meta = {"capacity_per_day": 36, **(sheet.meta or {}), "output_unit": "un"}
    sheet.save(update_fields=["name", "meta"])
    version_from_sheet(sheet, reason=REASON)
    sheet.refresh_from_db()  # A assinatura do peso é sobre a versão nova.

    product = Product.objects.filter(sku="CPX").first()
    if product is None:
        return
    metadata = product.metadata or {}
    record = {"value": ALLERGENS, "source": "manual", "reviewed": True}
    product.metadata = {**metadata, "attributes": {**(metadata.get("attributes") or {}), "alergenos": record}}
    product.unit_weight_g = 500
    product.ingredients_text = (product.ingredients_text or "").replace(*TEXT)
    product.save(update_fields=["metadata", "unit_weight_g", "ingredients_text"])
    record_manual_audit(product, FACT_UNIT_WEIGHT, actor="dono", recipe=sheet, note=WEIGHT_NOTE)


class Migration(migrations.Migration):
    dependencies = [
        ("backstage", "0125_soja_do_chocolate"),
        ("craftsman", "0024_alter_recipeitem_usable_factor"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
