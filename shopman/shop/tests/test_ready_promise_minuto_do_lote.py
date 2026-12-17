"""O horário oferecido nunca começa antes do lote previsto (DEV-2026-1363, #5074)."""

from __future__ import annotations

from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from shopman.shop.projections.ready_promise import PromiseFacts, _behind_open_lot

SP = ZoneInfo("America/Sao_Paulo")
TREZE = datetime(2026, 12, 17, 13, 0, tzinfo=SP)


def test_o_horario_nunca_comeca_antes_do_lote():
    """Previsão 13h30 e meio segundo: o primeiro minuto cheio que serve é 13h31."""
    facts = PromiseFacts(now=TREZE, today=date(2026, 12, 17))
    assert _behind_open_lot(None, datetime(2026, 12, 17, 13, 30, 0, 500000, tzinfo=SP), facts=facts) == time(13, 31)
    assert _behind_open_lot(None, datetime(2026, 12, 17, 13, 30, tzinfo=SP), facts=facts) == time(13, 30)
