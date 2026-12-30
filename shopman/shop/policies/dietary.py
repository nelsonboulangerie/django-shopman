"""O item serve para esta restrição? A resposta tem quatro valores, e a dúvida nunca vira "não leva".

Quem pergunta é qualquer superfície: o cardápio, a página, a sacola e a conversa. A resposta vem do rótulo do item
(``catalog_context.label_attributes``) e da dieta que a ficha dele prova; as frases são de quem mostra.

A pergunta é um alérgeno da casa ("leite") ou uma restrição da conta ("sem_lactose"), e as duas não se trocam: a
etiqueta "sem lactose" responde à intolerância e não diz nada sobre a alergia ao leite. Qualquer outra pergunta fica
sem regra, e a resposta é que a casa não sabe.

``FREE`` fala do que o item leva. O contato na cozinha compartilhada é outro fato (``Shop.food_safety_notice``).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass

CONTAINS = "contains"
MAY_CONTAIN = "may_contain"
UNKNOWN = "unknown"
FREE = "free"
#: Da que mais pesa à que menos pesa: quem tem duas restrições fica com a pior das duas respostas.
SEVERITY = (CONTAINS, MAY_CONTAIN, UNKNOWN, FREE)

#: O que falta para responder.
MISSING_DIET = "diet"
MISSING_PARTIAL_LIST = "partial_list"
MISSING_LIST = "list"
MISSING_RULE = "rule"
_LIST_GAP = {"informed": (), "partial": (MISSING_PARTIAL_LIST,)}

#: Castanha não é parente do amendoim, mas quem marca "Sem Nozes" conta com ele (#5868).
_NUTS = {
    "castanhas", "amêndoa", "avelã", "castanha de caju", "castanha do brasil", "macadâmia", "nozes", "pecã",
    "pistache", "pinoli", "amendoim",
}

#: As restrições que a conta oferece. ``triggers``: o que conflita, pelo nome inteiro; ``words``: basta uma palavra do
#: nome, porque a ficha traz a grafia do fornecedor ("lecitina de soja"); ``safe``: a etiqueta de dieta que libera;
#: ``diets``: quem responde é a origem dos ingredientes, e a ficha vence a etiqueta (#5861); ``traces``: o contato na
#: produção também conta (ser vegano é sobre a receita, não sobre traço); ``covers``: os alérgenos de que ela fala.
_PREFERENCES: dict[str, dict] = {
    "sem_gluten": {
        "triggers": {"glúten", "gluten", "trigo", "cevada", "centeio"},
        "safe": {"sem glúten", "sem gluten"}, "traces": True, "covers": ("glúten",),
    },
    "sem_lactose": {
        "triggers": {"lactose", "leite", "laticínios"}, "safe": {"sem lactose"}, "traces": True, "covers": ("leite",),
    },
    "vegano": {
        "triggers": {"leite", "ovo", "ovos", "mel", "manteiga", "lactose", "peixes", "crustáceos"},
        "safe": {"100% vegetal", "vegano"}, "diets": {"vegan"}, "covers": ("leite", "ovos", "peixes", "crustáceos"),
    },
    "vegetariano": {
        "triggers": {"peixes", "crustáceos"}, "safe": {"vegetariano", "vegano", "100% vegetal"},
        "diets": {"vegan", "vegetarian"}, "covers": ("peixes", "crustáceos"),
    },
    "sem_nozes": {
        "triggers": _NUTS, "words": {"castanha", "castanhas"}, "traces": True, "covers": ("castanhas", "amendoim"),
    },
    "sem_ovo": {"triggers": {"ovos"}, "words": {"ovo", "ovos"}, "traces": True, "covers": ("ovos",)},
    "sem_soja": {"triggers": {"soja"}, "words": {"soja"}, "traces": True, "covers": ("soja",)},
}

_CEREALS = {"trigo": {"trigo"}, "centeio": {"centeio"}, "cevada": {"cevada", "malte"}, "aveia": {"aveia"}}
_TREE_NUTS = {
    "amêndoa": {"amendoa", "amendoas"}, "avelã": {"avela", "avelas"}, "castanha-de-caju": {"caju"},
    "castanha-do-brasil": {"brasil"}, "macadâmia": {"macadamia", "macadamias"}, "pecã": {"peca"},
    "pistache": {"pistache", "pistaches"}, "pinoli": {"pinoli"},
}
_CEREAL_WORDS = {"gluten"}
_NUT_WORDS = {"castanha", "castanhas", "noz", "nozes"}

#: Os alérgenos da casa (``attribute_defaults.ALERGENOS_CANONICOS``) pelas palavras com que as fontes os escrevem, sem
#: acento. O gênero responde pelas espécies: "castanhas" e "nozes" por toda castanha, "glúten" por todo cereal.
_ALLERGENS: dict[str, set[str]] = {
    **_CEREALS, "glúten": _CEREAL_WORDS.union(*_CEREALS.values()),
    **_TREE_NUTS, **dict.fromkeys(("castanhas", "nozes"), _NUT_WORDS.union(*_TREE_NUTS.values())),
    "crustáceos": {"crustaceo", "crustaceos", "camarao", "camaroes"},
    "ovos": {"ovo", "ovos"},
    "peixes": {"peixe", "peixes"},
    "amendoim": {"amendoim", "amendoins"},
    "soja": {"soja"},
    "leite": {"leite", "lactose", "laticinio", "laticinios", "manteiga", "queijo", "caseina"},
    "gergelim": {"gergelim", "sesamo", "tahine"},
    "sulfitos": {"sulfito", "sulfitos"},
    "látex natural": {"latex"},
    "mostarda": {"mostarda"},
    "pimenta-do-reino": {"pimenta"},
}

#: O nome de gênero sem a espécie deixa a dúvida: "castanhas" pode ser amêndoa, e "glúten" pode ser trigo.
_FAMILIES = ((_CEREAL_WORDS, _CEREALS), (_NUT_WORDS, _TREE_NUTS))


@dataclass(frozen=True)
class DietaryReading:
    """O que o cadastro diz de um item diante de UMA pergunta. Os nomes são os que o rótulo traz: são o motivo."""

    contains: tuple[str, ...] = ()
    may_contain: tuple[str, ...] = ()
    #: A dieta que a ficha prova e que a restrição não aceita ("animal", "vegetarian").
    diet: str = ""
    missing: tuple[str, ...] = ()
    #: Nomes do rótulo que podem ser o que se perguntou, sem dar para afirmar ("castanhas", para quem pergunta amêndoa).
    doubts: tuple[str, ...] = ()

    @property
    def answer(self) -> str:
        if self.contains or self.diet:
            return CONTAINS
        if self.may_contain:
            return MAY_CONTAIN
        return UNKNOWN if self.missing or self.doubts else FREE


def answerable(restrictions: Iterable[str] | None) -> tuple[str, ...]:
    """As restrições da conta que têm regra. "Sem Açúcar", "Orgânico" e "Integral" ainda não têm."""
    return tuple(restriction for restriction in restrictions or () if restriction in _PREFERENCES)


def asks_diet(restrictions: Iterable[str] | None) -> bool:
    """Alguma das restrições depende da origem dos ingredientes, e por isso de ``catalog_context.recipe_diets``?"""
    return any("diets" in _PREFERENCES.get(restriction, {}) for restriction in restrictions or ())


def read(question: str, parts: Iterable[tuple[dict, str | None]]) -> DietaryReading:
    """A resposta do item inteiro: ``parts`` são o produto e cada escolha da linha, como ``(rótulo, dieta da ficha)``.

    Cada parte responde por si, porque o "100% vegetal" do produto não diz nada do creme que a pessoa escolheu. O que
    uma parte contém não se repete como o que outra pode conter. A dieta é ``""`` quando a ficha não prova nenhuma e
    ``None`` sem ficha.
    """
    parts = list(parts)
    if not parts:
        return DietaryReading(missing=(MISSING_LIST,))
    readings = [_read_part(question, label, diet) for label, diet in parts]
    contains = _unique(name for reading in readings for name in reading.contains)
    contained = {name.lower() for name in contains}
    return DietaryReading(
        contains=contains,
        may_contain=_unique(name for reading in readings for name in reading.may_contain if name.lower() not in contained),
        diet=next((reading.diet for reading in readings if reading.diet), ""),
        missing=_unique(gap for reading in readings for gap in reading.missing),
        doubts=_unique(name for reading in readings for name in reading.doubts),
    )


def _read_part(question: str, label: dict, recipe_diet: str | None) -> DietaryReading:
    allergens = tuple(str(name) for name in label.get("allergens") or ())
    traces = tuple(str(name) for name in label.get("allergens_may_contain") or ())
    gap = _LIST_GAP.get(label.get("allergens_status"), (MISSING_LIST,))
    rule = _PREFERENCES.get(question)
    if rule is None:
        return _read_allergen(question, allergens, traces, gap, label.get("ingredients") or "")

    tags = {str(tag).strip().lower() for tag in label.get("dietary_info") or ()}
    cleared = bool(rule.get("safe", set()) & tags)
    refused = ""
    if "diets" in rule:
        if recipe_diet == "" or (recipe_diet is None and not cleared):
            gap = (MISSING_DIET, *gap)
        refused = recipe_diet if recipe_diet and recipe_diet not in rule["diets"] else ""
        cleared = cleared and recipe_diet != ""
    settled = cleared or bool(refused)
    contains = () if settled else (*_avoided(rule, allergens), *sorted(rule["triggers"] & tags))
    may_contain = _avoided(rule, traces) if rule.get("traces") else ()
    # O alérgeno por trás da restrição reconhece o nome, ou não o conhece, e a regra da conta não disse nada.
    open_names = (*(() if settled else allergens), *(traces if rule.get("traces") else ()))
    doubts = _unique(
        name for allergen in rule["covers"] for name in open_names
        if name not in contains and name not in may_contain and _allergen_in(allergen, name) is not False
    )
    return DietaryReading(contains, may_contain, refused, gap, doubts)


def _read_allergen(question: str, allergens, traces, gap, ingredients: str) -> DietaryReading:
    """A alergia pergunta pelo alérgeno, e nenhuma etiqueta de dieta responde por ele.

    A lista que diz só o gênero ("glúten") se resolve nos ingredientes: a "farinha de trigo" escrita ali prova o trigo.
    O ingrediente que não aparece não prova nada, e a dúvida fica.
    """
    allergen = next((name for name in _ALLERGENS if _spelled(name) == _spelled(question)), None)
    if allergen is None:
        named = tuple(name for name in allergens if _spelled(name) == _spelled(question))
        return DietaryReading(contains=named, missing=(MISSING_RULE,))
    named = tuple(name for name in allergens if _allergen_in(allergen, name))
    doubts = _unique(name for name in (*allergens, *traces) if _allergen_in(allergen, name) is None)
    if not named and _ALLERGENS[allergen] & set(re.findall("[a-z]+", _spelled(ingredients))):
        generic = any(allergen in species for _genus, species in _FAMILIES) and set(doubts) & set(allergens)
        # Fora do gênero, o ingrediente que a lista não acompanha é contradição do cadastro, e contradição é dúvida.
        named, doubts = ((allergen,), doubts) if generic else ((), (*doubts, allergen))
    return DietaryReading(
        contains=named,
        may_contain=tuple(name for name in traces if _allergen_in(allergen, name)),
        missing=gap,
        doubts=doubts,
    )


def _allergen_in(allergen: str, name: str) -> bool | None:
    """O nome do rótulo é este alérgeno? ``None`` quando não dá para dizer: é o gênero dele, ou a casa não o conhece."""
    words = set(_spelled(name).split())
    if words & _ALLERGENS[allergen]:
        return True
    for genus, species in _FAMILIES:
        if allergen in species and words & genus and not any(words & known for known in species.values()):
            return None
    return False if any(words & known for known in _ALLERGENS.values()) else None


def _avoided(rule: dict, names) -> tuple[str, ...]:
    """Os nomes que a restrição evita, com hífen ou não e na grafia do fornecedor."""
    folded = {name: name.strip().lower().replace("-", " ") for name in names}
    return tuple(name for name, fold in folded.items() if fold in rule["triggers"] or rule.get("words", set()) & set(fold.split()))


def _spelled(name: str) -> str:
    plain = unicodedata.normalize("NFKD", str(name).lower().replace("-", " "))
    return " ".join("".join(char for char in plain if not unicodedata.combining(char)).split())


def _unique(names) -> tuple[str, ...]:
    return tuple(dict.fromkeys(names))
