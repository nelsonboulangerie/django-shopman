"""O quadro da estação diz à tela quando leu e quando vira sem evento (#5263).

O relógio do card anda na tela a partir de ``generated_at``; ``next_turn_in_seconds``
é a próxima virada de tempo que nenhum evento anuncia: o Pronto que sai da janela de
desfazer, ou o dia que vira (a encomenda vira trabalho, o cancelado de ontem sai).
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from django.utils import timezone
from shopman.orderman.models import Order

from shopman.backstage.models import KDSInstance, KDSTicket
from shopman.backstage.projections.kds import build_kds_board
from shopman.shop.models import Shop

pytestmark = pytest.mark.django_db


@pytest.fixture
def prep():
    Shop.objects.create(name="Loja")
    return KDSInstance.objects.create(ref="relogio", name="Preparo", type="prep", target_time_minutes=10)


@pytest.fixture
def moment(monkeypatch):
    at = timezone.make_aware(datetime(2026, 12, 16, 23, 0))
    monkeypatch.setattr(timezone, "now", lambda: at)
    return at


def test_sem_pronto_na_janela_a_virada_e_a_meia_noite(prep, moment):
    board = build_kds_board(prep.ref)

    assert getattr(board, "next_turn_in_seconds", None) == 3600 + 1
    assert datetime.fromisoformat(board.generated_at) == moment


def test_o_pronto_que_sai_da_janela_de_desfazer_vem_antes(prep, moment):
    order = Order.objects.create(
        ref="REL-1", channel_ref="web", session_key="sk-rel-1", status=Order.Status.READY,
        total_q=1000, data={"fulfillment_type": "pickup"},
    )
    KDSTicket.objects.create(
        session_key=order.session_key, kds_instance=prep, status="done",
        items=[{"sku": "SKU", "name": "Produto", "qty": 1}],
        completed_at=moment - timedelta(minutes=10),
    )

    board = build_kds_board(prep.ref)

    assert [t.order_ref for t in board.recent_done] == ["REL-1"]
    assert getattr(board, "next_turn_in_seconds", None) == 20 * 60 + 1
