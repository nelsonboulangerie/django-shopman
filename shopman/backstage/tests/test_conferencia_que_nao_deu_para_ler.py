"""Ao dono, o servidor diz se há conferência, se não houve turno ou se não deu para ler (29/12/2026)."""

from datetime import date

import pytest
from django.contrib.auth.models import User
from shopman.cashman import services as cash
from shopman.cashman.models import Terminal

from shopman.backstage.models import DayClosing
from shopman.backstage.projections import closing as projection
from shopman.backstage.services.closing import _cash_shift_summary

from .test_day_closing_reconciliation import closing_user  # noqa: F401
from .test_o_que_se_baixa_e_do_dia_fechado import relogio  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("fechado", [True, False], ids=["dia fechado", "dia aberto"])
@pytest.mark.parametrize("resposta", ["ready", "empty", "unreadable"])
def test_falha_de_leitura_nunca_vira_nenhum_turno(client, relogio, closing_user, monkeypatch, resposta, fechado):  # noqa: F811
    relogio(28, 18)
    if resposta != "empty":
        turno = cash.open_shift(operator=closing_user, terminal=Terminal.default(), float_q=1000)
        cash.close_shift(turno, counted_q=1000, actor=closing_user)
    if fechado:
        DayClosing.objects.create(date=date(2026, 12, 28), closed_by=closing_user, data={"cash_shift_summary": _cash_shift_summary(date(2026, 12, 28))})
    if resposta == "unreadable":
        monkeypatch.setattr(projection, "_shift_review", lambda *args, **kwargs: 1 / 0)

    lidos = []
    for pessoa in (User.objects.create_superuser("dono", password="x"), closing_user):
        client.force_login(pessoa)
        response = client.get("/api/v1/backstage/closing/")
        assert response.status_code == 200
        lidos.append(response.json()["closing"])
    dono, gerente = lidos

    assert dono.get("cash_review_state") == resposta
    assert dono.get("cash_review", "não veio") == {"ready": dono.get("cash_review"), "empty": [], "unreadable": "não veio"}[resposta]
    assert bool(dono.get("cash_review")) == (resposta == "ready")
    assert "cash_review_state" not in gerente
    assert not fechado or "cash_review" not in gerente
