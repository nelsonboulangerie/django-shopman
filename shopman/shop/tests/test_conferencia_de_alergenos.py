"""A lista de alérgenos que omite o que a ficha comprova vira aviso, e ele se fecha sozinho (DEV-2026-1632)."""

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
from shopman.shop.services import attributes

ALERT = "allergen_missing"


def check(*args):
    try:
        call_command("check_allergen_gaps", *args, stdout=StringIO())
    except CommandError as exc:
        raise AssertionError(f"a conferência de alérgenos não rodou: {exc}") from exc


def material(sku, name, allergens):
    return Material.objects.create(
        sku=sku, name=name, unit="g", metadata={"allergens": allergens, "diet": "vegan"},
    )


def recipe(output_sku, *input_skus):
    sheet = Recipe.objects.create(ref=output_sku.lower(), name=output_sku, output_sku=output_sku, batch_size=1)
    for sku in input_skus:
        RecipeItem.objects.create(recipe=sheet, input_sku=sku, quantity=100, unit="g")
    return sheet


def listed(sku, *allergens, source="manual"):
    product, _ = Product.objects.get_or_create(
        sku=sku, defaults={"name": f"Pão {sku}", "base_price_q": 1000, "is_sellable": True},
    )
    product.refresh_from_db()
    attributes.set(product, "alergenos", list(allergens), source=source)


def open_alerts():
    return list(OperatorAlert.objects.filter(type=ALERT, resolved_at__isnull=True).order_by("technical_detail"))


@pytest.fixture(autouse=True)
def house(db):
    cache.clear()
    material("FARINHA", "Farinha de trigo", ["glúten"])
    material("CHOCOLATE", "Gotas de chocolate", ["soja"])
    recipe("MASSA", "FARINHA", "CHOCOLATE")
    listed("KUP", "glúten")
    recipe("KUP", "MASSA")


def test_o_aviso_diz_o_alergeno_o_insumo_e_onde_corrigir():
    listed("CI", "glúten", "gergelim")
    recipe("CI", "FARINHA")

    check()

    [alert] = open_alerts()
    assert "Pão KUP" in alert.message
    assert "soja (vem de Gotas de chocolate)" in alert.message
    assert "no Catálogo" in alert.message
    assert "glúten" not in alert.message
    assert "—" not in alert.message
    assert alert_home(ALERT) == ("orders", "/catalog", "Abrir o Catálogo")


def test_um_aviso_por_produto_e_ele_se_fecha_quando_a_lista_e_corrigida():
    check("--all")
    check("--all")
    assert len(open_alerts()) == 1

    listed("KUP", "glúten", "soja")
    check()

    assert open_alerts() == []
    alert = OperatorAlert.objects.get(type=ALERT)
    assert alert.resolved_at is not None


def test_corrigir_o_insumo_tambem_fecha():
    check()
    Material.objects.filter(sku="CHOCOLATE").update(metadata={"allergens": [], "diet": "vegan"})

    check()

    assert open_alerts() == []


def test_o_que_falta_mudou_o_mesmo_aviso_muda_de_texto():
    check()
    [before] = open_alerts()
    Material.objects.filter(sku="FARINHA").update(metadata={"allergens": ["glúten", "centeio"], "diet": "vegan"})

    check()

    [after] = open_alerts()
    assert after.pk == before.pk
    assert "centeio (vem de Farinha de trigo)" in after.message
    assert "soja" in after.message


def test_a_varredura_inteira_e_diaria_e_o_ciclo_so_reconfere_quem_tem_aviso():
    check()
    listed("BRCH", "glúten")
    recipe("BRCH", "CHOCOLATE")

    check()
    assert [alert.technical_detail for alert in open_alerts()] == ["KUP"]

    check("--all")
    assert [alert.technical_detail for alert in open_alerts()] == ["BRCH", "KUP"]


def test_insumo_sem_perfil_nao_esconde_o_dos_outros_e_fora_de_venda_nao_avisa():
    RecipeItem.objects.create(
        recipe=Recipe.objects.get(output_sku="KUP"), input_sku="SEM-PERFIL", quantity=1, unit="g",
    )
    listed("VELHO", "glúten")
    recipe("VELHO", "CHOCOLATE")
    Product.objects.filter(sku="VELHO").update(is_sellable=False)

    check()

    assert [alert.technical_detail for alert in open_alerts()] == ["KUP"]
