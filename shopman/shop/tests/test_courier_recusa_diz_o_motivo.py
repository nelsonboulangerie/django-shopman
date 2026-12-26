"""O que a TaOn respondeu vira motivo na tela e rastro no recibo, sem credencial nem dado do cliente (DEV-2026-1714).

Os formatos são os da documentação pública da TaOn (``POST /entregas``, v2); na v1,
que usamos, eles são inferência: a primeira recusa real grava o corpo que prova.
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
from shopman.shop.adapters import courier_machine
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
LIMITE = "Limite de despachos simultâneos atingido."
FREE, UNSURE, WAITING = "not_applied", "unknown", "deferred"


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


def _refused(code, message, status=400):
    return _Response(status, {"success": False, "errors": [{"code": code, "message": message}]})


#: A tabela completa: (resposta, o que ela significa, o recibo da chamada, o que fica guardado).
ANSWERS = {
    "200 com id": (_ok(response={"id_mch": 901}), "ok", "accepted", None),
    "200 com id em data": (_ok(data={"id_mch": "901"}), "ok", "accepted", None),
    "200 com id e aviso": (_ok(response={"id_mch": 901, "mensagens": "Preço dinâmico."}), "ok", "accepted", None),
    "200 com erros": (_ok(response={"erros": [LIMITE]}), "refused", FREE, LIMITE),
    "200 com erros em data": (_ok(data={"erros": [LIMITE]}), "refused", FREE, LIMITE),
    "200 com erros na raiz": (_ok(erros=[LIMITE]), "refused", FREE, LIMITE),
    "200 com erros em objeto": (_ok(response={"erros": [{"code": 0, "message": LIMITE}]}), "refused", FREE, LIMITE),
    "200 com mensagens": (_ok(response={"mensagens": LIMITE}), "refused", FREE, LIMITE),
    "200 com success falso": (_refused(8, LIMITE, status=200), "refused", FREE, LIMITE),
    "200 programada": (_ok(response={"id_mch_programada": 103, "mensagens": "Agendada."}), "ok", UNSURE, "103"),
    "200 vazio": (_ok(response={}), "empty", UNSURE, "HTTP 200"),
    "200 vazio em lista": (_ok(response=[]), "empty", UNSURE, "HTTP 200"),
    "200 só success": (_ok(), "empty", UNSURE, "HTTP 200"),
    "200 com id vazio": (_ok(response={"id_mch": ""}), "ok", UNSURE, "id_mch: ''"),
    "200 com chave nova": (_ok(response={"motorista": "José"}), "ok", UNSURE, "motorista: <str>"),
    "200 sem JSON": (_Response(200, text="<html>Li</html>"), "unreadable", UNSURE, "não é JSON"),
    "4xx em JSON": (_refused(2, LIMITE), "refused", FREE, LIMITE),
    "4xx sem envelope": (_Response(403, {"message": "Proibido"}), "refused", FREE, "Proibido"),
    "4xx sem JSON": (_Response(404, text="<html>"), "refused", FREE, "HTTP 404"),
    "429 em JSON": (_refused(99, "Muitas chamadas.", status=429), "limited", WAITING, "Muitas chamadas."),
    "429 sem JSON": (_Response(429, text="slow down"), "limited", WAITING, "HTTP 429"),
    "5xx em JSON": (_refused(9, "Falha interna.", status=500), "unreadable", UNSURE, "Falha interna."),
    "5xx sem JSON": (_Response(502, text="bad gateway"), "unreadable", UNSURE, "HTTP 502"),
}


@pytest.fixture(autouse=True)
def _settings():
    with override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE,
                           SHOPMAN_COURIER_ADAPTER="shopman.shop.adapters.courier_machine"):
        yield


@pytest.fixture
def order(shop):  # noqa: F811
    return _delivery_order(ref="WEB-261226-M02", customer={"name": "Li de Lima", "phone": "5543999990000"})


def _answering(opening):
    def taon(method, url, **kwargs):
        answer = opening if url.endswith("/abrirSolicitacao") else _ok(response={})
        if isinstance(answer, Exception):
            raise answer
        return answer

    return patch("shopman.shop.adapters.courier_machine.requests.request", side_effect=taon)


def _call(order, opening, times=1):
    """Chama o entregador e roda a tarefa; devolve ela, o recibo e o erro com que terminou."""
    task, error = courier.request_dispatch(order, actor="caixa"), ""
    with _answering(opening):
        for turn in range(MAX_RATE_LIMIT_DEFERRALS + 1):
            task.refresh_from_db()
            if turn >= times and task.payload["dispatch_attempt"]["state"] != "checking":
                break
            try:
                CourierDispatchHandler().handle(message=task, ctx={})
            except DirectiveTerminalError as exc:
                error = str(exc)
                break
    task.refresh_from_db()
    order.refresh_from_db()
    return task, task.payload["dispatch_attempt"], error


def _alert():
    return OperatorAlert.objects.get(type="courier_dispatch_failed").message


@pytest.mark.parametrize("case", ANSWERS)
def test_every_answer_has_one_meaning_and_is_kept_in_the_receipt(order, case):
    opening, outcome, state, kept = ANSWERS[case]
    _, receipt, _ = _call(order, opening)
    assert receipt["state"] == state
    assert kept is None or kept in receipt.get("provider_response", "")
    assert hasattr(courier_machine, "read_answer")
    answer = courier_machine.read_answer(opening.status_code, opening._payload, opening.text)
    assert (answer.outcome, answer.ride) == (outcome, "901" if state == "accepted" else "")


@pytest.mark.parametrize(("reason", "todo"), [
    ("Saldo de créditos insuficiente na carteira.", "Recarregue no painel"),
    (LIMITE, "só aceita um pedido de entregador por vez"),
    ("Limite de solicitações simultâneas atingido.", "só aceita um pedido de entregador por vez"),
    ("ID Externo já utilizado.", "Veja essa corrida no painel"),
    ("Categoria indisponível.", "Resolva com ela"),
])
def test_refusal_says_why_and_what_to_do_and_frees_the_call(order, reason, todo):
    _call(order, _ok(response={"erros": [reason]}))
    shown = courier.get_block(order)["error"]["message"]
    assert todo in shown and reason.rstrip(".") in shown and shown in _alert() and "\u2014" not in shown
    assert courier.unresolved_dispatch(order) is None


@pytest.mark.parametrize("case", [name for name, row in ANSWERS.items() if row[2] == UNSURE])
def test_no_reason_no_guess(order, case):
    _call(order, ANSWERS[case][0])
    assert "Não sabemos se a corrida abriu" in _alert() and "de novo" not in _alert() and "por vez" not in _alert()
    assert courier.unresolved_dispatch(order) is not None


@pytest.mark.parametrize("opening", [
    _ok(response={"erros": [LEAK]}),
    _ok(erros=[{"code": 1, "message": LEAK}]),
    _ok(response={"mensagens": LEAK, LEAK: 1}),
    _ok(response={"id_mch_programada": 1, "mensagens": LEAK, "cliente": LEAK}),
    _refused(2, LEAK),
    _refused(9, LEAK, status=500),
    _refused(99, LEAK, status=429),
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
        "tela": courier.get_block(order)["error"]["message"], "aviso": _alert(),
        "linha do tempo": json.dumps(list(order.events.values_list("payload", flat=True)), ensure_ascii=False),
        "log": "\n".join(record.getMessage() for record in caplog.records),
    }
    assert error
    assert not {(name, secret) for name, text in exits.items() for secret in (*CREDENTIALS, *CUSTOMER) if secret in text}


@pytest.mark.parametrize("ask", [
    lambda: courier_machine.get_status("901"),
    lambda: courier_machine.get_details("901"),
    lambda: courier_machine.get_position("901"),
    lambda: courier_machine.tracking_links("901"),
    lambda: courier_machine.cancel("901", reason_id=1),
    lambda: courier_machine.list_webhooks(),
])
def test_every_other_question_to_the_provider_uses_the_same_mask(ask):
    with patch("shopman.shop.adapters.courier_machine.requests.request", return_value=_refused(2, LEAK)):
        with pytest.raises(courier_machine.CourierError) as failure:
            ask()
    assert "saldo insuficiente" in str(failure.value)
    assert not [secret for secret in CREDENTIALS if secret in str(failure.value)]
