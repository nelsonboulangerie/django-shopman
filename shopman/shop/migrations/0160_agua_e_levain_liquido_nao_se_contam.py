"""A água do filtro e o levain líquido não se compram nem se contam (DEV-2026-1672).

Os dois estão em fichas ativas sem fornecedor nem custo: travavam o lote por falta quando o saldo de
abertura acabava, e deixavam o custo da fornada em aberto. A marca vai no cadastro do insumo. Só
entra em quem não tem fornecedor nem custo: se a casa passou a comprar, fica como está.
"""

from django.db import migrations

SKUS = ("AGUA-FILTRADA", "LEVAIN-LIQUIDO")


def forwards(apps, schema_editor):
    Material = apps.get_model("buyman", "Material")
    Cost = apps.get_model("buyman", "SupplierMaterialCost")
    for material in Material.objects.filter(sku__in=SKUS):
        metadata = dict(material.metadata or {})
        bought = metadata.get("supplier") or metadata.get("alt_suppliers") or Cost.objects.filter(material=material).exists()
        if "uncounted" in metadata or bought:
            continue
        material.metadata = {**metadata, "uncounted": True}
        material.save(update_fields=["metadata"])


class Migration(migrations.Migration):
    dependencies = [
        ("shop", "0159_xepa_na_ultima_meia_hora"),
        ("buyman", "0014_historicalsuppliermaterialcost"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
