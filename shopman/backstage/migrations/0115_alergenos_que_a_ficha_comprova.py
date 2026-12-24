"""16 produtos ganham o alérgeno que levam e a lista gravada omitia (DEV-2026-1615).

As nove listas digitadas em 24/09 não acompanharam o conserto do seed em 13/12 (DEV-2026-1158).
As cinco bebidas nunca tiveram lista: a ficha delas virou vigente numa migração, que não dispara
a derivação. Em sete, a linha CONTÉM do texto de ingredientes repetia a falta. Dois vêm da palavra
do dono: o MELSA é montado no melonpan, que leva ovos (21/11), e o RTAT leva nata (24/09).

Cada valor muda só quando ainda é o de antes. A única coisa que sai é a afirmação de vegetal do
RTAT, que a nata contradiz: dieta, descrição e palavra de busca. O reverse é inerte.
"""

from django.db import migrations

GL = ("glúten", "leite")
GLO = ("glúten", "leite", "ovos")

#: sku → (lista de antes, o que entra). ``None`` = produto sem lista gravada.
ALLERGENS = {
    "BICH": (GL, ("ovos",)),
    "BRRSN": (GL, ("ovos",)),
    "DELI": (GL, ("ovos",)),
    "HOD": (GL, ("ovos",)),
    "KUP": (("glúten",), ("leite",)),
    "CQMO": (GL, ("mostarda", "pimenta-do-reino", "sulfitos")),
    "CQMA": (GLO, ("sulfitos",)),
    "CQCOM": (GLO, ("mostarda", "pimenta-do-reino", "sulfitos")),
    "QJQT": (GL, ("sulfitos",)),
    "MELSA": (GL, ("ovos",)),
    "RTAT": ((), ("leite",)),
    **dict.fromkeys(("CAFL", "CHOQ", "MOCHA", "SPMC", "VIEN"), (None, ("leite",))),
}

#: sku → (fim do texto de ingredientes antes, agora).
LINES = {
    "DELI": ("CONTÉM: glúten e leite.", "CONTÉM: glúten, leite e ovos."),
    "HOD": ("CONTÉM: glúten e leite.", "CONTÉM: glúten, leite e ovos."),
    "QJQT": ("CONTÉM: glúten e leite.", "CONTÉM: glúten, leite e sulfitos."),
    "CQMO": ("CONTÉM: glúten e leite.", "CONTÉM: glúten, leite, mostarda, pimenta-do-reino e sulfitos."),
    "CQMA": ("CONTÉM: glúten, leite e ovos.", "CONTÉM: glúten, leite, ovos e sulfitos."),
    "CQCOM": (
        "CONTÉM: glúten, leite e ovos.",
        "CONTÉM: glúten, leite, ovos, mostarda, pimenta-do-reino e sulfitos.",
    ),
    "MELSA": ("CONTÉM: glúten e leite.", "CONTÉM: glúten, leite e ovos."),
    "RTAT": ("cebola, azeite e ervas.", "cebola, nata, azeite e ervas. CONTÉM: leite."),
}

VEGAN = ["100% vegetal"]
RTAT_TEXT = ("Patê vegetal da casa", "Patê de ratatouille da casa")


def forwards(apps, schema_editor):
    Product = apps.get_model("offerman", "Product")
    ContentType = apps.get_model("contenttypes", "ContentType")
    TaggedItem = apps.get_model("taggit", "TaggedItem")

    for product in Product.objects.filter(sku__in=ALLERGENS):
        changes = {}
        before, added = ALLERGENS[product.sku]
        metadata = dict(product.metadata or {})
        attributes = dict(metadata.get("attributes") or {})
        record = attributes.get("alergenos")
        current = None if record is None else tuple(record.get("value") or ())
        if current == before:
            # Sem lista, o valor é o da ficha, e a derivação segue podendo recalculá-lo.
            record = record or {"source": "recipe", "reviewed": False}
            attributes["alergenos"] = {**record, "value": [*(before or ()), *added]}
        if product.sku == "RTAT":
            diet = attributes.get("dieta") or {}
            if diet.get("value") == VEGAN:
                attributes["dieta"] = {**diet, "value": []}
            if product.short_description == RTAT_TEXT[0]:
                changes["short_description"] = RTAT_TEXT[1]
            content_type = ContentType.objects.filter(app_label="offerman", model="product").first()
            TaggedItem.objects.filter(
                content_type=content_type, object_id=product.pk, tag__name="vegetal",
            ).delete()
        if attributes != (metadata.get("attributes") or {}):
            changes["metadata"] = {**metadata, "attributes": attributes}
        old, new = LINES.get(product.sku, ("", ""))
        text = product.ingredients_text or ""
        if old and text.endswith(old):
            changes["ingredients_text"] = text.removesuffix(old) + new
        if changes:
            Product.objects.filter(pk=product.pk).update(**changes)


class Migration(migrations.Migration):
    dependencies = [
        ("backstage", "0114_pain_aux_raisins_brioche"),
        ("offerman", "0007_historicallisting"),
        ("contenttypes", "0002_remove_content_type_name"),
        ("taggit", "0006_rename_taggeditem_content_type_object_id_taggit_tagg_content_8fc721_idx"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
