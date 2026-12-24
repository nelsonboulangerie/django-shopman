"""14 produtos ganham o alérgeno que a ficha ativa comprova e a lista gravada omitia (DEV-2026-1615).

As nove listas digitadas em 24/09 não acompanharam o conserto do seed em 13/12 (DEV-2026-1158).
As cinco bebidas nunca tiveram lista: a ficha delas virou vigente numa migração, que não dispara
a derivação. Em seis, a linha CONTÉM do texto de ingredientes repetia a falta.

Só acrescenta: a lista e a linha mudam apenas quando ainda são as de antes, e o resto do texto,
a dieta, o preço e a publicação ficam. O reverse é inerte.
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
}


def forwards(apps, schema_editor):
    Product = apps.get_model("offerman", "Product")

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
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
