"""O alérgeno que falta em dez produtos de revenda, como não revisado (DEV-2026-1648).

Mostarda, queijo, manteiga e tapenade: o próprio produto diz o alérgeno, mas ninguém leu o
rótulo. A lista entra como derivada do catálogo e não revisada, e a loja completa com "Outros
alérgenos: não informado". A Tapenade dizia "conferido, sem alérgenos". O que a casa declarou fica; o
reverse é inerte.
"""

from django.db import migrations

UNREAD_LABEL = {
    "TPND": ("sulfitos",),
    "MOSTARDA-ANCIENNE-MAILLE-210": ("mostarda",),
    "MOSTARDA-DIJON-MAILLE-215": ("mostarda",),
    "MOSTARDA-MEL-MAILLE-215": ("mostarda",),
    "CREME-BRIE-POMERODE-90": ("leite",),
    "CREME-GORGONZOLA-POMERODE-90": ("leite",),
    "CREME-PARMESAO-POMERODE-90": ("leite",),
    "QUEIJO-VALEDOTESTO-POMERODE": ("leite",),
    "QUEIJO-BRIE-ILEDEFRANCE-25": ("leite",),
    "MANTEIGA-SAL-PRESIDENT-200": ("leite",),
}
#: Só a Tapenade tinha lista: vazia, do seed, que se lia "conferido, sem alérgenos".
EMPTY_FROM_SEED = "TPND"


def forwards(apps, schema_editor):
    Product = apps.get_model("offerman", "Product")
    for product in Product.objects.filter(sku__in=UNREAD_LABEL):
        metadata = product.metadata or {}
        attributes = metadata.get("attributes") or {}
        record = attributes.get("alergenos")
        untouched = record is None or (product.sku == EMPTY_FROM_SEED and record.get("value") == [])
        if not untouched:
            continue
        value = {"value": list(UNREAD_LABEL[product.sku]), "source": "derived", "reviewed": False}
        product.metadata = {**metadata, "attributes": {**attributes, "alergenos": value}}
        Product.objects.filter(pk=product.pk).update(metadata=product.metadata)


class Migration(migrations.Migration):
    dependencies = [
        ("backstage", "0128_textos_que_o_seed_ja_trocou"),
        ("offerman", "0007_historicallisting"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
