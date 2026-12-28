"""O que o fechamento lê e baixa é do dia dele, não do dia do relógio (DEV-2026-1791)."""

from __future__ import annotations

import inspect
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from shopman.cashman import services as cash
from shopman.cashman.models import Terminal
from shopman.stockman.models import Batch, Move, Quant

from shopman.backstage.projections.bi_production import build_bi_production
from shopman.backstage.projections.closing import build_day_closing
from shopman.backstage.services.closing import perform_day_closing
from shopman.shop.services.in_house_stock import take_out
from shopman.shop.services.running_low import left_today

from .test_day_closing_reconciliation import closing_user  # noqa: F401
from .test_massa_vai_para_o_estoque import MASSA, PAO, _fazer, casa  # noqa: F401

pytestmark = pytest.mark.django_db

DIA_27, DIA_28 = date(2026, 12, 27), date(2026, 12, 28)


@pytest.fixture
def relogio(monkeypatch):
    def marca(dia: int, hora: int, minuto: int = 0) -> None:
        agora = timezone.make_aware(datetime(2026, 12, dia, hora, minuto))
        monkeypatch.setattr(timezone, "now", lambda: agora)
        # O Django guarda o relógio de verdade no padrão do campo: sem isto a baixa sai com a hora da máquina.
        monkeypatch.setitem(Move._meta.get_field("timestamp").__dict__, "_get_default", lambda: agora)

    marca(27, 23, 58)
    return marca


@pytest.fixture
def massa(relogio, casa):  # noqa: F811
    _fazer(casa, MASSA, 1000)


def _vale_ate(sku: str, dia: date) -> None:
    Batch.objects.filter(sku=sku).update(expiry_date=dia)


def _tela(dia: date):
    assert "day" in inspect.signature(build_day_closing).parameters, "a tela só sabe ler o dia do relógio"
    return build_day_closing(day=dia)


def _fechar_o_27(user, massa: str = "1000") -> None:
    perform_day_closing(
        user=user, items=[], quantities_by_sku={}, closing_date=DIA_27, expired_quantities={MASSA: massa},
    )


def test_a_massa_que_valia_ate_o_dia_fechado_nao_se_baixa(massa, relogio, closing_user):  # noqa: F811
    _vale_ate(MASSA, DIA_27)
    relogio(28, 0, 2)
    _fechar_o_27(closing_user)

    assert not Move.objects.filter(kind=Move.Kind.WASTE).exists(), "ainda valia no dia 27"
    assert [row.sku for row in _tela(DIA_28).expired_materials] == [MASSA], "é do dia 28"


def test_a_validade_da_vitrine_e_do_insumo_e_a_do_dia_da_tela(massa, casa, relogio):  # noqa: F811
    _fazer(casa, MASSA, 5000)
    _fazer(casa, PAO, 10)
    _vale_ate(PAO, DIA_28)
    _vale_ate(MASSA, DIA_27)
    relogio(28, 0, 2)

    def destino(tela):
        return [(i.sku, i.classification) for i in tela.items], [m.sku for m in tela.expired_materials]

    assert destino(_tela(DIA_27)) == ([(PAO, "keep")], [])
    assert destino(_tela(DIA_28)) == ([(PAO, "expired")], [MASSA])
    assert build_day_closing() == _tela(DIA_28), "sem o dia, a tela é a de hoje, como sempre foi"


def test_a_perda_conta_no_dia_fechado(massa, relogio, closing_user):  # noqa: F811
    dia_26 = DIA_27 - timedelta(days=1)
    _vale_ate(MASSA, dia_26)
    relogio(28, 0, 2)
    quant = Quant.objects.get(sku=MASSA, _quantity__gt=0)
    take_out(quant, Decimal(400), expired=True, reason=f"perda_vencido:{dia_26}", user=closing_user)
    _fechar_o_27(closing_user, "600")
    assert {timezone.localdate(m.timestamp) for m in Move.objects.filter(kind=Move.Kind.WASTE)} == {DIA_28}

    dias = {dia: [loss.date for loss in build_bi_production(date_from=dia, date_to=dia).stock_losses]
            for dia in (dia_26, DIA_27, DIA_28)}
    assert dias == {dia_26: ["2026-12-26"], DIA_27: ["2026-12-27"], DIA_28: []}
    assert left_today([MASSA]) == {}, "não saiu hoje: é a perda de outro dia"


def test_cada_dia_mostra_so_o_caixa_que_fechou_nele(relogio, closing_user):  # noqa: F811
    turnos = []
    for quando in ((27, 23, 55), (28, 0, 1)):
        relogio(*quando)
        turno = cash.open_shift(operator=closing_user, terminal=Terminal.default(), float_q=1000)
        cash.close_shift(turno, counted_q=1000, actor=closing_user)
        turnos.append(turno.pk)

    assert [linha.shift_id for linha in _tela(DIA_27).cash_review] == turnos[:1]
    assert [linha.shift_id for linha in _tela(DIA_28).cash_review] == turnos[1:]
