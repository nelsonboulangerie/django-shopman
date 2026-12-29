"""O Bloquear da Central vale também para o que não tem permissão de superfície (DEV-2026-1870).

``operator/lock/`` com ``scope: device`` promete que toda superfície desta sessão pede
PIN ou crachá. As telas com permissão já cumpriam; a busca (que traz cliente), os
avisos, as notificações, a Central e o Livro de Receitas seguiam respondendo.
"""

from __future__ import annotations

import pytest
from django.contrib.auth.models import Permission, User
from shopman.doorman.models import PinCredential

from shopman.shop.models import Shop

pytestmark = pytest.mark.django_db

API = "/api/v1/backstage"
READS = ("search/?q=ana", "alerts/", "notifications/", "notifications/v2/", "hub/", "sign-ins/", "recipes/access/")


@pytest.fixture
def operator(client):
    Shop.objects.create(name="Loja")
    user = User.objects.create_user("ana", password="segredo123", is_staff=True)
    for app, codename in (("shop", "manage_orders"), ("shop", "manage_customers")):
        user.user_permissions.add(Permission.objects.get(content_type__app_label=app, codename=codename))
    PinCredential.set_for(user, "4826")
    _enter(client)
    return user


def _enter(client):
    resp = client.post(
        f"{API}/operator/login/", {"username": "ana", "password": "segredo123"}, content_type="application/json"
    )
    assert resp.status_code == 200, resp.content


def _lock(client):
    resp = client.post(f"{API}/operator/lock/", {"scope": "device"}, content_type="application/json")
    assert resp.status_code == 200, resp.content


def _code(resp) -> str:
    return (resp.json().get("error") or {}).get("code", "")


@pytest.mark.parametrize("path", READS)
def test_bloqueado_pede_identificacao_em_vez_de_responder(client, operator, path):
    _lock(client)

    resp = client.get(f"{API}/{path}")

    assert resp.status_code == 403, resp.content
    assert _code(resp) == "station_locked"


def test_quem_se_identifica_volta_a_ser_atendido(client, operator):
    _lock(client)
    _enter(client)

    for path in ("search/?q=ana", "alerts/", "notifications/", "hub/"):
        assert client.get(f"{API}/{path}").status_code == 200, path


def test_bloquear_de_novo_nao_e_recusa_e_a_antessala_segue_aberta(client, operator):
    _lock(client)
    _lock(client)

    session = client.get(f"{API}/operator/session/")
    assert session.status_code == 200
    assert session.json()["locked"] is True


def test_trava_de_uma_superficie_nao_fecha_as_outras(client, operator):
    resp = client.post(f"{API}/operator/lock/", {"perm": "shop.manage_orders"}, content_type="application/json")
    assert resp.status_code == 200, resp.content

    assert client.get(f"{API}/hub/").status_code == 200
