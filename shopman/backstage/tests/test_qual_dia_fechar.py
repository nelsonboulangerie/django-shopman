"""O dia esquecido se fecha: a tela oferece o que ficou sem fechamento (#6091, dono 29/12/2026).

Só pergunta quando o ÚLTIMO dia que abriu ficou sem fechamento, contando feriado e folga, e
o mais antigo vem primeiro. A venda nunca espera por isso.
"""

from __future__ import annotations

from datetime import date

import pytest
from shopman.cashman import services as cash
from shopman.cashman.models import Entry, Terminal

from shopman.backstage.models import DayClosing, OperatorAlert
from shopman.backstage.services import pos as pos_service

from .test_day_closing_reconciliation import closing_user  # noqa: F401
from .test_o_que_se_baixa_e_do_dia_fechado import relogio  # noqa: F401

pytestmark = pytest.mark.django_db

URL = "/api/v1/backstage/closing/"


@pytest.fixture
def abrir(relogio, client, closing_user):  # noqa: F811
    """Abre e fecha o caixa num dia de dezembro: é isso que faz o dia ter aberto."""
    client.force_login(closing_user)

    def dia(numero: int, *, fecha_caixa: bool = True):
        relogio(numero, 8)
        turno = cash.open_shift(operator=closing_user, terminal=Terminal.default(), float_q=1000)
        if fecha_caixa:
            relogio(numero, 19)
            cash.close_shift(turno, counted_q=1000, actor=closing_user)
        return turno

    return dia


def _registra(user, *dias: int) -> None:
    for numero in dias:
        DayClosing.objects.create(date=date(2026, 12, numero), closed_by=user, data={})


def _oferta(client) -> list[tuple[str, bool]] | None:
    opcoes = client.get(URL).json()["closing"].get("days_to_close")
    return None if opcoes is None else [(opcao["date"][-2:], opcao["closed"]) for opcao in opcoes]


def _fecha(client, numero: int):
    corpo = {"closing_date": f"2026-12-{numero}", "quantities": {}, "nothing_to_count": True}
    return client.post(URL, corpo, content_type="application/json")


def test_ontem_esquecido_se_oferece_e_os_dois_dias_fecham(client, abrir, relogio):  # noqa: F811
    abrir(28)
    relogio(29, 9)
    assert _oferta(client) == [("28", False), ("29", False)]

    assert _fecha(client, 28).status_code == 200
    assert _oferta(client) == [], "ontem fechou: não há o que perguntar"
    assert _fecha(client, 29).status_code == 200


def test_o_ultimo_dia_que_abriu_pode_nao_ser_ontem(client, abrir, relogio):  # noqa: F811
    abrir(24)  # quinta; 25 é feriado, 26 e 27 a casa não abriu
    relogio(28, 9)
    assert _oferta(client) == [("24", False), ("28", False)]
    assert _fecha(client, 24).status_code == 200


def test_mais_de_um_dia_esquecido_o_mais_antigo_vem_primeiro(client, abrir, relogio, closing_user):  # noqa: F811
    for numero in (22, 23, 24, 26):
        abrir(numero)
    _registra(closing_user, 22)
    relogio(28, 9)
    assert _oferta(client) == [("23", False), ("24", False), ("26", False), ("28", False)]


def test_com_o_ultimo_dia_fechado_nao_pergunta(client, abrir, relogio, closing_user):  # noqa: F811
    for numero in (26, 27, 28):
        abrir(numero)
    _registra(closing_user, 28)
    relogio(29, 9)
    assert _oferta(client) == [], "o 26 e o 27 ficaram para trás: o último dia que abriu fechou"


def test_hoje_fechado_ainda_oferece_ontem_e_diz_que_hoje_ja_fechou(client, abrir, relogio, closing_user):  # noqa: F811
    abrir(28)
    relogio(29, 19)
    _registra(closing_user, 29)
    assert _oferta(client) == [("28", False), ("29", True)]


def test_a_venda_nao_espera_e_o_caixa_de_hoje_nao_e_do_dia_esquecido(client, abrir, relogio, closing_user):  # noqa: F811
    abrir(28)
    turno = abrir(29, fecha_caixa=False)
    assert pos_service.current_shift(turno.terminal.ref) == turno
    cash.record("sale", shift=turno, operator=closing_user, amount_q=1200, order_ref="PDV-1", payload={"method": "cash"})
    assert Entry.objects.filter(order_ref="PDV-1").exists()

    assert _fecha(client, 28).status_code == 200
    assert DayClosing.objects.get().data["cash_shift_summary"]["open_shifts"] == []
    assert not OperatorAlert.objects.filter(type="cash_shift_open_at_closing").exists()
