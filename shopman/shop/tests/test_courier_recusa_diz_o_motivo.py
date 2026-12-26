"""A chamada que não abriu a corrida diz por quê, e a que ficou em dúvida se confere sozinha (DEV-2026-1714).

Os formatos são os da documentação pública da TaOn (``POST /entregas``, v2); na v1,
que usamos, eles são inferência: a primeira recusa real grava o corpo que prova.
"""

from __future__ import annotations

from datetime import timedelta
from io import StringIO
from unittest.mock import patch

import pytest
import requests
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone
from shopman.orderman.exceptions import DirectiveTerminalError
from shopman.orderman.models import Directive

from shopman.backstage.models import OperatorAlert
from shopman.shop.adapters import courier_machine
from shopman.shop.handlers.courier_dispatch import CourierDispatchHandler
from shopman.shop.services import courier
from shopman.shop.tests.test_courier_service import _delivery_order, shop  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]

REF = "WEB-261226-M02"
MACHINE = {"base_url": "https://taon.test/api/integracao", "username": "u", "password": "senha-secreta", "api_key": "chave-secreta"}
LIMITE = "Limite de despachos simultâneos atingido."
CLIENTE = ("Ana Lima", "5543999990000", "Rua das Flores", "Portão azul", "senha-secreta", "chave-secreta")


class _Response:
    headers: dict = {}

    def __init__(self, status_code, payload=None, text=""):
        self.status_code, self._payload, self.text = status_code, payload, text or str(payload)

    def json(self):
        if self._payload is None:
            raise ValueError("sem JSON")
        return self._payload


def _ok(**content):
    return _Response(200, {"success": True, **content})


def _refused(code, message):
    return _Response(400, {"success": False, "errors": [{"code": code, "message": message}]})


CODE_24 = _refused(24, "Formato da entrada incorreto.")


class _TaOn:
    """Uma TaOn de mentira: a resposta da abertura, a de cada listagem, e o que foi pedido."""

    def __init__(self, opening, *listings):
        self.opening, self.listings, self.calls = opening, list(listings), []

    def __call__(self, method, url, **kwargs):
        path = url.rsplit("/", 1)[-1]
        self.calls.append((path, kwargs.get("params")))
        answer = self.listings.pop(0) if path == "solicitacao" else {"abrirSolicitacao": self.opening}.get(path, _ok())
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture(autouse=True)
def _settings():
    with override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE,
                           SHOPMAN_COURIER_ADAPTER="shopman.shop.adapters.courier_machine"):
        yield


@pytest.fixture
def order(shop):  # noqa: F811
    return _delivery_order(ref=REF)


def _call(order, taon, *, checks=0):
    """Chama o entregador e roda a tarefa, mais as conferências que a fila faria."""
    task = courier.request_dispatch(order, actor="caixa")
    with patch("shopman.shop.adapters.courier_machine.requests.request", side_effect=taon):
        for _ in range(1 + checks):
            try:
                CourierDispatchHandler().handle(message=task, ctx={})
            except DirectiveTerminalError:
                break
    task.refresh_from_db()
    order.refresh_from_db()
    return task, task.payload["dispatch_attempt"]


def _alert():
    return OperatorAlert.objects.get(type="courier_dispatch_failed").message


def _row(ride, *refs, status="D"):
    return {"id": ride, "status_solicitacao": status, "paradas": [{"numero_pedido": ref} for ref in refs]}


@pytest.mark.parametrize(("opening", "todo"), [
    (_ok(response={"erros": ["Saldo de créditos insuficiente na carteira."]}), "Recarregue no painel"),
    (_ok(data={"erros": ["Saldo de créditos insuficiente na carteira."]}), "Recarregue no painel"),
    (_ok(erros=[LIMITE]), "só aceita um pedido de entregador por vez"),
    (_ok(response={"mensagens": LIMITE}), "só aceita um pedido de entregador por vez"),
    (_ok(response={"erros": [{"code": 0, "message": "Categoria indisponível."}]}), "Resolva com ela"),
    (_refused(8, "ID Externo já utilizado."), "Veja essa corrida no painel"),
])
def test_refusal_says_why_and_what_to_do_and_frees_the_call(order, opening, todo):
    _, receipt = _call(order, _TaOn(opening))
    assert todo in courier.get_block(order)["error"]["message"]
    assert todo in _alert() and "Não sabemos" not in _alert() and "\u2014" not in _alert()
    assert receipt["state"] == "not_applied" and courier.unresolved_dispatch(order) is None


def test_the_reason_keeps_the_provider_words_without_the_customer(order):
    _, receipt = _call(order, _TaOn(_ok(response={"erros": [
        "Entrega de Ana Lima, Rua das Flores, fone (43) 99999-0000, ana@exemplo.com: saldo insuficiente."]})))
    shown = " ".join([receipt.get("provider_response", ""), courier.get_block(order)["error"]["message"], _alert()])
    assert "saldo insuficiente" in shown
    assert not [secret for secret in (*CLIENTE, "99999-0000", "ana@exemplo.com") if secret in shown]


@pytest.mark.parametrize(("opening", "trace"), [
    (_ok(response={}), "HTTP 200"),
    (_ok(response=[]), "HTTP 200"),
    (_ok(response={"id_mch": ""}), "id_mch: ''"),
    (_ok(response={"id_mch_programada": 103, "mensagens": "Agendada."}), "id_mch_programada: 103"),
    (_Response(200, text="<html>Ana Lima</html>"), "não é JSON"),
    (_Response(502, text="bad gateway"), "HTTP 502"),
    (requests.ConnectionError("caiu"), ""),
])
def test_unknown_answer_is_kept_and_checked_before_anyone_is_told(order, opening, trace):
    task, receipt = _call(order, _TaOn(opening))
    assert (receipt["state"], task.status, task.available_at > timezone.now()) == ("checking", "queued", True)
    kept = receipt.get("provider_response", "")
    assert trace in kept and not [secret for secret in CLIENTE if secret in kept]
    assert not OperatorAlert.objects.filter(type="courier_dispatch_failed").exists()
    with pytest.raises(ValueError, match="conferindo"):
        courier.release_unresolved_dispatch(order, actor="caixa")


def test_ride_found_in_the_listing_is_linked_and_not_opened_again(order):
    taon = _TaOn(_ok(response={}), _ok(response=[_row("900", "OUTRO"), _row("901", REF)]))
    _call(order, taon, checks=1)
    assert courier.get_block(order).get("ride_ref") == "901"
    assert [path for path, _ in taon.calls if path == "abrirSolicitacao"] == ["abrirSolicitacao"]


@pytest.mark.parametrize("listings", [
    [_ok(response=[])],
    [_ok()],
    [_ok(response=[_row("900", "OUTRO"), _row("899", "", status="F")])],
    [CODE_24, _ok(response=[])],  # a janela de data recusada: vale a lista sem data
])
def test_ride_absent_from_the_whole_listing_frees_a_new_call(order, listings):
    _, receipt = _call(order, _TaOn(_ok(response={}), *listings), checks=1)
    assert receipt["state"] == "not_applied" and "não confirmou" in _alert() and "por vez" not in _alert()


@pytest.mark.parametrize("listing", [
    CODE_24,
    _ok(response={}),
    _ok(erros=["Usuário sem permissão."]),
    _ok(response=[_row("900", "")]),  # corrida aberta sem o número do pedido
    _ok(response=[_row(str(n), "OUTRO") for n in range(100)]),  # lista cortada no teto
    _ok(response=[_row("901", REF), _row("902", REF)]),
])
def test_doubtful_listing_asks_a_person_and_does_not_offer_another_call(order, listing):
    _, receipt = _call(order, _TaOn(_ok(response={}), *[listing] * 4), checks=2)
    assert receipt["state"] == "unknown" and courier.ride_health(order).get("checking") is False
    assert "Não sabemos se a corrida abriu" in _alert() and "de novo" not in _alert()


def test_a_stopped_queue_gives_the_decision_back_to_the_person(order):
    task, _ = _call(order, _TaOn(_ok(response={})))
    Directive.objects.filter(pk=task.pk).update(updated_at=timezone.now() - timedelta(minutes=5))
    assert courier.release_unresolved_dispatch(order, actor="caixa").pk != task.pk


@pytest.mark.parametrize("listing", [CODE_24, _Response(502, text="bad gateway")])
def test_probe_never_reports_a_refused_listing_as_zero_rides(listing):
    out, taon = StringIO(), _TaOn(None, listing)
    with patch("requests.request", side_effect=taon):
        call_command("courier_machine_probe", "--window", "30", stdout=out)
    assert "Não consegui listar" in out.getvalue() and "0 corridas" not in out.getvalue()
    window = dict(taon.calls)["solicitacao"]
    assert "T" in window["data_hora_solicitacao_min"] and window["data_hora_solicitacao_max"].endswith("-03:00")


def test_the_lookup_ignores_the_rides_the_order_already_knows():
    assert hasattr(courier_machine, "find_rides")
    taon = _TaOn(None, _ok(response=[_row("900", REF, status="N")]))
    with patch("shopman.shop.adapters.courier_machine.requests.request", side_effect=taon):
        assert courier_machine.find_rides([REF], since=timezone.now(), exclude={"900"}) == ([], True)
