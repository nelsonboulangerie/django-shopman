"""A jornada do PIN pelas portas do balcão: o gerente redefine (ou dá o primeiro), a pessoa
define o dela e entra. Dono, 21/12/2026 (DEV-2026-1473): "não consegui de forma alguma resetar o
PIN da Fran... Será que vai funcionar no dia do Go-live?" e "Ana=KDS" (pessoa nova, sem PIN).
"""

import re

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client
from shopman.doorman.models import PinCredential

from shopman.backstage.tests.support import trust_station

User = get_user_model()

CHANGELIST = "/admin/doorman/pincredential/"
API = "/api/v1/backstage/operator/"
UNLOCK, CHANGE, SESSION, ELIGIBLE, LOCK = (API + p for p in ("unlock/", "pin/change/", "session/", "eligible/", "lock/"))
POS = "cashman.operate_pos"
KDS = "backstage.operate_kds"


@pytest.fixture
def loja(db):
    from shopman.shop.models import Shop

    Shop.objects.create(name="Nelson", brand_name="Nelson")
    call_command("setup_operators", "--yes", verbosity=0)
    # No alpha a Ana nasceu sem PIN (o elenco de dev dá 1234 a todos): o mesmo estado aqui.
    ana = User.objects.get(username="ana")
    assert list(ana.groups.values_list("name", flat=True)) == ["Cozinha"]
    PinCredential.objects.filter(user=ana).delete()
    gerente = Client()
    gerente.force_login(User.objects.get(username="joyce"))
    balcao = Client()
    trust_station(balcao, "pdv-main")
    return gerente, balcao


def _mensagens(resp) -> str:
    return " ".join(str(m) for m in resp.context["messages"])


def _define_o_proprio_pin_e_entra(balcao, user, temp: str, perm: str, novo: str) -> None:
    resp = balcao.post(UNLOCK, {"operator_id": user.pk, "pin": temp, "perm": perm})
    assert resp.status_code == 200, resp.content
    assert balcao.get(SESSION, {"perm": perm}).json()["pin_must_change"] is True

    corpo = {"operator_id": user.pk, "current_pin": temp, "new_pin": novo}
    assert balcao.post(CHANGE, corpo, content_type="application/json").status_code == 200

    sessao = balcao.get(SESSION, {"perm": perm}).json()
    assert (sessao["pin_must_change"], sessao["authorized"]) == (False, True)

    balcao.post(LOCK, {"perm": perm})  # no dia seguinte, entra com o PIN dela
    resp = balcao.post(UNLOCK, {"operator_id": user.pk, "pin": novo, "perm": perm})
    assert resp.status_code == 200, resp.content
    assert balcao.get(SESSION, {"perm": perm}).json()["authorized"] is True


@pytest.mark.django_db
def test_gerente_redefine_o_pin_da_fran_e_ela_entra_no_pdv_com_o_dela(loja):
    gerente, balcao = loja
    fran = User.objects.get(username="fran")
    linha = PinCredential.objects.get(user=fran)
    resp = gerente.post(CHANGELIST, {"action": "reset_pin", "_selected_action": [linha.pk], "index": "0"}, follow=True)
    achado = re.search(r"fran: (\d{4})", _mensagens(resp))
    assert achado, _mensagens(resp)
    _define_o_proprio_pin_e_entra(balcao, fran, achado.group(1), POS, "4826")


@pytest.mark.django_db
def test_a_ana_nova_ganha_o_primeiro_pin_aparece_no_kds_e_entra_com_o_dela(loja):
    gerente, balcao = loja
    ana = User.objects.get(username="ana")
    nomes = lambda: [op["username"] for op in balcao.get(ELIGIBLE, {"perm": KDS}).json()["operators"]]  # noqa: E731
    assert "ana" not in nomes()  # sem PIN, fora da trava do KDS

    lista = gerente.get(CHANGELIST)
    assert "Dar o primeiro PIN" in lista.content.decode(), "o Admin não oferece o primeiro PIN"
    resp = gerente.post(f"{CHANGELIST}first-pin/", {"_form_submitted": "on", "operador": ana.pk}, follow=True)
    achado = re.search(r"Ana \(anote e entregue, porque não será mostrado de novo\): (\d{4})", _mensagens(resp))
    assert achado, _mensagens(resp)
    assert "ana" in nomes()
    _define_o_proprio_pin_e_entra(balcao, ana, achado.group(1), KDS, "5937")


@pytest.mark.django_db
def test_o_primeiro_pin_recusa_quem_ja_tem_o_dono_e_quem_saiu_da_equipe(loja):
    """Recusa no diálogo e de novo sob a trava (dois gerentes ao mesmo tempo, quem saiu da equipe)."""
    from shopman.backstage.services import operator as servico
    issue_first_pin, PinChangeError = getattr(servico, "issue_first_pin", None), servico.PinChangeError
    assert issue_first_pin, "não há primeiro PIN conferido sob a trava"

    gerente, _ = loja
    fran, admin, ana = (User.objects.get(username=u) for u in ("fran", "admin", "ana"))
    antes = PinCredential.objects.get(user=fran).pin_hash
    for alvo in (fran, admin):
        resp = gerente.post(f"{CHANGELIST}first-pin/", {"_form_submitted": "on", "operador": alvo.pk})
        assert resp.status_code == 200  # o diálogo volta com a recusa
    assert PinCredential.objects.get(user=fran).pin_hash == antes
    assert not PinCredential.objects.filter(user=admin).exists()

    entregue = issue_first_pin(ana)
    with pytest.raises(PinChangeError, match="já tem PIN"):
        issue_first_pin(ana)  # o segundo gerente
    assert PinCredential.objects.get(user=ana).verify(entregue)

    joao = User.objects.create_user("joao_saiu", is_staff=False)
    with pytest.raises(PinChangeError, match="não está na equipe"):
        issue_first_pin(joao)
    assert not PinCredential.objects.filter(user=joao).exists()
    User.objects.filter(pk=joao.pk).update(is_staff=True)  # voltou: vale o estado de agora
    temp = issue_first_pin(joao)
    assert PinCredential.objects.get(user=joao).verify(temp)
