"""O que a casa assa pode conter soja, pela forma untada (DEV-2026-1643).

Dono, 24/12/2026: o óleo de soja unta formas, placas e caixas de massa, e "basicamente todas
as massas podem ter contato com Soja". É "pode conter", não ingrediente: a lista do que o
produto contém não muda aqui, e o que a casa já declarou em "pode conter" fica. O reverse é inerte.
"""

from django.db import migrations

SOY = "soja"
#: Todo assado da casa, os montados com pão da casa e os pacotes.
BAKED = """
    BAT BGG BGGP BGL BIAM BICH BIES BRBB BRBB2 BRBBP BRCH BRNT BRRSN CHLH CI CIP CIQ CN CO COC COE CPBG CPG
    CPR CPX CQCOM CQMA CQMO CRO CRP CRPQ DELI FENDU FFGO FFGOP FOA FOAP FOB FOBP FOC FOCP FORMA HOD HODP HOL
    HOL4 HOLP ITA JB JO KUBB KUP MA MDLN MELON MELSA MIB PCHOC PERDU PIT PIT4 PORQ QJQT TABAT TRABB TRADI URS
""".split()


def forwards(apps, schema_editor):
    products = list(apps.get_model("offerman", "Product").objects.filter(sku__in=BAKED))
    if not products:
        return
    from shopman.shop.services import attributes

    for product in products:
        attributes.add_may_contain(product, SOY)


class Migration(migrations.Migration):
    dependencies = [
        ("backstage", "0120_peso_e_texto_que_o_seed_ja_corrigiu"),
        ("offerman", "0007_historicallisting"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
