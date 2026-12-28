"""Redefinir o PIN pelo app e desbloquear pelo Admin ficam no histórico (DEV-2026-1876).

O reset e o crachá feitos no Admin já ficavam; os outros dois gestos não.
"""

from __future__ import annotations

import pytest
from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from shopman.doorman.models import PinCredential

from shopman.shop.models import Shop

pytestmark = pytest.mark.django_db

RESET = "/api/v1/backstage/operator/pin/reset/"


@pytest.fixture
def people(client):
    Shop.objects.create(name="Loja")  # sem Shop o OnboardingMiddleware desvia o /admin/
    User = get_user_model()
    manager = User.objects.create_user("gerente", password="x", is_staff=True)
    manager.user_permissions.add(
        Permission.objects.get(content_type__app_label="cashman", codename="manage_operators")
    )
    baker = User.objects.create_user("ana", password="x", is_staff=True)
    PinCredential.set_for(baker, "4826")
    client.force_login(manager)
    return manager, baker


def _history(manager, person) -> list[str]:
    rows = LogEntry.objects.filter(user=manager, object_id=str(person.pk), content_type__model="user")
    return list(rows.values_list("change_message", flat=True))


def test_reset_pelo_app_diz_quem_redefiniu_e_nao_guarda_o_pin(client, people):
    manager, baker = people

    resp = client.post(RESET, {"user_id": baker.pk}, content_type="application/json")

    assert resp.status_code == 200, resp.content
    rows = _history(manager, baker)
    assert len(rows) == 1
    assert "PIN redefinido pelo gerente" in rows[0]
    assert resp.json()["temp_pin"] not in rows[0]


def test_reset_recusado_nao_vira_linha(client, people):
    manager, baker = people

    resp = client.post(RESET, {"user_id": baker.pk, "temp_pin": "12"}, content_type="application/json")

    assert resp.status_code == 400
    assert _history(manager, baker) == []


def test_desbloquear_pelo_admin_diz_quem_desbloqueou(client, people):
    manager, baker = people
    cred = baker.pin_credential
    for _ in range(10):
        cred.verify("0000")

    client.post(
        "/admin/doorman/pincredential/",
        {"action": "unlock_pin", "_selected_action": [str(cred.pk)], "index": "0"},
    )

    assert _history(manager, baker) == ["PIN desbloqueado pelo gerente."]
    cred.refresh_from_db()
    assert cred.verify("4826")
