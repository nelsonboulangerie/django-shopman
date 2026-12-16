"""O caixa de ontem aberto aparece na hora, no PDV e para a gerência (DEV-2026-1258).

Fechar o caixa é da gerência. Sem ninguém dela no fim do expediente, a gaveta segue
aberta e as vendas do dia seguinte entram no caixa de ontem. A venda não para por isso
(fila de cliente nunca espera o fechamento); o que não pode é misturar os dias em
silêncio. Antes, o PDV não dizia nada e o único aviso (`cash_shift_open_at_closing`,
no fechamento do dia) ia só ao dono, justamente quem não conta a gaveta.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.utils import timezone
from shopman.cashman import services as cash
from shopman.cashman.models import Terminal

from shopman.backstage.models import OperatorAlert
from shopman.backstage.projections.pos import build_pos
from shopman.backstage.services.alerts import visible_alert_audiences
from shopman.backstage.services.closing import _alert_open_cash_shifts

pytestmark = [pytest.mark.django_db, pytest.mark.channels("pdv")]


@pytest.fixture
def operador():
    from shopman.shop.models import Shop

    Shop.objects.get_or_create(name="Test Shop", defaults={"brand_name": "Test"})
    return get_user_model().objects.create_user(username="marina", password="x", is_staff=True)


def test_a_gaveta_aberta_ontem_aparece_no_pdv_com_o_dia(operador):
    ontem = timezone.now() - timedelta(days=1)
    cash.open_shift(operator=operador, float_q=10000, at=ontem)

    runtime = build_pos(terminal=Terminal.default(), operator=operador).cash_runtime

    assert runtime.has_open_shift is True
    assert getattr(runtime, "opened_before_today", None) is True
    assert getattr(runtime, "opened_day_display", None) == timezone.localdate(ontem).strftime("%d/%m")


def test_a_gaveta_aberta_hoje_nao_avisa(operador):
    cash.open_shift(operator=operador, float_q=10000)

    runtime = build_pos(terminal=Terminal.default(), operator=operador).cash_runtime

    assert getattr(runtime, "opened_before_today", None) is False


def test_o_aviso_do_caixa_aberto_no_fechamento_do_dia_chega_a_gerencia(operador):
    gerente = get_user_model().objects.create_user(username="gerente", password="x", is_staff=True)
    gerente.user_permissions.add(Permission.objects.get(codename="manage_orders", content_type__app_label="shop"))
    gerente = get_user_model().objects.get(pk=gerente.pk)

    _alert_open_cash_shifts(timezone.localdate(), [{"operator": "marina", "terminal_ref": "balcao-1"}])

    alerta = OperatorAlert.objects.get(type="cash_shift_open_at_closing")
    # Quem conta e fecha a gaveta é a gerência: o aviso é dela, não só do dono.
    assert alerta.audience in visible_alert_audiences(gerente)
    # O aviso não leva dinheiro: a contagem cega continua cega.
    assert "R$" not in alerta.message
