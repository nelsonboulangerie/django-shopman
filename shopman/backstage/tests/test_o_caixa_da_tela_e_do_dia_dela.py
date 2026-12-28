"""O caixa fechado depois da meia-noite é do dia em que fechou, também na tela do dia anterior."""

from __future__ import annotations

import pytest
from shopman.cashman import services as cash
from shopman.cashman.models import Terminal

from shopman.backstage.projections.closing import build_day_closing

from .test_day_closing_reconciliation import closing_user  # noqa: F401
from .test_fechar_o_dia_que_a_tela_mostrou import DIA_27, DIA_28, relogio  # noqa: F401


@pytest.mark.django_db
def test_cada_dia_mostra_so_o_caixa_que_fechou_nele(relogio, closing_user):  # noqa: F811
    turnos = []
    for quando in ((27, 23, 55), (28, 0, 1)):
        relogio(*quando)
        turno = cash.open_shift(operator=closing_user, terminal=Terminal.default(), float_q=1000)
        cash.close_shift(turno, counted_q=1000, actor=closing_user)
        turnos.append(turno.pk)

    assert [linha.shift_id for linha in build_day_closing(day=DIA_27).cash_review] == turnos[:1]
    assert [linha.shift_id for linha in build_day_closing(day=DIA_28).cash_review] == turnos[1:]
