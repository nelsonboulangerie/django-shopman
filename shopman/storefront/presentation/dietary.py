"""As frases da restrição alimentar na loja (WP-5).

Omotenashi: avisar, nunca esconder em silêncio. Quem decide se o item leva, pode levar, não leva ou se ninguém sabe é
``shop.policies.dietary``; aqui a resposta vira o selo do cardápio, da página e da sacola.
"""

from __future__ import annotations

from dataclasses import replace
from typing import NamedTuple

from shopman.shop.policies import dietary

#: The preferences could not be read (``active_prefs is None``): every reader says so on the product, and nothing passes
#: as compatible (#5957). An empty set is another fact: the customer marked nothing.
PREFERENCES_UNREAD = "Não conseguimos ler suas restrições agora"

#: One phrase for the restriction; the ones left out are an allergen's, and warn by the name of each one found.
_CONFLICTS = {
    "sem_gluten": "Contém glúten", "sem_lactose": "Contém lactose",
    "vegano": "Não é vegano", "vegetariano": "Não é vegetariano",
}
#: What nobody informed: silence would read as "does not have it" (#5868).
_MISSING = {
    dietary.MISSING_DIET: "Dieta não informada",
    dietary.MISSING_PARTIAL_LIST: "Lista de alérgenos incompleta",
    dietary.MISSING_LIST: "Alérgenos não informados",
}


class DietaryNotices(NamedTuple):
    """What the customer who marked a restriction reads on the item, and the answer the menu filter goes by."""

    warnings: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()
    may_contain: tuple[str, ...] = ()
    diet_unknown: bool = False
    answer: str = dietary.UNKNOWN


def dietary_notices(active_prefs, parts) -> DietaryNotices:
    """The badges of the item: ``parts`` is the product and each chosen option, as ``(label, recipe_diet)``.

    No badge is the only silence, and it means the list was checked and has no conflict.
    """
    if active_prefs is None:
        return DietaryNotices(warnings=(PREFERENCES_UNREAD,))
    prefs = dietary.answerable(active_prefs)
    if not prefs:
        checked = all(label["allergens_status"] == "informed" for label, _diet in parts)
        return DietaryNotices(answer=dietary.FREE if checked else dietary.UNKNOWN)
    # ``doubts`` ainda não aparecem na loja: mostrá-las muda o cardápio, e isso o dono vê antes.
    readings = {pref: replace(dietary.read(pref, parts), doubts=()) for pref in prefs}
    conflicts = dict.fromkeys(
        phrase for pref, reading in readings.items() if reading.answer == dietary.CONTAINS
        for phrase in ((_CONFLICTS[pref],) if pref in _CONFLICTS else [f"Contém {name}" for name in reading.contains])
    )
    avoided = {name for reading in readings.values() for name in reading.may_contain}
    traces = tuple(dict.fromkeys(name for label, _diet in parts for name in label["allergens_may_contain"] if name in avoided))
    gaps = {gap for reading in readings.values() for gap in reading.missing}
    return DietaryNotices(
        warnings=(*conflicts, *(f"Pode conter {name}" for name in traces)),
        missing=tuple(phrase for gap, phrase in _MISSING.items() if gap in gaps),
        may_contain=() if conflicts else traces,
        diet_unknown=dietary.MISSING_DIET in gaps,
        answer=min((reading.answer for reading in readings.values()), key=dietary.SEVERITY.index),
    )


def may_contain_notice(names) -> str:
    """A linha do contato na produção, separada do que o produto contém; vazia sem a informação."""
    return f"Pode conter: {', '.join(names)}." if names else ""


def allergens_notice(status: str) -> str:
    """O que a loja diz quando a lista de alérgenos não responde por si; vazio quando ela foi conferida."""
    if status == "informed":
        return ""
    subject = "Outros alérgenos" if status == "partial" else "Alérgenos"
    return f"{subject}: não informado. Pergunte à equipe."
