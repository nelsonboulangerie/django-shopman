"""O fechamento é do dia que a tela mostrou, não do dia em que o toque chegou (DEV-2026-1783).

Contagem lida às 23h58 e confirmada às 00h02 gravava o dia seguinte: o dia que acabou ficava
sem fechamento e o seguinte, já "fechado" de madrugada, recusava a contagem da noite.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest
from django.utils import timezone
from shopman.stockman.models import Batch, Move

from shopman.backstage.models import DayClosing
from shopman.backstage.projections.bi_production import build_bi_production

from .test_day_closing_reconciliation import closing_user, house_recipe, setup_stock  # noqa: F401
from .test_massa_vai_para_o_estoque import MASSA, _fazer, casa  # noqa: F401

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
def quem_fecha(relogio, client, closing_user):  # noqa: F811
    client.force_login(closing_user)
    return closing_user


@pytest.fixture
def vitrine(relogio, setup_stock, house_recipe):  # noqa: F811
    """Duas peças do dia, sem lote: o que sobra vira perda no fechamento."""


def _tela(client, dia: str = "") -> dict:
    return client.get(FECHAMENTO, {"closing_date": dia} if dia else {}).json()["closing"]


def _fechar(client, tela: dict, **corpo):
    contagem = {item["sku"]: "2" for item in tela["items"]}
    corpo = {"closing_date": tela["today"], "quantities": contagem, **corpo}
    if not contagem and "expired_materials" not in corpo:
        corpo["nothing_to_count"] = True
    return client.post(FECHAMENTO, corpo, content_type="application/json")


def _dias() -> list[date]:
    return list(DayClosing.objects.order_by("date").values_list("date", flat=True))


def test_contado_as_23h58_e_confirmado_as_00h02_fecha_o_dia_contado(client, quem_fecha, vitrine, relogio):
    tela = _tela(client)
    relogio(28, 0, 2)
    resposta = _fechar(client, tela)

    assert (resposta.status_code, resposta.json().get("closing_date")) == (200, "2026-12-27"), resposta.content
    assert _dias() == [DIA_27]
    perdas = Move.objects.filter(kind=Move.Kind.WASTE)
    assert [(m.delta, m.reason) for m in perdas] == [(-2, "perda_vencido:2026-12-27")]


def test_o_dia_seguinte_ainda_fecha_as_19h(client, quem_fecha, vitrine, relogio):
    tela = _tela(client)
    relogio(28, 0, 2)
    _fechar(client, tela)
    relogio(28, 19)
    tela = _tela(client)

    assert (tela["today"], tela["already_closed"]) == ("2026-12-28", False)
    assert _fechar(client, tela).status_code == 200
    assert _dias() == [DIA_27, DIA_28]


def test_a_tela_que_rele_depois_da_meia_noite_segue_no_dia_dela(client, quem_fecha, vitrine, relogio):
    relogio(28, 0, 2)

    assert _tela(client, "2026-12-27")["today_display"] == "27/12/2026"
    assert _tela(client)["today"] == "2026-12-28", "quem abre agora vê o dia de agora"


def test_dois_toques_gravam_um_fechamento_so(client, quem_fecha, vitrine, relogio):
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
    ("", False, "Atualize a tela antes de fechar o dia."),
    (None, False, "Atualize a tela antes de fechar o dia."),
])
def test_fora_de_hoje_e_ontem_recusa_e_diz_o_que_fazer(client, quem_fecha, vitrine, dia, hoje_fechado, frase):
    if hoje_fechado:
        DayClosing.objects.create(date=DIA_27, closed_by=quem_fecha, data={})
    antes = _dias()
    resposta = _fechar(client, _tela(client), closing_date=dia)

    assert (resposta.status_code, resposta.json().get("detail")) == (409, frase)
    assert resposta.json()["error"]["code"] == "closing_day_refused"
    assert _dias() == antes
    assert not Move.objects.filter(kind=Move.Kind.WASTE).exists()


def test_a_massa_que_valia_ate_o_dia_contado_nao_vence_no_meio_do_gesto(client, quem_fecha, casa, relogio):  # noqa: F811
    _fazer(casa, MASSA, 1000)
    Batch.objects.filter(sku=MASSA).update(expiry_date=DIA_27)
    tela = _tela(client)
    assert not tela.get("expired_materials")
    relogio(28, 0, 2)

    resposta = _fechar(client, tela)
    assert (resposta.status_code, resposta.json().get("closing_date")) == (200, "2026-12-27"), resposta.content
    assert [row["sku"] for row in _tela(client)["expired_materials"]] == [MASSA], "é do fechamento do dia 28"


def test_a_perda_baixada_de_madrugada_conta_no_dia_fechado(client, quem_fecha, casa, relogio):  # noqa: F811
    from shopman.shop.services.running_low import left_today

    _fazer(casa, MASSA, 1000)
    Batch.objects.filter(sku=MASSA).update(expiry_date=DIA_27 - timedelta(days=1))
    tela = _tela(client)
    relogio(28, 0, 2)
    assert _fechar(client, tela, expired_materials={MASSA: "1000"}).status_code == 200

    assert [loss.date for loss in build_bi_production(date_from=DIA_27, date_to=DIA_27).stock_losses] == ["2026-12-27"]
    assert not build_bi_production(date_from=DIA_28, date_to=DIA_28).stock_losses
    assert left_today([MASSA]) == {}, "não saiu hoje: é a perda de ontem"
