"""Os quatro refrigerantes Wewi 255ml passam do CEST 03.011.00 para o 03.010.00 (DEV-2026-1602).

O 03.010.00 em vigor é "Refrigerante em vidro descartável", e o 03.011.00 ("demais
refrigerantes") o exclui. Só nestes quatro SKUs e só o CEST, quando ainda é o antigo:
preço, nome, publicação e canal não mudam. O reverse é inerte.
"""

from django.db import migrations

SKUS = (
    "REFRI-GUARANA-WEWI-255",
    "REFRI-LARANJA-WEWI-255",
    "REFRI-LEMONSOUR-WEWI-255",
    "TONICA-GINGER-WEWI-255",
)


def forwards(apps, schema_editor):
    Product = apps.get_model("offerman", "Product")

    for product in Product.objects.filter(sku__in=SKUS):
        fiscal = (product.metadata or {}).get("fiscal") or {}
        if fiscal.get("cest") != "0301100":
            continue
        metadata = {**product.metadata, "fiscal": {**fiscal, "cest": "0301000"}}
        Product.objects.filter(pk=product.pk).update(metadata=metadata)


class Migration(migrations.Migration):
    dependencies = [
        ("backstage", "0112_sucos_essere_cadastro_de_compra"),
        ("offerman", "0007_historicallisting"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
