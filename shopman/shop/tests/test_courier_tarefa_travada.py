""""Chamar de novo" com a tarefa travada cria outra, e nunca duas chamadas para o mesmo toque.

A TaOn de mentira conta as chamadas pagas (``abrirSolicitacao``): é o que ela cobraria.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from django.test import override_settings
from django.utils import timezone
from shopman.orderman.exceptions import DirectiveTerminalError
from shopman.orderman.models import Directive

from shopman.backstage.models import OperatorAlert
from shopman.shop.handlers.courier_dispatch import CourierDispatchHandler
from shopman.shop.services import courier
from shopman.shop.tests.test_courier_service import _delivery_order, shop  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]

MACHINE = {"base_url": "https://taon.test/api/integracao", "username": "u", "password": "p", "api_key": "k", "timeout": 15}
STUCK = [("started", "queued"), ("started", "running"), ("started", "failed"),
         ("unknown", "queued"), ("unknown", "running"), ("unknown", "failed")]


class _Response:
    headers: dict = {}

    def __init__(self, status_code, payload):
        self.status_code, self._payload, self.text = status_code, payload, str(payload)

    def json(self):
        return self._payload


class _TaOn:
    """Abre uma corrida por chamada paga; ``during`` roda com a primeira ainda no ar, ``answers`` troca a resposta."""

    def __init__(self, during=None, answers=()):
        self.posts, self.during, self.answers = 0, during, list(answers)

    def __call__(self, method, url, **kwargs):
        if not url.endswith("/abrirSolicitacao"):
            other = {"id": "800", "status_solicitacao": "F",
                     "data_hora_solicitacao": f"{timezone.localtime():%Y-%m-%d %H:%M:%S}", "paradas": [{"numero_pedido": "OUTRO"}]}
            return _Response(200, {"success": True, "response": [other]})  # a lista da TaOn, sem a corrida deste pedido
        self.posts += 1
        opened = _Response(200, {"success": True, "response": {"id_mch": str(900 + self.posts)}})
        if self.during and self.posts == 1:
            self.during()
        return self.answers.pop(0) if self.answers else opened


@pytest.fixture(autouse=True)
def _settings():
    with override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE,
                           SHOPMAN_COURIER_ADAPTER="shopman.shop.adapters.courier_machine"):
        yield


@pytest.fixture
def order(shop):  # noqa: F811
    return _delivery_order(ref="WEB-261226-M02")


def _run(task, taon):
    """O worker pega a tarefa e roda, como a fila faz; a tarefa encerrada ele não pega."""
    claimed = Directive.objects.filter(pk=task.pk, status="queued").update(status="running", started_at=timezone.now())
    if claimed:
        _handle(task, taon)


def _handle(task, taon):
    with patch("shopman.shop.adapters.courier_machine.requests.request", side_effect=taon):
        try:
            CourierDispatchHandler().handle(message=task, ctx={})
        except DirectiveTerminalError:
            Directive.objects.filter(pk=task.pk, status="running").update(status="failed")
    Directive.objects.filter(pk=task.pk, status="running").update(status="done")


def _leave(task, state, status, *, ago=300, **receipt):
    """A tarefa ficou assim: o worker morreu ``ago`` segundos depois de marcar o recibo."""
    started = (timezone.now() - timedelta(seconds=ago)).isoformat()
    task.refresh_from_db()
    attempt = {"state": state, "started_at": started, **receipt}
    Directive.objects.filter(pk=task.pk).update(status=status, payload={**task.payload, "dispatch_attempt": attempt})


def _tap(order):
    """Um toque: ``(a tarefa que ele devolveu, "")`` ou ``(None, o que a tela diz)``."""
    order.refresh_from_db()
    try:
        return courier.release_unresolved_dispatch(order, actor="caixa"), ""
    except ValueError as exc:
        return None, str(exc)


def _ride(order):
    order.refresh_from_db()
    return courier.get_block(order).get("ride_ref")


def _state(task):
    task.refresh_from_db()
    return task.payload["dispatch_attempt"]["state"]


@pytest.mark.parametrize(("state", "status"), STUCK)
def test_the_tap_ends_the_stuck_task_and_queues_another(order, state, status):
    task, taon = courier.request_dispatch(order, actor="caixa"), _TaOn()
    _leave(task, state, status)
    called, _ = _tap(order)
    assert called is not None and called.pk != task.pk, "o toque devolveu a própria tarefa travada"
    second, said = _tap(order)
    assert second is None and "Não há chamada sem resposta" in said
    assert _state(task) == "released" and task.status in ("done", "failed")
    _handle(task, taon)  # o worker da tarefa velha volta: não chama
    assert taon.posts == 0
    _run(called, taon)
    assert (taon.posts, _ride(order)) == (1, "901")


def test_a_receipt_without_the_start_time_does_not_hold_the_person(order):
    """O caso exato do revisor: tarefa na fila, recibo ``started`` sem hora."""
    task = courier.request_dispatch(order, actor="caixa")
    Directive.objects.filter(pk=task.pk).update(
        status="queued", payload={**task.payload, "dispatch_attempt": {"state": "started"}})
    called, _ = _tap(order)
    assert called is not None and called.pk != task.pk


def test_the_group_ride_is_called_again_whole(order):
    other = _delivery_order(ref="WEB-261226-N24")
    task = courier.request_group_dispatch([order, other], actor="caixa")
    _leave(task, "started", "queued")
    called, said = _tap(other)
    assert called is not None, said
    assert called.pk != task.pk and called.payload["order_refs"] == [order.ref, other.ref]
    taon = _TaOn()
    _run(called, taon)
    assert (taon.posts, _ride(order), _ride(other)) == (1, "901", "901")


def test_two_screens_that_read_the_same_stuck_call_open_one(order):
    """O segundo toque leu a tarefa antes de o primeiro gravar: depois da trava, ele vê que já foi liberada."""
    task = courier.request_dispatch(order, actor="caixa")
    _leave(task, "unknown", "failed")
    called, _ = _tap(order)
    with patch.object(courier, "unresolved_dispatch", side_effect=[task, None, None]):
        second, said = _tap(order)
    assert called is not None and second is None and "Não há chamada sem resposta" in said


# ── O worker está vivo ──────────────────────────────────────────────


def test_tap_before_the_call_changes_nothing(order):
    task = courier.request_dispatch(order, actor="caixa")
    Directive.objects.filter(pk=task.pk).update(status="running")
    assert _tap(order)[0] is None
    taon = _TaOn()
    _handle(task, taon)
    assert (taon.posts, _ride(order)) == (1, "901")


def test_tap_during_the_call_says_how_long_to_wait(order):
    said = []
    taon = _TaOn(during=lambda: said.append(_tap(order)))
    task = courier.request_dispatch(order, actor="caixa")
    _run(task, taon)
    called, message = said[0]
    assert called is None and "ainda pode estar em andamento. Espere 60 segundos" in message
    assert (taon.posts, _ride(order), Directive.objects.filter(topic=task.topic).count()) == (1, "901", 1)


@pytest.mark.parametrize(("state", "status"), [("started", "running"), ("unknown", "failed")])
@pytest.mark.parametrize(("ago", "waits"), [(0, True), (55, True), (61, False)])
def test_the_wait_ends_when_the_ride_can_no_longer_open(order, state, status, ago, waits):
    """Sem resposta, a central ainda pode estar abrindo a corrida: vale o mesmo prazo."""
    task = courier.request_dispatch(order, actor="caixa")
    _leave(task, state, status, ago=ago)
    called, said = _tap(order)
    assert (called is None and "Espere" in said) is waits


def test_a_longer_network_timeout_makes_the_wait_longer(order):
    assert hasattr(courier, "call_in_flight_seconds")
    receipt = {"state": "started", "started_at": timezone.now().isoformat()}
    with override_settings(SHOPMAN_MACHINE={**MACHINE, "timeout": 40}):
        assert courier.call_in_flight_seconds(receipt) == 110


def test_tap_after_the_call_links_the_ride_that_opened(order):
    task, taon = courier.request_dispatch(order, actor="caixa"), _TaOn()
    with patch.object(CourierDispatchHandler, "_adopt"):  # o worker morreu antes de gravar a corrida no pedido
        _run(task, taon)
    Directive.objects.filter(pk=task.pk).update(status="running", started_at=timezone.now() - timedelta(minutes=5))
    called, _ = _tap(order)
    assert called is not None and called.pk == task.pk and _state(task) == "accepted"
    second, said = _tap(order)
    assert second is None and "já aceitou a corrida" in said
    Directive.objects.filter(pk=task.pk).update(status="running", started_at=timezone.now())
    third, said = _tap(order)
    assert third is None and "já aceitou a corrida" in said, "o toque com o worker gravando a corrida não foi recusado"
    Directive.objects.filter(pk=task.pk).update(status="queued")
    _run(called, taon)
    assert (taon.posts, _ride(order)) == (1, "901")


# ── A cerca: a tentativa que perdeu a vez não chama ─────────────────


def _pausing(action):
    """Pausa o worker entre marcar o recibo e chamar a TaOn, e roda ``action`` nesse meio."""
    build, done = CourierDispatchHandler._set_attempt, []

    def pause(message, state, **values):
        result = build(message, state, **values)
        if state == "started" and not done:
            done.append(True)
            action()
        return result

    return patch.object(CourierDispatchHandler, "_set_attempt", staticmethod(pause))


def _age(task, seconds):
    task.refresh_from_db()
    receipt = task.payload["dispatch_attempt"]
    receipt["started_at"] = (datetime.fromisoformat(receipt["started_at"]) - timedelta(seconds=seconds)).isoformat()
    Directive.objects.filter(pk=task.pk).update(payload=task.payload)


def test_a_worker_paused_past_its_time_does_not_call_after_the_release(order):
    task, taon, taps = courier.request_dispatch(order, actor="caixa"), _TaOn(), []
    with _pausing(lambda: (_age(task, 120), taps.append(_tap(order)[0]))):
        _run(task, taon)
    assert taon.posts == 0, "a tentativa liberada chamou a TaOn"
    assert taps[0] is not None and taps[0].pk != task.pk and _state(task) == "released"
    _run(taps[0], taon)
    assert (taon.posts, _ride(order)) == (1, "901")


def test_a_worker_paused_past_its_time_goes_back_to_the_queue_without_calling(order):
    task, taon = courier.request_dispatch(order, actor="caixa"), _TaOn()
    real, clock = timezone.now, []
    with patch("shopman.shop.handlers.courier_dispatch.timezone.now", side_effect=lambda: real() + timedelta(
            seconds=30 if clock else 0)), _pausing(lambda: clock.append(True)):
        _run(task, taon)
    assert taon.posts == 0, "a chamada saiu depois do prazo"
    assert (_state(task), task.status) == ("deferred", "queued")
    _run(task, taon)
    assert (taon.posts, _ride(order)) == (1, "901")


@pytest.mark.parametrize("answer", [
    _Response(502, {"success": False, "errors": []}), _Response(400, {"success": False, "errors": [{"code": 1, "message": "não"}]}),
    _Response(429, {"success": False}),
])
def test_a_late_answer_without_a_ride_does_not_disturb_the_new_call(order, answer):
    """A resposta chegou depois da liberação: a tentativa velha não trava a nova nem avisa falha."""
    task, taps = courier.request_dispatch(order, actor="caixa"), []
    taon = _TaOn(during=lambda: (_age(task, 120), taps.append(_tap(order)[0])), answers=[answer])
    _run(task, taon)
    assert taps[0] is not None and taps[0].pk != task.pk and _state(task) == "released" and task.status == "done"
    order.refresh_from_db()
    assert not courier.get_block(order).get("error")
    _run(taps[0], taon)
    assert (taon.posts, _ride(order)) == (2, "902")  # a primeira não abriu corrida, e a pessoa pediu a segunda


def test_a_late_answer_with_a_ride_is_kept_and_the_new_call_does_not_go_out(order):
    task, taps = courier.request_dispatch(order, actor="caixa"), []
    taon = _TaOn(during=lambda: (_age(task, 120), taps.append(_tap(order)[0])))
    _run(task, taon)
    assert taps[0] is not None and taps[0].pk != task.pk and _ride(order) == "901"
    _run(taps[0], taon)
    assert taon.posts == 1


def test_two_open_rides_are_told_to_a_person_and_neither_is_lost(order):
    """O aceite da primeira só chegou depois de a segunda abrir: a tela não pode calar a que sobrou."""
    task, taps, taon = courier.request_dispatch(order, actor="caixa"), [], _TaOn()

    def during():
        _age(task, 120)
        taps.append(_tap(order)[0])
        assert taps[0] is not None and taps[0].pk != task.pk
        _run(taps[0], taon)

    taon.during = during
    _run(task, taon)
    assert (taon.posts, _ride(order)) == (2, "902")
    assert [attempt["ride_ref"] for attempt in courier.get_block(order).get("attempts") or []] == ["901"]
    said = " ".join(OperatorAlert.objects.filter(severity="critical").values_list("message", flat=True))
    assert "duas corridas abertas" in said and "Cancele a 901 no painel da TaOn" in said
    assert courier.unresolved_dispatch(order) is None
