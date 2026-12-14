"""Depois da abertura, o plano só cresce até a massa produzida (#3681).

Regra do dono (28/11/2026): "depois que planejado já foi confirmado para
produção: 1) se o total estiver dentro da capacidade total de massa produzida,
podemos remanejar; 2) se não estiver, não dá mais pra aumentar, então precisamos
declinar."

Medido no #3680: com o Pain au chocolat de 30/11 aberto (36), o Planejamento
aceitava um lote novo sem freio. A massa sai do plano (a Preparação pesa por
ele): aberto o primeiro lote que usa a massa, ela é a que o plano pedia ali.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from itertools import count

import pytest
from shopman.craftsman import craft
from shopman.craftsman.models import Recipe, RecipeItem, WorkOrder
from shopman.stockman import stock

from shopman.backstage.services.exceptions import ProductionError
from shopman.backstage.services.production import apply_planned

_keys = count(1)

TODAY = date.today()
DAY = TODAY.strftime("%d/%m")


def _recipe(ref: str, name: str, sku: str, batch: str, items: list[tuple[str, str]]) -> Recipe:
    recipe = Recipe.objects.create(ref=ref, name=name, output_sku=sku, batch_size=Decimal(batch))
    for order, (input_sku, qty) in enumerate(items):
        RecipeItem.objects.create(recipe=recipe, input_sku=input_sku, quantity=Decimal(qty), unit="g", sort_order=order)
    return recipe


@pytest.fixture
def recipes(db):
    """A massa de croissant e três produtos feitos dela (80, 80 e 36 g por unidade)."""
    _recipe("teto-massa", "Massa Teto", "MASSA-TETO", "9000", [("FARINHA-TETO", "9000")])
    return {
        "cro": _recipe("teto-cro", "Croissant Teto", "CRO-TETO", "1", [("MASSA-TETO", "80")]),
        "pchoc": _recipe("teto-pchoc", "Pain au Chocolat Teto", "PCHOC-TETO", "1", [("MASSA-TETO", "80")]),
        "mini": _recipe("teto-mini", "Croissant Mini Teto", "MINI-TETO", "1", [("MASSA-TETO", "36")]),
        "pao": _recipe("teto-pao", "Pão Sem Preparo", "PAO-TETO", "1", [("FARINHA-TETO", "100")]),
    }


@pytest.fixture
def confirmed(recipes):
    """30/11 medido: Croissant 48 planejado, Pain au chocolat 36 aberto."""
    cro = craft.plan(recipes["cro"], 48, date=TODAY, position_ref="")
    pchoc = craft.plan(recipes["pchoc"], 36, date=TODAY, position_ref="")
    craft.start(pchoc, quantity=36, expected_rev=pchoc.rev)
    # A massa batida pelo plano: (48 + 36) x 80 g.
    stock.receive(Decimal("6720"), "MASSA-TETO", reason="massa batida")
    cro.refresh_from_db()
    return cro, pchoc


def _plan(recipe: Recipe, quantity: str, *, work_order: WorkOrder | None = None, proof: str = ""):
    if work_order is not None:
        work_order.refresh_from_db()
    return apply_planned(
        projected_action_proof=proof,
        recipe_id=recipe.pk,
        quantity=quantity,
        target_date_value=TODAY.isoformat(),
        actor="production:test",
        expected_rev=work_order.rev if work_order is not None else None,
        work_order_id=work_order.pk if work_order is not None else None,
        idempotency_key=f"teto-massa-{next(_keys)}",
    )


def _refusal(recipe: Recipe, quantity: str, *, work_order: WorkOrder | None = None, proof: str = "") -> str:
    try:
        _plan(recipe, quantity, work_order=work_order, proof=proof)
    except ProductionError as exc:
        return str(exc)
    return ""


def _lots(recipe: Recipe) -> list[tuple[str, Decimal]]:
    return [
        (lot.status, lot.quantity) for lot in WorkOrder.objects.filter(recipe=recipe, target_date=TODAY).order_by("pk")
    ]


@pytest.mark.django_db
def test_lote_novo_depois_da_abertura_passa_da_massa_e_e_recusado(recipes, confirmed):
    refusal = _refusal(recipes["pchoc"], "4")

    assert refusal == (
        f"A produção de {DAY} já começou e Massa Teto não dá para mais Pain au Chocolat Teto. "
        "Para mais, diminua outro item planejado com Massa Teto."
    )
    assert _lots(recipes["pchoc"]) == [("started", Decimal("36"))]


@pytest.mark.django_db
def test_produto_novo_da_mesma_massa_tambem_nao_cabe(recipes, confirmed):
    refusal = _refusal(recipes["mini"], "10")

    assert "Massa Teto não dá para mais Croissant Mini Teto" in refusal
    assert _lots(recipes["mini"]) == []


@pytest.mark.django_db
def test_aumentar_o_planejado_da_mesma_massa_e_recusado(recipes, confirmed):
    cro, _ = confirmed

    refusal = _refusal(recipes["cro"], "50", work_order=cro)

    assert "Massa Teto não dá para mais Croissant Teto" in refusal
    cro.refresh_from_db()
    assert cro.quantity == Decimal("48")


@pytest.mark.django_db
def test_diminuir_um_item_devolve_a_massa_para_outro(recipes, confirmed):
    cro, _ = confirmed

    _plan(recipes["cro"], "44", work_order=cro)
    _plan(recipes["pchoc"], "4")

    assert _lots(recipes["cro"]) == [("planned", Decimal("44"))]
    assert _lots(recipes["pchoc"]) == [("started", Decimal("36")), ("planned", Decimal("4"))]


@pytest.mark.django_db
def test_cancelar_um_item_devolve_a_massa_e_a_recusa_diz_ate_quanto(recipes, confirmed):
    cro, _ = confirmed
    craft.void(cro, reason="Forno parou")

    refusal = _refusal(recipes["pchoc"], "49")

    assert refusal == (
        f"A produção de {DAY} já começou e Massa Teto só dá para planejar até 48 neste lote. "
        "Nenhum item planejado com ela pode diminuir: a encomenda acima disso fica com o Gestor."
    )
    _plan(recipes["pchoc"], "48")
    assert _lots(recipes["pchoc"]) == [("started", Decimal("36")), ("planned", Decimal("48"))]


@pytest.mark.django_db
def test_a_mesma_acao_serve_a_tentativa_revisada(recipes, confirmed):
    cro, _ = confirmed
    craft.void(cro, reason="Forno parou")

    refusal = _refusal(recipes["pchoc"], "49", proof="faixa-pchoc-1")

    assert "só dá para planejar até 48 neste lote" in refusal
    _plan(recipes["pchoc"], "48", proof="faixa-pchoc-1")
    assert _lots(recipes["pchoc"]) == [("started", Decimal("36")), ("planned", Decimal("48"))]


@pytest.mark.django_db
def test_antes_da_abertura_o_plano_cresce_livre(recipes):
    craft.plan(recipes["pchoc"], 36, date=TODAY, position_ref="")

    _plan(recipes["mini"], "200")

    assert _lots(recipes["mini"]) == [("planned", Decimal("200"))]


@pytest.mark.django_db
def test_item_sem_preparo_nao_entra_na_regra(recipes, confirmed):
    _plan(recipes["pao"], "30")

    assert _lots(recipes["pao"]) == [("planned", Decimal("30"))]


@pytest.mark.django_db
def test_sem_item_para_diminuir_a_recusa_manda_ao_gestor(recipes):
    pchoc = craft.plan(recipes["pchoc"], 10, date=TODAY, position_ref="")
    craft.start(pchoc, quantity=10, expected_rev=pchoc.rev)

    refusal = _refusal(recipes["pchoc"], "1")

    assert refusal == (
        f"A produção de {DAY} já começou e Massa Teto não dá para mais Pain au Chocolat Teto. "
        "Nenhum item planejado com ela pode diminuir: a encomenda acima disso fica com o Gestor."
    )
