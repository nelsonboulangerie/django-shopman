"""A listagem por data da TaOn: o formato que a produção aceita, e a recusa que nunca vira "não há corrida".

Medido em produção em 27/12/2026: com data em ISO e fuso, HTTP 400 e código 24; sem data, as 100
corridas mais antigas, com a hora da loja em ``AAAA-MM-DD HH:MM:SS``.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone

from shopman.shop.adapters import courier_machine
from shopman.shop.tests.test_courier_resposta_da_taon import MACHINE, _ok, _refused, _Response
from shopman.shop.tests.test_courier_sonda_diz_que_nao_listou import _probe, _row

REFUSED = _refused("Formato da entrada incorreto.", code=24, status=400)
#: A lista sem data de produção: cheia e antiga.
OLDEST = [{"id": str(n), "status_solicitacao": "F", "data_hora_solicitacao": "2026-06-24 11:50:40",
           "data_hora_solicitacao_utc": "2026-06-24T14:50:40Z", "paradas": [{"numero_pedido": f"A{n}"}]} for n in range(100)]
STORE, UTC, SLASHES = (r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ",
                       r"\d\d/\d\d/\d{4} \d\d:\d\d:\d\d")
STAMPS = {STORE: "%Y-%m-%d %H:%M:%S", UTC: "%Y-%m-%dT%H:%M:%SZ", SLASHES: "%d/%m/%Y %H:%M:%S"}


def _taon(accepts, *rows, otherwise=REFUSED):
    """A TaOn que só aceita a data no formato ``accepts``, e sem data lista as mais antigas."""
    def answer(method, url, params):
        if not url.endswith("/solicitacao"):
            return _ok(response=[])
        dates = [params.get(f"data_hora_solicitacao_{end}") for end in ("min", "max")]
        if not any(dates):
            return _ok(response=OLDEST)
        return _ok(response=list(rows)) if accepts and all(re.fullmatch(accepts, date) for date in dates) else otherwise

    return answer


def _find(answer, *refs, exclude=()):
    asked = []

    def ask(method, url, *, params=None, **kwargs):
        asked.append(params or {})
        return answer(method, url, params or {}) if callable(answer) else answer

    with override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE), patch("requests.request", side_effect=ask):
        found = courier_machine.find_rides(refs, since=timezone.now() - timedelta(minutes=5), exclude=exclude)
    return found, asked


def _summary(report):
    return next((line for line in report.splitlines() if line.startswith("RESUMO DA JANELA: ")), "")


def _dated(asked):
    return [params for _, path, params in asked if path == "solicitacao"]


def test_the_ride_is_found_by_date_in_the_store_time():
    (rides, complete), asked = _find(_taon(STORE, _row("901", 4)), "A47")
    assert (rides, complete, len(asked)) == (["901"], True, 1)


def test_the_window_covers_the_call_with_a_day_on_each_side():
    _, asked = _find(_taon(STORE, _row("901", 4)), "A47")
    assert re.fullmatch(STORE, asked[0]["data_hora_solicitacao_min"]), asked[0]
    start, end = (datetime.strptime(asked[0][f"data_hora_solicitacao_{name}"], STAMPS[STORE]) for name in ("min", "max"))
    now = timezone.localtime().replace(tzinfo=None)
    assert timedelta(hours=23) < now - start < timedelta(hours=25) and timedelta(hours=23) < end - now < timedelta(hours=25)


def test_absence_is_proved_only_by_a_list_that_shows_another_ride():
    assert _find(_taon(STORE, _row("901", 4)), "OUTRO")[0] == ([], True)
    assert _find(_taon(STORE), "OUTRO")[0] == ([], False)


@pytest.mark.parametrize("rows", [OLDEST[:5], [{**_row("901", 4), "data_hora_solicitacao": "ontem"}]])
def test_a_short_list_without_a_ride_of_the_period_proves_nothing(rows):
    """Achado da revisão: a TaOn aceita a data, ignora o filtro e devolve poucas corridas antigas."""
    assert _find(_ok(response=rows), "OUTRO")[0] == ([], False)


@pytest.mark.parametrize("answer", [REFUSED, _refused("Formato da entrada incorreto.", code=24, status=200),
                                    _Response(502, text="bad gateway"), _ok(response=OLDEST)])
def test_a_refused_or_ignored_date_never_says_there_is_no_ride(answer):
    taon = _taon(None, otherwise=answer)
    assert _find(taon, "OUTRO")[0] == ([], False)
    report, _, asked = _probe(taon, "--window", "30")
    assert "NÃO quer dizer que não há corrida aberta" in _summary(report) and "corridas na janela" not in report
    assert len(_dated(asked)) == 3


@pytest.mark.parametrize("accepts,tries", [(STORE, 1), (UTC, 2), (SLASHES, 3)])
def test_the_report_says_which_date_format_worked(accepts, tries):
    report, _, asked = _probe(_taon(accepts, _row("901", 5), _row("800", 300)), "--window", "30")
    summary = _summary(report)
    assert len(_dated(asked)) == tries and summary.count("recusado") == tries - 1
    assert summary.count("VALEU") == 1 and "1 corridas na janela, 2 na lista" in summary
    assert ("é o do adaptador" in summary) is (accepts == STORE)
    assert "id=901" in report and "id=800" not in report


def test_the_first_format_of_the_report_is_the_one_the_adapter_sends():
    _, asked = _find(_taon(STORE, _row("901", 4)), "A47")
    _, _, probed = _probe(_taon(STORE, _row("901", 5)), "--window", "5")
    shapes = [[bool(re.fullmatch(STORE, params.get(f"data_hora_solicitacao_{end}", ""))) for end in ("min", "max")]
              for params in (asked[0], _dated(probed)[0])]
    assert shapes == [[True, True], [True, True]]


def test_the_summary_comes_before_every_answer():
    report, _, _ = _probe(_taon(STORE, _row("901", 5)), "--window", "30")
    assert _summary(report) and report.index("RESUMO DA JANELA") < report.index("\n## ")


def test_an_empty_list_is_not_a_format_that_worked():
    report, _, asked = _probe(_taon(STORE), "--window", "30")
    assert len(_dated(asked)) == 3 and "VALEU" not in _summary(report)
    assert "aceito, com a lista vazia" in _summary(report) and "não prova" in _summary(report)


def test_the_probe_stops_when_the_provider_asks_to_wait():
    report, _, asked = _probe(_taon(None, otherwise=_Response(429, {"success": False})), "--window", "30")
    assert len(_dated(asked)) == 1 and "pediu para esperar" in _summary(report)


def test_an_unexpected_error_does_not_hide_what_was_read(capsys):
    with patch.object(courier_machine, "listed_rows", side_effect=RuntimeError("quebrou")), pytest.raises(RuntimeError):
        with override_settings(SHOPMAN_MACHINE=MACHINE), patch("requests.request", return_value=_ok(response=[])):
            call_command("courier_machine_probe", "--window", "30", "--pickup=-23.31,-51.16;Rua A 1;Centro;Londrina;PR")
    said = capsys.readouterr().out
    assert "RESUMO DA JANELA: a sonda parou no meio" in said and "listagem por data" in said
