"""Só o que a casa vende tem hora sem vender (#5905)."""

from __future__ import annotations

from datetime import datetime, time, timedelta

import pytest
from django.utils import timezone
from shopman.offerman.models import Product
from shopman.stockman.models import Quant

from shopman.backstage.models import OutageReason, ShelfOutage
from shopman.backstage.projections.bi_explore import build_bi_explore
from shopman.backstage.services import shelf_outages

from .test_shelf_outage import _receber, apos_commit, canal, expediente, pao, vitrine  # noqa: F401

pytestmark = pytest.mark.django_db

METRICAS = ("unavailable_hours", "paused_hours", "unavailable_share")


def _ontem(hora: int):
    dia = timezone.localdate() - timedelta(days=1)
    return timezone.make_aware(datetime.combine(dia, time(hora)))


def _periodo(sku: str, inicio: int = 10, fim: int | None = None, motivo=OutageReason.PAUSED):
    return ShelfOutage.objects.create(
        sku=sku, channel_ref="web", reason=motivo,
        started_at=_ontem(inicio), ended_at=_ontem(fim) if fim else None,
    )


def _por_sku(metrica: str) -> dict[str, float]:
    ontem = timezone.localdate() - timedelta(days=1)
    leitura = build_bi_explore(metric=metrica, by="sku", date_from=ontem, date_to=ontem)
    return {linha.key: linha.value for linha in leitura.rows}


def test_insumo_que_se_move_nao_abre_periodo(vitrine, canal, pao, apos_commit):  # noqa: F811
    with apos_commit():
        _receber(Quant.objects.create(sku="FARINHA", position=vitrine), 5)
    shelf_outages.reconcile_outages()
    assert not ShelfOutage.objects.filter(sku="FARINHA").exists()


def test_periodo_do_insumo_deixa_de_contar_sem_sumir(canal, pao, expediente):  # noqa: F811
    Product.objects.filter(sku="PAO").update(is_sellable=False)
    aberto, fechado = _periodo("FARINHA"), _periodo("LEVAIN", fim=12)
    pausado = _periodo("PAO")
    antes = {metrica: _por_sku(metrica)["PAO"] for metrica in METRICAS}

    assert shelf_outages.reconcile_outages()["closed"] == 1

    for metrica in METRICAS:
        assert _por_sku(metrica) == {"PAO": antes[metrica]}, metrica
    aberto.refresh_from_db(), fechado.refresh_from_db(), pausado.refresh_from_db()
    assert not aberto.is_open and aberto.started_at == _ontem(10)
    assert fechado.ended_at == _ontem(12), "o que já estava fechado não muda de hora"
    assert pausado.is_open, "pausado de verdade segue contando"
    assert shelf_outages.reconcile_outages()["closed"] == 0, "rodar de novo não fecha nada"

    Product.objects.create(sku="FARINHA", name="Farinha", unit="kg", base_price_q=900, is_sellable=False)
    shelf_outages.reconcile_outages()
    assert "FARINHA" not in _por_sku("paused_hours"), "passar a vender não traz de volta o tempo de insumo"
    assert ShelfOutage.objects.get(sku="FARINHA", ended_at__isnull=True), "e a pausa de agora conta"


def test_esgotado_antigo_sem_cadastro_no_historico_segue_contando(canal, pao, expediente):  # noqa: F811
    """O histórico do cadastro pode ser mais novo que a falta: "esgotado" prova que se vendia."""
    _periodo("CROISSANT", fim=12, motivo=OutageReason.SOLD_OUT)
    antes = _por_sku("unavailable_hours")
    shelf_outages.reconcile_outages()
    assert antes == {"CROISSANT": 2} and _por_sku("unavailable_hours") == antes


def test_produto_que_saiu_do_catalogo_guarda_a_falta_que_teve(canal, pao, expediente):  # noqa: F811
    periodo = _periodo("PAO")
    antes = _por_sku("paused_hours")
    Product.objects.get(sku="PAO").delete()
    shelf_outages.reconcile_outages()
    periodo.refresh_from_db()
    assert not periodo.is_open, "fora do catálogo, a falta acaba"
    assert antes and _por_sku("paused_hours") == antes
