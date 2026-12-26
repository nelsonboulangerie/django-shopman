"""Derive Product.ingredients_text + nutrition_facts from a Craftsman Recipe.

Design (see ``docs/decisions/adr-008-pdp-nutrition.md``):

- Product is the surface. Projection reads ``product.ingredients_text``
  and ``product.nutrition_facts`` directly, never imports Craftsman.
- When a Recipe is active and its ``output_sku`` matches a Product SKU,
  this service materializes both fields on the product. Called from:
  - a post_save signal on Recipe (shop.apps wires it);
  - a management command for bulk backfill.
- The service is idempotent and **refuses to overwrite a manual override**.
  The sentinel is ``nutrition_facts["auto_filled"]``: if absent/False,
  the current value is treated as manual and left alone.
- Toda derivação carimba de qual versão da ficha ela veio
  (:mod:`shopman.shop.services.derived_provenance`), para o catálogo nunca
  mostrar número velho com cara de atual. O carimbo é gravado mesmo quando os
  números não mudam: publicar uma versão que não altera nutriente ainda move a
  origem, e um carimbo parado deixaria o fato vencido para sempre.
- Bundles (``product.is_bundle=True``) are explicitly skipped — see ADR
  for rationale (summing component nutrition is too fragile for food
  labelling).

Ingredient profile lookup:
- Each ``RecipeItem.meta`` may carry::

      {
          "label": "Farinha de trigo",            # pt-BR, for ingredients_text
          "nutrition": {                           # per 100 g of the insumo
              "energy_kcal": 364,
              "carbohydrates_g": 76,
              ...
          }
      }

  Items without ``nutrition`` are ignored for nutritional totals but
  still contribute to ``ingredients_text``. Sem ``label``, vale o nome que o
  cadastro do insumo dá (``Material.metadata["label"]`` ou ``Material.name``).
  O código do insumo nunca chega ao cliente: sem nome nenhum, o texto fica
  como estava.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass
from decimal import Decimal
from math import ceil
from typing import Any

from django.db import transaction
from shopman.offerman.models import Product
from shopman.offerman.nutrition import NUTRIENT_FIELDS, NutritionFacts

from shopman.shop.services.derived_provenance import (
    FACT_NUTRITION,
    build_recipe_stamp,
    read_stamp,
    stamp_moved,
    with_stamp,
)
from shopman.shop.services.recipe_bom import item_quantity_grams, skus_made_with

logger = logging.getLogger(__name__)

#: ``Product.metadata``: o texto do produto e o da ficha, na última vez em que foram vistos juntos.
CHECKED_KEY = "ingredients_checked"


def fill_nutrition_from_recipe(product: Product) -> bool:
    """Materialize ingredients_text + nutrition_facts from the active Recipe.

    Returns ``True`` when the product was updated, ``False`` otherwise
    (no recipe, manual override present, bundle, etc.). Never raises on
    business conditions — logs and returns False.
    """
    if product.is_bundle:
        logger.debug(
            "nutrition_from_recipe: %s is a bundle; skipping.", product.sku,
        )
        return False

    if not _is_auto_filled(product.nutrition_facts):
        logger.info(
            "nutrition_from_recipe: %s has manual override (auto_filled=False); "
            "skipping.", product.sku,
        )
        return False

    from shopman.craftsman.services.recipes import get_active_recipe_for_output_sku

    recipe = get_active_recipe_for_output_sku(product.sku)
    if recipe is None:
        return False

    from shopman.shop.services.recipe_bom import expand_recipe_items

    items = expand_recipe_items(recipe)
    if not items:
        return False

    ingredients_text = _build_ingredients_text(items)
    nutrition = _sum_nutrition(items, recipe.batch_size, product)

    update_fields: list[str] = []
    if ingredients_text and ingredients_text != product.ingredients_text:
        product.ingredients_text = ingredients_text
        update_fields.append("ingredients_text")
    if nutrition is not None:
        new_dict = asdict(nutrition)
        if new_dict != (product.nutrition_facts or {}):
            product.nutrition_facts = new_dict
            update_fields.append("nutrition_facts")

    # O carimbo anda mesmo quando o número não anda: é ele, e não o valor, que
    # responde "isto veio da versão que está no ar?".
    stamp = build_recipe_stamp(recipe)
    current = read_stamp(product, FACT_NUTRITION)
    if stamp_moved(current, stamp):
        product.metadata = with_stamp(product.metadata, FACT_NUTRITION, stamp)
        update_fields.append("metadata")

    if not update_fields:
        return False

    product.save(update_fields=update_fields)
    logger.info(
        "nutrition_from_recipe: %s updated (%s).",
        product.sku, ", ".join(update_fields),
    )
    return True


def refresh_products_made_with(output_sku: str) -> None:
    """A ficha mudou: refaz o rótulo do produto dela e de todo produto que a leva por dentro.

    Roda depois do commit (``shop.apps``): a tela da ficha e o Admin gravam a ficha ANTES das
    linhas, e a conta feita na hora leria as linhas antigas. Cada produto falha sozinho.
    """
    for product in Product.objects.filter(sku__in=skus_made_with(output_sku)).order_by("sku"):
        try:
            fill_nutrition_from_recipe(product)
        except Exception:
            logger.exception("nutrition_from_recipe: failed for product=%s via=%s", product.sku, output_sku)


@dataclass(frozen=True)
class IngredientTextGap:
    """Produto escrito à mão cuja ficha mudou depois que o texto foi escrito."""

    sku: str
    name: str
    recipe_text: str


def ingredient_text_gaps(skus: list[str] | None = None) -> tuple[list[IngredientTextGap], set[str]]:
    """``(fichas que mudaram agora, SKUs já avisados que ainda esperam alguém conferir)``.

    Texto escrito à mão pode dizer a mesma coisa com outras palavras, então diferença não é defeito.
    O que se avisa é a MUDANÇA: ``Product.metadata["ingredients_checked"]`` guarda o texto do produto e
    o que a ficha dizia quando os dois foram vistos juntos (:func:`mark_ingredients_checked`), ao salvar o
    texto. No texto de antes desta regra, a primeira leitura só guarda. ``skus`` limita a conferência; ``None`` é o catálogo à venda.
    """
    products = Product.objects.filter(is_sellable=True).exclude(ingredients_text="").order_by("sku")
    if skus is not None:
        products = products.filter(sku__in=skus)

    gaps: list[IngredientTextGap] = []
    waiting: set[str] = set()
    for product in products:
        recipe_text = _recipe_text_beside_handwritten(product)
        if not recipe_text:
            continue
        seen = (product.metadata or {}).get(CHECKED_KEY) or {}
        if recipe_text == product.ingredients_text or seen.get("text") != product.ingredients_text:
            mark_ingredients_checked(product.sku, recipe_text)
        elif seen.get("recipe_text") == recipe_text:
            if seen.get("alerted"):
                waiting.add(product.sku)
        else:
            gaps.append(IngredientTextGap(sku=product.sku, name=product.name, recipe_text=recipe_text))
    return gaps, waiting


def remember_recipe_beside_new_text(product: Product) -> None:
    """A pessoa acabou de escrever o texto: guarda o que a ficha diz agora, para avisar já da próxima mudança.

    Roda em todo produto salvo (``shop.apps``), então vale para o Admin e para o Catálogo.
    """
    if ((product.metadata or {}).get(CHECKED_KEY) or {}).get("text") == product.ingredients_text:
        return
    recipe_text = _recipe_text_beside_handwritten(product)
    if recipe_text:
        mark_ingredients_checked(product.sku, recipe_text)
        # A instância em mãos pode ser salva de novo, e não pode apagar o que acabou de ser guardado.
        product.metadata = {**(product.metadata or {}), CHECKED_KEY: {"text": product.ingredients_text, "recipe_text": recipe_text}}


def _recipe_text_beside_handwritten(product: Product) -> str:
    """O texto que a ficha daria a um produto escrito à mão; vazio se ele é automático ou não tem ficha."""
    from shopman.craftsman.services.recipes import get_active_recipe_for_output_sku

    from shopman.shop.services.recipe_bom import expand_recipe_items

    if product.is_bundle or not product.ingredients_text or _is_auto_filled(product.nutrition_facts):
        return ""
    recipe = get_active_recipe_for_output_sku(product.sku)
    return _build_ingredients_text(expand_recipe_items(recipe)) if recipe else ""


def mark_ingredients_checked(sku: str, recipe_text: str, *, alerted: bool = False) -> None:
    """Guarda o texto do produto junto do que a ficha diz agora: daqui para a frente só a mudança avisa.

    ``alerted`` diz que a pessoa foi avisada e o texto ainda é o mesmo: é o que segura o aviso aberto.
    O par já guardado fica: o texto pode ter sido salvo enquanto o aviso saía.
    """
    with transaction.atomic():
        product = Product.objects.select_for_update().filter(sku=sku).first()
        if product is None:
            return
        pair = {"text": product.ingredients_text, "recipe_text": recipe_text}
        seen = (product.metadata or {}).get(CHECKED_KEY) or {}
        if any(seen.get(key) != value for key, value in pair.items()):
            # `update`: a conferência não é edição do produto e não entra no histórico dele.
            Product.objects.filter(pk=product.pk).update(metadata={**(product.metadata or {}), CHECKED_KEY: {**pair, "alerted": True} if alerted else pair})


# ──────────────────────────────────────────────────────────────────────
# Internals
# ──────────────────────────────────────────────────────────────────────


def _is_auto_filled(nutrition_facts: dict[str, Any] | None) -> bool:
    """A blank dict counts as auto-fillable; explicit False blocks."""
    if not nutrition_facts:
        return True
    return bool(nutrition_facts.get("auto_filled", False))


def _build_ingredients_text(items) -> str:
    """Lista legal de ingredientes: cada um uma vez, em ordem decrescente.

    RDC 429/2020 e IN 75/2020 pedem duas coisas do rótulo: nenhum ingrediente
    repetido e ordem decrescente de quantidade. A lista crua do BOM não dá
    nenhuma das duas. Um acabado que leva massa MAIS recheio expande dois
    preparos-base que dividem matéria-prima, então farinha, ovos e manteiga
    chegam aqui duas vezes; e a ordem que vem do BOM compara ``quantity`` sem
    olhar a unidade, então 900 g pareceria maior que 1 kg.

    Por isso a agregação é por ``input_sku`` e a chave de ordenação é a massa
    em gramas — a mesma conversão que a soma nutricional usa. Empate mantém a
    ordem em que o ingrediente apareceu na ficha.

    Linha sem ``meta["label"]`` usa o nome do cadastro do insumo. Sem nome nenhum, devolve vazio
    e o texto do produto fica como estava: o cliente nunca lê o código do insumo.
    """
    names = _names_of_unlabelled(items)
    # input_sku -> {"label": str, "grams": Decimal | None, "position": int}
    aggregated: dict[str, dict[str, Any]] = {}

    for position, item in enumerate(items):
        meta = item.meta if isinstance(item.meta, dict) else {}
        label = (meta.get("label") or "").strip() or names.get(item.input_sku, "")
        if not label:
            logger.warning("nutrition_from_recipe: insumo %s sem nome; o texto de ingredientes fica como está.", item.input_sku)
            return ""
        key = item.input_sku or label
        grams = item_quantity_grams(item)

        entry = aggregated.get(key)
        if entry is None:
            aggregated[key] = {"label": label, "grams": grams, "position": position}
            continue
        if entry["grams"] is None:
            entry["grams"] = grams
        elif grams is not None:
            entry["grams"] += grams

    if not aggregated:
        return ""

    # Sem ponte até grama (volume sem densidade, contagem sem peso unitário)
    # não há como posicionar o ingrediente na ordem decrescente. Ele continua
    # no rótulo — omitir ingrediente de uma lista legal é pior que ordená-lo
    # mal — mas vai para o fim, em ordem de ficha, onde não desloca quem tem
    # massa conhecida. Note que basta UMA ocorrência conversível para o
    # ingrediente voltar à ordenação: a soma parcial subestima a massa, o que
    # ainda diz mais sobre a posição dele do que jogá-lo na cauda.
    entries = list(aggregated.values())
    weighed = [e for e in entries if e["grams"] is not None]
    unweighed = [e for e in entries if e["grams"] is None]
    weighed.sort(key=lambda e: (-e["grams"], e["position"]))
    unweighed.sort(key=lambda e: e["position"])

    return ", ".join(e["label"] for e in weighed + unweighed) + "."


def _names_of_unlabelled(items) -> dict[str, str]:
    from shopman.buyman.models import Material

    skus = {item.input_sku for item in items if not (isinstance(item.meta, dict) and (item.meta.get("label") or "").strip())}
    if not skus:
        return {}
    rows = Material.objects.filter(sku__in=skus).values_list("sku", "name", "metadata")
    return {sku: ((metadata or {}).get("label") or "").strip() or name.strip() for sku, name, metadata in rows}


def _sum_nutrition(items, batch_size: Decimal, product: Product) -> NutritionFacts | None:
    """Sum per-100g insumo profiles into a per-serving dict.

    Math:
    - Each item is converted to grams before the per-unit calculation.
      Volume and unit counts require ``meta["density_g_per_ml"]`` or
      ``meta["unit_weight_g"]`` respectively; otherwise they are ignored
      for nutritional totals because per-100g math would be unsafe.
    - The resulting per-unit mass-in-grams is multiplied by
      ``nutrition_per_100g / 100`` to get absolute grams of each nutrient
      in one produced unit.
    - We then scale to a consumer-friendly serving:
      ``min(100g, product.unit_weight_g)``. A 400g bread is shown per 100g;
      a 50g bread is shown per unit.
    """
    if not items or batch_size <= 0:
        return None

    totals: dict[str, float] = dict.fromkeys(NUTRIENT_FIELDS, 0.0)
    has_any_nutrition = False

    for item in items:
        meta = item.meta if isinstance(item.meta, dict) else {}
        profile = meta.get("nutrition") or {}
        if not profile:
            continue
        item_grams = item_quantity_grams(item)
        if item_grams is None:
            logger.warning(
                "nutrition_from_recipe: skipping %s with unit=%s; grams conversion unavailable.",
                item.input_sku,
                item.unit,
            )
            continue
        has_any_nutrition = True
        grams_per_unit = float(item_grams / batch_size)
        for field in NUTRIENT_FIELDS:
            per_100g = profile.get(field)
            if per_100g is None:
                continue
            try:
                totals[field] += float(per_100g) * (grams_per_unit / 100.0)
            except (TypeError, ValueError):
                # O valor nutricional do insumo não se lê: a tabela do produto soma menos.
                logger.warning("nutrition_from_recipe.value_unreadable field=%s raw=%r", field, per_100g)
                continue

    if not has_any_nutrition:
        return None

    unit_weight_g = int(product.unit_weight_g or 0)
    serving_size_g = min(100, unit_weight_g) if unit_weight_g > 0 else 100
    serving_scale = (serving_size_g / unit_weight_g) if unit_weight_g > 0 else 1.0
    servings_per_container = max(1, ceil(unit_weight_g / serving_size_g)) if unit_weight_g > 0 else 1

    return NutritionFacts(
        serving_size_g=int(serving_size_g),
        servings_per_container=servings_per_container,
        energy_kcal=_round(totals["energy_kcal"] * serving_scale, 0),
        carbohydrates_g=_round(totals["carbohydrates_g"] * serving_scale, 1),
        sugars_g=_round(totals["sugars_g"] * serving_scale, 1),
        proteins_g=_round(totals["proteins_g"] * serving_scale, 1),
        total_fat_g=_round(totals["total_fat_g"] * serving_scale, 1),
        saturated_fat_g=_round(totals["saturated_fat_g"] * serving_scale, 1),
        trans_fat_g=_round(totals["trans_fat_g"] * serving_scale, 2),
        fiber_g=_round(totals["fiber_g"] * serving_scale, 1),
        sodium_mg=_round(totals["sodium_mg"] * serving_scale, 0),
        auto_filled=True,
    )


def _round(value: float, digits: int) -> float | None:
    """Round or return ``None`` when the running sum stayed at 0."""
    if value == 0:
        return None
    return round(value, digits)
