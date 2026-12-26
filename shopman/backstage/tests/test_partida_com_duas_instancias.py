"""Um deploy que sobe duas instâncias não é troca da plataforma (DEV-2026-1703).

As duas nascem com o mesmo deploy no nome. A segunda saía como fora de deploy, e com a loja aberta todo deploy avisaria o
gerente de uma queda que não houve.
"""

from __future__ import annotations

import socket
from datetime import datetime, timedelta

import pytest
from django.utils import timezone

from shopman.backstage.models import OperatorAlert, ServerStart
from shopman.backstage.services import server_starts
from shopman.shop.services import business_calendar

pytestmark = pytest.mark.django_db
OPENING = timezone.make_aware(datetime(2026, 12, 26, 12, 6))
A1, A2, A3 = (f"web-operator-76c769bbf8-{instance}" for instance in ("bjbh2", "gcgnq", "zs5kf"))
B1, B2 = (f"web-operator-78cd4768b-{instance}" for instance in ("hfv88", "8vkf5"))


@pytest.fixture
def boot(monkeypatch, settings):
    settings.DEBUG = False

    class Open:
        is_open = True

    monkeypatch.setattr(business_calendar, "current_business_state", lambda **kwargs: Open)

    def _boot(host, *, minute):
        monkeypatch.setattr(timezone, "now", lambda: OPENING + timedelta(minutes=minute))
        monkeypatch.setattr(socket, "gethostname", lambda: host)
        server_starts.record_start()

    return _boot


def _judged():
    return [(start.host, start.out_of_deploy) for start in ServerStart.objects.order_by("started_at")]


def _alerts():
    return OperatorAlert.objects.filter(type="server_restarted").count()


def test_a_segunda_instancia_do_deploy_nao_e_troca_nem_avisa(boot):
    boot(A1, minute=0)
    boot(A2, minute=3)
    boot(B1, minute=60)
    boot(B2, minute=62)
    assert _judged() == [(A1, False), (A2, False), (B1, False), (B2, False)]
    assert _alerts() == 0, "o deploy avisou de uma queda que não houve"


def test_com_duas_instancias_a_troca_da_plataforma_segue_avisando(boot):
    boot(A1, minute=0)
    boot(A2, minute=3)
    boot(A3, minute=9)  # 9 min depois da primeira, como em 26/12 às 12h15
    assert _judged() == [(A1, False), (A2, False), (A3, True)]
    assert _alerts() == 1


def test_o_deploy_que_volta_comeca_a_contar_de_novo(boot):
    boot(A1, minute=0)
    boot(B1, minute=60)
    boot(A2, minute=120)
    boot(A3, minute=122)
    assert _judged() == [(A1, False), (B1, False), (A2, False), (A3, False)]
    assert _alerts() == 0
