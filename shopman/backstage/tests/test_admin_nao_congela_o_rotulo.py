"""Salvar o produto no Admin não corta a ligação dele com a ficha; mudar o rótulo à mão corta, e a tela religa (DEV-2026-1707)."""

import pytest
from shopman.craftsman.models import Recipe, RecipeItem
from shopman.offerman.models import Product

from shopman.backstage.tests.test_admin_codigo_na_balanca import _dono, _recusa, _salvar, _url
from shopman.shop.models import Shop
from shopman.shop.services.nutrition_from_recipe import fill_nutrition_from_recipe

pytestmark = pytest.mark.django_db
SWITCH = "Acompanhar a ficha técnica"
FLOUR = {"label": "Farinha de trigo", "nutrition": {"energy_kcal": 364.3, "proteins_g": 10, "sodium_mg": 2}}


@pytest.fixture
def owner():
    Shop.objects.create(name="Loja", brand_name="Loja")
    return _dono()


def bread_with(meta):
    product = Product.objects.create(sku="PAO", name="Pão", base_price_q=1000, unit_weight_g=250, is_published=False)
    sheet = Recipe.objects.create(ref="pao", name="Pão", output_sku="PAO", batch_size=1)
    RecipeItem.objects.create(recipe=sheet, input_sku="FARINHA", quantity=250, unit="g", meta=meta)
    fill_nutrition_from_recipe(product)
    product.refresh_from_db()
    return product


@pytest.fixture
def bread():
    return bread_with(FLOUR)


def save_sheet(product):
    Recipe.objects.get(ref="pao").save()
    product.refresh_from_db()


def test_publicar_pelo_admin_mantem_a_tabela_ligada_a_ficha(owner, bread):
    before = bread.nutrition_facts
    assert before["auto_filled"] is True
    _salvar(owner, bread, is_published="on")
    bread.refresh_from_db()
    assert (bread.is_published, bread.nutrition_facts) == (True, before), "publicar não é escrever o rótulo à mão"
    RecipeItem.objects.update(meta={"label": "Farinha de trigo T55", "nutrition": {"energy_kcal": 300}})
    save_sheet(bread)
    assert (bread.ingredients_text, bread.nutrition_facts["energy_kcal"]) == ("Farinha de trigo T55.", 300)


@pytest.mark.parametrize(("field", "value"), [("energy_kcal", "250"), ("proteins_g", ""), ("ingredients_text", "Farinha e água.")])
def test_mudar_o_rotulo_no_admin_vale_mais_que_a_ficha_ate_a_pessoa_religar(owner, bread, field, value):
    before, text = bread.nutrition_facts, bread.ingredients_text
    _salvar(owner, bread, **{field: value})
    save_sheet(bread)
    assert SWITCH in owner.get(_url(bread)).content.decode()
    assert (bread.nutrition_facts, bread.ingredients_text) != (before, text)
    _salvar(owner, bread, is_published="on")
    bread.refresh_from_db()
    assert bread.nutrition_facts["auto_filled"] is False, "quem está à mão continua à mão"
    _salvar(owner, bread, follows_recipe="on")
    bread.refresh_from_db()
    assert (bread.nutrition_facts, bread.ingredients_text) == (before, text)


def test_ficha_sem_nutricao_respeita_o_texto_e_so_religa_sem_a_tabela_da_pessoa(owner):
    product = bread_with({"label": "Farinha"})
    _salvar(owner, product, ingredients_text="Farinha especial.")
    save_sheet(product)
    _salvar(owner, product, serving_size_g="100", energy_kcal="999")
    for blank in ({}, {"energy_kcal": ""}, {"energy_kcal": "", "serving_size_g": "", "servings_per_container": "4"}):
        _recusa(owner, product, "follows_recipe", follows_recipe="on", **blank)
    product.refresh_from_db()
    assert (product.ingredients_text, product.nutrition_facts["energy_kcal"]) == ("Farinha especial.", 999), "nada se perde"
    _salvar(owner, product, follows_recipe="on", energy_kcal="", serving_size_g="")
    product.refresh_from_db()
    assert (product.ingredients_text, product.nutrition_facts) == ("Farinha.", {"auto_filled": True})


def test_tabela_apagada_nao_volta_na_proxima_ficha_salva(owner, bread):
    _salvar(owner, bread, **dict.fromkeys(("energy_kcal", "proteins_g", "sodium_mg", "serving_size_g", "servings_per_container"), ""))
    save_sheet(bread)
    assert bread.nutrition_facts == {"auto_filled": False}


def test_produto_sem_ficha_segue_como_era(owner):
    product = Product.objects.create(sku="AGUA", name="Água", base_price_q=500)
    _salvar(owner, product, ingredients_text="Água mineral.")
    assert Product.objects.filter(sku="AGUA", ingredients_text="Água mineral.", nutrition_facts={}).exists()
    assert SWITCH not in owner.get(_url(product)).content.decode()
