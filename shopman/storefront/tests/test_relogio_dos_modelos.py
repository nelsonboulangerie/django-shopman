"""O que nasce pelo default dos modelos anda no relógio do atendimento (#4199)."""

from datetime import datetime, time

import pytest
from django.utils import timezone

pytestmark = pytest.mark.django_db


def test_o_que_nasce_no_relogio_do_atendimento_ja_esta_disponivel_depois_das_10h(monkeypatch, request):
    """A parede às 15:00: a Directive nasce no relógio do atendimento e o despacho a roda."""
    import django.utils.timezone as django_timezone
    from shopman.orderman.models import Directive

    quinze = timezone.make_aware(datetime.combine(timezone.localdate(), time(15, 0)))

    class Parede(datetime):
        @classmethod
        def now(cls, tz=None):
            return quinze.astimezone(tz) if tz else quinze.replace(tzinfo=None)

    monkeypatch.setattr(django_timezone, "datetime", Parede)
    request.getfixturevalue("service_hours_clock")
    directive = Directive.objects.create(topic="relogio.teste", payload={})
    assert directive.available_at <= timezone.now()
