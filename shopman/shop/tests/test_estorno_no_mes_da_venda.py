"""O aviso da nota de estorno cita o mês da VENDA, não o do pedido.

Encomenda feita em 30 de dezembro e retirada em 2 de janeiro tem nota de janeiro. O aviso
dizia "Envie ao contador agora (a venda é de dezembro)".
"""

from __future__ import annotations

from datetime import datetime

import pytest
from django.utils import timezone
from shopman.orderman.models import Order

from shopman.shop.services import fiscal
from shopman.shop.tests.fiscal_document_support import authorized_note

pytestmark = pytest.mark.django_db


def _at(day: int, month: int, year: int, hour: int = 10):
    return timezone.make_aware(datetime(year, month, day, hour))


@pytest.fixture
def on_january_3(monkeypatch):
    monkeypatch.setattr(timezone, "now", lambda: _at(3, 1, 2027))


def _order(*, authorized=None, **moments) -> Order:
    order = Order.objects.create(ref="VIRADA", channel_ref="pdv", status="returned", total_q=1000, data={})
    Order.objects.filter(pk=order.pk).update(created_at=_at(30, 12, 2026), **{"completed_at": None, **moments})
    order.refresh_from_db()
    if authorized:
        authorized_note(order, access_key="4127" + "1" * 40, authorized_at=authorized.isoformat())
    return order


def test_encomenda_de_dezembro_retirada_em_janeiro(on_january_3):
    order = _order(completed_at=_at(2, 1, 2027))

    assert fiscal._return_note_deadline(order) == "Envie ao contador até o fim de janeiro:"


def test_desfeita_antes_de_sair_vale_a_hora_da_nota(on_january_3):
    order = _order(authorized=_at(2, 1, 2027))

    assert fiscal._return_note_deadline(order) == "Envie ao contador até o fim de janeiro:"


def test_venda_das_23h_de_31_de_dezembro_segue_de_dezembro(on_january_3):
    """O relógio é o da casa: 23h em Brasília já é 1º de janeiro em UTC."""
    order = _order(completed_at=_at(31, 12, 2026, 23))

    assert fiscal._return_note_deadline(order) == "Envie ao contador agora (a venda é de dezembro):"
