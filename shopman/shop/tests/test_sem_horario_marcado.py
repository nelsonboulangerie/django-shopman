"""A linha "Sem horário marcado" se lê e se aceita como as outras da grade (DEV-2026-2042)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone

from shopman.shop.policies.no_set_time import NO_SET_TIME, is_no_set_time
from shopman.shop.services import fulfillment_window

pytestmark = pytest.mark.django_db


def test_a_linha_tem_rotulo_nao_tem_hora_e_e_aceita():
    ref = NO_SET_TIME["ref"]

    assert is_no_set_time(ref) and not is_no_set_time("slot-09") and not is_no_set_time("")
    assert fulfillment_window.window_label(ref, for_customer=True) == "Sem horário marcado"
    assert fulfillment_window.window_start_time(ref) is None
    assert fulfillment_window.validate(timezone.localdate() + timedelta(days=2), ref, ["CR"]) is None
