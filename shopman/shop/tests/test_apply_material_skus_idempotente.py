"""`apply_material_skus` é idempotente: rodar de novo num banco já curado não recusa.

Medido no ensaio do reseed (l73, 17/12) numa cópia do alpha: a curadoria já
estava aplicada (MOSTARDA-DIJON existe, a ficha do Vinagrete cita só ela) e o
comando saía 1 com duas recusas, contra o "Idempotente" da referência.
"""

from __future__ import annotations

from decimal import Decimal
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from shopman.buyman.models import Material
from shopman.craftsman.models import Recipe, RecipeItem
from shopman.offerman.models import Product

from config.management.commands.apply_material_skus import REAPONTAMENTOS

pytestmark = pytest.mark.django_db


def _rodar(**kwargs) -> str:
    saida = StringIO()
    try:
        call_command("apply_material_skus", stdout=saida, stderr=saida, **kwargs)
    except CommandError as exc:
        return f"{saida.getvalue()}\nRECUSOU: {exc}"
    return saida.getvalue()


def _vinagrete_com_o_produto():
    ficha, antigo, _novo = REAPONTAMENTOS[0]
    Product.objects.create(sku=antigo, name="Mostarda da Casa", unit="un", base_price_q=1800)
    receita = Recipe.objects.create(
        ref=ficha, name="Vinagrete à Francesa", output_sku="VINAGRETE-FRANCES",
        batch_size=Decimal("0.9"),
    )
    RecipeItem.objects.create(recipe=receita, input_sku=antigo, quantity=Decimal("0.1"), unit="kg")
    return receita


def test_a_segunda_gravacao_nao_recusa_e_diz_que_ja_esta_aplicada():
    receita = _vinagrete_com_o_produto()
    _ficha, _antigo, novo = REAPONTAMENTOS[0]

    _rodar(apply=True)
    saida = _rodar(apply=True)

    assert "RECUSOU" not in saida, saida
    assert f"já existe, nada a criar: {novo}" in saida
    assert "nenhuma linha a reapontar" in saida
    assert Material.objects.filter(sku=novo).count() == 1
    assert list(RecipeItem.objects.filter(recipe=receita).values_list("input_sku", flat=True)) == [novo]


def test_o_estado_do_alpha_ja_curado_passa_no_ensaio():
    """O estado medido na cópia: o produto MT saiu, o insumo e a linha nova ficaram."""
    ficha, _antigo, novo = REAPONTAMENTOS[0]
    Material.objects.create(sku=novo, name="Mostarda Dijon Beaufor (balde 1 kg)", unit="kg")
    receita = Recipe.objects.create(
        ref=ficha, name="Vinagrete à Francesa", output_sku="VINAGRETE-FRANCES",
        batch_size=Decimal("0.9"),
    )
    RecipeItem.objects.create(recipe=receita, input_sku=novo, quantity=Decimal("0.2"), unit="kg")

    saida = _rodar()

    assert "RECUSOU" not in saida, saida
    assert f"já existe, nada a criar: {novo}" in saida


def test_insumo_no_mesmo_sku_em_outra_unidade_segue_recusado():
    """Achado do revisor: mesmo SKU em outra unidade não é curadoria aplicada, é outro insumo."""
    _ficha, _antigo, novo = REAPONTAMENTOS[0]
    Material.objects.create(sku=novo, name="Outro insumo", unit="l")

    saida = _rodar()

    assert "RECUSOU" in saida
    assert "já existe, nada a criar" not in saida
