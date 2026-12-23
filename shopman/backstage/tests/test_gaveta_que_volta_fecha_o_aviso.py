"""O aviso "sensor da gaveta parou de responder" acaba quando a gaveta volta a responder (DEV-2026-1585, #5728).

Medido no alpha em 22/12/2026: às 17h46 o agente do balcão não respondeu durante a troca do agente (aviso
139901, causa ``no_answer``). 21 s depois a gaveta já abria, e as vendas seguintes saíram com a trava armada e a
leitura do sensor. A tela do balcão encerrou o episódio (``noteAnswered``), mas o aviso ao gerente ficou aberto
para sempre: nada o fechava. Aqui se prova pela entrada real (o relato da tela no endpoint e o lançamento no livro
do turno) que a leitura do sensor no mesmo terminal fecha o aviso, e que o que não é leitura não fecha.
"""

from __future__ import annotations

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.urls import reverse
from shopman.cashman import services as cash
from shopman.cashman.models import Shift, Terminal

from shopman.backstage.models import OperatorAlert
from shopman.backstage.services import pos as pos_service

pytestmark = [pytest.mark.django_db, pytest.mark.channels("pdv")]

LIDA = {"lock": "armed", "reading": "closed", "cause": "read_closed", "age_ms": 120}


@pytest.fixture
def operator():
    user = get_user_model().objects.create_user(username="joyce", password="x", is_staff=True)
    cash.open_shift(operator=user, float_q=10000)
    return user


def _cego_pela_tela(client, operator, cause="no_answer"):
    from shopman.backstage.tests.pos_test_runtime import bind_station

    ct = ContentType.objects.get_for_model(Shift)
    operator.user_permissions.add(Permission.objects.get(content_type=ct, codename="operate_pos"))
    client.force_login(operator)
    bind_station(client, Terminal.default().ref)
    response = client.post(
        reverse("api-backstage-pos-cash-drawer-blind"),
        data={"client_request_id": f"t-cego-{cause}", "cause": cause, "reason": "O agente não respondeu."},
        content_type="application/json",
    )
    assert response.status_code == 200
    [aviso] = OperatorAlert.objects.filter(type="pos_drawer_sensor_blind", resolved_at__isnull=True)
    return aviso


def _no_livro(capture, operator, kind, *, terminal=None, **kwargs):
    shift = cash.open_shift_for_terminal(terminal or Terminal.default())
    with capture(execute=True):  # o livro anuncia ``entry_recorded`` no commit
        cash.record(kind, shift=shift, operator=operator, **kwargs)


def test_venda_com_a_trava_armada_e_o_sensor_lido_fecha_o_aviso(client, operator, django_capture_on_commit_callbacks):
    aviso = _cego_pela_tela(client, operator)
    _no_livro(django_capture_on_commit_callbacks, operator, "sale", amount_q=1200, order_ref="POS-1",
              payload={"method": "cash", "drawer": LIDA})
    aviso.refresh_from_db()
    assert aviso.resolved_at is not None, "a gaveta voltou a responder e o aviso ao gerente seguiu aberto"
    assert aviso.resolved_by.startswith("sistema")


def test_bloqueio_que_acabou_pelo_sensor_fecha_o_aviso(client, operator, django_capture_on_commit_callbacks):
    aviso = _cego_pela_tela(client, operator)
    with django_capture_on_commit_callbacks(execute=True):
        pos_service.record_drawer_block(operator=operator, duration_ms=3200, outcome="closed", drawer_raw="0x12")
    aviso.refresh_from_db()
    assert aviso.resolved_at is not None


def test_o_que_nao_e_leitura_do_sensor_nao_fecha_o_aviso(client, operator, django_capture_on_commit_callbacks):
    aviso = _cego_pela_tela(client, operator)
    capture = django_capture_on_commit_callbacks
    _no_livro(capture, operator, "drawer_open", reason="Teste de gaveta", payload={"via": "local", "purpose": "no_sale"})  # pulso
    _no_livro(capture, operator, "sale", amount_q=500, order_ref="POS-2",
              payload={"method": "cash", "drawer": {**LIDA, "reading": "unknown", "cause": "no_answer"}})
    _no_livro(capture, operator, "sale", amount_q=500, order_ref="POS-3",
              payload={"method": "cash", "drawer": {**LIDA, "lock": "off"}})
    with capture(execute=True):
        pos_service.record_drawer_block(operator=operator, outcome="sensor_lost")
    aviso.refresh_from_db()
    assert aviso.resolved_at is None, "o aviso fechou sem o sensor ter respondido: falha calada"


def test_leitura_em_outro_terminal_nao_fecha_o_aviso_deste(client, operator, django_capture_on_commit_callbacks):
    aviso = _cego_pela_tela(client, operator)
    outro = Terminal.objects.create(ref="pdv-2", label="PDV 2")
    cash.open_shift(operator=get_user_model().objects.create_user(username="outra"), float_q=0, terminal=outro)
    _no_livro(django_capture_on_commit_callbacks, operator, "sale", terminal=outro, amount_q=900, order_ref="POS-4",
              payload={"method": "cash", "drawer": LIDA})
    aviso.refresh_from_db()
    assert aviso.resolved_at is None


def test_trava_que_mentiu_ao_pulso_nao_fecha_por_leitura_fechada(client, operator, django_capture_on_commit_callbacks):
    aviso = _cego_pela_tela(client, operator, cause="pulse_unseen")
    _no_livro(django_capture_on_commit_callbacks, operator, "sale", amount_q=700, order_ref="POS-5",
              payload={"method": "cash", "drawer": LIDA})
    aviso.refresh_from_db()
    assert aviso.resolved_at is None  # a prova dela é a abertura lida como aberta, na tela
