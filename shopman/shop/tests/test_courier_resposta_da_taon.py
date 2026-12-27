"""Toda resposta da TaOn tem um significado só, seja qual for a pergunta (DEV-2026-1714).

O aceite é a matriz pergunta x resposta. Os formatos são os da documentação pública
da TaOn; ``erros`` e ``mensagens`` num HTTP 200 só a v2 descreve (``POST /entregas``),
e na v1, que usamos, são inferência: a primeira recusa real grava o corpo que prova.
"""

from __future__ import annotations

import json
import logging
from base64 import b64encode
from unittest.mock import patch

import pytest
import requests
from django.test import override_settings
from shopman.orderman.exceptions import DirectiveTerminalError

from shopman.backstage.models import OperatorAlert
from shopman.shop.adapters import courier_machine as taon
from shopman.shop.handlers.courier_cancel import CourierCancelHandler
from shopman.shop.handlers.courier_dispatch import MAX_RATE_LIMIT_DEFERRALS, CourierDispatchHandler
from shopman.shop.services import courier
from shopman.shop.tests.test_courier_service import _delivery_order, shop  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]

MACHINE = {"base_url": "https://taon.test/api/integracao", "username": "loja-usuario", "password": "se'nha/secreta",
           "api_key": "chave-secreta"}
CREDENTIALS = ("loja-usuario", "se'nha/secreta", "se%27nha%2Fsecreta", "chave-secreta",
               b64encode(b"loja-usuario:se'nha/secreta").decode())
CUSTOMER = ("Li", "Lima", "5543999990000", "(43) 99999-0000", "li@exemplo.com", "Rua das Flores", "Portão azul")
LEAK = "Falha: " + " | ".join((*CREDENTIALS, *CUSTOMER)) + " | saldo insuficiente"
SAID = "Usuário sem permissão."


class _Response:
    def __init__(self, status_code, payload=None, text=""):
        self.status_code, self._payload, self.text = status_code, payload, text or str(payload)
        self.headers = {"Retry-After": "30"} if status_code == 429 else {}

    def json(self):
        if self._payload is None:
            raise ValueError("sem JSON")
        return self._payload


def _ok(**content):
    return _Response(200, {"success": True, **content})


def _refused(message, *, code=1, status=400):
    return _Response(status, {"success": False, "errors": [{"code": code, "message": message}]})


ROW = {"id": "901", "status_solicitacao": "D", "paradas": [{"id": 1, "numero_pedido": "A47"}]}
CANCELLED = {"status": "success", "mensagem": "Entrega cancelada com sucesso"}

#: Toda pergunta que o adapter faz: (a chamada, a resposta que a documentação dá).
QUESTIONS = {
    "cotar": (lambda: taon.estimate(pickup={"lat": 1, "lng": 2}, dropoff={"lat": 3, "lng": 4}), {"estimativa_valor": 9.5}),
    "abrir": (lambda: taon.dispatch({"paradas": []}), {"id_mch": "901"}),
    "cancelar": (lambda: taon.cancel("901", reason_id=10), CANCELLED),
    "status": (lambda: taon.get_status("901"), {"status": "A"}),
    "detalhes": (lambda: taon.get_details("901"), {"request_id": 901, "short_code": "A"}),
    "listar": (lambda: taon.ride_stops("901"), [ROW]),
    "ler a corrida": (lambda: taon.read_ride("901"), {"short_code": "A", "status": "A"}),
    "posição": (lambda: taon.get_position("901"), {"lat_condutor": "-23.3", "lng_condutor": "-51.1"}),
    "rastreio": (lambda: taon.tracking_links("901"), {"link": "https://rastreio.test/r/abc"}),
    "webhooks": (lambda: taon.list_webhooks(), {"webhooks": [{"id": "5", "tipo": "status"}]}),
    "cadastrar webhook": (lambda: taon.register_webhook("https://x.test/h", kind="status"), {"mensagem": "Webhook criado"}),
}

#: Todo tipo de resposta: (o corpo, o que ela significa).
ANSWERS = {
    "200 com erros": (_ok(response={"erros": [SAID]}), "refused"),
    "200 com erros em data": (_ok(data={"erros": [SAID]}), "refused"),
    "200 com erros na raiz": (_ok(erros=[SAID]), "refused"),
    "200 com erros em objeto": (_ok(response={"erros": [{"code": 0, "message": SAID}]}), "refused"),
    "200 com erros e conteúdo": (_ok(response={"erros": [SAID], "status": "success", "paradas": [1]}), "refused"),
    "200 com success falso": (_refused(SAID, status=200), "refused"),
    "4xx em JSON": (_refused(SAID), "refused"),
    "4xx com message na raiz": (_Response(403, {"message": SAID}), "refused"),
    "4xx sem JSON": (_Response(404, text="<html>"), "refused"),
    "200 com mensagens": (_ok(response={"mensagens": SAID}), "notice"),
    "200 com mensagens na raiz": (_ok(response=[], mensagens=[SAID]), "notice"),
    "200 vazio": (_ok(response={}), "empty"),
    "200 vazio em lista": (_ok(response=[]), "empty"),
    "200 só success": (_ok(), "empty"),
    "200 sem JSON": (_Response(200, text="<html>Li</html>"), "unreadable"),
    "429 em JSON": (_refused(SAID, status=429), "limited"),
    "429 sem JSON": (_Response(429, text="slow down"), "limited"),
    "200 com texto solto": (_Response(200, "ok"), "unreadable"),
    "5xx em JSON": (_refused(SAID, status=500), "unreadable"),
    "5xx sem JSON": (_Response(502, text="bad gateway"), "unreadable"),
}


@pytest.fixture(autouse=True)
def _settings():
    from django.core.cache import cache

    cache.clear()
    with override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE, SHOPMAN_COURIER_ADAPTER="shopman.shop.adapters.courier_machine"):
        yield


@pytest.fixture
def order(shop):  # noqa: F811
    return _delivery_order(ref="WEB-261226-M02", customer={"name": "Li de Lima", "phone": "5543999990000"})


def _answering(answer, **by_path):
    """A TaOn responde ``answer`` a tudo, menos aos caminhos de ``by_path``."""
    def ask(method, url, **kwargs):
        found = by_path.get(url.rsplit("/", 1)[-1], answer)
        if isinstance(found, Exception):
            raise found
        return found

    return patch("shopman.shop.adapters.courier_machine.requests.request", side_effect=ask)


# ── A matriz ────────────────────────────────────────────────────────


@pytest.mark.parametrize("question", QUESTIONS)
def test_the_documented_answer_is_accepted(question):
    ask, good = QUESTIONS[question]
    with _answering(_ok(response=good)):
        assert ask()


@pytest.mark.parametrize("answer", ANSWERS)
@pytest.mark.parametrize("question", QUESTIONS)
def test_every_question_reads_every_answer_the_same_way(question, answer):
    (ask, _good), (response, outcome) = QUESTIONS[question], ANSWERS[answer]
    result, failure = None, None
    with _answering(response):
        try:
            result = ask()
        except Exception as exc:  # noqa: BLE001 - o que não for CourierError reprova logo abaixo
            failure = exc
    assert failure is None or isinstance(failure, taon.CourierError), f"a resposta quebrou a pergunta: {failure!r}"
    if outcome == "empty" and question not in ("abrir", "cancelar"):
        # Leitura sem conteúdo: nada a mostrar. O cadastro de webhook não tem o que confirmar.
        assert not result or question == "cadastrar webhook"
        return
    assert failure is not None, f"passou por aceita: {result!r}"
    # Abrir sem número e com ``mensagens`` é recusa documentada; nas outras perguntas é só aviso.
    known = outcome in ("refused", "limited") or (question, outcome) == ("abrir", "notice")
    if question == "ler a corrida":
        # Ela junta o que as três vias disseram num erro só; o limite para na primeira.
        assert (SAID if SAID in response.text and outcome != "limited" else "HTTP") in str(failure)
        return
    assert failure.outcome_unknown is not known
    assert isinstance(failure, taon.CourierRateLimited) is (outcome == "limited")
    assert getattr(failure, "answer", None) is not None and failure.answer.outcome == outcome
    if SAID in response.text:
        assert failure.answer.reasons == (SAID,) and SAID in failure.answer.trace


# ── Abrir ───────────────────────────────────────────────────────────


def _call(order, opening, times=1):
    """Chama o entregador e roda a tarefa; devolve ela, o recibo e o erro com que terminou."""
    task, error = courier.request_dispatch(order, actor="caixa"), ""
    for number in range(MAX_RATE_LIMIT_DEFERRALS + 1):
        task.refresh_from_db()
        if number >= times and task.payload["dispatch_attempt"]["state"] != "checking":
            break
        if task.payload.get("dispatch_attempt", {}).get("state") == "checking":  # espera na fila até a corrida não poder mais abrir
            task.payload["dispatch_attempt"]["started_at"] = "2026-12-26T16:00:00-03:00"
            task.save(update_fields=["payload"])
        with _answering(_ok(response={}), abrirSolicitacao=opening[min(number, times - 1)] if isinstance(opening, list) else opening):
            try:
                CourierDispatchHandler().handle(message=task, ctx={})
            except DirectiveTerminalError as exc:
                error = str(exc)
                break
    task.refresh_from_db()
    order.refresh_from_db()
    return task, task.payload["dispatch_attempt"], error


@pytest.mark.parametrize(("opening", "state", "kept"), [
    *[(response, {"refused": "not_applied", "notice": "not_applied", "limited": "deferred"}.get(outcome, "unknown"), "HTTP")
      for response, outcome in ANSWERS.values()],
    (_ok(response={"id_mch_programada": 103, "mensagens": "Agendada."}), "unknown", "id_mch_programada: 103"),
    (_ok(response={"id_mch": "", "motorista": "José"}), "unknown", "motorista: <str>"),
    (_ok(response={"id_mch": 901, "erros": ["Preço dinâmico."]}), "accepted", ""),  # tem número: a corrida existe
])
def test_the_receipt_keeps_the_answer_and_the_right_state(order, opening, state, kept):
    _, receipt, _ = _call(order, opening)
    assert (receipt["state"], kept in receipt.get("provider_response", "")) == (state, True)
    assert (courier.unresolved_dispatch(order) is not None) is (state == "unknown")


def test_an_accepted_receipt_does_not_carry_the_old_answer(order):
    task, receipt, _ = _call(order, [_refused(SAID, status=429), _ok(response={"id_mch": 901})], times=2)
    assert receipt["state"] == "accepted" and not receipt.get("provider_response")
    assert "HTTP 429" not in json.dumps(task.payload)


# ── Cancelar ────────────────────────────────────────────────────────


@pytest.mark.parametrize("listed", ["C", "D", "recusada"])
@pytest.mark.parametrize("answer", [
    _ok(response={"mensagens": ["Solicitação em análise."]}), _ok(response={"id_mch": 901, "mensagens": "Aguarde."}),
    _ok(response={"mensagem": "Não foi possível cancelar."}), _ok(response={**CANCELLED, "mensagens": ["Aguarde."]}), _ok(),
])
def test_an_ambiguous_cancel_only_counts_when_the_listing_shows_it(answer, listed):
    listing = _refused(SAID) if listed == "recusada" else _ok(response=[{**ROW, "status_solicitacao": listed}])
    result, failure = None, None
    with _answering(answer, solicitacao=listing):
        try:
            result = taon.cancel("901", reason_id=10)
        except taon.CourierError as exc:
            failure = exc
    assert result is (True if listed == "C" else None)
    assert listed == "C" or failure.outcome_unknown is True


@pytest.mark.parametrize(("answer", "listed", "state", "warned"), [
    (_ok(response={"erros": [SAID]}), "D", "refused", "não cancelou"),
    (_ok(response={"mensagens": [SAID]}), "D", "unknown", "Cancelamento sem resultado confirmado"),
    (_ok(response={"mensagens": [SAID]}), "C", "accepted", ""),
    (_ok(response=CANCELLED), "D", "accepted", ""),
])
def test_the_order_only_loses_the_ride_that_was_really_cancelled(order, answer, listed, state, warned):
    _call(order, _ok(response={"id_mch": 901}))
    task = courier.cancel_ride(order, actor="caixa")
    reading, after = _ok(response=[ROW]), _ok(response=[{**ROW, "status_solicitacao": listed}])
    asked = []

    def ask(method, url, **kwargs):
        asked.append(url.rsplit("/", 1)[-1])
        if asked[-1] == "cancelar":
            return answer
        return (after if "cancelar" in asked else reading) if asked[-1] == "solicitacao" else _refused(SAID, code=67)

    with patch("shopman.shop.adapters.courier_machine.requests.request", side_effect=ask):
        try:
            CourierCancelHandler().handle(message=task, ctx={})
        except DirectiveTerminalError:
            pass
    task.refresh_from_db()
    order.refresh_from_db()
    assert task.payload["cancel_attempt"]["state"] == state
    assert courier.has_active_ride(order) is (state != "accepted")
    alerts = " ".join(OperatorAlert.objects.filter(type="integration_failed").values_list("message", flat=True))
    assert warned in alerts and bool(alerts) is bool(warned)


@pytest.mark.parametrize("where", ["errors", "response.errors", "response.erros", "data.erros", "erros"])
def test_a_reason_of_the_wrong_phase_is_recognised_wherever_the_code_comes(order, where):
    """O 102 num HTTP 200: o adapter diz o código, e o cancelamento relê a fase e reenvia com o motivo dela."""
    box, _, key = where.rpartition(".")
    said = {key: [{"code": 102, "message": "Motivo inválido."}]}
    refusal = _ok(**({box: said} if box else said))
    _call(order, _ok(response={"id_mch": 901}))
    task, sent, letters = courier.cancel_ride(order, actor="caixa"), [], iter("DA")

    def ask(method, url, **kwargs):
        if url.endswith("/cancelar"):
            sent.append(kwargs["json"]["motivo_id"])
            return refusal if len(sent) == 1 else _ok(response=CANCELLED)
        if url.endswith("/solicitacao"):
            return _ok(response=[{**ROW, "status_solicitacao": next(letters, "A")}])
        return _refused(SAID, code=67)

    with patch("shopman.shop.adapters.courier_machine.requests.request", side_effect=ask):
        try:
            CourierCancelHandler().handle(message=task, ctx={})
        except DirectiveTerminalError:
            pass
    task.refresh_from_db()
    assert (len(sent), task.payload["cancel_attempt"]["state"]) == (2, "accepted")
    assert sent[0] != sent[1]


# ── Nenhuma saída mostra credencial nem cliente ─────────────────────


@pytest.mark.parametrize("opening", [
    _ok(response={"erros": [LEAK]}),
    _ok(erros=[{"code": 1, "message": LEAK}]),
    _ok(response={"mensagens": LEAK, LEAK: ""}),
    _ok(response={"id_mch_programada": LEAK, "mensagens": LEAK, "cliente": LEAK, LEAK: 1}),
    _refused(LEAK),
    _refused(LEAK, status=500),
    _refused(LEAK, status=429),
    _Response(403, {"message": LEAK}),
    _Response(200, text=LEAK),
    _Response(502, text=LEAK),
    requests.ConnectionError(LEAK),
])
def test_no_exit_shows_a_credential_or_the_customer(order, opening, caplog):
    """Recibo, erro da tarefa, tela, aviso, linha do tempo do pedido e log."""
    with caplog.at_level(logging.DEBUG):
        task, receipt, error = _call(order, opening, times=MAX_RATE_LIMIT_DEFERRALS + 1)
    exits = {
        "recibo": receipt.get("provider_response", ""), "erro da tarefa": error,
        "tarefa": json.dumps(task.payload, ensure_ascii=False).replace(json.dumps(receipt.get("notes")), ""),
        "tela": courier.get_block(order)["error"]["message"],
        "aviso": OperatorAlert.objects.get(type="courier_dispatch_failed").message,
        "linha do tempo": json.dumps(list(order.events.values_list("payload", flat=True)), ensure_ascii=False),
        "log": "\n".join(record.getMessage() for record in caplog.records),
    }
    assert error
    assert not {(name, secret) for name, text in exits.items() for secret in (*CREDENTIALS, *CUSTOMER) if secret in text}


@pytest.mark.parametrize("answer", [_ok(response={"erros": [LEAK]}), _ok(response={"mensagens": LEAK}), _refused(LEAK),
                                    _refused(LEAK, status=500), _Response(502, text=LEAK), requests.ConnectionError(LEAK)])
@pytest.mark.parametrize("question", QUESTIONS)
def test_no_question_lets_a_credential_out(question, answer, caplog):
    seen = ""
    with caplog.at_level(logging.DEBUG), _answering(answer):
        try:
            QUESTIONS[question][0]()
        except taon.CourierError as exc:
            seen = str(exc)
    assert seen, "a resposta passou por aceita"
    seen += "\n".join(record.getMessage() for record in caplog.records)
    assert not [secret for secret in CREDENTIALS if secret in seen]
