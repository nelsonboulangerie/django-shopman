"""A purga do sintético deixa o estoque zerado de verdade (#2438, ensaio de 17/12/2026).

O Stockman lê SKU sem nenhum saldo como "não rastreado", e o SKU não rastreado sai
sempre disponível. A purga prometia "o estoque fica zerado" e apagava todo saldo:
na cópia do alpha, 31 produtos da loja online passaram a aceitar qualquer quantidade.
O SKU que tinha saldo antes da purga sai dela rastreado, com saldo zero, no mesmo lugar.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.db.models import Sum
from django.utils import timezone
from shopman.offerman.models import Product
from shopman.stockman import stock
from shopman.stockman.models import Move, Position, Quant

from config import synthetic_purge
from shopman.shop.services import availability

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _go_live_desarmado(monkeypatch):
    monkeypatch.setenv("SHOPMAN_GO_LIVE", "false")
    monkeypatch.delenv("SHOPMAN_ADR015_FORCE", raising=False)


@pytest.fixture
def baguete_com_saldo_do_ensaio():
    Product.objects.create(
        sku="BGG-TESTE", name="Baguete teste", unit="un", base_price_q=1200, availability_policy="planned_ok",
    )
    vitrine = Position.objects.create(ref="vitrine-teste", name="Vitrine", kind="physical", is_saleable=True)
    stock.receive(Decimal("10"), "BGG-TESTE", vitrine, reason="ensaio")
    return vitrine


def test_sku_rastreado_antes_da_purga_nao_vira_estoque_ilimitado(baguete_com_saldo_do_ensaio):
    synthetic_purge.run(apply=True)

    resultado = availability.check("BGG-TESTE", Decimal("50"))
    assert resultado["is_tracked"] is True
    assert resultado["ok"] is False


def test_o_saldo_fica_zero_no_mesmo_lugar_e_sem_movimento(baguete_com_saldo_do_ensaio):
    synthetic_purge.run(apply=True)

    assert Move.objects.count() == 0
    quants = list(Quant.objects.filter(sku="BGG-TESTE").values_list("position_id", "target_date", "batch"))
    assert quants == [(baguete_com_saldo_do_ensaio.pk, None, "")]
    assert Quant.objects.aggregate(total=Sum("_quantity"))["total"] == Decimal("0")


def test_lote_e_fornada_planejada_do_ensaio_viram_um_saldo_fisico_zero(baguete_com_saldo_do_ensaio):
    vitrine = baguete_com_saldo_do_ensaio
    stock.receive(Decimal("4"), "BGG-TESTE", vitrine, batch="LOTE-ENSAIO", reason="ensaio")
    amanha = timezone.localdate() + timedelta(days=1)
    stock.receive(Decimal("20"), "BGG-TESTE", vitrine, target_date=amanha, reason="ensaio")
    assert Quant.objects.filter(sku="BGG-TESTE").count() == 3

    synthetic_purge.run(apply=True)

    quants = list(Quant.objects.filter(sku="BGG-TESTE").values_list("position_id", "target_date", "batch"))
    assert quants == [(vitrine.pk, None, "")]
    assert Move.objects.count() == 0
    assert availability.check("BGG-TESTE", Decimal("1"))["ok"] is False


def test_segunda_rodada_mantem_o_rastreio_sem_mudar_nada(baguete_com_saldo_do_ensaio):
    synthetic_purge.run(apply=True)
    report = synthetic_purge.run(apply=True)

    assert report.before == report.after
    assert report.removed(synthetic_purge.ZERO) == 0
    assert availability.check("BGG-TESTE", Decimal("50"))["is_tracked"] is True
