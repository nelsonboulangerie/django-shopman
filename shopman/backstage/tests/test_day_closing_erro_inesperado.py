"""A falha inesperada no fechamento vira 500 com alerta, nunca 400 mudo.

A auditoria #4823 mediu que ``DayClosingView.post`` conservava um
``except Exception`` defensivo: um ``RuntimeError`` de ``perform_day_closing``
voltava 400, o ``got_request_exception`` não disparava e ninguém recebia o
``OperatorAlert``. O contrato da ficha DEV-2026-304 e o K2 mandam a exceção
inesperada seguir para o ``handler500``, que responde o JSON fixo e deixa o
alerta no sinal.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.test import Client
from django.utils import timezone

from shopman.backstage.models import DayClosing, OperatorAlert
from shopman.shop.api_errors import UNAVAILABLE_DETAIL

pytestmark = pytest.mark.django_db


def _staff_com_permissao():
    from shopman.shop.models import Shop

    Shop.objects.get_or_create(name="Test Shop", defaults={"brand_name": "Test"})
    user = get_user_model().objects.create_user(username="fechamento", password="x", is_staff=True)
    content_type = ContentType.objects.get_for_model(DayClosing)
    user.user_permissions.add(Permission.objects.get(content_type=content_type, codename="perform_closing"))
    return user


def _falha_inesperada(**kwargs):
    raise RuntimeError("falha de transporte no fechamento")


def test_falha_inesperada_no_fechamento_vira_500_com_alerta():
    user = _staff_com_permissao()
    client = Client(raise_request_exception=False)
    client.force_login(user)

    with patch("shopman.backstage.api.operations.closing_service.perform_day_closing", _falha_inesperada):
        response = client.post(
            "/api/v1/backstage/closing/",
            data={"closing_date": timezone.localdate().isoformat(), "quantities": {}},
            content_type="application/json",
        )

    assert response.status_code == 500
    assert response.json() == {"detail": UNAVAILABLE_DETAIL}
    assert "falha de transporte no fechamento" not in response.content.decode()
    assert OperatorAlert.objects.filter(type="unhandled_exception").exists()
