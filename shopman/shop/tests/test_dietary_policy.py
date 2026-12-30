"""Leva, pode levar, não leva ou não sei: a dúvida nunca vira "não leva" (saúde do cliente)."""
from __future__ import annotations

import pytest

from shopman.shop.attribute_defaults import ALERGENOS_CANONICOS
from shopman.shop.policies.dietary import CONTAINS, FREE, MAY_CONTAIN, UNKNOWN, answerable, read

#: Quem responde também pelo outro nome: o gênero responde pela espécie.
CEREALS = {"trigo", "centeio", "cevada", "aveia"}
TREE_NUTS = {
    "amêndoa", "avelã", "castanha-de-caju", "castanha-do-brasil", "macadâmia", "pecã", "pistache", "pinoli",
}
ANY_NUT = TREE_NUTS | {"castanhas", "nozes"}


def label(*allergens, status="informed", traces=(), diet=()):
    return {"allergens": allergens, "allergens_status": status, "allergens_may_contain": traces, "dietary_info": diet}


def ask(question, *labels, recipe=None):
    return read(question, [(item, recipe) for item in labels])


@pytest.mark.parametrize(("question", "item", "answer"), [
    ("ovos", label(), FREE),
    ("sem_ovo", label(), FREE),
    ("ovos", label(status="unknown"), UNKNOWN),
    ("sem_ovo", label(status="unknown"), UNKNOWN),
    ("ovos", label("trigo", status="partial"), UNKNOWN),
    ("sem_ovo", label("trigo", status="partial"), UNKNOWN),
    ("gergelim", label(status="unknown"), UNKNOWN),
    ("gergelim", label(), FREE),
    ("leite", label("leite", diet=("sem lactose",)), CONTAINS),
    ("sem_lactose", label("leite", diet=("sem lactose",)), FREE),
    ("ovos", label(traces=("ovos",)), MAY_CONTAIN),
    ("ovos", label("ovos", status="partial"), CONTAINS),
])
def test_each_line_of_the_table(question, item, answer):
    assert ask(question, item).answer == answer


@pytest.mark.parametrize("question", ["sem_acucar", "organico", "integral", "sem_gergelim", "cebola", ""])
def test_a_question_without_a_rule_is_never_free(question):
    assert ask(question, label()).answer == UNKNOWN
    assert answerable([question]) == ()


def test_a_name_the_house_never_listed_is_found_when_the_label_says_it():
    assert ask("cebola", label("Cebola")).answer == CONTAINS


@pytest.mark.parametrize("allergen", ALERGENOS_CANONICOS)
def test_every_allergen_of_the_house_has_the_four_answers(allergen):
    assert ask(allergen, label(allergen)).contains == (allergen,)
    assert ask(allergen, label(traces=(allergen,))).may_contain == (allergen,)
    assert ask(allergen, label()).answer == FREE
    for status in ("unknown", "partial"):
        assert ask(allergen, label(status=status)).answer == UNKNOWN
    assert ask(allergen, {}).answer == UNKNOWN, "rótulo sem as chaves não é lista conferida"


def _expected(asked, listed):
    if asked == listed or (asked == "glúten" and listed in CEREALS) or (asked in ("castanhas", "nozes") and listed in ANY_NUT):
        return CONTAINS
    if (listed == "glúten" and asked in CEREALS) or (listed in ("castanhas", "nozes") and asked in TREE_NUTS):
        return UNKNOWN
    return FREE


@pytest.mark.parametrize("asked", ALERGENOS_CANONICOS)
def test_every_pair_of_allergens(asked):
    """O gênero responde pela espécie; a espécie, diante do gênero, é dúvida; o resto não se confunde."""
    answers = {listed: ask(asked, label(listed)).answer for listed in ALERGENOS_CANONICOS}
    assert answers == {listed: _expected(asked, listed) for listed in ALERGENOS_CANONICOS}


@pytest.mark.parametrize("name", ["frutos do mar", "albumina", "shoyu"])
def test_a_name_the_house_does_not_know_is_a_doubt_for_every_allergen(name):
    for allergen in ALERGENOS_CANONICOS:
        reading = ask(allergen, label(name))
        assert (allergen, reading.answer, reading.doubts) == (allergen, UNKNOWN, (name,))


@pytest.mark.parametrize(("question", "listed", "answer"), [
    ("soja", "Lecitina de soja", CONTAINS),
    ("ovos", "ovo em pó", CONTAINS),
    ("leite", "manteiga", CONTAINS),
    ("leite", "Laticinios", CONTAINS),
    ("castanha de caju", "Castanha-de-Caju", CONTAINS),
    ("castanhas", "castanha-do-pará", CONTAINS),
    ("castanha-do-brasil", "castanha-do-pará", UNKNOWN),
    ("amêndoa", "castanha portuguesa", UNKNOWN),
])
def test_the_supplier_spelling(question, listed, answer):
    assert ask(question, label(listed)).answer == answer


@pytest.mark.parametrize(("restriction", "listed"), [
    ("sem_gluten", "aveia"), ("sem_lactose", "queijo"), ("sem_nozes", "amendoa"), ("sem_ovo", "albumina"), ("sem_soja", "shoyu"),
])
def test_what_the_account_rule_does_not_recognize_is_a_doubt(restriction, listed):
    assert ask(restriction, label(listed)).answer == UNKNOWN
    assert ask(restriction, label(traces=(listed,))).answer == UNKNOWN


def test_each_choice_of_the_line_answers_for_itself():
    checked, cream, unlisted = label(diet=("100% vegetal", "sem lactose")), label("leite"), label(status="unknown")
    assert ask("leite", checked).answer == FREE
    assert ask("leite", checked, cream).answer == CONTAINS
    assert ask("sem_lactose", checked, cream).answer == CONTAINS
    assert ask("leite", checked, unlisted).answer == UNKNOWN
    assert ask("leite", label(traces=("leite",)), cream).may_contain == ()
    assert read("leite", []).answer == UNKNOWN
    tagged = label("leite", diet=("sem lactose",))
    assert ask("sem_lactose", tagged, label(traces=("leite",))).answer == MAY_CONTAIN, "a etiqueta é só do produto"


@pytest.mark.parametrize(("recipe", "tags", "answer"), [
    ("animal", ("vegetariano",), CONTAINS), ("vegetarian", (), FREE), ("vegan", (), FREE),
    ("", ("vegetariano",), UNKNOWN), (None, (), UNKNOWN), (None, ("vegetariano",), FREE),
])
def test_the_diet_comes_from_the_recipe_before_the_tag(recipe, tags, answer):
    assert ask("vegetariano", label(diet=tags), recipe=recipe).answer == answer


FLOUR = "Farinha de trigo T55, água, malte e sal. CONTÉM: glúten."


@pytest.mark.parametrize(
    ("question", "listed", "ingredients", "answer"),
    [
        ("trigo", ("glúten",), FLOUR, "contains"),
        ("cevada", ("glúten",), FLOUR, "contains"),
        ("amêndoa", ("castanhas",), "Açúcar, AMÊNDOAS torradas.", "contains"),
        # O ingrediente que não aparece não prova que o item não leva.
        ("centeio", ("glúten",), FLOUR, "unknown"),
        ("trigo", ("glúten",), "Pão da casa, presunto e queijo.", "unknown"),
        ("trigo", ("glúten",), "", "unknown"),
        # A lista não diz e o texto diz: o cadastro se contradiz, e isso nunca vira "não leva".
        ("amêndoa", ("glúten",), "Farinha de amêndoas.", "unknown"),
        ("trigo", ("leite",), "Infusão. PODE CONTER TRIGO.", "unknown"),
        ("leite", ("glúten",), "Farinha de trigo e leite de coco.", "unknown"),
        ("leite", ("tremoço",), "Tremoço e leite de coco.", "unknown"),
        ("ovos", ("glúten",), FLOUR, "free"),
    ],
)
def test_the_ingredients_settle_only_the_generic_name(question, listed, ingredients, answer):
    item = {**label(*listed), "ingredients": ingredients}
    reading = ask(question, item)
    assert reading.answer == answer
    assert reading.contains == ((question,) if answer == "contains" else ())


def test_the_generic_gluten_in_the_traces_stays_a_doubt():
    assert ask("trigo", {**label(traces=("glúten",)), "ingredients": "Café, trigo."}).answer == "unknown"


@pytest.mark.django_db
def test_the_recipe_says_which_flour_when_the_product_text_says_bread():
    from decimal import Decimal

    from shopman.buyman.models import Material
    from shopman.craftsman.models import Recipe, RecipeItem
    from shopman.offerman.models import Product

    from shopman.shop.projections import catalog_context

    sandwich = Product.objects.create(sku="CQ", name="Croque", base_price_q=100, ingredients_text="Pão e queijo.")
    Material.objects.create(sku="FARINHA", name="Farinha de trigo", unit="g")
    dough = Recipe.objects.create(ref="massa", name="Massa", output_sku="MASSA", batch_size=Decimal("1"))
    RecipeItem.objects.create(recipe=dough, input_sku="FARINHA", quantity=Decimal("1"), unit="g")
    recipe = Recipe.objects.create(ref="cq", name="Croque", output_sku="CQ", batch_size=Decimal("1"))
    RecipeItem.objects.create(recipe=recipe, input_sku="MASSA", quantity=Decimal("1"), unit="un")

    without = catalog_context.label_attributes_by_sku([sandwich])["CQ"]["ingredients"]
    assert without == "Pão e queijo."
    whole = catalog_context.label_attributes_by_sku([sandwich], with_recipe=True)["CQ"]["ingredients"]
    assert whole == "Pão e queijo., Farinha de trigo"
