"""NCM e CEST de 21 produtos passam ao texto oficial em vigor (DEV-2026-1609).

- Tônicas Wewi Original e Rosé: têm quinino, são refrigerante (Decreto 12.709/2025, art. 36),
  em vidro: 03.010.00. O 03.007.00 exclui refrigerante.
- Folhados, madeleine, sanduíches e sobremesas montadas: não são pão, 17.062.01.
- Hot dogs: nenhum CEST do 1601.00.00 os descreve; ficam sem CEST.
- Soda de Laranja: água com gás e xarope, 2202.10.00, sem CEST.

Cada um só muda quando ainda tem o valor de antes, e só o NCM e o CEST: perfil, preço, nome,
publicação e canal ficam. O reverse é inerte.
"""

from django.db import migrations

BAKERY = (
    "CRO", "CRP", "PCHOC", "CRPQ", "BICH", "CN", "MA", "FFGO", "FFGOP", "MDLN",
    "CQMO", "CQMA", "CQCOM", "QJQT", "MELSA", "PERDU",
)

#: sku → ((ncm, cest) de antes, (ncm, cest) de agora). CEST vazio = produto sem CEST.
CHANGES = {
    "TONICA-ORIGINAL-WEWI-255": (("22021000", "0300700"), ("22021000", "0301000")),
    "TONICA-ROSE-WEWI-255": (("22021000", "0300700"), ("22021000", "0301000")),
    **dict.fromkeys(BAKERY, (("19059090", "1706200"), ("19059090", "1706201"))),
    "HOD": (("16010000", "1707600"), ("16010000", "")),
    "HODP": (("16010000", "1707600"), ("16010000", "")),
    "SDLA": (("22029900", ""), ("22021000", "")),
}


def forwards(apps, schema_editor):
    Product = apps.get_model("offerman", "Product")

    for product in Product.objects.filter(sku__in=CHANGES):
        before, (ncm, cest) = CHANGES[product.sku]
        fiscal = dict((product.metadata or {}).get("fiscal") or {})
        if (fiscal.get("ncm") or "", fiscal.pop("cest", None) or "") != before:
            continue
        fiscal["ncm"] = ncm
        if cest:
            fiscal["cest"] = cest
        Product.objects.filter(pk=product.pk).update(metadata={**product.metadata, "fiscal": fiscal})


class Migration(migrations.Migration):
    dependencies = [
        ("backstage", "0114_fiscal_agua_duga_coffee_cola"),
        ("offerman", "0007_historicallisting"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
