"""O fechamento é do dia que a tela mostrou, não do dia em que o toque chegou (DEV-2026-1783).

Contagem lida às 23h58 e confirmada às 00h02 gravava o dia seguinte: o dia que acabou ficava
sem fechamento e o seguinte, já "fechado" de madrugada, recusava a contagem da noite.
"""

from __future__ import annotations

from datetime import date, datetime

import pytest
from django.utils import timezone
from shopman.stockman.models import Move

from shopman.backstage.models import DayClosing

from .test_day_closing_reconciliation import closing_user, house_recipe, setup_stock  # noqa: F401

pytestmark = pytest.mark.django_db

FECHAMENTO = "/api/v1/backstage/closing/"
DIA_27, DIA_28 = date(2026, 12, 27), date(2026, 12, 28)


@pytest.fixture
def relogio(monkeypatch):
    def marca(dia: int, hora: int, minuto: int = 0) -> None:
        agora = timezone.make_aware(datetime(2026, 12, dia, hora, minuto))
        monkeypatch.setattr(timezone, "now", lambda: agora)

    marca(27, 23, 58)
    return marca


@pytest.fixture
def quem_fecha(relogio, client, closing_user, setup_stock, house_recipe):  # noqa: F811
    """Quem fecha o dia, com duas peças na vitrine: o que sobra vira perda no fechamento."""
    client.force_login(closing_user)
    return closing_user


def _tela(client, dia: str = "") -> dict:
    return client.get(FECHAMENTO, {"closing_date": dia} if dia else {}).json()["closing"]


def _fechar(client, tela: dict, **corpo):
    contagem = {item["sku"]: "2" for item in tela["items"]}
    corpo = {"closing_date": tela["today"], "quantities": contagem, **corpo}
    return client.post(FECHAMENTO, corpo, content_type="application/json")


def _dias() -> list[date]:
    return list(DayClosing.objects.order_by("date").values_list("date", flat=True))


def test_contado_as_23h58_e_confirmado_as_00h02_fecha_o_dia_contado_e_o_28_fecha_a_noite(client, quem_fecha, relogio):
    tela = _tela(client)
    relogio(28, 0, 2)
    resposta = _fechar(client, tela)

    assert (resposta.status_code, resposta.json().get("closing_date")) == (200, "2026-12-27"), resposta.content
    assert _dias() == [DIA_27]
    perdas = Move.objects.filter(kind=Move.Kind.WASTE)
    assert [(m.delta, m.reason) for m in perdas] == [(-2, "perda_vencido:2026-12-27")]

    relogio(28, 19)
    tela = _tela(client)
    assert (tela["today"], tela["already_closed"]) == ("2026-12-28", False), "o 28 segue aberto"
    assert _fechar(client, tela).status_code == 200
    assert _dias() == [DIA_27, DIA_28]


def test_a_tela_que_rele_depois_da_meia_noite_segue_no_dia_dela(client, quem_fecha, relogio):
    relogio(28, 0, 2)

    assert _tela(client, "2026-12-27")["today_display"] == "27/12/2026"
    assert _tela(client)["today"] == "2026-12-28", "quem abre agora vê o dia de agora"


def test_dois_toques_gravam_um_fechamento_so(client, quem_fecha, relogio):
    tela = _tela(client)
    relogio(28, 0, 2)
    primeira, segunda = _fechar(client, tela), _fechar(client, tela)

    assert (primeira.status_code, segunda.status_code) == (200, 409)
    assert segunda.json().get("detail") == "Fechamento do dia 27/12 já foi realizado."
    assert _dias() == [DIA_27]
    assert Move.objects.filter(kind=Move.Kind.WASTE).count() == 1


@pytest.mark.parametrize("dia, hoje_fechado, frase", [
    ("2026-12-25", False, "O dia 25/12 não pode ser fechado agora. O dia aberto é 27/12: atualize a tela e conte de novo."),
    ("2026-12-25", True, "O dia 25/12 não pode ser fechado agora. O dia de hoje já foi fechado."),
    ("2026-12-28", False, "O dia 28/12 não pode ser fechado agora. O dia aberto é 27/12: atualize a tela e conte de novo."),
    (None, False, "Atualize a tela antes de fechar o dia."),
])
def test_fora_de_hoje_e_ontem_recusa_e_diz_o_que_fazer(client, quem_fecha, dia, hoje_fechado, frase):
    if hoje_fechado:
        DayClosing.objects.create(date=DIA_27, closed_by=quem_fecha, data={})
    antes = _dias()
    resposta = _fechar(client, _tela(client), closing_date=dia)

    assert (resposta.status_code, resposta.json().get("detail")) == (409, frase)
    assert resposta.json()["error"]["code"] == "closing_day_refused"
    assert _dias() == antes
    assert not Move.objects.filter(kind=Move.Kind.WASTE).exists()


def test_dois_dispositivos_no_mesmo_instante_o_segundo_sabe_que_ja_fechou(client, quem_fecha, monkeypatch):
    from shopman.backstage.services import closing
    resumo = closing._cash_shift_summary

    def outro_fecha_antes(dia):
        DayClosing.objects.create(date=dia, closed_by=quem_fecha, data={})
        return resumo(dia)

    monkeypatch.setattr(closing, "_cash_shift_summary", outro_fecha_antes)
    client.raise_request_exception = False
    resposta = _fechar(client, _tela(client))

    assert (resposta.status_code, resposta.json().get("detail")) == (409, "Fechamento do dia 27/12 já foi realizado.")
    assert not Move.objects.filter(kind=Move.Kind.WASTE).exists(), "a baixa do segundo se desfaz"
