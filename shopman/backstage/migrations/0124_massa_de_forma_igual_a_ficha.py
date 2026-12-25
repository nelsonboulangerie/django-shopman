"""A versão publicada da Massa de Forma volta a ser a ficha em uso (DEV-2026-1647).

A versão 2 guarda o yudane só como proporção: 10,204%. Em setembro isso era a farinha de
dentro do yudane sobre a farinha total. ``craftsman.0020`` levou o número para o formato
novo, onde ele é o peso do yudane inteiro, e a tela passou a dizer metade. A impressão
digital é de antes, ainda confere, e por isso a ``0119`` pulou esta receita. A ficha não
muda, e a versão 2 fica no histórico. Só age sobre a ficha e a versão medidas em
24/12/2026, e diz no log a linha e o campo quando não age; o reverse é inerte.
"""

import logging
from decimal import Decimal

from django.db import migrations, models

logger = logging.getLogger(__name__)

REF, VERSION, PROPORTION = "massa-forma", 2, "10.204"
# As linhas do alpha em 24/12/2026, na ordem: insumo, gramas e o ``meta`` inteiro.
MEASURED = (
    ("FARINHA-ANACONDA-PREMIUM", "4400", {"diet": "vegan", "label": "Farinha de trigo T55", "allergens": ["glúten"],
     "nutrition": {"fiber_g": 2.7, "sugars_g": 0.3, "sodium_mg": 2, "proteins_g": 10, "energy_kcal": 364, "total_fat_g": 1.0, "trans_fat_g": 0, "carbohydrates_g": 76, "saturated_fat_g": 0.2}}),
    ("LEITE-INTEGRAL-A", "1854", {"diet": "vegetarian", "label": "Leite integral", "allergens": ["leite"],
     "nutrition": {"fiber_g": 0, "sugars_g": 4.8, "sodium_mg": 40, "proteins_g": 3.2, "energy_kcal": 61, "total_fat_g": 3.3, "trans_fat_g": 0.1, "carbohydrates_g": 4.8, "saturated_fat_g": 1.9},
     "density_g_per_ml": 1.03}),
    ("MANTEIGA-PRESIDENT-SEM-SAL", "700", {"diet": "vegetarian", "label": "Manteiga francesa", "allergens": ["leite"],
     "nutrition": {"fiber_g": 0, "sugars_g": 0.1, "sodium_mg": 11, "proteins_g": 0.9, "energy_kcal": 717, "total_fat_g": 81, "trans_fat_g": 3.3, "carbohydrates_g": 0.1, "saturated_fat_g": 51}}),
    ("ACUCAR-CRISTAL", "350", {"diet": "vegan", "label": "Açúcar", "allergens": [],
     "nutrition": {"fiber_g": 0, "sugars_g": 100, "sodium_mg": 1, "proteins_g": 0, "energy_kcal": 387, "total_fat_g": 0, "trans_fat_g": 0, "carbohydrates_g": 100, "saturated_fat_g": 0}}),
    ("FERMENTO-BIOLOGICO-FRESCO", "150", {"diet": "vegan", "label": "Fermento biológico", "allergens": [],
     "nutrition": {"fiber_g": 8.1, "sugars_g": 0, "sodium_mg": 30, "proteins_g": 13, "energy_kcal": 105, "total_fat_g": 1.5, "trans_fat_g": 0, "carbohydrates_g": 12, "saturated_fat_g": 0.2}}),
    ("SAL-REFINADO", "100", {"diet": "vegan", "label": "Sal marinho", "allergens": [],
     "nutrition": {"fiber_g": 0, "sugars_g": 0, "sodium_mg": 38758, "proteins_g": 0, "energy_kcal": 0, "total_fat_g": 0, "trans_fat_g": 0, "carbohydrates_g": 0, "saturated_fat_g": 0}}),
    ("YUDANE", "1000", {}),
)
SHEET = {
    sku: {
        "input_sku": sku, "quantity": Decimal(grams), "usable_factor": Decimal("1"), "unit": "g",
        "sort_order": order, "is_optional": False, "meta": meta,
    }
    for order, (sku, grams, meta) in enumerate(MEASURED)
}
REASON = (
    "Lida da ficha que a produção usa em 24/12/2026: 1000 g de yudane e 4400 g de farinha. A versão 2 mostrava "
    "metade do yudane, porque a proporção dela mudou de sentido na conversão de 29/10. A ficha em uso não mudou."
)


def line_fields(model):
    """Os campos da linha, tirados do modelo: todos, menos a chave, a ficha a que ela pertence e as datas."""
    return [
        field.name for field in model._meta.concrete_fields
        if not (field.primary_key or field.is_relation or isinstance(field, models.DateField))
    ]


def differences(sheet):
    """O que a ficha tem de diferente da medida, linha por linha e campo por campo."""
    found, fields = [], line_fields(sheet.items.model)
    lines = {item.input_sku: {name: getattr(item, name) for name in fields} for item in sheet.items.all()}
    for sku in dict.fromkeys([*SHEET, *lines]):
        if sku not in lines:
            found.append(f"{sku}: input_sku saiu da ficha")
        elif sku not in SHEET:
            found.append(f"{sku}: input_sku não estava na ficha medida")
        else:
            found += [
                f"{sku}: {name} é {lines[sku][name]!r}, esperado {SHEET[sku].get(name)!r}"
                for name in fields if lines[sku][name] != SHEET[sku].get(name)
            ]
    return found


def forwards(apps, schema_editor):
    sheet = apps.get_model("craftsman", "Recipe").objects.filter(ref=REF, is_active=True).first()
    entry = apps.get_model("craftsman", "RecipeEntry").objects.filter(ref=REF).select_related("current_version").first()
    if sheet is None and entry is None:
        return  # Banco sem esta receita (instalação nova): não há o que consertar nem o que avisar.
    version = entry.current_version if entry is not None else None
    formula = (version.formula if version is not None else None) or {}
    yudane = next((line.get("quantity") or {} for line in formula.get("ingredients") or [] if line.get("sku") == "YUDANE"), {})
    found = ["sem ficha ativa"] if sheet is None else differences(sheet)
    if version is None or version.number != VERSION:
        found.append(f"versão em uso é {version.number if version is not None else None}, esperada {VERSION}")
    elif (yudane.get("kind"), str(yudane.get("target"))) != ("ratio", PROPORTION):
        found.append(f"YUDANE da versão {VERSION} é {yudane}, esperado {PROPORTION}%")
    if found:
        logger.warning("0124: a Massa de Forma não foi corrigida na tela, porque mudou desde 24/12/2026: %s", "; ".join(found))
        return

    from shopman.backstage.services.recipe_book import version_from_sheet

    # A digital provava "a versão é a ficha" antes da conversão. Hoje ela só faria pular a leitura.
    version.meta = {key: value for key, value in (version.meta or {}).items() if key != "execution_digest"}
    version.save(update_fields=["meta"])
    version_from_sheet(sheet, reason=REASON)


class Migration(migrations.Migration):
    dependencies = [
        ("backstage", "0123_baguete_gergelim_rende_uma_peca"),
        ("craftsman", "0024_alter_recipeitem_usable_factor"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
