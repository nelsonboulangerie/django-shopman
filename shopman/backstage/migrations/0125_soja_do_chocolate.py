"""Soja nos chocolates, por precaução, e a lista que faltava em seis produtos (DEV-2026-1630).

O rótulo dos três chocolates ainda não foi lido, e chocolate industrial costuma levar
lecitina de soja. Até a prova em contrário, o insumo diz soja e os produtos também.
Ciabatta 170g, Ciabatta Quadrado, Mini Pão para Hot Dog e Pita com 4 não tinham lista:
recebem a do pão de mesma massa. Os dois biscoitos, feitos aqui (dono, 24/12/2026), recebem
a que o próprio texto já dizia. Só muda o que ainda está como estava, e diz no log o que deixou.
"""

import logging

from django.db import migrations

logger = logging.getLogger(__name__)

SOY = "soja"
NOTE = "Soja por precaução: rótulo não lido, a confirmar."
CHOCOLATES = ("CHOCOLATE-BATON-MEIOAMARGO", "CHOCOLATE-GOTAS-AOLEITE", "CHOCOLATE-GOTAS-MEIOAMARGO")

GL = ("glúten", "leite")
GLO = ("glúten", "leite", "ovos")
WITH_CHOCOLATE = {
    "BRCH": GLO, "COC": GLO, "COE": GLO,
    "KUP": GL, "KUBB": GL,
    "CAPMO": ("leite",), "CHOQ": ("leite",), "MOCHA": ("leite",),
    # A opção "Chocolate" do Frappé gasta as gotas meio amargo.
    "FRAP": ("leite",),
}
LINE = ("CONTÉM: leite.", "CONTÉM: leite e soja.")

#: pão sem lista → (pão de mesma massa, a lista dele)
SAME_DOUGH = {
    "CIP": ("CI", ("glúten",)),
    "CIQ": ("CI", ("glúten",)),
    "HOLP": ("HOL", GLO),
    "PIT4": ("PIT", ("glúten",)),
}
COOKIES = ("BIAM", "BIES")


def forwards(apps, schema_editor):
    Material = apps.get_model("buyman", "Material")
    Product = apps.get_model("offerman", "Product")

    for material in Material.objects.filter(sku__in=CHOCOLATES):
        metadata = material.metadata or {}
        allergens = metadata.get("allergens") or []
        if SOY not in allergens:
            Material.objects.filter(pk=material.pk).update(
                metadata={**metadata, "allergens": [*allergens, SOY], "allergens_note": NOTE},
            )

    products = {
        product.sku: product
        for product in Product.objects.filter(
            sku__in={*WITH_CHOCOLATE, *SAME_DOUGH, *(sibling for sibling, _ in SAME_DOUGH.values())},
        )
    }

    def allergens_of(sku):
        record = _attributes(products[sku]).get("alergenos") if sku in products else None
        return None if record is None else tuple(record.get("value") or ())

    for sku, before in WITH_CHOCOLATE.items():
        if allergens_of(sku) == before:
            product = products[sku]
            record = {**_attributes(product)["alergenos"], "value": [*before, SOY]}
            _save(Product, product, record)
        elif sku in products and SOY not in (allergens_of(sku) or ()):
            logger.warning("0125: %s usa chocolate e segue sem soja, porque a lista dele mudou: %s", sku, allergens_of(sku))

    for sku, (sibling, allergens) in SAME_DOUGH.items():
        if sku not in products or allergens_of(sku) is not None:
            continue
        if allergens_of(sibling) == allergens:
            _save(Product, products[sku], {"value": list(allergens), "source": "recipe", "reviewed": False})
        else:
            logger.warning("0125: %s segue sem lista de alérgenos, porque a de %s é %s", sku, sibling, allergens_of(sibling))

    for cookie in Product.objects.filter(sku__in=COOKIES):
        if "alergenos" in _attributes(cookie):
            continue
        if not cookie.short_description.endswith("Contém trigo, leite e ovo."):
            logger.warning("0125: %s segue sem lista de alérgenos, porque o texto dele mudou", cookie.sku)
        else:
            _save(Product, cookie, {"value": list(GLO), "source": "manual", "reviewed": True})


def _attributes(product):
    return (product.metadata or {}).get("attributes") or {}


def _save(Product, product, record):
    text = product.ingredients_text or ""
    if SOY in record["value"] and text.endswith(LINE[0]):
        text = text.removesuffix(LINE[0]) + LINE[1]
    Product.objects.filter(pk=product.pk).update(
        metadata={**(product.metadata or {}), "attributes": {**_attributes(product), "alergenos": record}},
        ingredients_text=text,
    )


class Migration(migrations.Migration):
    dependencies = [
        ("backstage", "0124_massa_de_forma_igual_a_ficha"),
        ("buyman", "0014_historicalsuppliermaterialcost"),
        ("offerman", "0007_historicallisting"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
