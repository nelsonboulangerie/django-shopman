"""A ponte de incidentes parada vira aviso (DEV-2026-1356, #3960).

O cron do GitHub não é relógio: a ``incident-bridge.yml`` pede 12 rodadas por dia e recebeu de 1 a 3.
Quem confere a ponte é o ``maintenance_worker`` do alpha, pelo carimbo que toda rodada deixa em
``IncidentReaderCredential.last_seen_at``. Antes, a ponte podia parar e ninguém sabia.
"""

from __future__ import annotations

from datetime import timedelta
from io import StringIO

import pytest
from django.conf import settings as django_settings
from django.core.cache import cache
from django.core.management import call_command
from django.utils import timezone
from shopman.watchman.contracts import CheckContext, Status
from shopman.watchman.registry import build_registry

from shopman.backstage.models import IncidentReaderCredential, OperatorAlert

pytestmark = pytest.mark.django_db
CHECK_ID = "incident_bridge"


def _check():
    by_id = {check.id: check for check in build_registry().checks}
    assert CHECK_ID in by_id, "sem a sonda, a ponte de incidentes para e ninguém fica sabendo"
    return by_id[CHECK_ID]


def _run():
    return _check().run(CheckContext(profile="alerting", deadline=float("inf")))


def _ponte(*, leu_ha=None, emitida_ha=timedelta(days=10), vale_ate=timedelta(days=60), ativa=True):
    credential, token = IncidentReaderCredential.issue(label="ponte", expires_at=timezone.now() + vale_ate)
    now = timezone.now()
    IncidentReaderCredential.objects.filter(pk=credential.pk).update(
        created_at=now - emitida_ha, is_active=ativa, last_seen_at=None if leu_ha is None else now - leu_ha
    )
    return token


def test_a_sonda_esta_no_perfil_que_vira_aviso_com_texto():
    assert CHECK_ID in django_settings.WATCHMAN["PROFILES"]["alerting"]
    copy_ = django_settings.WATCHMAN["ALERTING"][CHECK_ID]
    assert all(copy_.get(key) for key in ("label", "impact", "action"))


def test_ponte_desligada_nao_reprova():
    assert _run().status is Status.SKIPPED
    _ponte(leu_ha=timedelta(days=5), ativa=False)  # revogada no Admin: desligada de propósito
    assert _run().status is Status.SKIPPED


def test_ponte_que_leu_ha_pouco_passa_e_a_que_se_calou_reprova():
    _ponte(leu_ha=timedelta(hours=26))  # o maior buraco medido do cron do GitHub
    assert _run().status is Status.PASS
    IncidentReaderCredential.objects.update(last_seen_at=timezone.now() - timedelta(hours=31))
    result = _run()
    assert result.status is Status.FAIL
    assert result.evidence["limit_hours"] == 30 and result.evidence["age_hours"] >= 31


def test_credencial_emitida_e_nunca_lida_ou_vencida_tambem_e_ponte_parada():
    _ponte(emitida_ha=timedelta(hours=1))
    assert _run().status is Status.PASS, "recém-emitida: a primeira rodada ainda não veio"
    IncidentReaderCredential.objects.update(created_at=timezone.now() - timedelta(hours=31))
    assert _run().status is Status.FAIL
    IncidentReaderCredential.objects.all().delete()
    token = _ponte(leu_ha=timedelta(minutes=2), vale_ate=timedelta(minutes=-1))
    assert IncidentReaderCredential.verify(token) is None, "vencida, a ponte é recusada e o carimbo não anda"
    assert _run().status is Status.FAIL, "lida há 2 min e vencida há 1: a próxima rodada já é recusada"


def test_o_ciclo_do_maintenance_worker_abre_o_aviso_e_a_leitura_da_ponte_o_fecha(settings):
    _check()
    cache.clear()
    # Só esta sonda no ciclo: as outras do perfil perguntam à rede.
    settings.WATCHMAN = {**django_settings.WATCHMAN, "PROFILES": {"alerting": [CHECK_ID]}}
    token = _ponte(leu_ha=timedelta(hours=31))
    call_command("check_watchman_alerts", stdout=StringIO())
    [aviso] = OperatorAlert.objects.filter(type="watchman_check_failed", resolved_at__isnull=True)
    assert aviso.message.startswith("Ponte dos alertas para as issues do GitHub: com falha desde ")
    assert "O que fazer: rodar à mão o workflow Incident Bridge" in aviso.message
    assert "issue_incident_reader_credential" in aviso.message and "INCIDENTS_TOKEN" in aviso.message

    assert IncidentReaderCredential.verify(token) is not None  # a rodada seguinte da ponte
    for _ in range(3):  # fecha no 3º PASS seguido, a régua comum da ponte check para aviso
        cache.delete(f"watchman_alerts:{CHECK_ID}:ran_at")
        call_command("check_watchman_alerts", stdout=StringIO())
    assert not OperatorAlert.objects.filter(type="watchman_check_failed", resolved_at__isnull=True).exists()
