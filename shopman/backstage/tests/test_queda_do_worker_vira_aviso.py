"""O ``maintenance_worker`` que cai e volta deixa o fato, e o Watchman avisa (#5705, #5508).

De 22 a 28/12/2026 ele caiu em cinco dias e voltou em menos de um minuto: o vigia do que segue parado
(``flow_watch``) não abriu nenhum aviso.
"""

from __future__ import annotations

import socket
from datetime import timedelta
from io import StringIO

import pytest
from django.conf import settings as django_settings
from django.core.cache import cache
from django.core.management import call_command
from django.utils import timezone

from shopman.backstage.models import OperatorAlert, ServerStart
from shopman.shop.management.commands import maintenance_worker

pytestmark = pytest.mark.django_db
SONDA = "maintenance_worker_restarts"
MAQUINA, TROCADA, DEPLOY_NOVO = (
    "maintenance-worker-94b86b544-g86hm", "maintenance-worker-94b86b544-x7k2p", "maintenance-worker-5b8ddb6bf-z8htp",
)


@pytest.fixture
def relogio(monkeypatch):
    cache.clear()
    agora = [timezone.now()]
    monkeypatch.setattr(timezone, "now", lambda: agora[0])
    yield lambda **passou: agora.__setitem__(0, agora[0] + timedelta(**passou))
    cache.clear()


@pytest.fixture
def sobe(monkeypatch, relogio):
    """O worker sobe pela entrada dele na máquina ``host``; o laço não roda."""
    monkeypatch.setattr(maintenance_worker.Command, "_loop", lambda self, interval, once: None)

    def _sobe(host, *, renovado=False):
        relogio(minutes=20)
        monkeypatch.setattr(socket, "gethostname", lambda: host)
        if renovado:
            monkeypatch.setenv("SHOPMAN_MAINTENANCE_WORKER_RENEWED", "1")
        call_command("maintenance_worker")

    return _sobe


@pytest.fixture
def avisos(settings):
    assert SONDA in django_settings.WATCHMAN["PROFILES"]["alerting"], "o worker cai, volta, e nenhuma sonda olha"
    copy = {**settings.WATCHMAN["ALERTING"][SONDA], "every_minutes": 0}  # cada chamada é uma rodada
    settings.WATCHMAN = {**settings.WATCHMAN, "PROFILES": {"alerting": [SONDA]}, "ALERTING": {SONDA: copy}}

    def _avisos():
        call_command("check_watchman_alerts", stdout=StringIO())
        return list(OperatorAlert.objects.filter(resolved_at__isnull=True).order_by("pk"))

    return _avisos


def test_uma_queda_e_atencao_duas_e_critico_e_um_dia_sem_queda_fecha(avisos, sobe, relogio):
    sobe(MAQUINA)
    assert avisos() == [], "a partida do deploy não é queda"

    sobe(MAQUINA)  # o contêiner morreu e a plataforma o subiu de novo, na mesma máquina
    (aviso,) = avisos()
    assert (aviso.type, aviso.severity) == ("watchman_check_failed", "warning")
    assert "Subiu de novo sem atualização:" in aviso.message

    sobe(TROCADA)
    avisos()
    (aviso,) = avisos()
    assert aviso.severity == "critical", "duas quedas no dia são defeito, não acaso"

    relogio(hours=25)
    assert avisos() == [], "um dia sem queda fecha o aviso"


def test_deploy_e_renovacao_nao_sao_queda(avisos, sobe):
    sobe(MAQUINA)
    sobe(DEPLOY_NOVO)
    sobe(DEPLOY_NOVO, renovado=True)  # o worker se trocou depois da volta do fantasma
    assert ServerStart.objects.count() == 2
    assert avisos() == []

    sobe(DEPLOY_NOVO)  # a marca da renovação vale uma partida só
    assert [aviso.severity for aviso in avisos()] == ["warning"]


def test_sem_partida_gravada_a_sonda_pula(avisos):
    from shopman.watchman.registry import build_registry

    assert avisos() == []
    sonda = next(check for check in build_registry().checks if check.id == SONDA)
    assert sonda.run(None).status.value == "skipped"
