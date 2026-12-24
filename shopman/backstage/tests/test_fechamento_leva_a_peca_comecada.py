"""O fechamento leva a peça começada junto com o lote que morre (DEV-2026-1652).

O croque tira 0,2 do pão da vitrine, e a contagem do fechamento é de peça inteira: de
9,8 a perda levava 9, e 0,8 ficava para sempre no lote vencido.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from shopman.craftsman.models import Recipe
from shopman.offerman.models import Product
from shopman.stockman import stock
from shopman.stockman.models import Batch, Hold, HoldStatus, Move, Position

from shopman.backstage.models import DayClosing
from shopman.backstage.projections.closing import _build_items
from shopman.backstage.services.closing import perform_day_closing
from shopman.shop.models import Shop

pytestmark = pytest.mark.django_db

PAO = "PAO"


@pytest.fixture(autouse=True)
def vitrine(db):
    Shop.objects.create(name="Loja")
    return Position.objects.create(ref="vitrine", name="Vitrine", is_saleable=True)


def _lote(vitrine, qty, *, dias=0, unit="un", validade=2, **batch):
    product, _ = Product.objects.get_or_create(
        sku=PAO, defaults={"name": "Pão", "unit": unit, "shelf_life_days": validade},
    )
    Recipe.objects.get_or_create(ref="pao", defaults={"name": "Pão", "output_sku": PAO, "batch_size": 10})
    ref = ""
    if dias is not None:
        ref = f"L{Batch.objects.count()}"
        Batch.objects.create(ref=ref, sku=PAO, expiry_date=timezone.localdate() + timedelta(days=dias), **batch)
    return stock.receive(quantity=Decimal(qty), sku=PAO, position=vitrine, batch=ref, reason="fornada")


def _fecha(contou: str) -> dict:
    user = get_user_model().objects.create_user(username="quem-fecha", password="x")
    perform_day_closing(user=user, items=_build_items(), quantities_by_sku={PAO: contou})
    [row] = DayClosing.objects.get().data["items"]
    return row


def _ficou(quant) -> Decimal:
    quant.refresh_from_db()
    return quant.quantity


@pytest.mark.parametrize(("saldo", "contou", "ficou"), [
    ("9.8", "9", "0"),  # contou os inteiros
    ("9.8", "10", "0"),  # contou o começado como um
    ("0.8", "0", "0"),  # só restava o começado
    ("9.8", "7", "2"),  # a diferença da contagem segue à vista, em peça inteira
])
def test_a_peca_comecada_sai_com_o_lote_que_vence(vitrine, saldo, contou, ficou):
    quant = _lote(vitrine, saldo)
    row = _fecha(contou)
    assert _ficou(quant) == Decimal(ficou)
    assert row.get("qty_fraction_lost") == 0.8
    assert set(Move.objects.filter(quant=quant, delta__lt=0).values_list("kind", "reason")) == {
        (Move.Kind.WASTE, f"perda_vencido:{timezone.localdate()}")
    }


def test_lote_nao_conforme_leva_a_sua_com_o_motivo_dele(vitrine):
    quant = _lote(vitrine, "2.5", dias=1, nonconformity_reason="Assou demais", nonconformity_percent=20)
    _fecha("2")
    assert _ficou(quant) == 0
    assert set(Move.objects.filter(quant=quant, delta__lt=0).values_list("reason", flat=True)) == {
        f"perda_nao_conformidade:{timezone.localdate()}"
    }


def test_produto_do_dia_sem_lote_tambem_leva(vitrine):
    quant = _lote(vitrine, "3.6", dias=None, validade=0)
    _fecha("3")
    assert _ficou(quant) == 0


@pytest.mark.parametrize("reservado", ["1", "1.5"])
def test_o_reservado_fica_e_o_dia_fecha(vitrine, reservado):
    quant = _lote(vitrine, "1.8")
    Hold.objects.create(
        sku=PAO, quant=quant, quantity=Decimal(reservado), target_date=timezone.localdate(), status=HoldStatus.CONFIRMED,
    )
    _fecha("0")
    assert _ficou(quant) == Decimal(reservado)


def test_a_comecada_que_saiu_na_baixa_da_contagem_tambem_fica_registrada(vitrine):
    vence, vale = _lote(vitrine, "4.8"), _lote(vitrine, "5.2", dias=1)
    row = _fecha("10")
    assert (_ficou(vence), _ficou(vale)) == (Decimal("0"), Decimal("5.2"))
    assert (row["qty_expired"], row.get("qty_fraction_lost")) == (4, 0.8)


def test_lote_que_vale_amanha_guarda_a_peca_comecada(vitrine):
    quant = _lote(vitrine, "4.8", dias=1)
    row = _fecha("4")
    assert _ficou(quant) == Decimal("4.8")
    assert row.get("qty_fraction_lost", 0) == 0


def test_vendido_por_peso_segue_como_antes(vitrine):
    quant = _lote(vitrine, "2.5", unit="kg")
    row = _fecha("2")
    assert _ficou(quant) == Decimal("0.5")
    assert row.get("qty_fraction_lost", 0) == 0
