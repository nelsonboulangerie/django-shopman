"""A jornada do PIN de ponta a ponta: o gerente redefine, a pessoa cria o dela, entra.

Dono, 21/12/2026 (DEV-2026-1473): "não consegui de forma alguma resetar o PIN da
Fran... Será que vai funcionar no dia do Go-live OU vai acontecer o mesmo???" e
"Ana=KDS" (pessoa nova, sem PIN).

Duas jornadas, pelas mesmas portas que o balcão usa (Admin do gerente por HTTP,
API da trava numa estação reconhecida):

- Fran (já tinha PIN): a Gerente marca a linha dela em Credenciais PIN e roda
  "Resetar PIN"; a Fran escolhe o nome, digita o temporário, define o PIN dela e
  entra no PDV com ele.
- Ana (nova, sem PIN): ela não tem linha em Credenciais PIN, e por isso não havia
  como dar o primeiro PIN pelo produto. A Gerente usa "Dar o primeiro PIN"; a Ana
  aparece na trava do KDS, define o PIN dela e entra.
"""

import re

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import Client
from shopman.doorman.models import PinCredential

from shopman.backstage.tests.support import trust_station

User = get_user_model()

CHANGELIST = "/admin/doorman/pincredential/"
UNLOCK = "/api/v1/backstage/operator/unlock/"
CHANGE = "/api/v1/backstage/operator/pin/change/"
SESSION = "/api/v1/backstage/operator/session/"
ELIGIBLE = "/api/v1/backstage/operator/eligible/"
LOCK = "/api/v1/backstage/operator/lock/"
POS = "cashman.operate_pos"
KDS = "backstage.operate_kds"


@pytest.fixture
def loja(db):
    from shopman.shop.models import Shop

    Shop.objects.create(name="Nelson", brand_name="Nelson")
    call_command("setup_operators", "--yes", verbosity=0)
    ana = User.objects.create_user("ana", first_name="Ana", is_staff=True)
    ana.groups.set([Group.objects.get(name="Cozinha")])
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

    resp = balcao.post(
        CHANGE,
        {"operator_id": user.pk, "current_pin": temp, "new_pin": novo},
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content

    sessao = balcao.get(SESSION, {"perm": perm}).json()
    assert sessao["pin_must_change"] is False
    assert sessao["authorized"] is True

    # No dia seguinte: trava, e entra com o PIN que ela escolheu.
    balcao.post(LOCK, {"perm": perm})
    resp = balcao.post(UNLOCK, {"operator_id": user.pk, "pin": novo, "perm": perm})
    assert resp.status_code == 200, resp.content
    assert balcao.get(SESSION, {"perm": perm}).json()["authorized"] is True


@pytest.mark.django_db
def test_gerente_redefine_o_pin_da_fran_e_ela_entra_no_pdv_com_o_dela(loja):
    gerente, balcao = loja
    fran = User.objects.get(username="fran")
    linha = PinCredential.objects.get(user=fran)

    resp = gerente.post(
        CHANGELIST, {"action": "reset_pin", "_selected_action": [str(linha.pk)], "index": "0"}, follow=True
    )

    assert resp.status_code == 200
    achado = re.search(r"fran: (\d{4})", _mensagens(resp))
    assert achado, _mensagens(resp)
    _define_o_proprio_pin_e_entra(balcao, fran, achado.group(1), POS, "4826")


@pytest.mark.django_db
def test_a_ana_nova_ganha_o_primeiro_pin_aparece_no_kds_e_entra_com_o_dela(loja):
    gerente, balcao = loja
    ana = User.objects.get(username="ana")
    nomes = lambda: [op["username"] for op in balcao.get(ELIGIBLE, {"perm": KDS}).json()["operators"]]  # noqa: E731
    # Sem PIN, ela ainda não está na trava do KDS.
    assert "ana" not in nomes()

    lista = gerente.get(CHANGELIST)
    assert "Dar o primeiro PIN" in lista.content.decode(), "o Admin não oferece o primeiro PIN"
    resp = gerente.post(f"{CHANGELIST}first-pin/", {"_form_submitted": "on", "operador": ana.pk}, follow=True)

    assert resp.status_code == 200
    achado = re.search(r"Ana \(anote e entregue, porque não será mostrado de novo\): (\d{4})", _mensagens(resp))
    assert achado, _mensagens(resp)
    assert "ana" in nomes()
    _define_o_proprio_pin_e_entra(balcao, ana, achado.group(1), KDS, "5937")


@pytest.mark.django_db
def test_o_primeiro_pin_nao_serve_para_quem_ja_tem_nem_para_o_dono(loja):
    gerente, _ = loja
    fran = User.objects.get(username="fran")
    admin = User.objects.get(username="admin")
    antes = PinCredential.objects.get(user=fran).pin_hash

    for alvo in (fran, admin):
        resp = gerente.post(f"{CHANGELIST}first-pin/", {"_form_submitted": "on", "operador": alvo.pk})
        assert resp.status_code == 200  # o diálogo volta com a recusa, nada é gerado
    assert PinCredential.objects.get(user=fran).pin_hash == antes
    assert not PinCredential.objects.filter(user=admin).exists()


@pytest.mark.django_db
def test_o_primeiro_pin_pedido_duas_vezes_nao_invalida_o_que_foi_entregue(loja):
    """Dois gerentes com o diálogo aberto para a mesma pessoa: o segundo é recusado.

    O formulário dos dois validou quando a Ana ainda não tinha PIN; o segundo envio
    não pode gerar outro temporário por cima do que o primeiro gerente já entregou.
    """
    from shopman.backstage.services.operator import PinChangeError, issue_first_pin

    ana = User.objects.get(username="ana")
    entregue = issue_first_pin(ana)

    with pytest.raises(PinChangeError) as recusa:
        issue_first_pin(ana)

    assert recusa.value.code == "already_has_pin"
    assert PinCredential.objects.get(user=ana).verify(entregue)


@pytest.mark.django_db
def test_o_primeiro_pin_recusa_quem_saiu_da_equipe_depois_de_aberto_o_dialogo(loja):
    from shopman.backstage.services.operator import PinChangeError, issue_first_pin

    ana = User.objects.get(username="ana")
    User.objects.filter(pk=ana.pk).update(is_staff=False)

    with pytest.raises(PinChangeError) as recusa:
        issue_first_pin(ana)

    assert recusa.value.code == "not_team"
    assert not PinCredential.objects.filter(user=ana).exists()
