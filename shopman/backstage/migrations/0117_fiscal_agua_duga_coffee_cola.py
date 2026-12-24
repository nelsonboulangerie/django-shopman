"""NCM e CEST de cinco produtos passam ao texto oficial em vigor (DEV-2026-1607).

- Água Prata, com e sem gás: 03.005.00 é só copo plástico; a garrafa é 03.005.04.
- Relish de Pepino Duga: pepino tem NCM próprio, 2001.10.00.
- Berinjela Insalata Duga: conserva da posição 2001, como na nota de compra.
- Coffee Cola: bebida pronta feita no balcão, 2202.99.00 sem CEST, como as outras da casa.

Cada um só muda quando ainda tem o valor de antes, e só o NCM e o CEST: preço, nome,
publicação e canal ficam. O reverse é inerte.
"""

from django.db import migrations

#: sku → ((ncm, cest) de antes, (ncm, cest) de agora). CEST vazio = produto sem CEST.
CHANGES = {
    "AGUA-GAS-PRATA-310": (("22011000", "0300500"), ("22011000", "0300504")),
    "AGUA-MINERAL-PRATA-310": (("22011000", "0300500"), ("22011000", "0300504")),
    "RELISH-PEPINO-DUGA-320": (("20019000", "1709000"), ("20011000", "1709000")),
    "BERINJELA-DUGA-320": (("20059900", "1709200"), ("20019000", "1709000")),
    "COLA": (("21011200", "1701000"), ("22029900", "")),
}


def forwards(apps, schema_editor):
    Product = apps.get_model("offerman", "Product")

    for product in Product.objects.filter(sku__in=CHANGES):
        before, (ncm, cest) = CHANGES[product.sku]
        fiscal = dict((product.metadata or {}).get("fiscal") or {})
        if (fiscal.get("ncm"), fiscal.get("cest")) != before:
            continue
        fiscal["ncm"] = ncm
        if cest:
            fiscal["cest"] = cest
        else:
            del fiscal["cest"]
        Product.objects.filter(pk=product.pk).update(metadata={**product.metadata, "fiscal": fiscal})


class Migration(migrations.Migration):
    dependencies = [
        ("backstage", "0116_fichas_de_quatro_paes_no_banco_vivo"),
        ("offerman", "0007_historicallisting"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
