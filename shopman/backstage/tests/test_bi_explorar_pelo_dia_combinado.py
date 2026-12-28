"""O Explorar põe a encomenda no dia combinado, o mesmo em que a tela Vendas a soma (#3427)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone
from shopman.orderman.models import Order

from shopman.backstage.projections.bi_explore import WEEKDAY_LABELS, build_bi_explore
from shopman.backstage.projections.bi_sales import build_bi_sales
from shopman.shop.tests.test_pos_scheduled_order import _close, _payload, balcao  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def dias(balcao, monkeypatch):  # noqa: F811
    """Vende hoje, no balcão, um item para já e dois para amanhã. O B.I. é lido amanhã, na mesma hora."""
    operator, shift = balcao
    hoje = timezone.localdate()
    amanha = hoje + timedelta(days=1)
    _close(operator, _payload(shift, client_request_id="para-ja"))
    dois = [{"sku": "CR", "name": "CR", "qty": 2, "unit_price_q": 900}]
    result = _close(operator, _payload(
        shift, client_request_id="encomenda", items=dois,
        delivery_date=amanha.isoformat(), delivery_time_slot="10:00-10:30",
    ))
    encomenda = Order.objects.get(ref=result.order_ref)
    assert timezone.localdate(encomenda.created_at) == hoje and encomenda.total_q == 1800

    agora = timezone.now
    monkeypatch.setattr(timezone, "now", lambda: agora() + timedelta(days=1))
    return hoje, amanha, timezone.localtime(encomenda.created_at).hour


def _explora(metric: str, by: str, de, ate) -> dict[str, float]:
    return {row.key: row.value for row in build_bi_explore(metric=metric, by=by, date_from=de, date_to=ate).rows}


def test_cada_dia_do_explorar_bate_com_vendas(dias):
    hoje, amanha, _hora = dias
    vendas = {day.date: float(day.revenue_q) for day in build_bi_sales(date_from=hoje, date_to=amanha).days}
    assert vendas == {hoje.isoformat(): 900.0, amanha.isoformat(): 1800.0}

    assert _explora("revenue", "time", hoje, amanha) == vendas
    assert _explora("payment_received", "time", hoje, amanha) == vendas
    assert _explora("qty_sold", "time", hoje, amanha) == {hoje.isoformat(): 1.0, amanha.isoformat(): 2.0}


@pytest.mark.parametrize("metric", ["revenue", "orders", "qty_sold", "payment_received", "payment_orders"])
def test_o_dia_da_semana_e_o_do_dia_combinado_e_a_hora_e_a_do_pedido(dias, metric):
    _hoje, amanha, hora = dias
    report = build_bi_explore(metric=metric, by="weekday", by2="hour", date_from=amanha, date_to=amanha)

    assert [(row.label, row.key2) for row in report.rows] == [(WEEKDAY_LABELS[amanha.weekday()], f"{hora:02d}")]
