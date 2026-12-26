"""O texto de ingredientes acompanha a ficha, ou avisa quando não pode (DEV-2026-1708)."""

from io import StringIO

import pytest
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from shopman.buyman.models import Material
from shopman.craftsman.models import Recipe, RecipeItem
from shopman.offerman.models import Product

from shopman.backstage.models import OperatorAlert
from shopman.backstage.projections.alerts import alert_home
from shopman.backstage.services.catalog import update_product_detail
from shopman.shop.services.nutrition_from_recipe import fill_nutrition_from_recipe

pytestmark = pytest.mark.django_db
ALERT = "ingredients_text_outdated"


def sheet(ref, *lines):
    recipe = Recipe.objects.create(ref=ref.lower(), name=ref, output_sku=ref, batch_size=1)
    for order, (sku, grams, label) in enumerate(lines):
        meta = {"label": label, "nutrition": {"energy_kcal": 100}} if label else {}
        RecipeItem.objects.create(recipe=recipe, input_sku=sku, quantity=grams, unit="g", sort_order=order, meta=meta)
    return recipe


def bread(sku="BAT", **extra):
    return Product.objects.create(sku=sku, name=f"Pão {sku}", base_price_q=1000, unit_weight_g=100, is_sellable=True, **extra)


def text_of(product):
    product.refresh_from_db()
    return product.ingredients_text


@pytest.fixture(autouse=True)
def dough():
    cache.clear()
    recipe = sheet("MASSA", ("FARINHA", 100, "Farinha de trigo"), ("MALTE", 5, "Malte"))
    sheet("MASSA-DIVIDIDA", ("MASSA", 100, None))
    return recipe


@pytest.fixture
def by_hand():
    sheet("BAT", ("MASSA", 100, None))
    return bread(ingredients_text="Farinha e malte.", nutrition_facts={"energy_kcal": 90, "serving_size_g": 100, "auto_filled": False})


def check(*args):
    try:
        call_command("check_ingredient_text_gaps", *args, stdout=StringIO())
    except CommandError as exc:
        raise AssertionError(f"a conferência do texto não rodou: {exc}") from exc


def open_alerts():
    return list(OperatorAlert.objects.filter(type=ALERT, resolved_at__isnull=True))


def test_salvar_a_massa_refaz_o_texto_de_quem_a_leva_por_dentro(dough, django_capture_on_commit_callbacks):
    sheet("BAT", ("MASSA-DIVIDIDA", 100, None))
    product = bread()
    fill_nutrition_from_recipe(product)
    assert text_of(product) == "Farinha de trigo, Malte."

    with django_capture_on_commit_callbacks(execute=True):
        dough.save()
        # A tela da ficha grava as linhas depois da ficha: a conta tem de ler as novas.
        dough.items.filter(input_sku="MALTE").delete()

    assert text_of(product) == "Farinha de trigo."


def test_salvar_a_massa_nao_escreve_no_produto_feito_a_mao(dough, by_hand, django_capture_on_commit_callbacks):
    dough.items.filter(input_sku="MALTE").delete()
    with django_capture_on_commit_callbacks(execute=True):
        dough.save()
    assert text_of(by_hand) == "Farinha e malte."


def test_texto_mudado_no_catalogo_vale_mais_que_a_proxima_ficha(dough, django_capture_on_commit_callbacks):
    own = sheet("BAT", ("MASSA", 100, None))
    product = bread()
    fill_nutrition_from_recipe(product)

    update_product_detail("BAT", {"name": "Baguete"})
    product.refresh_from_db()
    assert product.nutrition_facts["auto_filled"] is True, "mudar o nome não desliga o produto da ficha"

    update_product_detail("BAT", {"ingredients_text": "Farinha e malte da casa."})
    with django_capture_on_commit_callbacks(execute=True):
        dough.save()
        own.save()
    assert text_of(product) == "Farinha e malte da casa."

    dough.items.filter(input_sku="MALTE").delete()
    check()
    assert len(open_alerts()) == 1, "a ficha mudou no mesmo dia em que o texto foi escrito"


def test_linha_sem_rotulo_usa_o_nome_do_insumo_e_nunca_o_codigo():
    Material.objects.create(sku="AGUA-FILTRADA", name="Água filtrada", unit="g", metadata={"label": " "})
    Material.objects.create(sku="FARINHA-ANACONDA", name="Farinha premium", unit="g", metadata={"label": "Farinha de trigo"})
    product = bread(ingredients_text="Farinha e água.")
    recipe = sheet("BAT", ("FARINHA-ANACONDA", 100, None), ("AGUA-FILTRADA", 60, None))

    fill_nutrition_from_recipe(product)
    assert text_of(product) == "Farinha de trigo, Água filtrada."

    RecipeItem.objects.create(recipe=recipe, input_sku="SEM-CADASTRO", quantity=1, unit="g")
    fill_nutrition_from_recipe(product)
    assert text_of(product) == "Farinha de trigo, Água filtrada.", "sem nome, o texto fica como estava"


def test_ficha_que_mudou_avisa_e_o_aviso_se_fecha_quando_o_texto_e_corrigido(dough, by_hand):
    check("--all")
    assert open_alerts() == [], "texto com outras palavras não é defeito; só a mudança avisa"

    dough.items.filter(input_sku="MALTE").delete()
    check("--all")
    check("--all")

    [alert] = open_alerts()
    assert "Pão BAT" in alert.message
    assert "A ficha diz hoje: Farinha de trigo." in alert.message
    assert "no Catálogo" in alert.message
    assert "\u2014" not in alert.message
    assert alert_home(ALERT) == ("orders", "/catalog", "Abrir o Catálogo")

    update_product_detail("BAT", {"name": "Baguete"})
    check("--all")
    assert len(open_alerts()) == 1, "mudar o nome não corrige o texto"

    update_product_detail("BAT", {"ingredients_text": "Farinha de trigo peneirada."})
    check()
    assert open_alerts() == []


def test_a_ficha_muda_de_novo_e_o_mesmo_aviso_muda_de_texto(dough, by_hand):
    check("--all")
    dough.items.filter(input_sku="MALTE").delete()
    check("--all")
    [before] = open_alerts()

    RecipeItem.objects.create(recipe=dough, input_sku="SAL", quantity=2, unit="g", meta={"label": "Sal refinado"})
    check()

    [after] = open_alerts()
    assert after.pk == before.pk
    assert "Sal refinado" in after.message


def test_aviso_que_nao_saiu_sai_no_ciclo_seguinte(dough, by_hand, monkeypatch):
    check()
    dough.items.filter(input_sku="MALTE").delete()
    with monkeypatch.context() as broken:
        broken.setattr("shopman.shop.adapters.alert.create", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("banco fora")))
        check("--all")
    assert open_alerts() == []

    check()
    assert len(open_alerts()) == 1


def test_conferir_nao_enche_o_historico_do_produto(by_hand):
    Product.objects.filter(pk=by_hand.pk).update(metadata={})
    before = by_hand.history.count()
    check("--all")
    by_hand.refresh_from_db()
    assert by_hand.metadata["ingredients_checked"] == {"text": "Farinha e malte.", "recipe_text": "Farinha de trigo, Malte."}
    assert by_hand.history.count() == before
