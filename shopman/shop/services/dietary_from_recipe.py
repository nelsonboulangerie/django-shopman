"""Deriva os atributos ``alergenos`` e ``dieta`` do produto a partir da Recipe.

Mirror of :mod:`shopman.shop.services.nutrition_from_recipe`, for the
dietary axis that ADR-008 deliberately postponed (nutrients are an
arithmetic sum; allergens are a *union* and require per-insumo flags).

Design
------
- Product is the surface. The storefront reads
  os atributos ``alergenos`` / ``dieta`` do registro, pelo service
  (see :mod:`shopman.shop.policies.dietary`); it never imports
  Craftsman.
- When a Recipe is active and its ``output_sku`` matches a Product SKU,
  this service unions the dietary profile of every leaf insumo
  (:class:`shopman.craftsman.dietary.IngredientDietary`) and writes the
  result back onto the Product. Called from the same Recipe ``post_save``
  signal as the nutrition derivation (``shop.apps`` wires it).
- Idempotente e **recusa sobrescrever o que o gestor escreveu**. Quem diz isso
  é a PROVENIÊNCIA do valor (``source``), não mais um sentinela à parte:
  ``manual`` bloqueia, ``recipe`` é recalculável, ausente é preenchível — a
  ficha, que é a fonte da verdade, ganha.
- Carimba a versão de origem em ``metadata['derived_from']['dietary']``
  (:mod:`shopman.shop.services.derived_provenance`), pelo mesmo motivo da
  nutrição: alérgeno que veio de uma versão antiga é promessa velha, e sem o
  carimbo ninguém consegue perguntar de qual versão ele veio.
- Bundles (``is_bundle=True``) are skipped, like nutrition.
- **Safety:** allergen labelling is materialized only when *every* leaf
  insumo declares a dietary profile. A single undeclared insumo means we
  cannot guarantee what is absent, so we leave whatever is there untouched
  rather than risk an under-reported allergen or a false "sem X" claim.

O ``dieta`` derivado tem UM termo: ``100% vegetal``. Os avisos de preferência
da loja (contém glúten, contém lactose) vêm do campo de ALÉRGENOS, não daqui —
e afirmação de ausência que a casa não pode honrar não é derivada de propósito.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from shopman.craftsman.dietary import (
    DIET_ANIMAL,
    DIET_VEGAN,
    DIET_VEGETARIAN,
    IngredientDietary,
)
from shopman.offerman.models import Product

from shopman.shop.services.derived_provenance import (
    FACT_DIETARY,
    build_recipe_stamp,
    read_stamp,
    stamp_moved,
    with_stamp,
)

logger = logging.getLogger(__name__)

#: O que, no vocabulário dos insumos, significa LEITE — e portanto lactose.
#:
#: ⚠️ Não há `GLUTEN_TOKENS` gêmeo, e a ausência é deliberada: a casa não afirma
#: ausência de glúten em produto nenhum (sem linha segregada, e sem intenção de
#: ter). Ver `shop/legal_parameters.py::declaracao_gluten`.
LACTOSE_TOKENS = frozenset({"lactose", "leite", "laticínios", "laticinios", "manteiga"})

# Allergen tokens that defeat a free-from claim. Matched case-insensitively
# against the unioned allergen list. Kept aligned with the storefront
# preference triggers in ``shop.policies.dietary``.


def aggregate_dietary_from_recipe(product: Product) -> bool:
    """Materialize allergens + dietary_info from the active Recipe.

    Returns ``True`` when the product was updated, ``False`` otherwise
    (no recipe, manual override, bundle, incomplete insumo data, no change).
    Never raises on business conditions — logs and returns ``False``.
    """
    if product.is_bundle:
        logger.debug("dietary_from_recipe: %s is a bundle; skipping.", product.sku)
        return False

    if not recipe_may_overwrite_dietary_attributes(product):
        logger.info(
            "dietary_from_recipe: %s tem valor escrito pelo gestor "
            "(source=manual); não sobrescreve.", product.sku,
        )
        return False

    from shopman.craftsman.services.recipes import get_active_recipe_for_output_sku

    recipe = get_active_recipe_for_output_sku(product.sku)
    if recipe is None:
        return False

    label = derived_label(recipe)
    if label is None:
        return False
    allergens, dietary_info = label["alergenos"], label["dieta"]

    from shopman.shop.services import attributes

    current = dict(product.metadata or {})
    attributes.set(product, "alergenos", allergens, source="recipe", save=False)
    attributes.set(product, "dieta", dietary_info, source="recipe", save=False)

    # Carimbo da origem: mesmo quando alérgeno e dieta não mudam, publicar uma
    # versão nova move a versão de origem, e é isso que a leitura compara.
    # ⚠️ `attributes.set(save=False)` já mutou `product.metadata`; o carimbo
    # entra por cima dela, e `with_stamp` devolve cópia (não muta), então a
    # comparação com `current` continua valendo.
    stamp = build_recipe_stamp(recipe)
    if stamp_moved(read_stamp(product, FACT_DIETARY), stamp):
        product.metadata = with_stamp(product.metadata, FACT_DIETARY, stamp)

    if product.metadata == current:
        return False

    product.save(update_fields=["metadata"])
    logger.info(
        "dietary_from_recipe: %s updated (allergens=%s, dietary_info=%s).",
        product.sku, allergens, dietary_info,
    )
    return True


def derived_label(recipe) -> dict[str, list[str]] | None:
    """``alergenos`` e ``dieta`` que a ficha comprova, ou ``None`` se ela não basta para dizer."""
    from shopman.shop.services.recipe_bom import expand_recipe_items

    items = expand_recipe_items(recipe)
    if not items:
        return None

    profiles, missing = dietary_profiles_for_items(items)
    if missing:
        for input_sku in missing:
            logger.info(
                "dietary_from_recipe: %s has insumo without dietary profile (%s); "
                "skipping (incomplete data is unsafe for allergen labelling).",
                recipe.output_sku, input_sku,
            )
        return None

    allergens = _union_allergens(profiles)
    return {"alergenos": allergens, "dieta": derive_recipe_dietary_claims(profiles, allergens)}


@dataclass(frozen=True)
class AllergenGap:
    """O que a ficha comprova e a lista do produto não diz: alérgeno e os insumos que o trazem."""

    sku: str
    name: str
    missing: dict[str, list[str]]


def allergen_gaps(skus: list[str] | None = None) -> list[AllergenGap]:
    """Produtos à venda cuja lista de alérgenos omite o que a ficha vigente comprova.

    Só FALTA: alérgeno a mais na lista é decisão da casa (a forma untada com óleo de soja,
    por exemplo). Insumo sem perfil não esconde o dos outros: o que já se sabe basta para
    dizer que falta. ``skus`` limita a conferência; ``None`` é o catálogo à venda.
    """
    from shopman.craftsman.services.recipes import get_active_recipe_for_output_sku

    from shopman.shop.services import attributes
    from shopman.shop.services.recipe_bom import expand_recipe_items

    products = Product.objects.filter(is_sellable=True).order_by("sku")
    if skus is not None:
        products = products.filter(sku__in=skus)

    gaps: list[AllergenGap] = []
    for product in products:
        recipe = None if product.is_bundle else get_active_recipe_for_output_sku(product.sku)
        if recipe is None:
            continue
        items = expand_recipe_items(recipe)
        listed = {str(value).lower() for value in attributes.get(product, "alergenos") or ()}
        profiles, _unknown = dietary_profiles_for_items(items)
        missing: dict[str, list[str]] = {
            allergen: [] for allergen in _union_allergens(profiles) if allergen.lower() not in listed
        }
        if not missing:
            continue
        for item in items:
            for profile in dietary_profiles_for_items([item])[0]:
                name = _insumo_name(item)
                for allergen in profile.allergens:
                    if allergen in missing and name not in missing[allergen]:
                        missing[allergen].append(name)
        gaps.append(AllergenGap(sku=product.sku, name=product.name, missing=missing))
    return gaps


def _insumo_name(item) -> str:
    from shopman.buyman.models import Material

    name = Material.objects.filter(sku=item.input_sku).values_list("name", flat=True).first()
    label = item.meta.get("label") if isinstance(item.meta, dict) else ""
    return str(name or label or item.input_sku)


def recipe_diets(skus) -> dict[str, str]:
    """A dieta que a ficha vigente prova, por produto: ``vegan``, ``vegetarian`` ou ``animal``.

    Um insumo de origem animal basta para provar ``animal``, mesmo que falte a dieta de outro. As outras duas pedem
    a dieta de todos; ``""`` é a ficha que não prova nenhuma. Sem ficha ativa, o produto fica fora do retorno.
    Leitura em lote (o cardápio): três consultas, sem gravar.
    """
    from shopman.buyman.models import Material

    materials = {
        sku: metadata["diet"]
        for sku, metadata in Material.objects.filter(metadata__has_key="diet").values_list("sku", "metadata")
        if isinstance(metadata, dict)
    }

    def diet(item):
        if item is None:
            return None
        return materials.get(item.input_sku, item.meta.get("diet") if isinstance(item.meta, dict) else None)

    return {sku: _proven_diet(map(diet, leaves)) for sku, leaves in _recipe_leaves(skus).items()}


def recipe_ingredients(skus) -> dict[str, tuple[str, ...]]:
    """O nome dos insumos da ficha vigente, por produto: o rótulo da linha e o do cadastro de Compras. Só lê."""
    from shopman.buyman.models import Material

    leaves_by_sku = {sku: [item for item in leaves if item] for sku, leaves in _recipe_leaves(skus).items()}
    inputs = {item.input_sku for leaves in leaves_by_sku.values() for item in leaves}
    names = dict(Material.objects.filter(sku__in=inputs).values_list("sku", "name")) if inputs else {}
    return {
        sku: _names(name for item in leaves for name in (_line_label(item), names.get(item.input_sku)))
        for sku, leaves in leaves_by_sku.items()
    }


def _line_label(item) -> str:
    return str(item.meta.get("label") or "") if isinstance(item.meta, dict) else ""


def _names(names) -> tuple[str, ...]:
    return tuple(dict.fromkeys(name for name in names if name))


def _recipe_leaves(skus) -> dict[str, list]:
    """As linhas de insumo da ficha vigente de cada produto, abertas até o fim. Opcional fica fora.

    ``None`` no lugar da linha é a ficha que volta a si mesma: não prova nada.
    """
    from shopman.craftsman.models import Recipe

    recipes = {
        recipe.output_sku: [item for item in recipe.items.all() if not item.is_optional]
        for recipe in Recipe.objects.filter(is_active=True).prefetch_related("items")
    }

    def leaves(sku: str, path: tuple[str, ...]):
        for item in recipes[sku]:
            if item.input_sku not in recipes:
                yield item
            elif item.input_sku in path:
                yield None
            else:
                yield from leaves(item.input_sku, (*path, item.input_sku))

    return {sku: list(leaves(sku, (sku,))) for sku in set(skus) & recipes.keys()}


def _proven_diet(ingredient_diets) -> str:
    diets = {str(diet or "").strip().lower() for diet in ingredient_diets}
    if DIET_ANIMAL in diets:
        return DIET_ANIMAL
    if diets and diets <= {DIET_VEGAN, DIET_VEGETARIAN}:
        return DIET_VEGETARIAN if DIET_VEGETARIAN in diets else DIET_VEGAN
    return ""


def labels_from_ingredients(ingredients_by_key: dict) -> dict:
    """``{chave: (rótulo, dieta)}`` do que é feito só dos insumos dados (a opção de uma escolha: o que ela gasta).

    O rótulo tem o formato de ``catalog_context.label_attributes``. Só é ``informed`` com ao menos um insumo e com os
    alérgenos de todos no cadastro de Compras; o que um deles declara vale mesmo que falte o de outro.
    """
    from shopman.buyman.models import Material

    skus = {sku for ingredients in ingredients_by_key.values() for sku in ingredients}
    known = dict(Material.objects.filter(sku__in=skus).values_list("sku", "metadata")) if skus else {}
    labels = {}
    for key, ingredients in ingredients_by_key.items():
        profiles = [known[sku] if isinstance(known.get(sku), dict) else {} for sku in ingredients]
        declared = [profile["allergens"] for profile in profiles if isinstance(profile.get("allergens"), list)]
        labels[key] = {
            "allergens": tuple(dict.fromkeys(str(name) for names in declared for name in names if name)),
            "allergens_status": "informed" if declared and len(declared) == len(profiles) else "unknown",
            "allergens_may_contain": (),
            "dietary_info": (),
        }, _proven_diet(profile.get("diet") for profile in profiles)
    return labels


def dietary_profiles_for_items(items) -> tuple[list[IngredientDietary], list[str]]:
    """Perfis efetivos das folhas, com o Material sobre o snapshot da ficha.

    ``RecipeItem.meta`` continua sendo o snapshot publicável e o fallback.
    Quando o cadastro do insumo declara ``allergens`` ou ``diet``, esses campos
    vencem individualmente. Assim a curadoria por GTIN corrige o rótulo sem
    reescrever receitas, mas uma folha sem ``diet`` continua bloqueando tudo.
    """
    from shopman.buyman.models import Material

    items = list(items)
    skus = {item.input_sku for item in items}
    material_meta = {
        sku: metadata or {}
        for sku, metadata in Material.objects.filter(sku__in=skus).values_list("sku", "metadata")
    }
    profiles: list[IngredientDietary] = []
    missing: list[str] = []
    for item in items:
        effective = dict(item.meta) if isinstance(item.meta, dict) else {}
        current = material_meta.get(item.input_sku, {})
        for key in ("allergens", "diet"):
            if key in current:
                effective[key] = current[key]
        profile = IngredientDietary.from_meta(effective)
        if profile is None:
            missing.append(item.input_sku)
        else:
            profiles.append(profile)
    return profiles, missing


# ──────────────────────────────────────────────────────────────────────
# Internals
# ──────────────────────────────────────────────────────────────────────


def recipe_may_overwrite_dietary_attributes(product) -> bool:
    """Se a ficha técnica pode sobrescrever o que está gravado.

    Era o sentinela `metadata["dietary_auto_filled"]`; agora é a **proveniência
    do próprio valor**, que é onde essa informação sempre pertenceu: valor que o
    gestor escreveu (`source="manual"`) manda; valor que veio da ficha
    (`source="recipe"`) é recalculável. Sem valor nenhum, não há o que proteger.
    """
    from shopman.shop.services import attributes

    for ref in ("alergenos", "dieta"):
        if attributes.get(product, ref) is None:
            continue
        if attributes.source(product, ref) != "recipe":
            return False
    return True


def _union_allergens(profiles: list[IngredientDietary]) -> list[str]:
    """Union of insumo allergens, in first-appearance order (heaviest first)."""
    seen: list[str] = []
    for profile in profiles:
        for allergen in profile.allergens:
            if allergen not in seen:
                seen.append(allergen)
    return seen


def derive_recipe_dietary_claims(
    profiles: list[IngredientDietary], allergens: list[str]
) -> list[str]:
    """O que a FÓRMULA permite afirmar — nunca o que o ambiente não garante.

    ⚠️ A linha que separa o que entra do que não entra é
    **composição × contaminação cruzada**, e confundi-las custou uma correção no
    ar (08/09/2026):

    - `100% vegetal` e `vegetariano` são fatos sobre a receita. Só eles sabem
      dizer "não tem NADA de origem animal": mel, banha e gelatina não são
      alergênicos e não aparecem no campo de alérgenos.
    - `sem lactose` é fato sobre a receita **com limiar objetivo na norma**
      (RDC 715/2022: < 100 mg/100 g). Pão de farinha, água, sal e levain está em
      zero. E não conflita com o aviso de traços: intolerância à lactose é
      dose-dependente; alergia à proteína do leite é outra coisa, e é dela que o
      `food_safety_notice` cuida.
    - `sem glúten` **NÃO é derivado, nunca**. Numa casa sem linha segregada — e a
      Nelson não tem nem pretende ter — a afirmação seria sobre o ambiente, não
      sobre a fórmula. É a única da família em que um celíaco pode se machucar,
      e a casa declara o oposto em voz alta.

    Ver `shop/legal_parameters.py`: os números que vêm da lei têm data de
    conferência e catraca.
    """
    diets = {profile.diet for profile in profiles}
    lowered = {a.lower() for a in allergens}
    info: list[str] = []

    if diets <= {DIET_VEGAN}:
        info.append("100% vegetal")
    elif DIET_ANIMAL not in diets:
        info.append("vegetariano")

    if not (lowered & LACTOSE_TOKENS):
        info.append("sem lactose")

    return info
