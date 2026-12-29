"""A massa velha registrada sai de onde veio, uma vez (DEV-2026-1846, #5932).

Registrar a sobra só dava entrada na massa velha: a mesma massa ficava contada duas vezes.
Pela ficha, 360 g de massa são 210 g de farinha, 10 de água, 4 de sal e 25 de cebola bruta.
"""

from datetime import timedelta
from decimal import Decimal as D

import pytest
from django.utils import timezone

from shopman.backstage.models import OperatorAlert
from shopman.backstage.services import production

from .test_massa_sai_pela_ficha import (  # noqa: F401
    AGUA,
    CEBOLA,
    FARINHA,
    MASSA,
    PAO,
    SAL,
    _abrir,
    _entrada,
    _fazer,
    _fechar,
    _planejar,
    _saiu,
    _saldos,
    casa,
)

pytestmark = pytest.mark.django_db

VELHA = {MASSA: "MASSA-VELHA-MASSA-CAMPAGNE", PAO: "MASSA-VELHA-CPG"}
PELA_FICHA = {FARINHA: D(210), AGUA: D(10), SAL: D(4), CEBOLA: D(25)}
RENDEU_MENOS = {"yield_deviation_confirmed": True, "yield_deviation_reason": "sobra da divisão"}
METADE = {MASSA: D(180), FARINHA: D(105), AGUA: D(5), SAL: D(2), CEBOLA: D("12.5")}


def _registrar(wo, gramas, chave="k1"):
    return production.register_old_dough(
        work_order_id=wo.pk, quantity=str(gramas), unit="g", actor="production:ana", idempotency_key=chave,
        expiry_date=timezone.localdate() + timedelta(days=1),
    )


@pytest.mark.parametrize(
    ("em_estoque", "sai"),
    [(0, PELA_FICHA), (180, METADE), (2400, {MASSA: D(360)})],
    ids=["sem massa registrada", "massa que cobre metade", "massa que cobre tudo"],
)
def test_a_sobra_do_pao_sai_da_massa_registrada_e_no_que_faltar_da_ficha(casa, em_estoque, sai):  # noqa: F811
    if em_estoque:
        _entrada(MASSA, 3600 + em_estoque, "l1", dias=1)
    pao = _fazer(casa, PAO, 10)
    antes = _saldos()

    _registrar(pao, 360)
    assert _saiu(antes) == sai
    assert _saldos()[VELHA[PAO]] == D(360)

    assert _registrar(pao, 360)["replayed"]
    assert _saiu(antes) == sai, "repetir o gesto não tira de novo"
    _registrar(pao, 360, chave="k2")
    assert _saldos()[VELHA[PAO]] == D(720), "outra sobra é outra massa velha"


def test_a_sobra_do_lote_da_massa_desconta_o_que_ele_ja_deixou_de_render(casa):  # noqa: F811
    massa = _planejar(casa, MASSA, 3600)
    _abrir(massa, 3600)
    _fechar(massa, 3240, **RENDEU_MENOS)
    antes = _saldos()

    _registrar(massa, 260)
    assert _saiu(antes) == {}, "saiu dos insumos com o lote e não entrou como massa"
    _registrar(massa, 200, chave="k2")
    assert _saiu(antes) == {MASSA: D(100)}, "dos 460, o lote já não rendeu 360"


@pytest.mark.parametrize(("rendeu", "fica"), [(3600, 3240), (3240, 3240), (3400, 3240)])
def test_registrada_com_o_lote_da_massa_aberto_ela_sai_quando_ele_fecha(casa, rendeu, fica):  # noqa: F811
    massa = _planejar(casa, MASSA, 3600)
    _abrir(massa, 3600)
    antes = _saldos()

    _registrar(massa, 360)
    assert _saiu(antes) == {}, "aberto, ninguém sabe ainda quanto rendeu"
    _fechar(massa, rendeu, **RENDEU_MENOS)
    _fechar(massa, rendeu, rev=massa.rev - 1, **RENDEU_MENOS)

    assert _saldos()[MASSA] == D(fica)
    assert _saldos()[VELHA[MASSA]] == D(360)
    assert _saiu(antes) == {FARINHA: D(2100), AGUA: D(100), SAL: D(40), CEBOLA: D(250)}, "a farinha sai uma vez só"


@pytest.mark.parametrize("fecha", [True, False], ids=["o lote fecha", "o lote é cancelado"])
def test_a_sobra_do_pao_espera_o_lote_da_massa_que_esta_aberto(casa, fecha):  # noqa: F811
    _entrada(MASSA, 3600, "l1", dias=1)
    pao = _fazer(casa, PAO, 10)  # usa os 3.600
    massa = _planejar(casa, MASSA, 1800)
    _abrir(massa, 1800)
    antes = _saldos()

    _registrar(pao, 360)
    assert _saiu(antes) == {}, "a massa do lote aberto ainda não está no estoque"
    if fecha:
        _fechar(massa, 1800)
        assert _saldos()[MASSA] == D(1440)
    else:
        production.apply_void(
            work_order_id=massa.pk, actor="t", expected_rev=massa.rev, idempotency_key="v1", reason="caiu no chão"
        )
        assert _saiu(antes) == PELA_FICHA


def test_o_insumo_que_nao_cobre_a_sobra_vira_aviso_e_a_massa_velha_entra(casa):  # noqa: F811
    pao = _fazer(casa, PAO, 10)
    _registrar(pao, 18000)

    assert _saldos()[VELHA[PAO]] == D(18000)
    aviso = OperatorAlert.objects.get(type="production_stock_shortfall")
    assert f"{FARINHA} (faltou 2650" in aviso.message
