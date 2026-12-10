"""A encomenda só promete turno que a casa configurou.

O fallback 9h/12h/15h prometia fornada que a padaria pode não ter para uma
instalação nova, ou quando o Admin limpava os turnos. A fonte é a viva:
``Shop.defaults["pickup_slots"]``. Sem ela, a grade de encomenda fica vazia e
a loja pede outra data em vez de inventar horário.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from shopman.shop.models import Shop
from shopman.shop.services import fulfillment_window

pytestmark = pytest.mark.django_db

EVERY_DAY = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
ABERTO = {day: {"open": "07:00", "close": "22:00"} for day in EVERY_DAY}
TURNOS = [
    {"ref": "slot-10", "label": "A partir das 10h", "starts_at": "10:00"},
    {"ref": "slot-16", "label": "A partir das 16h", "starts_at": "16:00"},
]


def test_casa_sem_turnos_configurados_nao_inventa_9h_12h_15h():
    Shop.objects.create(name="Casa nova", opening_hours=ABERTO, defaults={})

    assert fulfillment_window.canonical_slots() == []


def test_leitura_da_fonte_viva_que_falha_nao_cai_nos_turnos_de_ontem(monkeypatch):
    monkeypatch.setattr(Shop, "load", classmethod(lambda cls: SimpleNamespace(defaults={})))

    assert fulfillment_window.canonical_slots() == []


def test_casa_configurada_entrega_exatamente_os_turnos_dela():
    Shop.objects.create(name="Casa configurada", opening_hours=ABERTO, defaults={"pickup_slots": TURNOS})

    assert fulfillment_window.canonical_slots() == TURNOS
