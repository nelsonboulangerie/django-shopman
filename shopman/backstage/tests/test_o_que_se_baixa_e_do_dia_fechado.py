"""O que se baixa de madrugada é do dia fechado, não do dia do relógio."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from shopman.stockman.models import Batch

from shopman.backstage.projections.bi_production import build_bi_production
from shopman.shop.services.running_low import left_today

from .test_day_closing_reconciliation import closing_user  # noqa: F401
from .test_fechar_o_dia_que_a_tela_mostrou import DIA_27, DIA_28, FECHAMENTO, relogio  # noqa: F401
from .test_massa_vai_para_o_estoque import MASSA, PAO, _fazer, casa  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def quem_fecha(relogio, client, closing_user, casa):  # noqa: F811
    _fazer(casa, MASSA, 1000)
    client.force_login(closing_user)


def _massa_vale_ate(dia: date) -> None:
    Batch.objects.filter(sku=MASSA).update(expiry_date=dia)


def _fechar_o_27(client, **corpo):
    return client.post(
        FECHAMENTO, {"closing_date": "2026-12-27", "quantities": {}, **corpo}, content_type="application/json",
    )


def _tela(client, dia: str) -> dict:
    return client.get(FECHAMENTO, {"closing_date": dia}).json()["closing"]


def test_a_massa_que_valia_ate_o_dia_contado_nao_vence_no_meio_do_gesto(client, relogio):  # noqa: F811
    _massa_vale_ate(DIA_27)
    relogio(28, 0, 2)

    assert not _tela(client, "2026-12-27")["expired_materials"]
    resposta = _fechar_o_27(client, nothing_to_count=True)
    assert resposta.status_code == 200, resposta.content
    assert [row["sku"] for row in _tela(client, "2026-12-28")["expired_materials"]] == [MASSA], "é do dia 28"


def test_a_peca_que_vence_no_dia_seguinte_ainda_fica(client, casa, relogio):  # noqa: F811
    _fazer(casa, MASSA, 5000)
    _fazer(casa, PAO, 10)
    Batch.objects.filter(sku=PAO).update(expiry_date=DIA_28)
    relogio(28, 0, 2)

    def destino(dia):
        return [(item["sku"], item["classification"]) for item in _tela(client, dia)["items"]]

    assert destino("2026-12-27") == [(PAO, "keep")]
    assert destino("2026-12-28") == [(PAO, "expired")]


def test_a_perda_conta_no_dia_fechado(client, relogio):  # noqa: F811
    _massa_vale_ate(DIA_27 - timedelta(days=1))
    relogio(28, 0, 2)
    assert _fechar_o_27(client, expired_materials={MASSA: "1000"}).status_code == 200

    dias = {dia: [loss.date for loss in build_bi_production(date_from=dia, date_to=dia).stock_losses]
            for dia in (DIA_27, DIA_28)}
    assert dias == {DIA_27: ["2026-12-27"], DIA_28: []}
    assert left_today([MASSA]) == {}, "não saiu hoje: é a perda de ontem"
