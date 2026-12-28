"""A etiqueta que não saiu e ninguém tratou aparece para o Watchman (#6340, DEV-2026-1990)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.conf import settings
from django.utils import timezone
from shopman.watchman.contracts import CheckContext, Status
from shopman.watchman.registry import build_registry

from shopman.backstage.models import OperatorAlert

pytestmark = pytest.mark.django_db
CHECK_ID = "labels_not_printed"
MESSAGE = "Não saiu: etiquetas 51 a 68 de 68 de pesagem, do dia 28/12."


def _run():
    by_id = {check.id: check for check in build_registry().checks}
    assert CHECK_ID in by_id, "a etiqueta não saiu, ninguém tratou e o Watchman não sabe"
    return by_id[CHECK_ID].run(CheckContext(profile="alerting", deadline=float("inf")))


def test_a_sonda_vira_aviso_com_texto():
    assert CHECK_ID in settings.WATCHMAN["PROFILES"]["alerting"], "a sonda não vira aviso"
    assert all(settings.WATCHMAN["ALERTING"][CHECK_ID].get(key) for key in ("label", "impact", "action"))


@pytest.mark.parametrize(
    ("minutes", "handled", "status"),
    [
        (10, {}, Status.PASS),
        (31, {}, Status.FAIL),
        (31, {"acknowledged": True}, Status.PASS),
        (31, {"resolved_at": timezone.now()}, Status.PASS),
    ],
)
def test_so_reprova_o_aviso_que_ficou_meia_hora_sem_ninguem(minutes, handled, status):
    assert _run().status is Status.PASS
    alert = OperatorAlert.objects.create(type="production_labels_not_printed", severity="error", message=MESSAGE)
    OperatorAlert.objects.filter(pk=alert.pk).update(
        created_at=timezone.now() - timedelta(minutes=minutes), **handled
    )
    result = _run()
    assert result.status is status
    if status is Status.FAIL:
        assert result.evidence["operator_where"] == MESSAGE
