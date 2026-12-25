"""O recheio de frango leva óleo de girassol; o de soja só unta forma e placa (DEV-2026-1638).

Dono, 24/12/2026. A ficha passa a dizer girassol, e os dois folhados refazem dela o que dizem
ao cliente. A soja sai do "contém" deles porque não é ingrediente; o "pode conter", pela
forma untada, já está gravado (``0121``). O aviso geral e a resposta sobre alérgenos dizem a
soja, com o motivo, e também mostarda e sulfitos. Só muda o que ainda está como estava,
palavra por palavra; o reverse é inerte.
"""

import logging

from django.core.cache import cache
from django.db import migrations

logger = logging.getLogger(__name__)

OLD_OIL, NEW_OIL = "OLEO-SOJA", "OLEO-GIRASSOL"
REASON = (
    "O óleo do recheio é de girassol, não de soja (dono, 24/12/2026). A quantidade não mudou. "
    "O óleo de soja só unta formas, placas e caixas de massa."
)
PASTRIES = ("FFGO", "FFGOP")
TEXT = ("Óleo de soja", "Óleo de girassol")

TRACES = (
    "traços de leite, ovos, castanha-do-brasil, castanha de caju, gergelim e pimenta-do-reino.",
    "traços de leite, ovos, castanha-do-brasil, castanha de caju, gergelim, mostarda, sulfitos e pimenta-do-reino.",
)
OPENING = (
    "Somos uma padaria: trabalhamos com farinha de trigo todos os dias. Todos os nossos produtos contêm ou "
    "podem conter glúten, e não temos como assegurar a ausência dele em nenhum item. "
)
GREASE = "Untamos formas, placas e caixas de massa com óleo de soja, então nossas massas podem conter soja. "
KITCHEN = "Produzido em cozinha compartilhada, pode conter ainda "
NOTICE = (OPENING + KITCHEN + TRACES[0], OPENING + GREASE + KITCHEN + TRACES[1])

FAQ_OPENING = (
    "Não temos. Somos uma padaria e trabalhamos com farinha de trigo todos os dias, então todos os nossos "
    "produtos contêm ou podem conter glúten. "
)
FAQ_KITCHEN = "A produção é feita em cozinha compartilhada, e os produtos podem conter "
FAQ_CLOSING = (
    " Na página de cada produto, em Ingredientes e restrições, listamos os ingredientes e os alérgenos declarados."
)
ANSWER = (
    FAQ_OPENING + FAQ_KITCHEN + TRACES[0] + FAQ_CLOSING,
    FAQ_OPENING + GREASE + FAQ_KITCHEN + TRACES[1] + FAQ_CLOSING,
)
SEARCH_TERMS = ("soja", "mostarda", "sulfitos")


def forwards(apps, schema_editor):
    Material = apps.get_model("buyman", "Material")
    RecipeItem = apps.get_model("craftsman", "RecipeItem")

    oil = Material.objects.filter(sku=NEW_OIL).first()
    line = RecipeItem.objects.filter(
        recipe__ref="recheio-frango", recipe__is_active=True, input_sku=OLD_OIL, quantity=200, unit="g",
    ).select_related("recipe").first()
    if oil is not None and line is not None and not line.recipe.items.filter(input_sku=NEW_OIL).exists():
        from shopman.backstage.services.recipe_book import version_from_sheet

        profile = {key: oil.metadata[key] for key in ("diet", "allergens", "nutrition") if key in (oil.metadata or {})}
        RecipeItem.objects.filter(pk=line.pk).update(input_sku=NEW_OIL, meta={**(line.meta or {}), "label": oil.name, **profile})
        version_from_sheet(line.recipe, reason=REASON)
        _tell_the_customer()

    apps.get_model("shop", "Shop").objects.filter(food_safety_notice=NOTICE[0]).update(food_safety_notice=NOTICE[1])
    for entry in apps.get_model("shop", "FAQEntry").objects.filter(answer=ANSWER[0]):
        known = [term.strip() for term in entry.search_terms.split(",") if term.strip()]
        entry.answer, entry.search_terms = ANSWER[1], ", ".join(dict.fromkeys([*known, *SEARCH_TERMS]))
        entry.save(update_fields=["answer", "search_terms"])
    cache.delete("shop_singleton")


def _tell_the_customer():
    """Alérgeno, ingredientes e tabela saem da ficha; texto preso a uma tabela da casa troca só a palavra.

    Lista de alérgenos escrita à mão fica: no pior caso a loja declara soja a mais, nunca a menos.
    """
    from shopman.offerman.models import Product

    from shopman.shop.services.dietary_from_recipe import (
        aggregate_dietary_from_recipe,
        recipe_may_overwrite_dietary_attributes,
    )
    from shopman.shop.services.nutrition_from_recipe import fill_nutrition_from_recipe

    for product in Product.objects.filter(sku__in=PASTRIES):
        if not recipe_may_overwrite_dietary_attributes(product):
            logger.warning("0122: %s tem alérgeno ou dieta escritos à mão; ficam como estão. Confira a soja.", product.sku)
        aggregate_dietary_from_recipe(product)
        fill_nutrition_from_recipe(product)
        if TEXT[0] in (product.ingredients_text or ""):
            product.ingredients_text = product.ingredients_text.replace(*TEXT)
            product.save(update_fields=["ingredients_text"])


class Migration(migrations.Migration):
    dependencies = [
        ("backstage", "0121_massas_podem_conter_soja"),
        ("buyman", "0014_historicalsuppliermaterialcost"),
        ("offerman", "0007_historicallisting"),
        ("shop", "0158_ficha_em_peca"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
