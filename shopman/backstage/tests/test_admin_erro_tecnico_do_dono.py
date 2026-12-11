"""O alerta de erro não tratado: frase em português para todos, código só para o dono.

Decisão do dono em #2416: todos leem a mensagem do alerta em português; o código
técnico cru aparece só para o dono (mesma régua do caixa às cegas, ``can_audit_cash``).
A gerente não vê o código, nem em alerta novo nem em linha antiga já gravada.
"""

from __future__ import annotations

import pytest
from django.contrib.auth.models import Permission, User
from django.test import RequestFactory
from django.urls import reverse

from shopman.backstage.models import OperatorAlert
from shopman.backstage.projections.dashboard import build_dashboard
from shopman.shop.models import Shop
from shopman.shop.services import unhandled_errors

pytestmark = pytest.mark.django_db

FRASE = "Não foi possível concluir uma ação por um erro interno. A equipe técnica já foi avisada."
CODIGO_ANTIGO = (
    "Erro não tratado em GET /api/v1/pedidos/: ValueError: total do pedido inválido\n"
    "Local: shop/services/pos.py:10 em fechar\n"
    "Rastro:\n  shop/services/pos.py:10 em fechar"
)


@pytest.fixture(autouse=True)
def _reset_gate():
    unhandled_errors.reset_local_gate()
    yield
    unhandled_errors.reset_local_gate()


@pytest.fixture
def loja():
    """Sem Shop o OnboardingMiddleware desvia todo /admin/ para o cadastro da loja."""
    return Shop.objects.create(name="Nelson")


@pytest.fixture
def gerente(loja):
    user = User.objects.create_user("gerente-erro", password="pw", is_staff=True)
    user.user_permissions.add(
        Permission.objects.get(content_type__app_label="shop", codename="manage_orders"),
        Permission.objects.get(content_type__app_label="backstage", codename="view_operatoralert"),
    )
    return User.objects.get(pk=user.pk)


@pytest.fixture
def dono(loja):
    return User.objects.create_superuser("dono-erro", "dono@example.com", "pw")


def _capturar_erro():
    """Passa pelo emissor real do 500, com um traceback de verdade."""
    try:
        raise ValueError("total do pedido inválido")
    except ValueError as exc:
        request = RequestFactory().get("/api/v1/pedidos/")
        return unhandled_errors.record_unhandled_exception(exc, request=request)


def _pagina_do_alerta(client, user, alert):
    client.force_login(user)
    response = client.get(reverse("admin:backstage_operatoralert_change", args=[alert.pk]))
    assert response.status_code == 200
    return response.content.decode()


def test_mensagem_do_erro_nao_tratado_e_frase_em_portugues():
    alert = _capturar_erro()

    assert alert is not None
    assert alert.message == FRASE
    assert "ValueError" not in alert.message
    assert "Rastro" not in alert.message
    assert "test_admin_erro_tecnico_do_dono.py" not in alert.message

    technical = getattr(alert, "technical_detail", "")
    assert "ValueError" in technical
    assert "test_admin_erro_tecnico_do_dono.py" in technical
    assert "Rastro" in technical


def test_gerente_le_a_frase_e_nao_o_codigo_tecnico_no_admin(client, gerente, loja):
    alert = _capturar_erro()

    html = _pagina_do_alerta(client, gerente, alert)

    assert FRASE in html
    assert "ValueError" not in html
    assert "Rastro" not in html
    assert "test_admin_erro_tecnico_do_dono.py" not in html


def test_dono_ve_o_codigo_tecnico_no_admin(client, dono, loja):
    alert = _capturar_erro()

    html = _pagina_do_alerta(client, dono, alert)

    assert FRASE in html
    assert "ValueError" in html
    assert "test_admin_erro_tecnico_do_dono.py" in html


def test_gerente_nao_ve_codigo_de_alerta_antigo_ja_gravado(client, gerente, loja):
    alert = OperatorAlert.objects.create(
        type="unhandled_exception",
        severity="error",
        audience="operations",
        message=CODIGO_ANTIGO,
    )

    html = _pagina_do_alerta(client, gerente, alert)

    assert FRASE in html
    assert "ValueError" not in html
    assert "Rastro" not in html
    assert "shop/services/pos.py" not in html


def test_dashboard_da_gerente_mostra_a_frase_sem_o_codigo(gerente, loja):
    alert = _capturar_erro()

    rows = {row.pk: row for row in build_dashboard(gerente).operator_alerts}

    assert alert.pk in rows
    assert rows[alert.pk].message == FRASE
    assert "ValueError" not in rows[alert.pk].message


def test_dashboard_do_dono_tambem_mostra_a_frase_em_alerta_antigo(dono, loja):
    alert = OperatorAlert.objects.create(
        type="unhandled_exception",
        severity="error",
        audience="operations",
        message=CODIGO_ANTIGO,
    )

    rows = {row.pk: row for row in build_dashboard(dono).operator_alerts}

    assert rows[alert.pk].message == FRASE
    assert "ValueError" not in rows[alert.pk].message
