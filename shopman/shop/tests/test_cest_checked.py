"""``cest_checked`` (DEV-2026-1623): passou de 45 dias sem conferir o CEST com o CONFAZ, vira aviso com a data."""

from __future__ import annotations

import time
from datetime import date, timedelta

import pytest
from django.conf import settings as django_settings
from django.core.cache import cache
from django.core.management import call_command
from django.utils import timezone
from shopman.watchman.contracts import CheckContext, Status
from shopman.watchman.registry import build_registry

pytestmark = pytest.mark.django_db


@pytest.fixture
def checked(monkeypatch, settings):
    settings.SHOPMAN_ENVIRONMENT = "staging"
    from shopman.fiscalman import cest_table

    def on(days_ago: int) -> date:
        day = timezone.localdate() - timedelta(days=days_ago)
        source = {"cest": {"read_on": "2020-01-01", "checked_on": day.isoformat(), "url": "https://www.confaz.fazenda.gov.br/x"}}
        monkeypatch.setattr(cest_table, "table_sources", lambda: source, raising=False)
        return day

    cache.clear()
    yield on
    cache.clear()


def _run():
    check = next((c for c in build_registry().for_profile("alerting") if c.id == "cest_checked"), None)
    assert check is not None, "ninguém percebe quando a conferência do CEST com o CONFAZ para"
    return check.run(CheckContext(profile="alerting", deadline=time.monotonic() + 5))


@pytest.mark.parametrize(("days", "status"), [(0, Status.PASS), (45, Status.PASS), (46, Status.FAIL)])
def test_it_fails_after_45_days(checked, days, status):
    checked(days)
    assert _run().status is status


def test_the_alert_says_the_date_the_source_and_what_to_do(checked):
    from shopman.backstage.models import OperatorAlert

    day = checked(60)
    call_command("check_watchman_alerts")
    alert = OperatorAlert.objects.filter(message__contains="CEST").first()
    assert alert, "sem aviso"
    for text in (f"Última leitura boa: {day:%d/%m/%Y}.", "www.confaz.fazenda.gov.br", "scripts/conferir_cest.sh"):
        assert text in alert.message
    assert alert.severity != "critical"
    assert django_settings.WATCHMAN["ALERTING"]["cest_checked"]["fails_to_page"] > 365, "aviso de cadastro não acorda ninguém"


def test_the_date_of_the_package_is_the_last_check_and_not_only_the_last_change(monkeypatch):
    from shopman.fiscalman import cest_table

    assert hasattr(cest_table, "table_checked_on"), "o pacote não diz quando a tabela foi conferida"
    for source, day in (({"read_on": "2026-12-24"}, 24), ({"read_on": "2026-12-24", "checked_on": "2026-12-30"}, 30)):
        monkeypatch.setattr(cest_table, "table_sources", lambda source=source: {"cest": source})
        assert cest_table.table_checked_on("cest") == date(2026, 12, day)
