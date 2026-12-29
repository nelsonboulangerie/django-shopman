"""O código de acesso que ficou no meio do envio vira aviso, com a porta que segue valendo (DEV-2026-1873)."""

from __future__ import annotations

from datetime import timedelta
from io import StringIO

import pytest
from django.conf import settings as django_settings
from django.core.cache import cache
from django.core.management import call_command
from django.utils import timezone
from shopman.doorman.models import VerificationCode

from shopman.backstage.models import OperatorAlert

pytestmark = pytest.mark.django_db

CHECK = "login_code_delivery"
PHONE = "+5543999990001"


def _only_this_check(settings):
    """Roda só esta sonda, a cada chamada. Afirma no teste, e não numa fixture, que ela existe."""
    cache.clear()
    assert CHECK in django_settings.WATCHMAN["PROFILES"]["alerting"]
    copy = {**settings.WATCHMAN["ALERTING"][CHECK], "every_minutes": 0}
    settings.WATCHMAN = {**settings.WATCHMAN, "PROFILES": {"alerting": [CHECK]}, "ALERTING": {CHECK: copy}}


def _code(*, started=True, expired=True, status="pending"):
    now = timezone.now()
    return VerificationCode.objects.create(
        target_value=PHONE,
        status=status,
        delivery_started_at=now - timedelta(minutes=20) if started else None,
        expires_at=now + timedelta(minutes=-10 if expired else 5),
    )


def _round() -> None:
    call_command("check_watchman_alerts", stdout=StringIO())


def test_o_envio_interrompido_abre_um_aviso_que_diz_por_onde_o_cliente_entra(settings):
    _only_this_check(settings)
    code = _code()

    _round()
    _round()

    alert = OperatorAlert.objects.get(resolved_at__isnull=True)
    assert "Entrar pelo WhatsApp segue valendo" in alert.message
    assert "1 código parou no meio do envio" in alert.message
    assert alert.severity == "error", "não é urgência: não sai e-mail"
    assert str(code.pk) in alert.technical_detail
    assert "reconcile_otp_delivery_privacy" in alert.technical_detail
    assert PHONE not in alert.message + alert.technical_detail


def test_a_conferencia_feita_fecha_o_aviso(settings):
    _only_this_check(settings)
    code = _code()
    _round()

    call_command(
        "reconcile_otp_delivery_privacy", code_id=str(code.pk), outcome="rejected", evidence_ref="sms/2026-001"
    )
    _round()

    assert not OperatorAlert.objects.filter(resolved_at__isnull=True).exists()


@pytest.mark.parametrize(
    "case",
    [{"expired": False}, {"started": False}, {"status": "sent"}, {"status": "failed"}],
    ids=["envio em curso", "nunca comecou", "enviado", "recusado"],
)
def test_envio_normal_nao_vira_aviso(case, settings):
    _only_this_check(settings)
    _code(**case)

    _round()

    assert not OperatorAlert.objects.exists()
