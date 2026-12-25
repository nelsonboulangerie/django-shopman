"""O agente do balcão que se cala só vira aviso com a loja aberta (DEV-2026-1662, #5657).

Em 22, 23 e 24/12/2026 o computador do balcão foi desligado no fim do dia com o caixa ainda aberto, e cada noite
abriu um aviso crítico (18h40, 17h54 e 17h14, com a loja fechando às 17h). O horário vem do calendário vivo da casa.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from io import StringIO
from zoneinfo import ZoneInfo

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.utils import timezone
from shopman.cashman.models import Shift, Terminal
from shopman.watchman.registry import build_registry

from shopman.backstage.models import OperatorAlert, PrintAgentCredential
from shopman.shop.models import Shop

pytestmark = pytest.mark.django_db
TZ = ZoneInfo("America/Sao_Paulo")
GRADE = {dia: {"open": "09:00", "close": "17:00"} for dia in ("tuesday", "wednesday", "thursday", "friday", "saturday")}
EXCECOES = [
    {"date": "2026-12-25", "label": "Natal"},
    {"date": "2026-12-31", "label": "Véspera", "closed": False, "open": "09:00", "close": "12:00"},
]


def _em(dia: int, hora: int, minuto: int = 0) -> datetime:
    """Dezembro de 2026: 24 quinta, 25 sexta (Natal), 26 sábado, 28 segunda, 31 quinta."""
    return datetime(2026, 12, dia, hora, minuto, tzinfo=TZ)


@pytest.fixture
def balcao(monkeypatch):
    cache.clear()
    Shop.objects.create(name="Loja", timezone="America/Sao_Paulo", opening_hours=GRADE, defaults={"closed_dates": EXCECOES})
    terminal = Terminal.objects.create(ref="pdv-main", label="PDV principal")
    credential, _ = PrintAgentCredential.issue(terminal=terminal, label="relay")
    Shift.objects.create(terminal=terminal, opened_by=get_user_model().objects.create_user(username="caixa"))

    def em(agora: datetime, *, falou: datetime) -> None:
        PrintAgentCredential.objects.filter(pk=credential.pk).update(rotated_at=_em(1, 9), last_seen_at=falou)
        monkeypatch.setattr(timezone, "now", lambda: agora)

    yield em
    cache.clear()


def _sonda() -> str:
    return next(c for c in build_registry().checks if c.id == "print_relay").run(None).status.value


@pytest.mark.parametrize(
    ("agora", "falou", "esperado"),
    [
        pytest.param(_em(24, 17, 14), _em(24, 17, 3), "skipped", id="desligado-depois-de-fechar"),
        pytest.param(_em(24, 14, 11), _em(24, 14), "fail", id="caiu-no-expediente"),
        pytest.param(_em(24, 14, 9), _em(24, 14), "skipped", id="nove-minutos-ainda-nao"),
        pytest.param(_em(24, 16, 59), _em(24, 16, 48), "fail", id="caiu-e-deu-10-min-antes-de-fechar"),
        pytest.param(_em(24, 17, 5), _em(24, 16, 54), "skipped", id="caiu-perto-de-fechar"),
        pytest.param(_em(25, 11), _em(24, 16, 54), "skipped", id="feriado"),
        pytest.param(_em(26, 8, 50), _em(24, 16, 54), "skipped", id="antes-de-abrir"),
        pytest.param(_em(26, 9, 5), _em(24, 16, 54), "skipped", id="abriu-ha-5-min"),
        pytest.param(_em(26, 9, 10), _em(24, 16, 54), "fail", id="abriu-e-segue-mudo"),
        pytest.param(_em(28, 11), _em(26, 16), "skipped", id="segunda-fechada"),
        pytest.param(_em(31, 11), _em(31, 10), "fail", id="excecao-dentro-do-horario"),
        pytest.param(_em(31, 12, 30), _em(31, 12, 5), "skipped", id="excecao-fecha-mais-cedo"),
    ],
)
def test_o_agente_calado_so_reprova_com_a_loja_aberta_ha_10_min(balcao, agora, falou, esperado):
    balcao(agora, falou=falou)
    assert _sonda() == esperado


def test_o_horario_vem_do_calendario_da_casa(balcao):
    balcao(_em(24, 18, 30), falou=_em(24, 18))
    assert _sonda() == "skipped"
    Shop.objects.update(opening_hours={"thursday": {"open": "09:00", "close": "20:00"}})
    cache.clear()
    assert _sonda() == "fail"


def test_o_aviso_do_expediente_atravessa_a_noite_aberto_e_fecha_quando_o_agente_fala(balcao, settings):
    copy = {**settings.WATCHMAN["ALERTING"]["print_relay"], "every_minutes": 0}  # cada chamada é uma rodada
    settings.WATCHMAN = {**settings.WATCHMAN, "PROFILES": {"alerting": ["print_relay"]}, "ALERTING": {"print_relay": copy}}

    def rodada(agora, falou, vezes=1):
        balcao(agora, falou=falou)
        for _ in range(vezes):
            call_command("check_watchman_alerts", stdout=StringIO())

    parou = _em(24, 16, 48)
    rodada(_em(24, 16, 59), parou)
    aviso = OperatorAlert.objects.get(type="pos_relay_silent")
    assert aviso.severity == "error"

    rodada(_em(24, 17, 30), parou, vezes=4)  # fechada: não fecha o aviso, e também não o agrava à noite
    aviso.refresh_from_db()
    assert aviso.resolved_at is None and aviso.severity == "error"

    rodada(_em(26, 9, 10), parou)
    aviso.refresh_from_db()
    assert aviso.severity == "critical"

    rodada(_em(26, 9, 30), _em(26, 9, 30) - timedelta(seconds=2), vezes=3)
    aviso.refresh_from_db()
    assert aviso.resolved_at is not None and OperatorAlert.objects.filter(type="pos_relay_silent").count() == 1
