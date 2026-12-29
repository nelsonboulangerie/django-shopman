"""Quem fecha o dia não lê no Admin valor nenhum somado, nem depois da conciliação (DEV-2026-1852).

O registro nasce pelo fechamento de verdade e recebe a conciliação pelo serviço que o worker chama.
"""

from __future__ import annotations

import json

import pytest
from django.contrib import admin
from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from shopman.backstage.models import DayClosing
from shopman.backstage.services.closing import perform_day_closing
from shopman.backstage.services.financial_reconciliation import (
    build_financial_reconciliation,
    persist_financial_reconciliation,
)
from shopman.shop.tests.test_estorno_na_maquininha import _Balcao

pytestmark = pytest.mark.django_db

#: Chaves do fechamento e da conciliação que carregam valor somado.
MONEY = ("cash_shift_summary", "financial_reconciliation", "financial_reconciliation_errors")


@pytest.fixture
def fechamento() -> DayClosing:
    balcao = _Balcao()
    balcao.vender(client_request_id="adm-fech", payment_method="credit")
    perform_day_closing(user=balcao.manager, items=[], quantities_by_sku={}, nothing_to_count=True)
    persist_financial_reconciliation(build_financial_reconciliation(reconciliation_date=timezone.localdate()))
    closing = DayClosing.objects.get()
    assert closing.data["financial_reconciliation"]["captured_q"] == 1200, "a conciliação gravou o recebido"
    return closing


def _quem(username: str, *groups: str) -> User:
    call_command("setup_groups")
    user = User.objects.create_user(username, password="pw", is_staff=True)
    user.groups.add(*Group.objects.filter(name__in=groups))
    return user


def _pagina(client, user, closing) -> str:
    client.force_login(user)
    response = client.get(reverse("admin:backstage_dayclosing_change", args=[closing.pk]))
    assert response.status_code == 200
    return response.content.decode()


def test_o_gerente_abre_o_fechamento_e_nao_ve_valor_somado(client, fechamento):
    pagina = _pagina(client, _quem("gerente-adm", "Gerente"), fechamento)

    assert "production_summary" in pagina, "o que é da operação continua lá"
    assert [key for key in (*MONEY, "captured_q", "order_gross_q", "net_q") if key in pagina] == []


def test_o_dono_ve_o_registro_inteiro(client, fechamento):
    pagina = _pagina(client, _quem("dono-adm", "Dono", "Gerente"), fechamento)

    assert [key for key in MONEY if key not in pagina] == []


def test_chave_nova_nasce_escondida_de_quem_fecha(fechamento):
    fechamento.data["total_que_ainda_nao_existe"] = 123456
    visible = json.loads(admin.site._registry[DayClosing].operation_data_display(fechamento))

    assert "total_que_ainda_nao_existe" not in visible
    assert set(visible) == set(fechamento.data) - {*MONEY, "total_que_ainda_nao_existe"}
