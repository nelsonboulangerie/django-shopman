"""O ovo do croque é o caipira vermelho, outro insumo e outro custo (DEV-2026-2054).

Dono, 29/12/2026: "No Croque, normalmente usamos ovos caipiras vermelhos". O Croque Madame, o
Croque Complet e o adicional Ovo frito passam a gastar ``OVO-CAIPIRA``; massas e cremes seguem
em ``OVOS``. Só o insumo muda: a linha guarda quantidade, alérgeno e o nome que o cliente lê,
"Ovos". Só troca o que ainda está em ``OVOS`` com 50 g; o resto fica e vai para o log. O custo
entra pelo Compras. A volta devolve o consumo e deixa o insumo no cadastro, que a essa altura
pode ter custo e estoque.
"""

import logging
from decimal import Decimal, InvalidOperation

from django.db import migrations

logger = logging.getLogger(__name__)

BOX_EGG, FREE_RANGE = "OVOS", "OVO-CAIPIRA"
NAME, LABEL = "Ovo caipira vermelho", "Ovos"
GRAMS = Decimal("50")
PROFILE = ("diet", "allergens", "nutrition")
SHEETS = ("croque-madame", "croque-complet")
SANDWICH, OPTION = "CQMO", "ovo-frito"
REASON = (
    "O ovo do croque é o caipira vermelho (dono, 29/12/2026). A quantidade não mudou. "
    "As massas e os cremes seguem com o ovo de caixa."
)
UNDONE = "A troca pelo ovo caipira foi desfeita: a ficha volta ao ovo de caixa. A quantidade não mudou."


def register(apps) -> bool:
    """O insumo novo com o perfil do ovo de caixa. ``False`` se a ficha não pode contar com ele."""
    Material = apps.get_model("buyman", "Material")
    egg = Material.objects.filter(sku=BOX_EGG).first()
    if egg is None:
        return False  # Banco sem os insumos da casa: quem os cria é o seed.
    profile = {key: egg.metadata[key] for key in PROFILE if key in (egg.metadata or {})}
    free_range, _created = Material.objects.get_or_create(
        sku=FREE_RANGE,
        defaults={
            "name": NAME, "unit": egg.unit, "shelf_life_days": egg.shelf_life_days, "metadata": {"label": LABEL, **profile},
        },
    )
    if free_range.unit != "g" or "ovos" not in ((free_range.metadata or {}).get("allergens") or []):
        logger.warning("0135: %s não conta em gramas ou não declara o alérgeno ovos; nada foi trocado.", FREE_RANGE)
        return False
    apps.get_model("buyman", "MaterialConversion").objects.get_or_create(
        material=free_range, supplier=None, label="Ovo",
        defaults={"to_base_factor": GRAMS, "kind": "approximate", "source": "estimate"},
    )
    return True


def is_one_egg(quantity, unit) -> bool:
    try:
        return unit == "g" and Decimal(str(quantity)) == GRAMS
    except InvalidOperation:
        return False


def swap(apps, source: str, target: str, reason: str) -> None:
    sheets = apps.get_model("craftsman", "Recipe").objects.filter(ref__in=SHEETS)
    for sheet in sheets:
        eggs = [item for item in sheet.items.all() if item.input_sku in (source, target)]
        if [item.input_sku for item in eggs] == [target]:
            continue
        if not sheet.is_active or len(eggs) != 1 or not is_one_egg(eggs[0].quantity, eggs[0].unit):
            found = ", ".join(f"{item.input_sku} {item.quantity} {item.unit}" for item in eggs) or "sem ovo"
            logger.warning("0135: a ficha %s ficou como estava (ativa: %s; %s).", sheet.ref, sheet.is_active, found)
            continue
        from shopman.backstage.services.recipe_book import version_from_sheet

        sheet.items.filter(pk=eggs[0].pk).update(input_sku=target)
        version_from_sheet(sheet, reason=reason)

    for product in apps.get_model("offerman", "Product").objects.filter(sku=SANDWICH):
        groups = (product.metadata or {}).get("option_groups") or []
        for option in [option for group in groups for option in group.get("options") or [] if option.get("ref") == OPTION]:
            consumes = option.get("consumes") or []
            if [entry.get("sku") for entry in consumes] == [target]:
                continue
            if len(consumes) != 1 or consumes[0].get("sku") != source or not is_one_egg(consumes[0].get("qty"), consumes[0].get("unit")):
                logger.warning("0135: o adicional %s do %s ficou como estava: %s.", OPTION, SANDWICH, consumes)
                continue
            consumes[0]["sku"] = target
            product.save(update_fields=["metadata"])


def forwards(apps, schema_editor):
    if register(apps):
        swap(apps, BOX_EGG, FREE_RANGE, REASON)


def backwards(apps, schema_editor):
    if apps.get_model("buyman", "Material").objects.filter(sku=BOX_EGG).exists():
        swap(apps, FREE_RANGE, BOX_EGG, UNDONE)


class Migration(migrations.Migration):
    dependencies = [
        ("backstage", "0133_kdsticket_known_notes"),
        ("buyman", "0014_historicalsuppliermaterialcost"),
        ("craftsman", "0024_alter_recipeitem_usable_factor"),
        ("offerman", "0007_historicallisting"),
    ]

    operations = [migrations.RunPython(forwards, backwards)]
