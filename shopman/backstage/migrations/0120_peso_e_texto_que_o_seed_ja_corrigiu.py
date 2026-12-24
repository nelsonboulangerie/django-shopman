"""Peso e texto que o seed já corrigiu chegam ao banco vivo.

O seed só roda em banco novo. O peso digitado sai, e o anunciado passa a ser o da ficha
(``shop.services.unit_weight_from_recipe``): o carimbo diz que foi a derivação que o deixou
ali, então mudar a ficha muda o peso. Melonpan e Melon Iced Sando ainda não têm ficha e
ficam sem peso até ela chegar. Cada valor só muda quando ainda é o antigo; o reverse é inerte.
"""

from decimal import Decimal

from django.db import migrations
from django.utils import timezone

#: SKU: (peso digitado, peso que a ficha dá, ficha).
WEIGHTS = {
    "BGL": (230, 142, "baguete-lanche"),
    "BRBB": (100, 50, "brioche-burger-bun"),
    "HOL": (80, 52, "pao-hot-dog"),
    "KUBB": (90, 80, "kuro-pan-burger"),
    "MELON": (100, None, ""),
    "MELSA": (200, None, ""),
}
#: Pacote: (peso digitado, a peça, quantas). Pesa a soma das peças, e a derivação não o toca.
PACKS = {"BRBB2": (200, "BRBB", 2), "HOL4": (320, "HOL", 4)}

#: A tabela nutricional segue a mesma por grama, na porção da peça que se entrega.
BRBB_FACTS = {
    "serving_size_g": 50, "energy_kcal": 165.0, "carbohydrates_g": 23.0, "sugars_g": 4.0, "proteins_g": 4.5,
    "total_fat_g": 6.0, "saturated_fat_g": 3.5, "fiber_g": 0.8, "sodium_mg": 180.0,
}
HOL_FACTS = {
    "serving_size_g": 52, "energy_kcal": 172.0, "carbohydrates_g": 24.1, "sugars_g": 3.9, "proteins_g": 4.6,
    "total_fat_g": 6.2, "saturated_fat_g": 3.6, "fiber_g": 0.8, "sodium_mg": 189.0,
}
#: SKU: (porção antiga, o que muda na tabela).
FACTS = {
    "BGL": (100, {"servings_per_container": 2}),  # 142 g em porções de 100 g, para cima como na derivação
    "BRBB": (100, BRBB_FACTS),
    "HOL": (80, HOL_FACTS),
    "KUBB": (90, {
        "serving_size_g": 80, "energy_kcal": 260.4, "carbohydrates_g": 41.8, "sugars_g": 5.9, "proteins_g": 5.8,
        "total_fat_g": 7.5, "saturated_fat_g": 4.4, "trans_fat_g": 0.21, "fiber_g": 1.8, "sodium_mg": 388.4,
    }),
    "AGUA-MINERAL-PRATA-310": (500, {"serving_size_g": 310, "sodium_mg": 6.2}),
}

#: SKU: {campo: (antigo, novo)}.
TEXTS = {
    "BGL": {"short_description": (
        "Baguete no tamanho de lanche",
        "Baguete no tamanho de lanche, com fermentação 100% natural (levain) e toque de azeite",
    )},
    "JB": {"short_description": (
        "Baguette, manteiga e presunto \u2014 o clássico parisiense",
        "Baguette, manteiga e presunto: o clássico parisiense",
    )},
    "AGUA-MINERAL-PRATA-310": {
        "short_description": ("Água mineral, com ou sem gás", "Água mineral sem gás"),
        "ingredients_text": ("Água mineral natural, com ou sem gás.", "Água mineral natural sem gás."),
    },
}
DIMENSIONS = {
    "BGL": (None, "aprox. 26 x 5 x 4 cm"),
    "AGUA-MINERAL-PRATA-310": ("garrafa 500 ml", "garrafa 310 ml"),
}
BGL_SERVES = {"value": "1 pessoa", "source": "manual", "reviewed": True}
BGL_KEYWORDS = ("pao", "baguete", "levain", "lanche", "individual")
#: A linha de ficha que pede a peça guarda o peso dela (nutrição e peso; fórmula do caderno).
PIECE_WEIGHT_KEYS = ("unit_weight_g", "grams_per_unit")
#: Dono, 21/11/2026: "170g massa ciabatta".
BGL_DOUGH_G = (Decimal("260"), Decimal("170"))
BGL_REASON = "A Baguete Lanche leva 170 g de massa ciabatta, não 260 g (dono, 21/11/2026)."


def forwards(apps, schema_editor):
    Product = apps.get_model("offerman", "Product")
    RecipeItem = apps.get_model("craftsman", "RecipeItem")

    dough = RecipeItem.objects.filter(
        recipe__ref="baguete-lanche", input_sku="MASSA-CIABATTA", unit="g", quantity=BGL_DOUGH_G[0],
    ).select_related("recipe").first()
    if dough is not None:
        from shopman.backstage.services.recipe_book import version_from_sheet

        RecipeItem.objects.filter(pk=dough.pk).update(quantity=BGL_DOUGH_G[1])
        version_from_sheet(dough.recipe, reason=BGL_REASON)

    for product in Product.objects.filter(sku__in={*WEIGHTS, *FACTS, *TEXTS}):
        changes = {field: new for field, (old, new) in TEXTS.get(product.sku, {}).items() if getattr(product, field) == old}
        metadata = dict(product.metadata or {})
        typed, announced, recipe_ref = WEIGHTS.get(product.sku, (product.unit_weight_g, product.unit_weight_g, ""))
        if product.unit_weight_g == typed:
            changes["unit_weight_g"] = announced
            if recipe_ref:
                stamp = {"source": "recipe", "recipe_ref": recipe_ref, "version_ref": "", "by": "",
                         "at": timezone.now().isoformat(), "value": announced}
                metadata["derived_from"] = {**(metadata.get("derived_from") or {}), "unit_weight": stamp}
            portion, facts = FACTS.get(product.sku, (None, {}))
            if facts and (product.nutrition_facts or {}).get("serving_size_g") == portion:
                changes["nutrition_facts"] = {**product.nutrition_facts, **facts}
        old, new = DIMENSIONS.get(product.sku, (None, None))
        if new and metadata.get("approx_dimensions") == old:
            metadata["approx_dimensions"] = new
        attributes = metadata.get("attributes") or {}
        if product.sku == "BGL" and "porcoes" not in attributes:
            metadata["attributes"] = {**attributes, "porcoes": BGL_SERVES}
        if metadata != (product.metadata or {}):
            changes["metadata"] = metadata
        if changes:
            Product.objects.filter(pk=product.pk).update(**changes)
        _carry_piece_weight(RecipeItem, product.sku, typed, changes.get("unit_weight_g", product.unit_weight_g))
        if product.sku == "BGL":
            _tag(apps, product.pk)
    _weigh_packs(Product)


def _weigh_packs(Product):
    """O pacote segue a peça como ela ficou, inclusive a que a casa já tinha editado."""
    for sku, (typed, piece_sku, count) in PACKS.items():
        pack = Product.objects.filter(sku=sku, unit_weight_g=typed).first()
        piece = Product.objects.filter(sku=piece_sku, unit_weight_g__isnull=False).first()
        if pack is None or piece is None:
            continue
        pack.unit_weight_g = count * piece.unit_weight_g
        portion, facts = FACTS[piece_sku]
        portions = [(item.nutrition_facts or {}).get("serving_size_g") for item in (pack, piece)]
        if portions == [portion, facts["serving_size_g"]]:
            pack.nutrition_facts = {**pack.nutrition_facts, **facts}
        pack.save(update_fields=["unit_weight_g", "nutrition_facts"])


def _carry_piece_weight(RecipeItem, sku, old, new):
    """A linha em peça (a BGL do Jambon-Beurre) acompanha o peso; se guarda outro número, fica."""
    if old == new:
        return
    for item in RecipeItem.objects.filter(input_sku=sku, unit="un"):
        meta = dict(item.meta or {})
        if {meta.pop(key, None) for key in PIECE_WEIGHT_KEYS} <= {None, old}:
            item.meta = {**meta, **(dict.fromkeys(PIECE_WEIGHT_KEYS, new) if new else {})}
            item.save(update_fields=["meta"])


def _tag(apps, product_pk):
    """As palavras de busca da Baguete Lanche, só enquanto ela não tem nenhuma."""
    ContentType = apps.get_model("contenttypes", "ContentType")
    Tag = apps.get_model("taggit", "Tag")
    TaggedItem = apps.get_model("taggit", "TaggedItem")
    content_type, _ = ContentType.objects.get_or_create(app_label="offerman", model="product")
    if TaggedItem.objects.filter(content_type=content_type, object_id=product_pk).exists():
        return
    for word in BGL_KEYWORDS:
        tag, _ = Tag.objects.get_or_create(name=word, defaults={"slug": word})
        TaggedItem.objects.create(content_type=content_type, object_id=product_pk, tag=tag)


class Migration(migrations.Migration):
    dependencies = [
        ("backstage", "0119_receitas_iguais_a_ficha_em_uso"),
        ("craftsman", "0024_alter_recipeitem_usable_factor"),
        ("offerman", "0007_historicallisting"),
        ("contenttypes", "0002_remove_content_type_name"),
        ("taggit", "0006_rename_taggeditem_content_type_object_id_taggit_tagg_content_8fc721_idx"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
