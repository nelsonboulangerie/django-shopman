"""A listagem da TaOn como a produção respondeu em 27/12/2026: só a data em UTC com ``Z`` é aceita, e filtra."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from django.test import override_settings
from django.utils import timezone

from shopman.shop.adapters import courier_machine
from shopman.shop.tests.test_courier_resposta_da_taon import MACHINE, _ok, _refused
from shopman.shop.tests.test_courier_sonda_diz_que_nao_listou import _probe

OURS = "PDV-261226-J92"


def _row(ride, number, opened, status="F"):
    return {"id": ride, "status_solicitacao": status, "data_hora_solicitacao": f"{timezone.localtime(opened):%Y-%m-%d %H:%M:%S}",
            "data_hora_solicitacao_utc": f"{opened.astimezone(UTC):%Y-%m-%dT%H:%M:%SZ}", "paradas": [{"numero_pedido": number}]}


def _day(opened, status="D"):
    """O dia medido: a corrida do pedido entre as pedidas à mão no painel, que acabaram e vêm sem número."""
    return [_row("901", "", opened - timedelta(hours=2)), _row("902", "PDV-261226-L65", opened - timedelta(hours=1)),
            _row("903", OURS, opened, status), _row("904", "", opened + timedelta(minutes=1))]


def _taon(rows):
    """Recusa a data fora do formato medido (código 24) e, no formato, filtra de verdade."""
    def answer(method, url, params):
        if not url.endswith("/solicitacao"):
            return _ok(response=[])
        dates = [params.get(f"data_hora_solicitacao_{end}", "") for end in ("min", "max")]
        if not all(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", date) for date in dates):
            return _refused("Formato da entrada incorreto.", code=24, status=400)
        return _ok(response=[row for row in rows if dates[0] <= row["data_hora_solicitacao_utc"] <= dates[1]])

    return answer


def _find(rows, ref, since):
    asked = []

    def ask(method, url, *, params=None, **kwargs):
        asked.append(params or {})
        return _taon(rows)(method, url, params or {})

    with override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE), patch("requests.request", side_effect=ask):
        return courier_machine.find_rides([ref], since=since), asked


def test_the_ride_is_found_by_the_order_number_among_the_ones_without_it():
    opened = timezone.now() - timedelta(minutes=5)
    (rides, complete), asked = _find(_day(opened), OURS, opened)
    assert (rides, complete, len(asked)) == (["903"], True, 1)


def test_finished_rides_without_a_number_do_not_hide_that_ours_is_not_there():
    opened = timezone.now() - timedelta(minutes=5)
    assert _find(_day(opened), "PDV-261226-Z99", opened)[0] == ([], True)


@pytest.mark.parametrize("hour,minute,start,end", [
    (23, 50, "2026-12-26T02:50:00Z", "2026-12-28T02:50:00Z"),  # na loja ainda é dia 26; em UTC já é 27
    (20, 59, "2026-12-25T23:59:00Z", "2026-12-27T23:59:00Z"),
    (21, 0, "2026-12-26T00:00:00Z", "2026-12-28T00:00:00Z"),
])
def test_near_midnight_the_window_goes_in_utc_and_finds_the_ride(hour, minute, start, end):
    opened = timezone.make_aware(datetime(2026, 12, 26, hour, minute))
    with patch("django.utils.timezone.now", return_value=opened):
        (rides, complete), asked = _find(_day(opened), OURS, opened)
    assert (asked[0].get("data_hora_solicitacao_min"), asked[0].get("data_hora_solicitacao_max")) == (start, end)
    assert (rides, complete) == (["903"], True)


def test_the_probe_starts_by_the_format_of_the_adapter_and_needs_one_read():
    report, _, asked = _probe(_taon(_day(timezone.now() - timedelta(minutes=5))), "--window", "30")
    assert len([path for _, path, _ in asked if path == "solicitacao"]) == 1
    assert "em UTC: VALEU, e é o do adaptador. 2 corridas na janela, 4 na lista" in report and OURS in report
