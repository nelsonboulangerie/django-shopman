"""A volta do fantasma que não aconteceu vira aviso (DEV-2026-1502, #5647): sem ``FantasmaAlphaRun`` ok no
último dia de volta (segunda a sábado, 10h30 e a folga), a sonda ``fantasma_alpha`` do perfil ``alerting`` reprova.
"""

from __future__ import annotations

from datetime import datetime
from io import StringIO
from zoneinfo import ZoneInfo

import pytest
from django.conf import settings as django_settings
from django.core.cache import cache
from django.core.management import call_command
from django.utils import timezone
from shopman.watchman.contracts import CheckContext, Status
from shopman.watchman.registry import build_registry

from shopman.backstage.models import FantasmaAlphaRun, OperatorAlert

pytestmark = pytest.mark.django_db
CHECK_ID = "fantasma_alpha"
TZ = ZoneInfo(django_settings.TIME_ZONE)


def _em(dia: int, hora: int, minuto: int = 0) -> datetime:
    """Dezembro de 2026: 5 sábado, 7 segunda, 8 terça."""
    return datetime(2026, 12, dia, hora, minuto, tzinfo=TZ)


@pytest.fixture(autouse=True)
def alpha(monkeypatch, settings):
    monkeypatch.setenv("SHOPMAN_ADR015_FORCE", "0")
    settings.SHOPMAN_ENVIRONMENT = "staging"


def _check():
    by_id = {check.id: check for check in build_registry().checks}
    assert CHECK_ID in by_id, "sem a sonda, a volta do fantasma que não aconteceu fica calada"
    return by_id[CHECK_ID]


def _run(monkeypatch, agora: datetime):
    check = _check()
    monkeypatch.setattr(timezone, "now", lambda: agora)
    return check.run(CheckContext(profile="alerting", deadline=float("inf")))


def _volta(quando: datetime, *, ok: bool = True) -> None:
    FantasmaAlphaRun.objects.create(day=quando.date(), ran_at=quando, ok=ok)


def test_a_sonda_esta_no_perfil_que_vira_aviso_com_texto():
    _check()
    assert CHECK_ID in django_settings.WATCHMAN["PROFILES"]["alerting"]
    copy_ = django_settings.WATCHMAN["ALERTING"][CHECK_ID]
    assert all(copy_.get(key) for key in ("label", "impact", "action"))


def test_fora_do_alpha_ou_com_go_live_pula(monkeypatch, settings):
    settings.SHOPMAN_ENVIRONMENT = "production"
    assert _run(monkeypatch, _em(8, 12)).status is Status.SKIPPED
    settings.SHOPMAN_ENVIRONMENT = "staging"
    monkeypatch.setenv("SHOPMAN_ADR015_FORCE", "1")
    assert _run(monkeypatch, _em(8, 12)).status is Status.SKIPPED


def test_dia_sem_volta_ok_reprova_e_a_volta_ok_passa(monkeypatch):
    assert _run(monkeypatch, _em(8, 12)).status is Status.FAIL  # terça, nenhuma volta
    _volta(_em(8, 10, 31), ok=False)
    resultado = _run(monkeypatch, _em(8, 12))
    assert resultado.status is Status.FAIL, "a volta que falhou não conta como volta"
    assert resultado.evidence == {"day": "2026-12-08", "rounds": 1, "ok_rounds": 0}
    _volta(_em(8, 10, 36))
    assert _run(monkeypatch, _em(8, 12)).status is Status.PASS


def test_antes_da_janela_com_folga_vale_o_dia_de_volta_anterior(monkeypatch):
    _volta(_em(7, 10, 31))  # segunda
    assert _run(monkeypatch, _em(8, 11)).status is Status.PASS  # terça 11h: a volta de terça ainda cabe na folga
    assert _run(monkeypatch, _em(8, 11, 30)).status is Status.FAIL
    _volta(_em(5, 10, 31))  # sábado
    assert _run(monkeypatch, _em(7, 9)).status is Status.PASS  # segunda 9h: vale o sábado, o domingo não tem volta


def test_o_ciclo_abre_o_aviso_com_o_texto_da_casa(monkeypatch, settings):
    _check()
    cache.clear()
    settings.WATCHMAN = {**django_settings.WATCHMAN, "PROFILES": {"alerting": [CHECK_ID]}}
    for _ in range(2):  # a régua comum: o aviso nasce no 2º FAIL seguido
        cache.delete(f"watchman_alerts:{CHECK_ID}:ran_at")
        call_command("check_watchman_alerts", stdout=StringIO())
    [aviso] = OperatorAlert.objects.filter(type="watchman_check_failed", resolved_at__isnull=True)
    assert aviso.message.startswith("Volta diária do fantasma no alpha: com falha desde ")
    assert "manage.py fantasma_alpha --resultado" in aviso.message
