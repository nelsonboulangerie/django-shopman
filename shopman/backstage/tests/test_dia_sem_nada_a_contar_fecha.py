"""O dia em que tudo se vendeu também fecha, e fica dito que não havia nada a contar."""

from __future__ import annotations

import pytest
from django.contrib.auth.models import Group, User
from django.utils import timezone
from shopman.stockman import stock
from shopman.stockman.models import Quant

from shopman.backstage.models import DayClosing
from shopman.backstage.services.financial_reconciliation import build_financial_reconciliation

from .test_massa_vai_para_o_estoque import PAO, _fazer, casa  # noqa: F401
from .test_vencido_da_casa_no_fechamento import FECHAMENTO, _tela, gerente  # noqa: F401

pytestmark = pytest.mark.django_db

NADA = {"quantities": {}, "nothing_to_count": True}


def _fecha(client, corpo):
    return client.post(FECHAMENTO, {"closing_date": timezone.localdate().isoformat(), **corpo}, content_type="application/json")


def _pao_na_vitrine(casa):  # noqa: F811
    from .test_massa_vai_para_o_estoque import MASSA

    _fazer(casa, MASSA, 5000)
    _fazer(casa, PAO, 10)


def _vende_tudo() -> None:
    for quant in Quant.objects.filter(sku=PAO, _quantity__gt=0):
        stock.issue(quant.quantity, quant, reason="venda")


def _faltas() -> set[str]:
    hoje = timezone.localdate()
    return {issue.code for issue in build_financial_reconciliation(reconciliation_date=hoje, require_closing=True).issues}


def test_vendeu_tudo_o_dia_fecha_uma_vez_e_diz_que_nao_havia_nada(client, gerente, casa):  # noqa: F811
    _pao_na_vitrine(casa)
    assert [item["sku"] for item in _tela(client)["items"]] == [PAO]
    _vende_tudo()
    assert _tela(client)["items"] == [], "casa cheia que vendeu tudo não tem o que contar"
    assert "day_closing_missing" in _faltas()

    assert _fecha(client, NADA).status_code == 200
    dia = DayClosing.objects.get()
    assert (dia.closed_by, dia.data["items"], dia.data.get("nothing_to_count")) == (gerente, [], True)
    assert dia.closed_at and _tela(client)["nothing_to_count"] is True
    assert "day_closing_missing" not in _faltas()

    assert _fecha(client, NADA).status_code == 409, "a repetição não fecha de novo"
    assert DayClosing.objects.count() == 1


def test_item_que_entrou_depois_da_tela_nao_passa_por_contado(client, gerente, casa):  # noqa: F811
    assert _tela(client)["items"] == []
    _pao_na_vitrine(casa)
    resposta = _fecha(client, NADA)
    assert resposta.status_code == 400, "há pão na vitrine: fechar sem contar gravaria zero"
    assert resposta.json()["detail"] == "Há item para contar que não estava na tela. Conte antes de fechar o dia."
    assert not DayClosing.objects.exists()


def test_com_item_contado_o_dia_fecha_como_antes(client, gerente, casa):  # noqa: F811
    _pao_na_vitrine(casa)
    assert _fecha(client, {"quantities": {PAO: "10"}}).status_code == 200
    dia = DayClosing.objects.get()
    assert [row["sku"] for row in dia.data["items"]] == [PAO] and dia.data.get("nothing_to_count") is False
    assert _fecha(client, {"quantities": {PAO: "10"}}).status_code == 409
    assert DayClosing.objects.count() == 1


def test_quem_nao_fecha_o_dia_continua_fora(client, gerente):  # noqa: F811
    for grupo in Group.objects.exclude(name="Gerente"):
        user = User.objects.create_user(f"do-grupo-{grupo.pk}", password="pw", is_staff=True)
        user.groups.add(grupo)
        client.force_login(user)
        assert _fecha(client, NADA).status_code == 403, grupo.name
    assert not DayClosing.objects.exists()
