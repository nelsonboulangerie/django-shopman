"""Preference-aware dietary warnings (WP-5).

Omotenashi: inform, never hide silently. Given the customer's *active* food
preferences and a product's declared ``dietary_info``/``allergens``, surface a
short warning when there's a CLEAR conflict (a known trigger is present). We do
NOT warn on absence of a positive tag — incomplete data must not cry wolf.
Absence is not compatibility either: ``allergens_status`` travels with the list,
the menu filter only keeps ``informed`` items, and :func:`allergens_notice` is
what the product page and the search description say (#5851).

Mapping is conservative and tunable. Source of the dietary attributes will move
to the Recipe/BOM (WP-7); this layer is agnostic to where they come from.
"""

from __future__ import annotations

#: As castanhas do vocabulário do registro (``attribute_defaults.ALERGENOS_CANONICOS``) e o amendoim: alérgeno à
#: parte, mas quem marca "Sem Nozes" conta com ele (#5868). O aviso diz qual é, pelo nome.
_NUTS = {
    "castanhas", "amêndoa", "avelã", "castanha de caju", "castanha do brasil", "macadâmia", "nozes", "pecã",
    "pistache", "pinoli", "amendoim",
}

# pref_key → {triggers: matched against allergens+dietary; safe: dietary tags
# that explicitly clear the restriction; label: pt-BR warning copy, or None for
# one warning per allergen found, by its name; traces: the restriction is an
# allergen's, so a product that MAY contain one of the triggers is not
# compatible either (being vegan is about the recipe, not about traces);
# words: any name with one of these words is a trigger, because the recipe
# brings the supplier's own spelling ("castanha de caju", "lecitina de soja");
# diets: the restriction is answered by what the recipe's ingredients are, so
# the recipe wins over the tag, and without either the answer is "unknown" (#5861)}
_PREF_CONFLICTS: dict[str, dict] = {
    "sem_gluten": {
        "triggers": {"glúten", "gluten", "trigo", "cevada", "centeio"},
        "safe": {"sem glúten", "sem gluten"},
        "label": "Contém glúten",
        "traces": True,
    },
    "sem_lactose": {
        "triggers": {"lactose", "leite", "laticínios"},
        "safe": {"sem lactose"},
        "label": "Contém lactose",
        "traces": True,
    },
    "vegano": {
        "triggers": {"leite", "ovo", "ovos", "mel", "manteiga", "lactose", "peixes", "crustáceos"},
        "safe": {"100% vegetal", "vegano"},
        "label": "Não é vegano",
        "diets": {"vegan"},
    },
    "vegetariano": {
        "triggers": {"peixes", "crustáceos"},
        "safe": {"vegetariano", "vegano", "100% vegetal"},
        "label": "Não é vegetariano",
        "diets": {"vegan", "vegetarian"},
    },
    "sem_nozes": {"triggers": _NUTS, "words": {"castanha", "castanhas"}, "safe": set(), "label": None, "traces": True},
    "sem_ovo": {"triggers": {"ovos"}, "words": {"ovo", "ovos"}, "safe": set(), "label": None, "traces": True},
    "sem_soja": {"triggers": {"soja"}, "words": {"soja"}, "safe": set(), "label": None, "traces": True},
}


#: The preferences could not be read (``active_prefs is None``): every reader says so on the product, and nothing passes
#: as compatible (#5957). An empty set is another fact: the customer marked nothing.
PREFERENCES_UNREAD = "Não conseguimos ler suas restrições agora"


def _avoided(spec: dict, names) -> tuple[str, ...]:
    """The names this restriction avoids, whatever the hyphen or the supplier's own spelling."""
    folded = {str(name): str(name).strip().lower().replace("-", " ") for name in names or ()}
    return tuple(name for name, fold in folded.items()
                 if fold in spec["triggers"] or spec.get("words", set()) & set(fold.split()))


def dietary_warnings(
    active_prefs,
    *,
    dietary_info=(),
    allergens=(),
    recipe_diet: str | None = None,
) -> tuple[str, ...]:
    """Warnings for a product given the customer's active food preferences.

    Empty when there is no logged-in preference or no clear conflict; ``None`` (unread) is never empty.
    ``recipe_diet`` is the diet the product's recipe proves (``catalog_context.recipe_diets``); "" when the recipe proves none, ``None`` without a recipe.
    """
    if active_prefs is None:
        return (PREFERENCES_UNREAD,)
    if not active_prefs:
        return ()

    diet = {str(d).strip().lower() for d in (dietary_info or ())}
    warnings: list[str] = []
    for pref in active_prefs:
        spec = _PREF_CONFLICTS.get(pref)
        if not spec:
            continue
        if recipe_diet and "diets" in spec and recipe_diet not in spec["diets"]:
            warnings.append(spec["label"])
            continue
        if spec.get("safe") and (spec["safe"] & diet) and not ("diets" in spec and recipe_diet == ""):
            continue  # product explicitly declares it's compatible
        found = _avoided(spec, allergens)
        if spec["label"] and (found or spec["triggers"] & diet):
            warnings.append(spec["label"])
        elif not spec["label"]:
            warnings.extend(f"Contém {name}" for name in found)
    return tuple(warnings)


def has_restriction(active_prefs) -> bool:
    """Whether the customer marked something the menu filter can answer: it is what puts the filter on the screen (#5866)."""
    return any(pref in _PREF_CONFLICTS for pref in active_prefs or ())


def asks_diet(active_prefs) -> bool:
    """Whether the customer marked a restriction that only the diet of the ingredients answers."""
    return any("diets" in _PREF_CONFLICTS.get(pref, {}) for pref in active_prefs or ())


def diet_unknown(active_prefs, *, dietary_info=(), recipe_diet: str | None = None) -> bool:
    """The customer avoids meat (or anything animal) and nobody answers for the product: the recipe does not prove
    its diet or, without a recipe, there is no diet tag."""
    diet = {str(d).strip().lower() for d in (dietary_info or ())}
    specs = [spec for pref in active_prefs or () if "diets" in (spec := _PREF_CONFLICTS.get(pref, {}))]
    return any(recipe_diet == "" or (recipe_diet is None and not spec["safe"] & diet) for spec in specs)


#: What nobody informed about the product, on the badge of who marked a restriction: silence would read as "does not
#: have it" (#5868).
_MISSING_ALLERGENS = {"partial": "Lista de alérgenos incompleta", "unknown": "Alérgenos não informados"}


def missing_information(active_prefs, *, allergens_status: str, dietary_info=(), recipe_diet: str | None = None) -> tuple[str, ...]:
    """What the store does not know about the product and the customer's restriction depends on."""
    if not has_restriction(active_prefs):
        return ()
    marks = ("Dieta não informada",) if diet_unknown(active_prefs, dietary_info=dietary_info, recipe_diet=recipe_diet) else ()
    return (*marks, *((_MISSING_ALLERGENS[allergens_status],) if allergens_status in _MISSING_ALLERGENS else ()))


def product_notices(active_prefs, label: dict, recipe_diet: str | None = None) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """``(warnings, missing)`` of one product, from its ``catalog_context.label_attributes``: contains, may contain, and
    what nobody informed. Both empty is the only silence, and it means the list was checked and has no conflict."""
    found = dietary_warnings(
        active_prefs, dietary_info=label["dietary_info"], allergens=label["allergens"], recipe_diet=recipe_diet)
    traces = may_contain_conflicts(active_prefs, label["allergens_may_contain"])
    missing = missing_information(
        active_prefs, allergens_status=label["allergens_status"], dietary_info=label["dietary_info"], recipe_diet=recipe_diet)
    return (*found, *(f"Pode conter {name}" for name in traces)), missing


def choice_notices(active_prefs, parts) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """``product_notices`` of what is in the cart: the product plus each chosen option, as ``(label, recipe_diet)``.

    Each part answers for itself, because the product's "100% vegetal" says nothing about the cream of the option.
    What one part contains is not repeated as what another may contain.
    """
    contained = {name.lower() for label, _diet in parts for name in label["allergens"]}
    found: dict[str, None] = {}
    missing: dict[str, None] = {}
    for label, diet in parts:
        traces = tuple(name for name in label["allergens_may_contain"] if name.lower() not in contained)
        warnings, unknown = product_notices(active_prefs, {**label, "allergens_may_contain": traces}, diet)
        found |= dict.fromkeys(warnings)
        missing |= dict.fromkeys(unknown)
    return tuple(found), tuple(missing)


def may_contain_conflicts(active_prefs, may_contain) -> tuple[str, ...]:
    """What the product may contain and the customer avoids, by name.

    A "sem lactose" tag does not clear it: the tag speaks of the recipe, not of the shared kitchen.
    """
    specs = [spec for pref in active_prefs or () if (spec := _PREF_CONFLICTS.get(pref, {})).get("traces")]
    return tuple(name for name in may_contain if any(_avoided(spec, [name]) for spec in specs))


def may_contain_notice(names) -> str:
    """A linha do contato na produção, separada do que o produto contém; vazia sem a informação."""
    return f"Pode conter: {', '.join(names)}." if names else ""


def allergens_notice(status: str) -> str:
    """O que a loja diz quando a lista de alérgenos não responde por si; vazio quando ela foi conferida."""
    if status == "informed":
        return ""
    subject = "Outros alérgenos" if status == "partial" else "Alérgenos"
    return f"{subject}: não informado. Pergunte à equipe."
