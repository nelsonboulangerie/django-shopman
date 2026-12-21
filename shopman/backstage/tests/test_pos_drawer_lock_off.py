"""Vender com a trava da gaveta desligada nunca é silencioso (DEV-2026-1486).

O dono, 21/12: "falhar silenciosamente, algo proibido no nosso sistema". A venda
segue, mas o fato fica no livro e o gerente recebe o alerta com o gesto.
"""

from __future__ import annotations

import hashlib
import sys

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.urls import NoReverseMatch, reverse
from shopman.cashman import services as cash
from shopman.cashman.models import Entry, Shift, Terminal

from shopman.backstage.projections.pos import build_pos
from shopman.backstage.services import pos as pos_service

pytestmark = [pytest.mark.django_db, pytest.mark.channels("pdv")]


@pytest.fixture
def operator():
    user = get_user_model().objects.create_user(username="marina", password="x", is_staff=True)
    cash.open_shift(operator=user, float_q=10000)
    return user


def _alerts():
    from shopman.backstage.models import OperatorAlert

    return list(OperatorAlert.objects.filter(type="pos_drawer_lock_off"))


def _notes():
    return list(
        Entry.objects.filter(
            shift=cash.open_shift_for_terminal(Terminal.default()),
            kind=Entry.Kind.NOTE,
            payload__event="drawer_lock_off",
        )
    )


def _report(operator, cause="agent_outdated", reason="esta estacao nunca mediu a gaveta."):
    report = getattr(pos_service, "report_drawer_lock_off", None)
    assert report is not None, "não existe registro de venda com a trava desligada"
    return report(operator=operator, cause=cause, reason=reason)


def test_venda_com_a_trava_desligada_vira_linha_no_livro_e_alerta_ao_gerente(operator):
    _report(operator)

    (nota,) = _notes()
    assert nota.payload == {
        "event": "drawer_lock_off",
        "cause": "agent_outdated",
        "detail": "esta estacao nunca mediu a gaveta.",
    }
    assert nota.amount_q == 0, "aviso não mexe em dinheiro"
    (alerta,) = _alerts()
    assert alerta.severity == "warning"
    assert "marina" in alerta.message
    assert "seguem" in alerta.message, "o gerente lê que o balcão não parou"
    assert "Baixar o agente" in alerta.message, "a frase leva o gesto que resolve"
    assert "\u2014" not in alerta.message and "\u2013" not in alerta.message


@pytest.mark.parametrize(
    ("cause", "gesto"),
    [("never_measured", "Ligar a trava"), ("agent_unreachable", "reinicie")],
)
def test_cada_causa_leva_o_seu_gesto(operator, cause, gesto):
    _report(operator, cause=cause)
    (alerta,) = _alerts()
    assert gesto in alerta.message


def test_uma_linha_por_turno_e_causa_a_tela_pode_repetir(operator):
    """A tela avisa a cada venda sem inflar o livro nem empilhar alertas."""
    _report(operator)
    _report(operator)
    _report(operator, cause="never_measured")

    assert sorted(n.payload["cause"] for n in _notes()) == ["agent_outdated", "never_measured"]
    assert len(_alerts()) == 2


def _ao_travar_o_turno(monkeypatch, antes):
    from shopman.cashman.models import Shift as ShiftModel

    original = ShiftModel.objects.select_for_update
    monkeypatch.setattr(ShiftModel.objects, "select_for_update", lambda *a, **k: (antes(), original(*a, **k))[1])


def test_a_checagem_e_a_gravacao_acontecem_com_o_turno_travado(operator, monkeypatch):
    """Duas vendas simultâneas não gravam duas vezes: quem chega segundo espera o turno."""
    travados = []
    _ao_travar_o_turno(monkeypatch, lambda: travados.append(True))
    _report(operator)
    assert travados, "sem travar o turno, duas primeiras vendas simultâneas gravam a mesma causa duas vezes"


def test_turno_fechado_enquanto_esperava_a_vez_recusa_e_nao_grava(operator, monkeypatch):
    from shopman.backstage.services.exceptions import POSError

    _ao_travar_o_turno(monkeypatch, lambda: Shift.objects.filter(status="open").update(status="closed"))
    with pytest.raises(POSError, match="Caixa não aberto"):
        _report(operator)
    assert _notes() == [] and _alerts() == []


def test_alerta_que_falha_desfaz_a_linha_e_a_proxima_venda_tenta_os_dois(operator, monkeypatch):
    """Linha sem alerta diria no livro que o gerente soube, sem ele saber."""
    from shopman.backstage.services import alerts

    original, falhas = alerts.create_alert, [RuntimeError("banco piscou")]

    def instavel(**kwargs):
        if falhas:
            raise falhas.pop()
        return original(**kwargs)

    monkeypatch.setattr(alerts, "create_alert", instavel)
    with pytest.raises(RuntimeError):
        _report(operator, cause="never_measured")
    assert _notes() == []
    _report(operator, cause="never_measured")
    assert len(_notes()) == 1 and len(_alerts()) == 1


def _post_pela_tela(client, operator, corpo):
    from shopman.backstage.tests.pos_test_runtime import bind_station

    ct = ContentType.objects.get_for_model(Shift)
    operator.user_permissions.add(Permission.objects.get(content_type=ct, codename="operate_pos"))
    client.force_login(operator)
    bind_station(client, Terminal.default().ref)
    try:
        url = reverse("api-backstage-pos-cash-drawer-lock-off")
    except NoReverseMatch:
        url = ""
    assert url, "a tela não tem onde registrar a venda com a trava desligada"
    return client.post(url, data={"client_request_id": "t-lock-off", **corpo}, content_type="application/json")


@pytest.mark.parametrize("corpo", [{}, {"cause": "qualquer"}, {"cause": ["never_measured"]}])
def test_endpoint_recusa_causa_ausente_ou_invalida_com_400_e_frase(client, operator, corpo):
    response = _post_pela_tela(client, operator, corpo)
    assert response.status_code == 400
    assert response.json()["detail"].endswith("Recarregue o PDV.")
    assert _notes() == []


def test_endpoint_registra_pela_tela(client, operator):
    response = _post_pela_tela(client, operator, {"cause": "never_measured", "reason": "nunca mediu"})
    assert (response.status_code, response.json()) == (200, {"ok": True})
    (nota,) = _notes()
    assert nota.payload["cause"] == "never_measured"


def test_a_tela_sabe_qual_agente_o_servidor_entrega_e_como_registrar(operator):
    """O carimbo da Projection é o mesmo que o `/health` do agente responde."""
    from shopman.backstage.projections.pos_agent import AGENT_SOURCE

    projection = build_pos(operator=operator)
    sys.path.insert(0, str(AGENT_SOURCE.parent))
    try:
        import counter_agent as agente
    finally:
        sys.path.pop(0)

    assert getattr(projection, "agent_build", None) == agente.build_id()
    assert agente.build_id() == hashlib.sha256(AGENT_SOURCE.read_bytes()).hexdigest()[:8]
    assert "drawer_lock_off" in {a.ref for a in projection.actions}
