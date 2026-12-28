"""Quem toca por último no mesmo card não leva erro falso (DEV-2026-1734).

Com duas telas na mesma estação, "Recebi o cancelamento" e "Reabrir" tocados nas
duas davam erro na segunda ("Ticket não está cancelado."), depois de a primeira já
ter feito o que as duas pediram. É o que o Pronto já resolvia (DEV-2026-1262). E a
recusa de verdade passa a dizer o que houve e o que fazer.
"""

from __future__ import annotations

import pytest
from django.utils import timezone
from shopman.orderman.models import Order

from shopman.backstage.models import KDSInstance, KDSTicket
from shopman.backstage.services import kds
from shopman.backstage.services.exceptions import KDSError

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]


@pytest.fixture
def ticket(db):
    order = Order.objects.create(
        ref="KDS-DUPLO-1", channel_ref="web", session_key="sk-kds-duplo-1",
        status=Order.Status.PREPARING, total_q=1000,
    )
    station = KDSInstance.objects.create(ref="lanches", name="Lanches", type="prep")
    return KDSTicket.objects.create(
        session_key=order.session_key, kds_instance=station, items=[{"sku": "A", "name": "Croque", "qty": 1}],
    )


def _refusal(act, ticket, actor):
    """A frase da recusa, ou ``None`` quando o toque foi aceito."""
    try:
        act(ticket_pk=ticket.pk, actor=actor)
    except KDSError as exc:
        return str(exc)
    return None


def _cancel(ticket):
    KDSTicket.objects.filter(pk=ticket.pk).update(status="cancelled", cancelled_at=timezone.now())


def test_ciencia_do_cancelamento_nas_duas_telas_e_sucesso_e_guarda_quem_deu(ticket):
    _cancel(ticket)

    assert _refusal(kds.acknowledge_ticket, ticket, "kds:ana") is None
    assert _refusal(kds.acknowledge_ticket, ticket, "kds:bia") is None

    ticket.refresh_from_db()
    assert ticket.acknowledged_by == "kds:ana"


def test_reabrir_nas_duas_telas_e_sucesso_e_registra_uma_volta(ticket):
    kds.mark_ticket_done(ticket_pk=ticket.pk, actor="kds:ana")

    assert _refusal(kds.recall_ticket, ticket, "kds:ana") is None
    assert _refusal(kds.recall_ticket, ticket, "kds:bia") is None

    ticket.refresh_from_db()
    assert ticket.status == "in_progress"
    assert [entry["undone_by"] for entry in ticket.reopenings] == ["kds:ana"]


@pytest.mark.parametrize(
    ("prepare", "act", "says"),
    [
        (lambda t: _cancel(t), kds.start_ticket, "cancelado nesta estação. Não prepare"),
        (lambda t: _cancel(t), kds.mark_ticket_done, "cancelado nesta estação. Não prepare"),
        (lambda t: _cancel(t), kds.recall_ticket, "cancelado nesta estação. Não prepare"),
        (lambda t: kds.mark_ticket_done(ticket_pk=t.pk, actor="kds:ana"), kds.start_ticket, "toque em Reabrir no Histórico"),
        (lambda t: None, kds.recall_ticket, "ainda não foi marcado Pronto"),
        (lambda t: None, kds.acknowledge_ticket, "não foi cancelado nesta estação. Siga o preparo"),
    ],
    ids=["iniciar-cancelado", "pronto-cancelado", "reabrir-cancelado", "iniciar-pronto", "reabrir-aberto", "ciencia-viva"],
)
def test_a_recusa_diz_o_que_houve_e_o_que_fazer(ticket, prepare, act, says):
    prepare(ticket)

    assert says in (_refusal(act, ticket, "kds:bia") or "")
