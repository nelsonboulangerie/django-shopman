"""Salvar o produto no Admin não corta a ligação dele com a ficha; mudar o rótulo à mão, sim (DEV-2026-1707)."""

import pytest
from shopman.craftsman.models import Recipe, RecipeItem
from shopman.offerman.models import Product

from shopman.backstage.tests.test_admin_codigo_na_balanca import _dono, _salvar
from shopman.shop.models import Shop
from shopman.shop.services.nutrition_from_recipe import fill_nutrition_from_recipe

pytestmark = pytest.mark.django_db


@pytest.fixture
def bread():
    Shop.objects.create(name="Loja", brand_name="Loja")
    product = Product.objects.create(sku="PAO", name="Pão", base_price_q=1000, unit_weight_g=250, is_published=False)
    sheet = Recipe.objects.create(ref="pao", name="Pão", output_sku="PAO", batch_size=1)
    RecipeItem.objects.create(
        recipe=sheet, input_sku="FARINHA", quantity=250, unit="g",
        meta={"label": "Farinha de trigo", "nutrition": {"energy_kcal": 364.3, "proteins_g": 10, "sodium_mg": 2}},
    )
    fill_nutrition_from_recipe(product)
    product.refresh_from_db()
    assert product.nutrition_facts["auto_filled"] is True
    return product


def test_publicar_pelo_admin_mantem_a_tabela_ligada_a_ficha(bread):
    before = bread.nutrition_facts

    _salvar(_dono(), bread, is_published="on")

    bread.refresh_from_db()
    assert bread.is_published is True
    assert bread.nutrition_facts == before, "publicar não é escrever o rótulo à mão"

    RecipeItem.objects.filter(input_sku="FARINHA").update(meta={"label": "Farinha de trigo T55", "nutrition": {"energy_kcal": 300}})
    Recipe.objects.get(ref="pao").save()
    bread.refresh_from_db()
    assert bread.ingredients_text == "Farinha de trigo T55."
    assert bread.nutrition_facts["energy_kcal"] == 300


@pytest.mark.parametrize(("field", "value"), [("energy_kcal", "250"), ("proteins_g", ""), ("ingredients_text", "Farinha e água.")])
def test_mudar_o_rotulo_no_admin_continua_valendo_mais_que_a_ficha(bread, field, value):
    _salvar(_dono(), bread, **{field: value})

    bread.refresh_from_db()
    assert bread.nutrition_facts["auto_filled"] is False
    text = bread.ingredients_text
    Recipe.objects.get(ref="pao").save()
    bread.refresh_from_db()
    assert bread.nutrition_facts["auto_filled"] is False
    assert bread.ingredients_text == text


def test_quem_ja_esta_escrito_a_mao_continua_escrito_a_mao(bread):
    Product.objects.filter(pk=bread.pk).update(nutrition_facts={**bread.nutrition_facts, "auto_filled": False})

    _salvar(_dono(), bread, is_published="on")

    bread.refresh_from_db()
    assert bread.nutrition_facts["auto_filled"] is False


def test_ingredientes_reescritos_valem_mesmo_sem_tabela():
    """Ficha sem perfil nutricional: não há tabela, e o texto da pessoa tem de resistir à próxima ficha salva."""
    Shop.objects.create(name="Loja", brand_name="Loja")
    product = Product.objects.create(sku="CESTA", name="Cesta", base_price_q=1000, unit_weight_g=250)
    sheet = Recipe.objects.create(ref="cesta", name="Cesta", output_sku="CESTA", batch_size=1)
    RecipeItem.objects.create(recipe=sheet, input_sku="FARINHA", quantity=250, unit="g", meta={"label": "Farinha"})
    fill_nutrition_from_recipe(product)

    _salvar(_dono(), product, ingredients_text="Farinha especial.")
    sheet.save()

    product.refresh_from_db()
    assert product.ingredients_text == "Farinha especial."


def test_tabela_apagada_nao_volta_na_proxima_ficha_salva(bread):
    blank = dict.fromkeys(("energy_kcal", "proteins_g", "sodium_mg", "serving_size_g", "servings_per_container"), "")
    _salvar(_dono(), bread, **blank)
    Recipe.objects.get(ref="pao").save()

    bread.refresh_from_db()
    assert bread.nutrition_facts == {"auto_filled": False}


def test_produto_sem_ficha_segue_como_era():
    Shop.objects.create(name="Loja", brand_name="Loja")
    product = Product.objects.create(sku="AGUA", name="Água", base_price_q=500)

    _salvar(_dono(), product, ingredients_text="Água mineral.")

    product.refresh_from_db()
    assert product.ingredients_text == "Água mineral."
    assert product.nutrition_facts == {}
