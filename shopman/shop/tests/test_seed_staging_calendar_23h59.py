"""Aceite do #5785: o teste do staging 24/7 não depende do relógio de parede."""

from __future__ import annotations

from datetime import datetime, time

import pytest
from django.utils import timezone

from shopman.shop.tests import test_seed_staging_calendar as calendar_tests

pytestmark = pytest.mark.django_db


def test_the_staging_store_test_passes_at_the_last_minute_of_the_day(settings, monkeypatch):
    last_minute = timezone.make_aware(datetime.combine(timezone.localdate(), time(23, 59, 30)))
    monkeypatch.setattr("django.utils.timezone.now", lambda: last_minute)

    calendar_tests.test_store_is_open_right_now_under_staging_autopilot(settings)
