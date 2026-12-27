"""A chamada em dúvida se confere sozinha, e "Chamar de novo" nunca abre duas corridas (DEV-2026-1716).

A TaOn de mentira guarda as corridas que abriu: o que se conta é o que ela cobraria.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
import requests
from django.test import override_settings
from django.utils import timezone
from shopman.orderman.exceptions import DirectiveTerminalError
from shopman.orderman.models import Directive

from shopman.backstage.models import OperatorAlert
from shopman.backstage.projections.order_queue import build_operator_order
from shopman.shop.adapters import courier_machine
from shopman.shop.handlers.courier_dispatch import CourierDispatchHandler
from shopman.shop.services import courier
from shopman.shop.tests.test_courier_resposta_da_taon import MACHINE, _ok, _refused, _Response
from shopman.shop.tests.test_courier_service import _delivery_order, shop  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]

REF = "WEB-261226-M02"
CODE_24 = _refused("Formato da entrada incorreto.", code=24)
LOST = {"vazia": _ok(response={}), "sem JSON": _Response(200, text="<html>"), "502": _Response(502, text="bad gateway"),
        "queda": requests.ConnectionError("caiu")}


def _row(ride, *refs, status="D"):
    return {"id": ride, "status_solicitacao": status,
            "data_hora_solicitacao": f"{timezone.localtime():%Y-%m-%d %H:%M:%S}", "paradas": [{"numero_pedido": ref} for ref in refs]}


class _TaOn:
    """``opens``: a primeira chamada abriu a corrida, embora a resposta se perca. ``listing``: ``None`` lista a verdade."""

    def __init__(self, first=None, *, opens=False, listing=None):
        self.first, self.opens, self.listing, self.rides, self.posts = first, opens, listing, [], 0

    def __call__(self, method, url, **kwargs):
        path = url.rsplit("/", 1)[-1]
        if path == "abrirSolicitacao":
            self.posts += 1
            lost = self.posts == 1 and self.first is not None
            if not lost or self.opens:
                self.rides.append(str(900 + self.posts))
            answer = self.first if lost else _ok(response={"id_mch": self.rides[-1]})
        elif path == "solicitacao":
            truth = [_row("800", "OUTRO", status="F"), *(_row(ride, REF) for ride in self.rides)]
            answer = _ok(response=truth) if self.listing is None else self.listing
        else:
            answer = _ok(response={})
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


def _wait(task):
    """O tempo que a tarefa espera na fila passa: a hora da chamada fica para trás o mesmo tanto."""
    receipt = task.payload.get("dispatch_attempt") or {}
    waited = (task.available_at or timezone.now()) - timezone.now()
    if receipt.get("started_at") and waited > timedelta(0):
        receipt["started_at"] = (datetime.fromisoformat(receipt["started_at"]) - waited).isoformat()
        Directive.objects.filter(pk=task.pk).update(payload=task.payload)


def _run(task, taon, times=1):
    """Roda a tarefa como a fila faria, até ``times`` vezes, enquanto ela estiver na fila."""
    with patch("shopman.shop.adapters.courier_machine.requests.request", side_effect=taon):
        for _ in range(times):
            task.refresh_from_db()
            if task.status != "queued":
                break
            _wait(task)
            try:
                CourierDispatchHandler().handle(message=task, ctx={})
            except DirectiveTerminalError:
                Directive.objects.filter(pk=task.pk).update(status="failed")
    task.refresh_from_db()
    return task, task.payload.get("dispatch_attempt") or {}


def _call(order, taon, times=1):
    return _run(courier.request_dispatch(order, actor="caixa"), taon, times)


def _tap(order):
    """Um toque em "Chamar de novo"; a recusa da tela é resposta válida, e não abre nada."""
    order.refresh_from_db()
    try:
        return courier.release_unresolved_dispatch(order, actor="caixa")
    except ValueError:
        return None


def _confirmation(order):
    """O que a tela pergunta antes do "Chamar de novo"."""
    order.refresh_from_db()
    again = next(action for action in build_operator_order(order).actions if action.ref == "courier-dispatch-again")
    return again.confirmation["description"]


def _alert():
    return OperatorAlert.objects.filter(type="courier_dispatch_failed").order_by("-pk").first().message


@pytest.mark.parametrize(("reason", "todo"), [
    ("Saldo de créditos insuficiente na carteira.", "Recarregue no painel"),
    ("Limite de despachos simultâneos atingido.", "só aceita um pedido de entregador por vez"),
    ("Limite de solicitações simultâneas atingido.", "só aceita um pedido de entregador por vez"),
    ("ID Externo já utilizado.", "Veja essa corrida no painel"),
    ("Categoria indisponível.", "Resolva com ela"),
])
def test_refusal_says_why_and_what_to_do_and_frees_the_call(order, reason, todo):
    _call(order, _TaOn(_ok(response={"erros": [reason]})))
    order.refresh_from_db()
    shown = courier.get_block(order)["error"]["message"]
    assert todo in shown and reason.rstrip(".") in shown and shown in _alert() and "\u2014" not in shown
    assert courier.unresolved_dispatch(order) is None


@pytest.mark.parametrize("lost", LOST)
def test_unknown_answer_is_checked_before_anyone_is_told(order, lost):
    task, receipt = _call(order, _TaOn(LOST[lost]))
    assert (receipt["state"], task.status, task.available_at > timezone.now()) == ("checking", "queued", True)
    assert not OperatorAlert.objects.filter(type="courier_dispatch_failed").exists()
    assert _tap(order) is None and courier.ride_health(order)["checking"]


@pytest.mark.parametrize("lost", LOST)
def test_ride_found_in_the_listing_is_linked_and_not_opened_again(order, lost):
    taon = _TaOn(LOST[lost], opens=True)
    _call(order, taon, times=2)
    order.refresh_from_db()
    assert (taon.rides, courier.get_block(order).get("ride_ref")) == (["901"], "901")


@pytest.mark.parametrize("listing", [
    _ok(response=[_row("900", "OUTRO"), _row("899", "", status="F")]),
    _ok(response=[_row("898", REF, status="C")]),  # a corrida que acabou sem levar o pedido
])
def test_ride_absent_from_the_whole_listing_frees_a_new_call(order, listing):
    _, receipt = _call(order, _TaOn(_ok(response={}), listing=listing), times=3)
    assert receipt["state"] == "not_applied" and "não confirmou" in _alert() and "Chame de novo" in _alert()


@pytest.mark.parametrize("listing", [
    CODE_24,
    _ok(response=[]),  # vazia: um filtro mal lido também a devolve
    _ok(),
    _ok(response={}),
    _ok(erros=["Usuário sem permissão."]),
    _ok(response=[], mensagens=["Serviço indisponível."]),
    _Response(502, text="bad gateway"),
    _Response(200, text="<html>"),
    _Response(429, {"success": False}),
    _ok(response=[_row("900", "")]),  # corrida aberta sem o número do pedido
    _ok(response=[_row(None, REF)]),  # a corrida deste pedido, sem o id dela
    _ok(response=[_row(str(n), "OUTRO") for n in range(100)]),  # lista cortada no teto
    _ok(response=[_row("901", REF), _row("902", REF)]),
])
def test_doubtful_listing_asks_a_person_and_does_not_offer_another_call(order, listing):
    _, receipt = _call(order, _TaOn(_ok(response={}), listing=listing), times=4)
    assert receipt["state"] == "unknown" and courier.ride_health(order).get("checking") is False
    assert "Não sabemos se a corrida abriu" in _alert() and "de novo" not in _alert()


def test_absence_from_the_listing_proves_nothing_while_the_ride_can_still_open(order):
    """A TaOn demora a abrir: a primeira leitura não acha a corrida, e a seguinte acha."""
    taon = _TaOn(_ok(response={}))
    task, receipt = _call(order, taon, times=2)
    assert receipt["state"] == "checking" and _tap(order) is None
    taon.rides.append("901")
    _run(task, taon)
    order.refresh_from_db()
    assert (taon.posts, courier.get_block(order).get("ride_ref")) == (1, "901")


def test_an_unanswered_call_that_may_still_open_shows_as_checking(order):
    task, _ = _call(order, _TaOn(_ok(response={})))
    task.payload["dispatch_attempt"].update(state="unknown", started_at=timezone.now().isoformat())
    Directive.objects.filter(pk=task.pk).update(payload=task.payload, status="failed")
    order.refresh_from_db()
    assert courier.ride_health(order).get("checking") is True
    assert not next(action for action in build_operator_order(order).actions if action.ref == "courier-dispatch-again").enabled


def test_a_listed_ride_without_an_id_stops_the_call_even_after_a_person_confirmed(order):
    taon = _TaOn(_ok(response={}), opens=True, listing=_ok(response=[_row(None, REF)]))
    _call(order, taon, times=4)
    called = _tap(order)
    assert called is not None
    assert _run(called, taon)[1]["state"] == "unknown" and taon.rides == ["901"]


@pytest.mark.parametrize("lost", LOST)
@pytest.mark.parametrize("opens", [True, False])
@pytest.mark.parametrize("listing", [None, CODE_24])
@pytest.mark.parametrize(("state", "status"), [
    ("checking", "queued"), ("checking", "running"), ("started", "running"), ("started", "failed"), ("unknown", "failed"),
])
def test_two_taps_never_open_two_rides(order, lost, opens, listing, state, status):
    """A tarefa parou em cada ponto possível, e a pessoa toca duas vezes, antes e depois de a fila andar."""
    taon = _TaOn(LOST[lost], opens=opens, listing=listing)
    task, _ = _call(order, taon)
    before = timezone.now() - timedelta(minutes=5)
    task.payload["dispatch_attempt"].update(state=state, started_at=before.isoformat())
    Directive.objects.filter(pk=task.pk).update(payload=task.payload, status=status, updated_at=before)
    asked = _confirmation(order)
    first, second = _tap(order), _tap(order)
    assert first is not None and first.pk != task.pk and second is None
    _run(first, taon, times=3)
    third = _tap(order) if listing is None else None
    # Com a lista ilegível, vale a palavra de quem conferiu no painel. Se ela errou, são duas
    # corridas, e a confirmação que ela aceitou disse isso.
    mistaken = opens and listing is not None and state == "unknown"
    assert third is None and len(taon.rides) == (2 if mistaken else 1 if taon.rides else 0)
    assert "uma segunda corrida, e a TaOn pode cobrar as duas" in asked
    assert _run(task, taon)[1]["state"] == "released"  # o worker que volta não chama a TaOn
    order.refresh_from_db()
    if listing is None:
        assert [courier.get_block(order).get("ride_ref")] == taon.rides


def test_the_group_ride_is_looked_up_with_every_stop_before_another_opens(order):
    other = _delivery_order(ref="WEB-261226-N24")
    task = courier.request_group_dispatch([order, other], actor="caixa")
    taon = _TaOn(_ok(response={}), opens=True, listing=_ok(response=[_row("901", REF, other.ref)]))
    _run(task, taon)
    before = timezone.now() - timedelta(minutes=5)
    task.payload["dispatch_attempt"]["started_at"] = before.isoformat()
    Directive.objects.filter(pk=task.pk).update(payload=task.payload, status="running", updated_at=before)
    called = _tap(order)
    assert called is not None
    _run(called, taon)
    for member in (order, other):
        member.refresh_from_db()
        assert courier.get_block(member).get("ride_ref") == "901"
    assert taon.rides == ["901"]


def test_a_call_with_the_task_still_queued_gets_a_new_task(order):
    """O achado das duas revisões: o worker morre com o recibo em ``started`` e a fila devolve a tarefa."""
    task = courier.request_dispatch(order, actor="caixa")
    task.payload["dispatch_attempt"] = {
        "state": "started", "started_at": (timezone.now() - timedelta(minutes=5)).isoformat()}
    Directive.objects.filter(pk=task.pk).update(payload=task.payload, status="queued")
    called = _tap(order)
    assert called is not None and called.pk != task.pk


def test_the_tap_during_the_call_is_refused(order):
    task, _ = _call(order, _TaOn(_ok(response={})))
    task.payload["dispatch_attempt"]["state"] = "started"
    Directive.objects.filter(pk=task.pk).update(payload=task.payload, status="running", updated_at=timezone.now())
    assert _tap(order) is None and courier.ride_health(order).get("checking") is True


def test_an_accepted_ride_is_linked_by_the_tap_and_not_opened_again(order):
    taon = _TaOn(_ok(response={}), opens=True)
    task, _ = _call(order, taon)
    task.payload["dispatch_attempt"].update(state="accepted", courier_ref="901")
    Directive.objects.filter(pk=task.pk).update(payload=task.payload, status="failed")
    assert _tap(order).pk == task.pk
    _run(task, taon)
    order.refresh_from_db()
    assert (taon.rides, courier.get_block(order).get("ride_ref")) == (["901"], "901")


def test_the_lookup_reads_the_window_and_falls_back_to_the_plain_list():
    asked = []

    def taon(method, url, *, params, **kwargs):
        asked.append(params)
        return CODE_24 if len(asked) == 1 else _ok(response=[_row("900", REF)])

    assert hasattr(courier_machine, "find_rides")
    with patch("shopman.shop.adapters.courier_machine.requests.request", side_effect=taon):
        assert courier_machine.find_rides([REF], since=timezone.now(), exclude={"900"}) == ([], True)
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", asked[0]["data_hora_solicitacao_max"]) and asked[1] == {"limite": 100}
