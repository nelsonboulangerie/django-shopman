"""O que nasce pelo default dos modelos anda no relógio do atendimento (#4199)."""

from datetime import datetime, time

import django.utils.timezone as django_timezone
import pytest
from django.apps import apps
from django.utils import timezone

pytestmark = pytest.mark.django_db


@pytest.fixture
def parede_as_15h(monkeypatch):
    """A parede às 15:00 de hoje: é também o relógio que os defaults capturaram."""
    quinze = timezone.make_aware(datetime.combine(timezone.localdate(), time(15, 0)))

    class Parede(datetime):
        @classmethod
        def now(cls, tz=None):
            return quinze.astimezone(tz) if tz else quinze.replace(tzinfo=None)

    monkeypatch.setattr(django_timezone, "datetime", Parede)


def test_o_que_nasce_no_relogio_do_atendimento_ja_esta_disponivel_depois_das_10h(parede_as_15h, request):
    """A Directive nasce no relógio do atendimento e o despacho a roda."""
    from shopman.orderman.models import Directive

    request.getfixturevalue("service_hours_clock")
    directive = Directive.objects.create(topic="relogio.teste", payload={})
    assert directive.available_at <= timezone.now()


def test_todo_default_do_relogio_anda_com_o_atendimento(parede_as_15h, request):
    """Todo campo ``default=timezone.now`` nasce no relógio do atendimento, não na parede."""
    campos = {
        f"{model.__name__}.{field.name}": field
        for model in apps.get_models()
        for field in model._meta.concrete_fields
        if field.default is timezone.now
    }
    do_shopman = [nome for nome, field in campos.items() if field.model.__module__.startswith("shopman.")]
    assert len(do_shopman) >= 15
    assert {"Directive.available_at", "OvenRun.armed_at", "Move.timestamp", "Shift.opened_at"} <= set(do_shopman)
    for field in campos.values():
        field.get_default()  # o callable fica no cache, como depois de um teste anterior
    request.getfixturevalue("service_hours_clock")
    assert [nome for nome, field in campos.items() if field.get_default() > timezone.now()] == []
