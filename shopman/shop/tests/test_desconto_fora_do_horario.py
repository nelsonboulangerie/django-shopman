"""O desconto por horário que nunca encontra a casa aberta vira aviso, e o aviso se fecha sozinho (#5893)."""

from __future__ import annotations

import pytest
from django.core.management import CommandError, call_command

from shopman.backstage.models import OperatorAlert
from shopman.backstage.projections.alerts import alert_context_href
from shopman.shop.models import RuleConfig, Shop

pytestmark = pytest.mark.django_db

ALERT = "discount_outside_opening_hours"


def _varre():
    try:
        call_command("check_discount_hours")
    except CommandError as exc:
        raise AssertionError(f"ninguém confere o horário do desconto: {exc}") from exc
    return OperatorAlert.objects.filter(type=ALERT, resolved_at__isnull=True)


@pytest.fixture
def loja():
    return Shop.objects.create(name="Casa", opening_hours={"tuesday": {"open": "09:00", "close": "17:00"}})


@pytest.fixture
def xepa(loja):
    RuleConfig.objects.filter(ref="happy_hour").delete()
    return RuleConfig.objects.create(
        ref="happy_hour", label="Hora da Xepa", rule_path="shopman.shop.rules.pricing.HappyHourRule", enabled=True,
        params={"discount_percent": 25, "start": "17:30", "end": "18:00"},
    )


def _janela(rule, start, end):
    RuleConfig.objects.filter(pk=rule.pk).update(params={"discount_percent": 25, "start": start, "end": end})


def _horario(loja, grade):
    loja.opening_hours = grade
    loja.save()


def test_a_janela_fora_do_horario_avisa_uma_vez_com_o_que_mudar(xepa, settings):
    settings.SHOPMAN_ADMIN_HOST = "admin.example.test"
    _varre()
    aviso = _varre().get()
    assert aviso.message == (
        "Hora da Xepa vale das 17h30 às 18h, mas a casa abre das 9h às 17h: o desconto nunca acontece. "
        "Mude o horário da regra no Admin, ou desligue-a."
    )
    href, label = alert_context_href(aviso, surface="orders", target_date="")
    assert href == f"https://admin.example.test/admin/shop/ruleconfig/{xepa.pk}/change/"
    assert label == "Abrir a regra no Admin"


def test_mudar_so_o_horario_da_loja_tambem_avisa_e_o_acerto_fecha(loja, xepa):
    _janela(xepa, "16:30", "17:00")
    assert not _varre().exists()

    _horario(loja, {"tuesday": {"open": "09:00", "close": "16:00"}})
    assert "abre das 9h às 16h" in _varre().get().message

    _horario(loja, {"tuesday": {"open": "09:00", "close": "16:31"}})
    assert not _varre().exists()


@pytest.mark.parametrize(
    ("start", "end", "avisa"),
    [("16:59", "18:00", False), ("17:00", "18:00", True), ("08:00", "09:00", True), ("08:00", "09:01", False),
     ("23:00", "09:30", False), ("23:00", "01:00", True), ("12:00", "12:00", True)],
)
def test_um_minuto_de_casa_aberta_basta(xepa, start, end, avisa):
    _janela(xepa, start, end)
    assert _varre().exists() is avisa


def test_regra_desligada_e_loja_sem_horario_nao_avisam(loja, xepa):
    assert _varre().exists()
    RuleConfig.objects.filter(pk=xepa.pk).update(enabled=False)
    assert not _varre().exists()
    RuleConfig.objects.filter(pk=xepa.pk).update(enabled=True)
    _horario(loja, {})
    assert not _varre().exists()


def test_a_janela_na_pausa_do_meio_do_dia_diz_os_turnos_reais(loja, xepa):
    _janela(xepa, "12:30", "13:30")
    _horario(loja, {"tuesday": {"open": "09:00", "close": "17:00", "breaks": [{"start": "12:00", "end": "14:00"}]}})
    assert "a casa abre das 9h às 12h e das 14h às 17h: o desconto nunca acontece." in _varre().get().message
