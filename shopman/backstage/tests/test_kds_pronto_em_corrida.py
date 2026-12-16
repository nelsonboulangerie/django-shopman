"""Dois dispositivos dando Pronto no mesmo card, no mesmo instante (DEV-2026-1262).

O segundo toque leu o ticket ainda aberto e chegou ao lock depois do primeiro. O
estado que ele pede ("pronto") já é o estado do ticket: é sucesso, nunca a recusa
"Ticket não está aberto." que a tela mostrava como erro falso, com o card preso
até o próximo refresh.
"""

from __future__ import annotations

import pytest
from shopman.orderman.models import Order

from shopman.backstage.models import KDSInstance, KDSTicket
from shopman.backstage.services import kds
from shopman.backstage.services.exceptions import KDSError

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]


@pytest.fixture
def ticket(db):
    order = Order.objects.create(
        ref="KDS-CORRIDA-1",
        channel_ref="web",
        session_key="sk-kds-corrida-1",
        status=Order.Status.PREPARING,
        total_q=1000,
    )
    instance = KDSInstance.objects.create(ref="prep-corrida", name="Preparo", type="prep")
    return KDSTicket.objects.create(
        session_key=order.session_key,
        kds_instance=instance,
        items=[{"sku": "A", "name": "Item", "qty": 1}],
    )


def _outro_dispositivo_vence_a_corrida(monkeypatch):
    """O Pronto do outro dispositivo entra entre a leitura deste toque e o lock dele."""
    real = kds.kds_core.complete_ticket

    def corrida(ticket, **kwargs):
        real(KDSTicket.objects.get(pk=ticket.pk), actor="kds:outro-dispositivo")
        return real(ticket, **kwargs)

    monkeypatch.setattr(kds.kds_core, "complete_ticket", corrida)


def test_pronto_simultaneo_de_dois_dispositivos_e_sucesso_para_os_dois(ticket, monkeypatch):
    _outro_dispositivo_vence_a_corrida(monkeypatch)

    try:
        result = kds.mark_ticket_done(ticket_pk=ticket.pk, actor="kds:este-dispositivo")
        recusa = None
    except KDSError as exc:
        result, recusa = None, str(exc)

    assert recusa is None, f"o segundo Pronto foi recusado: {recusa!r}"
    assert result.pk == ticket.pk
    assert result.status == "done"
    # Quem concluiu de fato fica registrado; o toque repetido não reescreve o fato.
    assert result.completed_by == "kds:outro-dispositivo"


def test_pronto_pela_api_em_corrida_responde_200(ticket, monkeypatch, client, django_user_model):
    from django.contrib.auth.models import Permission

    user = django_user_model.objects.create_user(username="kds-corrida", password="x", is_staff=True)
    user.user_permissions.add(Permission.objects.get(codename="operate_kds", content_type__app_label="backstage"))
    client.force_login(user)
    _outro_dispositivo_vence_a_corrida(monkeypatch)

    response = client.post(f"/api/v1/backstage/kds/tickets/{ticket.pk}/done/", content_type="application/json")

    assert response.status_code == 200, response.content
    ticket.refresh_from_db()
    assert ticket.status == "done"


def test_pronto_em_ticket_cancelado_continua_recusado(ticket, monkeypatch):
    """O atalho vale só para "já está pronto": ticket cancelado na corrida segue recusa."""
    from django.utils import timezone

    def cancelado_na_corrida(t, **kwargs):
        KDSTicket.objects.filter(pk=t.pk).update(status="cancelled", cancelled_at=timezone.now())
        return False

    monkeypatch.setattr(kds.kds_core, "complete_ticket", cancelado_na_corrida)

    with pytest.raises(KDSError):
        kds.mark_ticket_done(ticket_pk=ticket.pk, actor="kds:op")
