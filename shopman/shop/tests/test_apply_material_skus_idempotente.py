"""`apply_material_skus` é idempotente: rodar de novo num banco já curado não recusa.

Medido no ensaio do reseed (l73, 17/12) numa cópia do alpha: a curadoria já
estava aplicada (MOSTARDA-DIJON existe, a ficha do Vinagrete cita só ela) e o
comando saía 1 com duas recusas, contra o "Idempotente" da referência.
"""

from __future__ import annotations

import re
from decimal import Decimal
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from shopman.buyman.models import Material
from shopman.craftsman.models import Recipe, RecipeItem
from shopman.offerman.models import Product

from config.management.commands.apply_material_skus import CRIACOES, DIVISOES, REAPONTAMENTOS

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
    """O estado medido na cópia de 25/12: insumo, saldo e ficha em gramas, sem compra nem custo."""
    ficha, _antigo, novo = REAPONTAMENTOS[0]
    Material.objects.create(sku=novo, name="Mostarda Dijon Beaufor (balde 1 kg)", unit="g")
    receita = Recipe.objects.create(
        ref=ficha, name="Vinagrete à Francesa", output_sku="VINAGRETE-FRANCES",
        batch_size=Decimal("825"),
    )
    linha = RecipeItem.objects.create(recipe=receita, input_sku=novo, quantity=Decimal("200"), unit="g")

    saida = _rodar(apply=True)

    assert "RECUSOU" not in saida, saida
    assert f"já existe, nada a criar: {novo}" in saida
    linha.refresh_from_db()
    assert (linha.quantity, linha.unit) == (Decimal("200"), "g")
    assert Material.objects.get(sku=novo).unit == "g"


def test_a_curadoria_pede_a_unidade_em_que_o_seed_conta():
    """O insumo que a curadoria cria e o que o seed cria são o mesmo: uma unidade só (DEV-2026-1676)."""
    seed = (Path(__file__).resolve().parents[3] / "config/management/commands/seed.py").read_text()
    criados = {c["sku"]: c["unit"] for c in (*CRIACOES, *(d["nasce"] for d in DIVISOES))}
    do_seed = {sku: re.findall(rf'"{sku}": \("(\w+)", (?:None|\d+)\)', seed) for sku in criados}

    assert do_seed == {sku: [unit] for sku, unit in criados.items()}


def test_insumo_no_mesmo_sku_em_outra_unidade_segue_recusado():
    """Achado do revisor: mesmo SKU em outra unidade não é curadoria aplicada, é outro insumo."""
    _ficha, _antigo, novo = REAPONTAMENTOS[0]
    Material.objects.create(sku=novo, name="Outro insumo", unit="l")

    saida = _rodar()

    assert "RECUSOU" in saida
    assert "já existe, nada a criar" not in saida


@pytest.mark.parametrize(("unidade", "recusa"), [("kg", True), ("g", False)])
def test_o_insumo_nascido_da_divisao_ja_aplicada_responde_pela_mesma_regua(unidade, recusa):
    """O café genérico já virou dois: o que nasceu passa em gramas e é recusado em outra unidade."""
    [divisao] = DIVISOES
    Material.objects.create(sku=divisao["nasce"]["sku"], name="Café", unit=unidade)

    assert ("RECUSOU" in _rodar()) is recusa
