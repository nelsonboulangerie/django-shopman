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
    agora = timezone.now()
    assert agora == timezone.make_aware(datetime.combine(timezone.localdate(), time(10, 0)))
    # Os dois caminhos do Django: o ``default`` do campo e o cache que o ``get_default`` lê (#4276, #4279).
    assert [nome for nome, field in campos.items() if not field.default() == field.get_default() == agora] == []


def test_o_relogio_do_atendimento_nao_toca_os_outros_defaults(request):
    """Só anda quem capturou a parede: a expiração, a retenção e o default fixo seguem os seus (#4279)."""
    outros = {
        f"{model._meta.label}.{field.name}": (field, field.default)
        for model in apps.get_models()
        for field in model._meta.concrete_fields
        if field.default is not timezone.now
    }
    assert {
        "shop.UserNotification.retention_until",
        "doorman.VerificationCode.expires_at",
        "otp_totp.TOTPDevice.throttling_failure_timestamp",
    } <= set(outros)
    for field, _ in outros.values():
        field.get_default()
    caches = {nome: field.__dict__.get("_get_default") for nome, (field, _) in outros.items()}
    request.getfixturevalue("service_hours_clock")
    assert [
        nome
        for nome, (field, default) in outros.items()
        if field.default is not default or field.__dict__.get("_get_default") is not caches[nome]
    ] == []


@pytest.mark.parametrize("cache", ["cheio", "vazio"])
def test_o_relogio_do_atendimento_devolve_os_defaults_ao_sair(monkeypatch, request, cache):
    """Depois do teardown da fixture, todo default volta à parede, com ou sem cache antes (#4276)."""
    parede = timezone.now
    campos = {
        f"{model._meta.label}.{field.name}": field
        for model in apps.get_models()
        for field in model._meta.concrete_fields
        if field.default is parede
    }
    assert len(campos) >= 15
    for field in campos.values():
        if cache == "cheio":
            field.get_default()
        else:
            field.__dict__.pop("_get_default", None)  # o cached_property refaz o cache no próximo uso
    request.getfixturevalue("service_hours_clock")
    for field in campos.values():
        field.get_default()  # o uso durante o teste, que enche o cache se estava vazio
    monkeypatch.undo()  # o teardown da fixture, que desfaz o que ela trocou pelo monkeypatch
    assert timezone.now is parede
    assert [
        nome for nome, field in campos.items() if not (field.default is parede and field._get_default is parede)
    ] == []
