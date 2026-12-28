"""PIN e crachá do Dono: uma régua só para reset, primeiro PIN e crachá (DEV-2026-1863).

O reset de PIN já recusava a conta que administra o sistema. O crachá abre a mesma
sessão que o PIN, então obedece à mesma recusa, e a régua passa a valer também para o
Dono que não administra o sistema (quem confere o caixa, ``can_audit_cash``).
"""

from __future__ import annotations

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.messages import get_messages
from django.urls import reverse
from shopman.doorman.models import PinCredential

from shopman.backstage.admin_console.operator_badge import BADGE_SESSION_KEY
from shopman.shop.models import Shop

pytestmark = pytest.mark.django_db

User = get_user_model()
CHANGELIST = "/admin/doorman/pincredential/"
RESET = "/api/v1/backstage/operator/pin/reset/"


def _staff(username, *codenames):
    user = User.objects.create_user(username, password="x", is_staff=True)
    for codename in codenames:
        user.user_permissions.add(Permission.objects.get(content_type__app_label="cashman", codename=codename))
    return user


def _owner(kind):
    user = User.objects.create_superuser("dona", password="x") if kind == "sistema" else _staff("dona", "audit_shift")
    return user


@pytest.fixture
def loja():
    # Sem Shop o OnboardingMiddleware desvia todo /admin/ para o cadastro da loja.
    return Shop.objects.create(name="Loja")


def _act(client, action, cred):
    return client.post(CHANGELIST, {"action": action, "_selected_action": [str(cred.pk)], "index": "0"})


def _said(resp) -> str:
    return " ".join(str(message) for message in get_messages(resp.wsgi_request))


@pytest.mark.parametrize("kind", ["sistema", "caixa"])
def test_gerente_nao_emite_cracha_do_dono_e_o_que_ele_tinha_segue_valendo(client, loja, kind):
    owner = _owner(kind)
    PinCredential.set_for(owner, "4321")
    badge = PinCredential.issue_badge(owner)
    client.force_login(_staff("gerente", "manage_operators"))

    resp = _act(client, "issue_badge", owner.pin_credential)

    assert BADGE_SESSION_KEY not in client.session
    assert PinCredential.resolve_by_badge(badge) == owner
    assert "crachá dela só" in _said(resp)


def test_gerente_nao_troca_o_pin_de_quem_confere_o_caixa(client, loja):
    owner = _owner("caixa")
    PinCredential.set_for(owner, "4321")
    client.force_login(_staff("gerente", "manage_operators"))

    resp = _act(client, "reset_pin", owner.pin_credential)
    assert PinCredential.objects.get(user=owner).verify("4321")
    assert "administra o sistema pode emitir" in _said(resp)

    api = client.post(RESET, {"user_id": owner.pk}, content_type="application/json")
    assert api.status_code == 403
    assert api.json()["error"]["code"] == "owner_target"
    assert PinCredential.objects.get(user=owner).verify("4321")


def test_gerente_nao_da_o_primeiro_pin_de_quem_confere_o_caixa(client, loja):
    owner = _owner("caixa")
    client.force_login(_staff("gerente", "manage_operators"))

    client.post(f"{CHANGELIST}first-pin/", {"_form_submitted": "on", "operador": owner.pk})

    assert not PinCredential.objects.filter(user=owner).exists()


def test_conta_desativada_nao_ganha_cracha(client, loja):
    former = _staff("ex")
    PinCredential.set_for(former, "4321")
    User.objects.filter(pk=former.pk).update(is_active=False)
    client.force_login(_staff("gerente", "manage_operators"))

    _act(client, "issue_badge", former.pin_credential)

    assert PinCredential.objects.get(user=former).badge_hash is None


def test_quem_administra_o_sistema_da_credencial_ao_dono_e_a_si_mesmo(client, loja):
    owner = _owner("caixa")
    admin = User.objects.create_superuser("admin", password="x")
    PinCredential.set_for(owner, "4321")
    PinCredential.set_for(admin, "4321")
    client.force_login(admin)

    for person in (owner, admin):
        resp = _act(client, "issue_badge", person.pin_credential)
        assert resp["Location"] == reverse("admin_console_operator_badge")
        assert PinCredential.resolve_by_badge(client.session[BADGE_SESSION_KEY]["token"]) == person


def test_gerente_segue_emitindo_cracha_e_pin_da_equipe(client, loja):
    baker = _staff("ana")
    PinCredential.set_for(baker, "4321")
    client.force_login(_staff("gerente", "manage_operators"))

    _act(client, "issue_badge", baker.pin_credential)
    assert PinCredential.resolve_by_badge(client.session[BADGE_SESSION_KEY]["token"]) == baker

    _act(client, "reset_pin", baker.pin_credential)
    assert not PinCredential.objects.get(user=baker).verify("4321")
