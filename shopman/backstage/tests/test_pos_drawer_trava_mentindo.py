"""A trava armada que não age nunca cala: linha no livro e alerta com a causa (DEV-2026-1526)."""

from __future__ import annotations

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.urls import reverse
from shopman.cashman import services as cash
from shopman.cashman.models import Entry, Shift, Terminal

from shopman.backstage.services import pos as pos_service

pytestmark = [pytest.mark.django_db, pytest.mark.channels("pdv")]


@pytest.fixture
def operator():
    user = get_user_model().objects.create_user(username="marina", password="x", is_staff=True)
    cash.open_shift(operator=user, float_q=10000)
    return user


def _alerts():
    from shopman.backstage.models import OperatorAlert

    return list(OperatorAlert.objects.filter(type="pos_drawer_sensor_blind"))


def _notes():
    return list(
        Entry.objects.filter(
            shift=cash.open_shift_for_terminal(Terminal.default()),
            kind=Entry.Kind.NOTE,
            payload__event="drawer_sensor_blind",
        )
    )


def _post_pela_tela(client, operator, corpo):
    from shopman.backstage.tests.pos_test_runtime import bind_station

    ct = ContentType.objects.get_for_model(Shift)  # permissão de operar o PDV
    operator.user_permissions.add(Permission.objects.get(content_type=ct, codename="operate_pos"))
    client.force_login(operator)
    bind_station(client, Terminal.default().ref)
    return client.post(
        reverse("api-backstage-pos-cash-drawer-blind"),
        data={"client_request_id": "t-trava-mentindo", **corpo},
        content_type="application/json",
    )


def test_trava_que_mente_ao_pulso_vira_linha_com_a_causa_e_alerta_com_o_gesto(client, operator):
    """Caso B: o sensor leu fechada logo depois de o sistema abrir a gaveta."""
    response = _post_pela_tela(
        client, operator, {"cause": "pulse_unseen", "reason": "o sistema abriu a gaveta e o sensor leu fechada"}
    )
    assert (response.status_code, response.json()) == (200, {"ok": True})
    (nota,) = _notes()
    assert {k: nota.payload.get(k) for k in ("event", "cause", "detail")} == {
        "event": "drawer_sensor_blind",
        "cause": "pulse_unseen",
        "detail": "o sistema abriu a gaveta e o sensor leu fechada",
    }
    assert nota.reason == "Sensor da gaveta não viu a abertura pelo sistema"
    assert nota.amount_q == 0, "aviso não mexe em dinheiro"
    (alerta,) = _alerts()
    assert alerta.severity == "warning"
    assert "marina" in alerta.message
    assert "não leu aberta" in alerta.message, "o gerente lê que a trava mentiu, não que o sensor sumiu"
    assert "seguem" in alerta.message, "o gerente lê que o balcão não parou"
    assert "Testar a gaveta" in alerta.message, "a frase leva o gesto que resolve"
    assert "\u2014" not in alerta.message and "\u2013" not in alerta.message


def test_leitura_sem_resposta_com_a_trava_armada_registra_a_causa(client, operator):
    """Caso A: a tela manda `no_answer`; a tela antiga, sem causa, vale o mesmo."""
    _post_pela_tela(client, operator, {"cause": "no_answer", "reason": "O agente não respondeu."})
    _post_pela_tela(client, operator, {"reason": "impressora não respondeu"})
    assert [n.payload.get("cause") for n in _notes()] == ["no_answer", "no_answer"]
    assert len(_alerts()) == 2
    assert all("Confira o cabo da gaveta" in a.message for a in _alerts())


def test_causa_que_o_sistema_nao_conhece_recusa_com_frase_e_nao_grava(client, operator):
    response = _post_pela_tela(client, operator, {"cause": "qualquer", "reason": "x"})
    assert response.status_code == 400
    assert response.json()["detail"].endswith("Recarregue o PDV.")
    assert _notes() == [] and _alerts() == []


def test_alerta_que_falha_desfaz_a_linha(operator, monkeypatch):
    """Linha sem alerta diria no livro que o gerente soube, sem ele saber."""
    from shopman.backstage.services import alerts

    def falha(**kwargs):
        raise RuntimeError("banco piscou")

    monkeypatch.setattr(alerts, "create_alert", falha)
    with pytest.raises(RuntimeError):
        pos_service.report_drawer_blind(operator=operator, reason="sem resposta")
    assert _notes() == []
