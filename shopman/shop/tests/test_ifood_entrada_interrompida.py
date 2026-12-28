"""O evento do iFood interrompido no meio volta a tempo do aceite, e alguém fica sabendo.

O iFood cancela em 8 minutos o pedido que ninguém aceita. O worker reserva o evento
antes de tratá-lo; se ele morre ali, ou se o banco cai antes de soltar a reserva, a
reentrega batia numa reserva de 15 minutos, calada: o pedido se perdia sem aviso.
"""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from django.db import OperationalError
from django.utils import timezone
from shopman.orderman.models import IdempotencyKey, Order

from shopman.backstage.models import OperatorAlert
from shopman.shop.models import Channel
from shopman.shop.services import ifood_events, webhook_idempotency

pytestmark = pytest.mark.django_db

_FIXTURE = Path(__file__).parent / "fixtures" / "ifood_order_real.json"
PEDIDO = "pedido-interrompido"
ACEITE = timedelta(minutes=8)


@pytest.fixture(autouse=True)
def _canal():
    Channel.objects.update_or_create(ref="ifood", defaults={
        "name": "iFood", "is_active": True,
        "config": {"confirmation": {"mode": "manual", "external_sla_minutes": 8}},
    })


def _pedido_do_ifood() -> dict:
    return {**json.loads(_FIXTURE.read_text()), "id": PEDIDO}


def _evento(code: str = "PLACED") -> dict:
    return {"id": f"evt-{code}", "fullCode": code, "orderId": PEDIDO, "createdAt": timezone.now().isoformat()}


def _ciclo(evento: dict, **fetch) -> tuple[dict, list[str]]:
    fetch = fetch or {"return_value": _pedido_do_ifood()}
    acked: list[str] = []
    with (
        patch("shopman.shop.services.ifood_orders.fetch_order", **fetch),
        patch.object(ifood_events, "acknowledge", side_effect=lambda ids: acked.extend(ids) or True),
    ):
        return ifood_events.process_events([evento]), acked


def _passam(tempo: timedelta) -> None:
    """O relógio anda: a reserva gravada fica ``tempo`` mais perto do fim."""
    for chave in IdempotencyKey.objects.filter(scope="webhook:ifood"):
        IdempotencyKey.objects.filter(pk=chave.pk).update(expires_at=chave.expires_at - tempo)


def _avisos():
    return OperatorAlert.objects.filter(type="ifood_order_not_ingested", resolved_at__isnull=True)


def _o_worker_morre_buscando_o_pedido(evento: dict) -> None:
    # ``SystemExit`` não é ``Exception``: atravessa o tratamento como a morte do processo.
    with pytest.raises(SystemExit):
        _ciclo(evento, side_effect=SystemExit)


def test_o_pedido_interrompido_entra_antes_de_o_ifood_cancelar():
    evento = _evento()
    _o_worker_morre_buscando_o_pedido(evento)

    _passam(timedelta(minutes=4))
    _ciclo(evento)

    assert Order.objects.filter(channel_ref="ifood", external_ref=PEDIDO).count() == 1


def test_a_reserva_parada_avisa_uma_vez_e_o_aviso_fecha_quando_o_pedido_entra():
    evento = _evento()
    _o_worker_morre_buscando_o_pedido(evento)

    _passam(timedelta(seconds=90))
    _, acked = _ciclo(evento)
    _ciclo(evento)

    assert acked == []
    assert _avisos().count() == 1
    assert "Portal do Parceiro" in _avisos().get().message

    _passam(timedelta(minutes=2))
    _, acked = _ciclo(evento)

    assert acked == [evento["id"]]
    assert not _avisos().exists()


def test_outra_instancia_trabalhando_agora_nao_e_aviso():
    evento = _evento()
    _o_worker_morre_buscando_o_pedido(evento)

    _passam(timedelta(seconds=20))
    _, acked = _ciclo(evento)

    assert acked == []
    assert not _avisos().exists()


def test_o_banco_que_cai_antes_de_soltar_a_reserva_nao_cala_o_aviso():
    evento = _evento()
    with patch.object(webhook_idempotency, "mark_failed", side_effect=OperationalError("conexão caiu")):
        _, acked = _ciclo(evento, side_effect=OperationalError("conexão caiu"))

    assert acked == []
    assert _avisos().count() == 1

    _passam(timedelta(minutes=4))
    _ciclo(evento)

    assert Order.objects.filter(channel_ref="ifood", external_ref=PEDIDO).count() == 1
    assert not _avisos().exists()


@pytest.mark.parametrize("code", [
    "PLACED", "ORDER_PATCHED", "CANCELLED", "CANCELLATION_REQUEST_FAILED",
    "CONFIRMED", "DISPATCHED", "CONCLUDED", "HANDSHAKE_DISPUTE", "HANDSHAKE_SETTLEMENT",
])
def test_nenhum_evento_fica_reservado_ate_o_prazo_do_aceite(code):
    """O worker morre logo depois de reservar: a reserva vence com folga para a reentrega."""
    reservar = webhook_idempotency.claim

    def reserva_e_morre(*args, **kwargs):
        reservar(*args, **kwargs)
        raise SystemExit

    with patch.object(webhook_idempotency, "claim", side_effect=reserva_e_morre), pytest.raises(SystemExit):
        _ciclo(_evento(code))

    reserva = IdempotencyKey.objects.get(scope="webhook:ifood")
    assert reserva.status == "in_progress"
    assert reserva.expires_at - timezone.now() < ACEITE / 2
