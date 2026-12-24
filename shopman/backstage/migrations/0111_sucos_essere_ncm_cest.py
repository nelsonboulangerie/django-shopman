"""Os seis sucos Éssere 300ml ganham o NCM de cada fruta e o CEST (DEV-2026-1598).

O banco vivo recebe o que o seed aplica pela tabela ``GROCERY``, só nestes seis SKUs e só no
``metadata``: preço, publicação e canal não mudam. Vale a regra do comando: só o perfil sem ST
e sem CEST é reclassificado (curadoria do gestor fica). O reverse é inerte.
"""

from django.db import migrations

#: SKU -> (NCM, GTIN da NF-e). Fontes em ``FISCAL_NOTES["sucos_essere"]``.
JUICES = {
    "SUCO-ABACAXI-ESSERE-300": ("20094100", "751320763693"),
    "SUCO-GOIABA-ESSERE-300": ("20098990", "751320453648"),
    "SUCO-LARANJA-ESSERE-300": ("20091200", "751320341617"),
    "SUCO-MACA-ESSERE-300": ("20097100", "751320453600"),
    "SUCO-MARACUJA-ESSERE-300": ("20098913", "751320763686"),
    "SUCO-UVA-ESSERE-300": ("20096100", "751320341631"),
}
CEST = "1701000"


def forwards(apps, schema_editor):
    Product = apps.get_model("offerman", "Product")

    for product in Product.objects.filter(sku__in=JUICES):
        ncm, gtin = JUICES[product.sku]
        metadata = dict(product.metadata or {})
        fiscal = dict(metadata.get("fiscal") or {})
        if fiscal.get("profile", "standard") == "standard" and not fiscal.get("cest"):
            metadata["fiscal"] = {**fiscal, "profile": "standard", "ncm": ncm, "unit": "UN", "cest": CEST}
        social = dict(metadata.get("social") or {})
        if not social.get("gtin"):
            metadata["social"] = {**social, "gtin": gtin}
        if metadata != product.metadata:
            Product.objects.filter(pk=product.pk).update(metadata=metadata)


class Migration(migrations.Migration):
    dependencies = [
        ("backstage", "0110_so_no_balcao_e_de_paras_23_12"),
        ("offerman", "0007_historicallisting"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
