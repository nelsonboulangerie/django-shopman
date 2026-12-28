"""Encerrar os não retirados confere a lista do dia que a tela mostrou (DEV-2026-1822, #6108).

Com a tela de ontem ainda aberta, um pedido de hoje que já passou da hora travava o gesto:
"Há pedido pronto que a tela ainda não mostrava", e reler a tela de ontem não o mostrava.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone
from shopman.orderman.models import Order

from shopman.shop.tests import _no_show as world

from .test_day_closing_not_picked_up import (  # noqa: F401
    _assinatura,
    _gerencia,
    _today_at,
    build_day_closing,
    manager,
    paes,
    relogio,
    user,
)

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web", "pdv")]

GESTO = "/api/v1/backstage/closing/not-picked-up/"


@pytest.fixture
def ontem_e_hoje(paes, relogio, client, user, manager):  # noqa: F811
    """A tela lida ontem às 19h; hoje às 11h, um pedido de hoje também passou da hora."""
    relogio(9)
    world.ready_order("NR-ONTEM", [("CROIS", 1, 935)], data=_today_at("09:00-09:30"))
    world.ready_order("NR-HOJE", [("CROIS", 1, 935)], data=_today_at("09:00-09:30", days=1))
    _gerencia(user)
    client.force_login(user)
    relogio(19)
    tela = {**_assinatura(manager, build_day_closing()), "closing_date": timezone.localdate().isoformat()}
    assert [row["ref"] for row in tela["orders"]] == ["NR-ONTEM"]
    relogio(11, days=1)
    return tela


def _encerrados() -> set[str]:
    return set(Order.objects.filter(status=Order.Status.CANCELLED).values_list("ref", flat=True))


def test_a_tela_de_ontem_encerra_os_de_ontem_e_nao_toca_no_de_hoje(client, ontem_e_hoje):
    resposta = client.post(GESTO, ontem_e_hoje, content_type="application/json")

    assert resposta.status_code == 200, resposta.content.decode()
    assert resposta.json()["orders"] == ["NR-ONTEM"]
    assert _encerrados() == {"NR-ONTEM"}


@pytest.mark.parametrize("dias", [None, -1, 2], ids=["sem o dia", "anteontem", "amanhã"])
def test_sem_o_dia_ou_com_outro_recusa_e_manda_atualizar(client, ontem_e_hoje, dias):
    ontem = timezone.localdate() - timedelta(days=1)
    dia = None if dias is None else (ontem + timedelta(days=dias)).isoformat()
    resposta = client.post(GESTO, {**ontem_e_hoje, "closing_date": dia}, content_type="application/json")

    assert resposta.status_code == 409
    assert resposta.json()["detail"] == "Atualize a tela antes de encerrar os pedidos não retirados."
    assert resposta.json()["error"]["code"] == "closing_day_refused"
    assert _encerrados() == set()
