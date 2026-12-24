"""Cinco sucos Éssere 300ml ganham o cadastro de compra do mesmo SKU (DEV-2026-1600, #5823).

A casa compra os cinco (NF-e da Éssere), e sem ``buyman.Material`` o Compras não recebe a nota.
É o mesmo ``ensure_purchase_record`` que o ``apply_grocery_catalog`` usa no banco novo. Só cria o
que falta: cadastro que já existe fica como está. Sem estoque, custo, pedido nem fornecedor.
O reverse é inerte.
"""

from django.db import migrations

SKUS = (
    "SUCO-ABACAXI-ESSERE-300",
    "SUCO-LARANJA-ESSERE-300",
    "SUCO-MACA-ESSERE-300",
    "SUCO-MARACUJA-ESSERE-300",
    "SUCO-UVA-ESSERE-300",
)


def forwards(apps, schema_editor):
    # O serviço importa os modelos de agora: só entra quando há o que criar (banco novo não tem).
    from shopman.shop.services.sku_records import ensure_purchase_record

    Product = apps.get_model("offerman", "Product")
    Material = apps.get_model("buyman", "Material")

    existing = set(Material.objects.filter(sku__in=SKUS).values_list("sku", flat=True))
    for product in Product.objects.filter(sku__in=SKUS).exclude(sku__in=existing):
        ensure_purchase_record(product)


class Migration(migrations.Migration):
    dependencies = [
        ("backstage", "0111_sucos_essere_ncm_cest"),
        ("offerman", "0007_historicallisting"),
        ("buyman", "0014_historicalsuppliermaterialcost"),
        ("craftsman", "0024_alter_recipeitem_usable_factor"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
