"""A sonda da TaOn lê a resposta como o adaptador lê: recusa nunca sai no laudo como fato."""

from __future__ import annotations

from datetime import timedelta
from io import StringIO
from unittest.mock import patch

import pytest
import requests
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings
from django.utils import timezone

from shopman.shop.tests.test_courier_resposta_da_taon import ANSWERS, CREDENTIALS, MACHINE, _ok, _refused, _Response

NOT_LISTED = "Não consegui listar"
LEAK = " | ".join((*CREDENTIALS, "li@exemplo.com", "(43) 99999-0000")) + " | sem saldo"
WRITES = {"impulsionar": ("--boost", "3"), "agrupar": ("--attach", "901"), "paradas": ("--remove-stop", "7"),
          "cancelar": ("--cancel", "10")}
#: O sucesso que a documentação dá para cada escrita.
DONE = {"impulsionar": _ok(data={"id_mch": 900, "valor": 3.0}),
        "agrupar": _ok(message="Solicitações agrupadas com sucesso!", __links={"self": {"metodo": "post"}}),
        "paradas": _ok(data={"status": "OK", "estimativa": {"estimativa_km": 5.4}}),
        "cancelar": _ok(response={"status": "success", "mensagem": "Entrega cancelada com sucesso"})}


def _row(ride, minutes_ago, field="data_hora_solicitacao"):
    """A linha da listagem v1: a hora da loja, sem fuso; ou a ``_utc``, com fuso."""
    opened = timezone.now() - timedelta(minutes=minutes_ago)
    shown = (opened.strftime("%Y-%m-%dT%H:%M:%SZ") if field.endswith("_utc")
             else timezone.localtime(opened).strftime("%Y-%m-%d %H:%M:%S"))
    return {"id": ride, "status_solicitacao": "D", field: shown, "paradas": [{"numero_pedido": "A47"}]}


def _probe(answer, *args):
    """Roda a sonda com a TaOn respondendo ``answer`` (ou o que a função dela devolver); devolve laudo, erro e chamadas."""
    asked, out, error = [], StringIO(), ""

    def ask(method, url, **kwargs):
        asked.append((method, url.rsplit("/", 1)[-1], kwargs.get("params") or {}))
        found = answer(method, url, kwargs.get("params") or {}) if callable(answer) else answer
        if isinstance(found, Exception):
            raise found
        return found

    with override_settings(SHOPMAN_MACHINE=MACHINE), patch("requests.request", side_effect=ask):
        try:
            call_command("courier_machine_probe", "--pickup=-23.31,-51.16;Rua A 1;Centro;Londrina;PR", *args, stdout=out)
        except CommandError as exc:
            error = str(exc)
    return out.getvalue(), error, asked


@pytest.mark.parametrize("name", [*ANSWERS, "sem resposta"])
def test_the_window_only_counts_rides_when_the_list_came(name):
    answer, outcome = ANSWERS.get(name) or (requests.ConnectionError("caiu"), "")
    report, _, _ = _probe(answer, "--window", "30")
    listed = name in ("200 vazio em lista", "200 só success")  # a lista veio, e veio vazia
    assert (("0 corridas na janela" in report), (NOT_LISTED in report)) == (listed, not listed)
    assert "1 corridas" not in report
    assert ("a api-key VALE na v2" in report) is (outcome == "empty")


def _refuses_dates(*rows):
    """A TaOn que recusa o filtro de data e lista tudo sem ele."""
    def taon(method, url, params):
        if not url.endswith("/solicitacao"):
            return _ok(response=[])
        return _refused("Formato da entrada incorreto.", code=24) if len(params) > 1 else _ok(response=list(rows))

    return taon


@pytest.mark.parametrize("field", ["data_hora_solicitacao", "data_hora_solicitacao_utc"])
def test_the_date_filter_has_a_timezone_and_the_plain_list_covers_its_refusal(field):
    taon = _refuses_dates(_row("901", 5, field), _row("800", 300, field))
    report, _, asked = _probe(taon, "--window", "30")
    listings = [params for _, path, params in asked if path == "solicitacao"]
    assert len(listings) == 2, "a recusa do filtro de data não levou à lista sem data"
    dated, plain = listings
    assert dated.get("data_hora_solicitacao_min", "").endswith("-03:00") and dated.get("data_hora_solicitacao_max")
    assert plain == {"limite": 100}
    assert "1 corridas na janela" in report and "id=901" in report and "id=800" not in report


def test_a_ride_outside_the_window_is_not_counted_even_when_the_date_filter_was_accepted():
    rows = [_row("901", 5), _row("800", 300)]
    report, _, _ = _probe(lambda method, url, params: _ok(response=rows if url.endswith("/solicitacao") else []), "--window", "30")
    assert "1 corridas na janela" in report and "id=901" in report and "id=800" not in report


@pytest.mark.parametrize("unread", ["", None, "ontem", "2026-13-45 99:00:00"])
def test_a_ride_whose_time_cannot_be_read_is_shown(unread):
    report, _, _ = _probe(_refuses_dates({**_row("901", 5), "data_hora_solicitacao": unread}), "--window", "30")
    assert "1 corridas na janela" in report and "id=901" in report


def test_a_list_cut_at_the_limit_says_so():
    report, _, _ = _probe(_ok(response=[_row(str(n), 1) for n in range(100)]), "--window", "30")
    assert "100 corridas na janela" in report and "pode haver corrida fora dela" in report


@pytest.mark.parametrize("name", ANSWERS)
@pytest.mark.parametrize("write", WRITES)
def test_a_write_that_was_not_confirmed_ends_in_error(write, name):
    answer, outcome = ANSWERS[name]
    report, error, asked = _probe(answer, "--ride", "900", *WRITES[write], "--write", "--confirm", "900")
    assert [method for method, _, _ in asked] == ["DELETE" if write == "paradas" else "POST", "GET"]
    assert ("RECUSOU" if outcome == "refused" else "NÃO CONFIRMOU") in error
    assert "ESCRITA na corrida 900" in report


@pytest.mark.parametrize("write", WRITES)
def test_the_documented_success_of_each_write_is_accepted(write):
    _, error, _ = _probe(DONE[write], "--ride", "900", *WRITES[write], "--write", "--confirm", "900")
    assert error == ""


@pytest.mark.parametrize("answer", [
    _ok(response={"erros": [LEAK], "mensagens": LEAK}), _ok(response={"mensagem": LEAK, "id": LEAK, LEAK: 1}),
    _ok(response=[{"id": LEAK, "status_solicitacao": LEAK, "paradas": [{"numero_pedido": LEAK}]}]),
    _refused(LEAK), _refused(LEAK, status=500), _Response(403, {"message": LEAK}), _Response(502, text=LEAK),
    requests.ConnectionError(LEAK),
])
@pytest.mark.parametrize("args", [("--window", "30", "--ride", "900"),
                                  *[("--ride", "900", *flag, "--write", "--confirm", "900") for flag in WRITES.values()]])
def test_the_report_never_shows_a_credential(answer, args, tmp_path):
    out = tmp_path / "laudo.txt"
    report, error, _ = _probe(answer, *args, "--out", str(out))
    assert not [secret for secret in CREDENTIALS if secret in report + error + out.read_text(encoding="utf-8")]


def test_what_the_provider_says_is_readable_and_clean():
    report, _, _ = _probe(_ok(response={"erros": [LEAK]}), "--window", "30")
    assert "sem saldo" in report and "li@exemplo.com" not in report and "99999-0000" not in report
