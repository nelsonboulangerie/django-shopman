"""Decisões do dono de 24/12/2026 sobre Maçã, Melonpan, Baguete Gergelim e ensaios (DEV-2026-1637).

A Maçã é massa amanteigada no formato de maçã, com creme, e não está sendo feita: sai de
todos os canais, e a ficha dela, que era a do Chausson, sai de uso. O Melonpan é de
massa amanteigada. A Baguete Gergelim é feita aqui e não se compra. Os pães de ensaio saem.
Só muda o que ainda está como estava; nada é apagado, o log diz
o que ficou, e o reverse é inerte.
"""

import logging

from django.db import migrations

logger = logging.getLogger(__name__)

ALLERGENS = ["glúten", "leite", "ovos"]
APPLE_TEXT = (
    "Massa amanteigada no formato de maçã, com recheio de creme. CONTÉM: glúten, leite e ovos."
)
APPLE_REASON = (
    "Ficha fora de uso desde 24/12/2026: usava a massa folhada e o recheio do Chausson. A Maçã é "
    "massa amanteigada com recheio de creme, e a casa não a está fazendo. Volta com as quantidades certas."
)
#: sku → (texto de antes, texto de agora)
SHORT = {
    "MA": ("Doce de maçã da casa", "Massa amanteigada no formato de maçã, com recheio de creme"),
    "MELON": (
        "Clássico japonês amanteigado com cobertura crocante e levemente doce",
        "Clássico japonês de massa amanteigada, com cobertura crocante e levemente doce",
    ),
    "MELSA": (
        "Melonpan com uma bola de sorvete de creme",
        "Melonpan de massa amanteigada com uma bola de sorvete de creme",
    ),
}
REHEARSAL = ("ENSAIO-PAO-1", "ENSAIO-PAO-2", "ENSAIO-PAO-3")


def forwards(apps, schema_editor):
    Product = apps.get_model("offerman", "Product")
    Recipe = apps.get_model("craftsman", "Recipe")

    apple = Product.objects.filter(sku="MA", short_description=SHORT["MA"][0]).first()
    if apple is not None:
        _set_allergens(apple)
        # A tabela nutricional saía da ficha errada.
        apple.nutrition_facts = {}
        apple.ingredients_text = APPLE_TEXT
        apple.is_published = False
        apple.save(update_fields=["metadata", "nutrition_facts", "ingredients_text", "is_published"])
        for sheet in Recipe.objects.filter(output_sku="MA", is_active=True, items__input_sku="RECHEIO-MACA").distinct():
            Recipe.objects.filter(pk=sheet.pk).update(is_active=False)
            for entry in apps.get_model("craftsman", "RecipeEntry").objects.filter(ref=sheet.ref):
                entry.is_active, entry.notes = False, "\n\n".join(filter(None, [entry.notes, APPLE_REASON]))
                entry.save(update_fields=["is_active", "notes"])

    for sku, (old, new) in SHORT.items():
        Product.objects.filter(sku=sku, short_description=old).update(short_description=new)
        if Product.objects.filter(sku=sku).exclude(short_description=new).exists():
            logger.warning("0127: %s ficou como estava, porque a descrição dele mudou", sku)

    purchase = apps.get_model("buyman", "Material").objects.filter(sku="BGG", is_active=True)
    if Recipe.objects.filter(output_sku="BGG", is_active=True).exists():
        purchase.update(is_active=False)
    elif purchase.exists():
        logger.warning("0127: a compra da BGG segue ativa, porque a casa não tem ficha ativa dela")
    Product.objects.filter(sku__in=REHEARSAL).update(is_published=False, is_sellable=False)


def _set_allergens(product):
    metadata = product.metadata or {}
    record = {"value": ALLERGENS, "source": "manual", "reviewed": True}
    product.metadata = {**metadata, "attributes": {**(metadata.get("attributes") or {}), "alergenos": record}}


class Migration(migrations.Migration):
    dependencies = [
        ("backstage", "0126_campagne_passas_castanhas"),
        ("craftsman", "0024_alter_recipeitem_usable_factor"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
