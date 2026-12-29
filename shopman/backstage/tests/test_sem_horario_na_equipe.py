"""O pedido "Sem horário marcado" na mão da equipe: o prazo é o fechamento (dono, 29/12/2026).

"avisamos assim que ficar pronto (dentro do expediente, claro)". Sem hora combinada, a
Cozinha e o Gestor contavam a meta da etapa: o pedido de 60 croissants ficava atrasado dez
minutos depois de chegar. E o não retirado liberava uma hora depois de pronto, com o cliente
recém-avisado. A casa aqui fecha às 19h.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone
from shopman.orderman.models import Order

from shopman.backstage.models import KDSInstance, KDSTicket
from shopman.backstage.projections.kds import build_kds_board
from shopman.backstage.projections.order_attention import _agreed_goal
from shopman.shop.services import kds_alerts, no_show
from shopman.shop.tests import _no_show as world

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web", "pdv")]

SEM_HORARIO = "no-set-time"


@pytest.fixture
def relogio(monkeypatch):
    def set_now(hour: int, minute: int = 0):
        moment = world.at(hour, minute)
        monkeypatch.setattr(timezone, "now", lambda: moment)
        return moment

    return set_now


@pytest.fixture(autouse=True)
def casa():
    world.make_shop()
    world.product("CROIS", price_q=935)
    world.lot("CROIS")


def _combinado(slot: str) -> dict:
    data = {"delivery_date": timezone.localdate().isoformat(), "fulfillment_type": "pickup", "is_preorder": True}
    return {**data, "delivery_time_slot": slot} if slot else data


def _na_cozinha(slot: str):
    order = Order.objects.create(
        ref="WEB-GRANDE", channel_ref="web", session_key="sk-grande", status=Order.Status.PREPARING,
        total_q=56100, data=_combinado(slot),
    )
    forno = KDSInstance.objects.create(ref="forno", name="Forno", type="prep", target_time_minutes=10)
    ticket = KDSTicket.objects.create(
        session_key=order.session_key, kds_instance=forno,
        items=[{"sku": "CROIS", "name": "Croissant", "qty": 60, "line_id": "L1"}],
    )
    KDSTicket.objects.filter(pk=ticket.pk).update(created_at=world.at(9))
    ticket.refresh_from_db()
    return order, ticket


def _card():
    [card] = build_kds_board("forno").tickets
    return card


def test_na_cozinha_o_prazo_e_o_fechamento_e_o_card_diz_sem_horario(relogio):
    relogio(11)
    _order, ticket = _na_cozinha(SEM_HORARIO)

    assert _card().timer_class == "timer-ok"
    assert _card().due_time_display == "retirada sem horário marcado"
    assert _card().due_clock_display == "19h"
    assert kds_alerts.late_check_at(ticket) == world.at(19)

    relogio(19, 1)
    assert _card().timer_class == "timer-late"


def test_na_cozinha_sem_nada_combinado_segue_a_meta_da_estacao(relogio):
    relogio(11)
    _order, ticket = _na_cozinha("")

    assert _card().timer_class == "timer-late"
    assert _card().due_time_display == ""
    assert kds_alerts.late_check_at(ticket) == world.at(9, 10)


def test_no_gestor_a_meta_se_estica_ate_o_fechamento(relogio):
    relogio(11)
    order, _ticket = _na_cozinha(SEM_HORARIO)

    meta = _agreed_goal(order, "mark_ready", world.at(9).isoformat(), 10, None)

    assert meta == {"goal_minutes": 600, "goal_label": "sem horário marcado, prazo até as 19h"}


def test_nao_retirado_espera_o_corte_do_dia_mesmo_sem_pagamento(relogio):
    relogio(12)
    order = world.ready_order("NS-GRANDE", [("CROIS", 2, 935)], data=_combinado(SEM_HORARIO))

    relogio(15)
    assert no_show.release_gate(order) == (
        world.at(19), "Pedido sem horário marcado: o não retirado libera às 19h.",
    )
    relogio(19)
    assert no_show.release_gate(order) == (None, "")


def test_pronto_em_cima_do_corte_a_tolerancia_conta_do_aviso(relogio):
    relogio(18, 50)
    order = world.ready_order("NS-TARDE", [("CROIS", 2, 935)], data=_combinado(SEM_HORARIO))

    relogio(19)
    assert no_show.release_gate(order)[0] == world.at(18, 50) + timedelta(hours=1)
