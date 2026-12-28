"""O fechamento diz, na linha do pedido, o que está reservado em lote que vence (#5907).

O reservado não se baixa e não trava o dia (#5896): sem o aviso, o pão vencia preso a um
pedido, e o de outro dia não aparecia em lugar nenhum da tela.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from shopman.orderman.models import Order
from shopman.stockman.models import Hold, HoldStatus

from shopman.backstage.models import DayClosing
from shopman.shop.tests import _no_show as world

from .test_day_closing_not_picked_up import (  # noqa: F401
    _aberto,
    _fechar,
    _gerencia,
    _today_at,
    relogio,
    user,
)

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web", "pdv")]


@pytest.fixture
def vitrine(relogio):  # noqa: F811
    """Um lote de croissant que vence hoje e um de baguete que vale amanhã."""
    relogio(9)
    hoje = timezone.localdate()
    world.make_shop()
    lotes = {}
    for sku, vale_ate in (("CROISSANT", hoje), ("BAGUETE", hoje + timedelta(days=1))):
        world.product(sku, shelf_life_days=1)
        lotes[sku] = world.lot(sku, expires=vale_ate)
    relogio(19)
    return lotes


def _reserva(quant, qtd, referencia: str) -> None:
    Hold.objects.create(
        sku=quant.sku, quant=quant, quantity=Decimal(qtd), target_date=timezone.localdate(),
        status=HoldStatus.CONFIRMED, metadata={"reference": referencia},
    )


def _linhas(client, user) -> dict[str, str]:  # noqa: F811
    _gerencia(user)
    client.force_login(user)
    corpo = client.get("/api/v1/backstage/closing/").json()["closing"]
    return {linha["ref"]: linha["path_sentence"] for linha in corpo["pending_open_orders"]}


def test_o_pedido_de_hoje_e_o_de_amanha_dizem_o_que_vence_e_o_que_fazer(client, user, vitrine):  # noqa: F811
    vence = f"Tem reserva que vence até {timezone.localdate():%d/%m}: "
    _aberto("FV-HOJE", Order.Status.ACCEPTED, data=_today_at("18:00-18:30"))
    _aberto("FV-AMANHA", Order.Status.ACCEPTED, data=_today_at("09:00-09:30", days=1))
    _reserva(vitrine["CROISSANT"], 2, "order:FV-HOJE")
    _reserva(vitrine["CROISSANT"], 1, "order:FV-AMANHA")
    _reserva(vitrine["CROISSANT"], 2, "order:FV-AMANHA")

    assert _linhas(client, user) == {
        "FV-HOJE": f"{vence}2 un. de Croissant. Cancele ou remarque no Gestor.",
        "FV-AMANHA": f"{vence}3 un. de Croissant. Cancele ou remarque no Gestor.",
    }

    _fechar(user)
    registro = DayClosing.objects.get().data["pending_open_orders"]
    assert {linha["ref"] for linha in registro} == {"FV-HOJE", "FV-AMANHA"}, "o fechamento grava o que a tela disse"


def test_o_que_vale_amanha_e_a_sacola_nao_viram_aviso(client, user, vitrine):  # noqa: F811
    _aberto("FV-HOJE", Order.Status.ACCEPTED, data=_today_at("18:00-18:30"))
    _aberto("FV-AMANHA", Order.Status.ACCEPTED, data=_today_at("09:00-09:30", days=1))
    _reserva(vitrine["BAGUETE"], 2, "order:FV-HOJE")
    _reserva(vitrine["BAGUETE"], 2, "order:FV-AMANHA")
    _reserva(vitrine["CROISSANT"], 1, "sacola-aberta")

    assert _linhas(client, user) == {"FV-HOJE": "Cancele ou remarque no Gestor."}
