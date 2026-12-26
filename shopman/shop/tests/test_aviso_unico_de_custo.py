"""Um aviso só diz todo insumo sem custo, e não um por lote (DEV-2026-1689).

No alpha eram 36 abertos, 30 da mesma baguete, e cada um citava só o primeiro insumo sem
preço da massa: quem o acertasse veria o aviso continuar.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.contrib.auth.models import User
from django.core.management import call_command
from django.utils import timezone
from shopman.buyman.models import Material, Supplier, SupplierMaterialCost
from shopman.craftsman.models import Recipe, RecipeItem, WorkOrder, WorkOrderItem

from shopman.backstage.models import OperatorAlert
from shopman.shop.handlers.production_cost import COST_GAP_ALERT_TYPE, freeze_work_order_cost
from shopman.shop.models import Shop

pytestmark = pytest.mark.django_db

NAMES = {"SAL": "Sal", "FARINHA": "Farinha", "OVO": "Ovo", "LEITE": "Leite", "MEL": "Mel", "NOZ": "Noz", "UVA": "Uva"}


@pytest.fixture(autouse=True)
def shop(db):
    return Shop.objects.create(name="Loja")


def _recipe(sku: str, *inputs: str) -> Recipe:
    recipe = Recipe.objects.create(ref=sku.lower(), name=sku.title(), output_sku=sku, batch_size=1)
    for input_sku in inputs:
        if input_sku in NAMES:
            Material.objects.get_or_create(sku=input_sku, defaults={"name": NAMES[input_sku], "unit": "g"})
        RecipeItem.objects.create(recipe=recipe, input_sku=input_sku, quantity=Decimal("10"), unit="g")
    return recipe


def _close_lot(recipe: Recipe, *consumed: str) -> WorkOrder:
    """Lote fechado com o consumo dado, já com o custo congelado pelo caminho de verdade."""
    lot = WorkOrder.objects.create(
        recipe=recipe, output_sku=recipe.output_sku, quantity=3, status="finished",
        source_ref="production:gerente", finished_at=timezone.now(),
    )
    for sku in consumed:
        WorkOrderItem.objects.create(
            work_order=lot, kind=WorkOrderItem.Kind.CONSUMPTION, item_ref=sku, quantity=Decimal("10"), unit="g",
            recorded_at=timezone.now(),
        )
    freeze_work_order_cost(lot)
    return lot


def _price(*skus: str) -> None:
    supplier, _ = Supplier.objects.get_or_create(ref="casa", defaults={"name": "Fornecedor"})
    for sku in skus:
        SupplierMaterialCost.objects.create(
            supplier=supplier, material=Material.objects.get(sku=sku), cost_q=600, is_preferred=True
        )


def _open() -> list[OperatorAlert]:
    return list(OperatorAlert.objects.filter(type=COST_GAP_ALERT_TYPE, resolved_at__isnull=True).order_by("pk"))


def _sweep() -> None:
    call_command("sweep_unrealized_production")


def _old_alert(lot: WorkOrder) -> OperatorAlert:
    """O aviso como nascia antes, um por lote, só com o primeiro motivo de cada linha."""
    gaps = " ".join(lot.meta["cost_snapshot"]["gaps"])
    return OperatorAlert.objects.create(
        type=COST_GAP_ALERT_TYPE, severity="warning", audience="finance",
        message=f"A fornada {lot.ref} de {lot.recipe.name} fechou sem custo. {gaps} "
        "Acerte o custo no Compras: o aviso fecha sozinho quando ele entrar.",
    )


def test_varios_lotes_dao_um_aviso_so_com_cada_insumo_da_massa():
    _recipe("MASSA", "SAL", "FARINHA")
    bread = _recipe("PAO", "MASSA")
    for _ in range(3):
        _close_lot(bread, "MASSA")

    assert len(_open()) == 1, "um aviso, não um por lote"
    text = _open()[0].message
    assert text.startswith("2 insumos sem custo no Compras: Farinha, Sal."), "a massa se abre até o último insumo"
    assert "fornada" not in text.lower() and "—" not in text


def test_ate_cinco_nomes_e_o_total():
    _close_lot(_recipe("BOLO", *NAMES), *NAMES)

    assert len(_open()) == 1
    assert "7 insumos sem custo no Compras: Farinha, Leite, Mel, Noz, Ovo e mais 2." in _open()[0].message


def test_falta_nova_volta_a_tela_e_a_repetida_nao():
    bread, cake = _recipe("PAO", "SAL"), _recipe("BOLO", "OVO")
    _close_lot(bread, "SAL")
    OperatorAlert.objects.filter(type=COST_GAP_ALERT_TYPE).update(acknowledged=True)
    _close_lot(bread, "SAL")
    assert [alert.acknowledged for alert in _open()] == [True], "a mesma falta não repete nem reabre"

    _close_lot(cake, "OVO")
    assert [alert.acknowledged for alert in _open()] == [False], "falta nova é fato novo"
    assert "Ovo, Sal" in _open()[0].message


def test_quem_ganha_custo_sai_da_lista_e_o_ultimo_fecha_o_aviso():
    _close_lot(_recipe("PAO", "SAL", "OVO"), "SAL", "OVO")
    _price("SAL")
    _sweep()
    assert len(_open()) == 1
    assert _open()[0].message.startswith("1 insumo sem custo no Compras: Ovo.")

    _price("OVO")
    _sweep()
    assert not _open()
    assert OperatorAlert.objects.get(type=COST_GAP_ALERT_TYPE).resolved_by == "sistema: não falta mais nada para custear"


def test_os_36_avisos_antigos_viram_um_na_primeira_varredura():
    """A mesma composição do alpha: 30 de um pão, 5 de outros e 1 de lote que fechou sem consumo."""
    _recipe("MASSA", "SAL", "FARINHA")
    baguette, rustic, plain = _recipe("BAGUETE", "MASSA"), _recipe("RUSTICO", "OVO"), _recipe("CAMPAGNE", "LEITE")
    lots = [_close_lot(baguette, "MASSA") for _ in range(30)]
    lots += [_close_lot(rustic, "OVO") for _ in range(5)] + [_close_lot(plain)]
    OperatorAlert.objects.all().delete()
    old = [_old_alert(lot) for lot in lots]
    assert len(old) == len(_open()) == 36
    call_command("sweep_unrealized_production", "--dry-run")
    assert len(_open()) == 36, "a prévia não grava"

    _sweep()

    assert [alert.pk for alert in _open()] == [old[0].pk], "sobra um"
    text = _open()[0].message
    assert text.startswith("3 insumos sem custo no Compras: Farinha, Ovo, Sal.")
    assert lots[-1].ref in text, "o lote sem consumo não some calado"
    others = OperatorAlert.objects.filter(pk__in=[alert.pk for alert in old[1:]])
    assert set(others.values_list("resolved_by", flat=True)) == {"sistema: reunido no aviso único de custo"}

    rev = _open()[0].rev
    _sweep()
    assert [alert.rev for alert in _open()] == [rev], "a varredura seguinte não mexe em nada"

    _price("SAL", "FARINHA", "OVO", "LEITE")
    _close_lot(plain, "LEITE")
    _sweep()
    assert not _open(), "com preço em todos e o pão seguinte com consumo, o aviso fecha"


def test_o_que_nao_e_preco_diz_o_motivo_e_onde_se_acerta():
    bread = _recipe("PAO", *NAMES)
    _price(*NAMES)
    Material.objects.update(unit="un")
    _close_lot(bread, *NAMES)
    empty = _close_lot(bread)

    assert len(_open()) == 1
    text = _open()[0].message
    assert text.startswith("O custo não fecha por outro motivo: FARINHA: a unidade 'g' não converte para 'un'")
    assert "e mais 2. Acerte o insumo no Compras ou a ficha na Produção." in text
    assert f"1 lote fechou sem baixar nenhum insumo: {empty.ref}. Confira a ficha na Produção." in text


def test_a_juncao_nao_desfaz_o_visto_de_quem_ja_leu_tudo():
    """Quem deu Visto no aviso antigo já leu o que ele citava; o resto da massa, não."""
    _recipe("MASSA", "SAL", "FARINHA")
    lots = [_close_lot(_recipe("PAO", "OVO"), "OVO"), _close_lot(_recipe("BAGUETE", "MASSA"), "MASSA")]
    for lot, back in zip(lots, (False, True), strict=True):
        OperatorAlert.objects.all().delete()
        alert = _old_alert(lot)
        OperatorAlert.objects.filter(pk=alert.pk).update(acknowledged=True)
        _sweep()
        alert.refresh_from_db()
        assert alert.message.startswith(("1 insumo", "2 insumos"))
        assert alert.acknowledged is not back


def test_insumo_que_saiu_do_cadastro_e_das_fichas_nao_prende_o_aviso():
    recipe = _recipe("PAO", "SAL")
    _close_lot(recipe, "SAL")
    recipe.items.all().delete()
    Material.objects.filter(sku="SAL").delete()
    _sweep()
    assert not _open()


def test_a_tela_diz_lote_e_o_botao_leva_a_lista_do_compras(client):
    _close_lot(_recipe("PAO", "SAL"), "SAL")
    client.force_login(User.objects.create_superuser("dono", password="x"))

    row = next(a for a in client.get("/api/v1/backstage/alerts/").json()["alerts"] if a["type"] == COST_GAP_ALERT_TYPE)

    assert row["type_label"] == "Lote fechou sem custo"
    assert "Dedupe" not in str(row)
    assert "/base/costs" in str(row["actions"]) and "Lançar os custos" in str(row["actions"])
