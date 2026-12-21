"""O dispositivo parado não conta como "neste balcão" (DEV-2026-1495).

21/12/2026: o PDV avisava que vários dispositivos estavam ligados ao caixa pdv-main.
Eram 7 confiáveis e válidos até 2027; só um tinha sido usado no dia, os outros 6
estavam parados desde 01/12 ou antes (navegadores de teste e da origem antiga). O
aviso (D-007) e a confirmação 409 contavam todos, e quem limpava era uma pessoa no
Admin. Agora conta só quem está em uso; o parado segue confiável, aparece à parte
no Admin com o porquê, e volta à conta no próprio uso.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from shopman.cashman.models import Shift, Terminal
from shopman.doorman.models import SubjectType, TrustedDevice

from shopman.backstage import station_trust
from shopman.backstage.models import SignInEvent
from shopman.backstage.tests.support import trust_station
from shopman.shop.models import Shop

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("_loja")]

STATION_URL = "/api/v1/backstage/operator/station/"


@pytest.fixture
def _loja():
    return Shop.objects.create(name="Nelson", brand_name="Nelson")


@pytest.fixture
def terminal():
    return Terminal.objects.create(ref="pdv-main", label="PDV principal")


@pytest.fixture
def gerente(terminal):
    user = get_user_model().objects.create_user("marina", password="x", is_staff=True)
    ct = ContentType.objects.get_for_model(Shift)
    for codename in ("manage_operators", "operate_pos"):
        user.user_permissions.add(Permission.objects.get(content_type=ct, codename=codename))
    return get_user_model().objects.get(pk=user.pk)


def _dispositivo(ref: str, *, dias_sem_uso: int | None) -> tuple[Client, TrustedDevice]:
    """Um navegador com confiança de estação, usado pela última vez há ``dias_sem_uso``."""
    navegador = Client()
    trust_station(navegador, ref)
    device = TrustedDevice.objects.filter(subject_type=SubjectType.STATION, subject_id=ref).latest("created_at")
    if dias_sem_uso is not None:
        quando = timezone.now() - timedelta(days=dias_sem_uso)
        TrustedDevice.objects.filter(pk=device.pk).update(last_used_at=quando, created_at=quando - timedelta(days=30))
        device.refresh_from_db()
    return navegador, device


def _posto_operou(ref: str, *dias_atras: int) -> None:
    """Uma entrada bem-sucedida no posto em cada um destes dias (a trilha de acesso)."""
    for dias in dias_atras:
        evento = SignInEvent.objects.create(username="joyce", method="pin", outcome="success", station_ref=ref)
        SignInEvent.objects.filter(pk=evento.pk).update(created_at=timezone.now() - timedelta(days=dias))


def test_um_de_hoje_e_um_parado_ha_20_dias_o_aviso_diz_um(terminal):
    """O caso do alpha, reduzido: o parado não divide gaveta nenhuma."""
    from shopman.backstage.projections.pos import _station_devices

    _, hoje = _dispositivo(terminal.ref, dias_sem_uso=0)
    _dispositivo(terminal.ref, dias_sem_uso=20)

    assert [d.pk for d in station_trust.active_station_devices(terminal.ref)] == [hoje.pk]
    assert _station_devices(terminal.ref) == 1


def test_vincular_um_navegador_novo_nao_pede_confirmacao_por_causa_do_parado(client, gerente, terminal):
    """A 409 `station_cash_desk_shared` só pede a segunda palavra por quem está em uso."""
    _dispositivo(terminal.ref, dias_sem_uso=20)
    client.force_login(gerente)

    resposta = client.post(STATION_URL, {"workstation_ref": terminal.ref}, content_type="application/json")

    assert resposta.status_code == 200, resposta.json()


def test_com_outro_em_uso_a_confirmacao_segue_pedida(client, gerente, terminal):
    """D-007 intacta: dois em uso dividem a gaveta, e isso se confirma."""
    _dispositivo(terminal.ref, dias_sem_uso=1)
    _dispositivo(terminal.ref, dias_sem_uso=20)
    client.force_login(gerente)

    resposta = client.post(STATION_URL, {"workstation_ref": terminal.ref}, content_type="application/json")

    assert resposta.status_code == 409
    assert resposta.json()["error"]["context"]["other_devices"] == 1


def test_a_lista_de_postos_conta_so_quem_esta_em_uso(client, gerente, terminal):
    _dispositivo(terminal.ref, dias_sem_uso=0)
    _dispositivo(terminal.ref, dias_sem_uso=20)
    client.force_login(gerente)

    postos = {w["ref"]: w for w in client.get(STATION_URL).json()["workstations"]}

    assert postos[terminal.ref]["active_devices"] == 1


def test_a_janela_aprende_o_ritmo_do_posto_ferias_nao_tornam_parado(terminal):
    """Com histórico, a janela são os últimos 7 dias em que o posto operou.

    O posto operou ontem e, antes disso, só seis dias há mais de um mês (férias no
    meio). O tablet usado no último dia antes das férias segue no balcão; o de
    antes da janela, não. Só com o piso de 7 dias corridos, os dois seriam parados.
    """
    _posto_operou(terminal.ref, 1, 30, 31, 32, 33, 34, 35)
    _, antes_das_ferias = _dispositivo(terminal.ref, dias_sem_uso=30)
    _, muito_antes = _dispositivo(terminal.ref, dias_sem_uso=40)

    ativos = {d.pk for d in station_trust.active_station_devices(terminal.ref)}

    assert antes_das_ferias.pk in ativos
    assert muito_antes.pk not in ativos


def test_sem_historico_vale_o_piso_de_sete_dias(terminal):
    """Posto sem trilha de acesso: vale o piso documentado (``IDLE_FLOOR_DAYS``, 7 dias corridos)."""
    _, seis = _dispositivo(terminal.ref, dias_sem_uso=6)
    _dispositivo(terminal.ref, dias_sem_uso=8)

    assert [d.pk for d in station_trust.active_station_devices(terminal.ref)] == [seis.pk]


def test_o_parado_que_volta_e_estacao_e_conta_de_novo(terminal):
    """Nunca tela morta: nada foi revogado, a tela de PIN aparece e o uso o recoloca na conta."""
    navegador, parado = _dispositivo(terminal.ref, dias_sem_uso=20)
    assert parado.pk not in {d.pk for d in station_trust.active_station_devices(terminal.ref)}

    sessao = navegador.get(reverse("api-backstage-operator-session"))

    assert sessao.status_code == 200
    assert sessao.json()["station"] == terminal.ref
    assert parado.pk in {d.pk for d in station_trust.active_station_devices(terminal.ref)}


def test_o_admin_mostra_o_parado_a_parte_com_o_porque(terminal):
    """Onde o gestor olha (Admin › Terminais › "Dispositivos neste balcão"), nada some calado."""
    from django.contrib import admin as django_admin

    _dispositivo(terminal.ref, dias_sem_uso=0)
    _dispositivo(terminal.ref, dias_sem_uso=20)

    html = str(django_admin.site._registry[Terminal].station_devices_display(terminal))

    assert "1 dispositivo em uso" in html
    assert "último uso em" in html
    assert "não contam no aviso do PDV" in html
    assert "Revogar na lista de dispositivos" in html


def test_o_admin_com_so_parados_mostra_os_parados(terminal):
    from django.contrib import admin as django_admin

    _dispositivo(terminal.ref, dias_sem_uso=20)

    html = str(django_admin.site._registry[Terminal].station_devices_display(terminal))

    assert "nenhum dispositivo em uso" in html
    assert "último uso em" in html
    assert "Revogar na lista de dispositivos" in html


def test_posto_sazonal_a_janela_vai_ate_o_setimo_dia_de_operacao(terminal):
    """Operou poucas vezes no ano: a janela segue os dias reais, mesmo os de muito tempo atrás."""
    _posto_operou(terminal.ref, 1, 50, 100, 140, 160, 200, 240)
    _, sazonal = _dispositivo(terminal.ref, dias_sem_uso=150)

    assert sazonal.pk in {d.pk for d in station_trust.active_station_devices(terminal.ref)}


def test_o_parado_segue_na_custodia_para_ser_desvinculado(terminal):
    """Nenhum recurso some: a lista de dispositivos do posto ainda o traz."""
    from shopman.backstage.services import workstations

    _dispositivo(terminal.ref, dias_sem_uso=0)
    _, parado = _dispositivo(terminal.ref, dias_sem_uso=20)

    assert str(parado.pk) in {d["id"] for d in workstations.devices(terminal.ref)}
    assert parado.is_valid
