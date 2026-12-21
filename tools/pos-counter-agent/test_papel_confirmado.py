"""O /print só diz "impresso" com papel: o estado da impressora antes e depois (DEV-2026-1490).

O spooler aceita trabalho com a impressora sem papel, de tampa aberta ou desligada.
"OK" do /print era isso, e o PDV dizia "impressa" com o cliente saindo sem a nota
(PDV-261221-N85, 21/12/2026). Agora o agente lê o status em tempo real (`DLE EOT`,
o mesmo da trava da gaveta) antes e depois do trabalho.
"""

from __future__ import annotations

import base64
import json
import sys
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

import counter_agent  # noqa: E402
from counter_agent import AgentConfig, CounterAgentHandler  # noqa: E402

TOKEN = "token-do-balcao-com-folga-suficiente-123456"
ORIGIN = "https://pos.example"
OK = 0x12  # status sem problema: só os bits fixos
SEM_PAPEL_SENSOR = OK | 0x60
TAMPA_ABERTA = OK | 0x04


@pytest.fixture
def balcao(monkeypatch):
    """O agente de verdade numa porta efêmera; o spooler, a fila e a impressora dublados."""
    estado = {"antes": {2: OK, 4: OK}, "depois": {2: OK, 4: OK}, "fila": [False], "enviado": [], "perguntas": []}

    def fake_send_raw(payload, *, queue, title="cash-drawer"):
        estado["enviado"].append(payload)
        return "42"

    def fake_ler_estado(config, *, query):
        n = query[2]
        estado["perguntas"].append(n)
        fase = "depois" if estado["enviado"] else "antes"
        byte = estado[fase].get(n)
        return (byte, "") if byte is not None else (None, "a impressora nao devolveu nada")

    def fake_na_fila(queue, job):
        respostas = estado["fila"]
        return respostas.pop(0) if len(respostas) > 1 else respostas[0]

    monkeypatch.setattr(counter_agent, "send_raw", fake_send_raw)
    monkeypatch.setattr(counter_agent, "_ler_estado", fake_ler_estado)
    monkeypatch.setattr(counter_agent, "_trabalho_na_fila", fake_na_fila, raising=False)
    monkeypatch.setattr(counter_agent, "PRAZO_DA_FILA", 0.3, raising=False)
    monkeypatch.setattr(counter_agent, "_status_mudo_ate", 0.0, raising=False)

    config = AgentConfig.from_dict({"queue": "TM-T20", "token": TOKEN, "port": 0, "allowed_origins": [ORIGIN]})
    handler = type("Bound", (CounterAgentHandler,), {"config": config})
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        yield base, estado
    finally:
        httpd.shutdown()
        httpd.server_close()


def _imprimir(base: str) -> tuple[int, dict]:
    body = {"token": TOKEN, "title": "danfe:PDV-N85", "payload_b64": base64.b64encode(b"\x1b@NOTA\n").decode()}
    request = urllib.request.Request(
        base + "/print",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Origin": ORIGIN},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def test_papel_saiu_e_impressora_sem_erro_e_impresso_confirmado(balcao):
    base, estado = balcao

    status, body = _imprimir(base)

    assert status == 200
    assert body["ok"] is True
    assert body.get("paper") == "confirmed"
    assert estado["enviado"] == [b"\x1b@NOTA\n"]


def test_impressora_sem_papel_nao_recebe_o_trabalho_e_a_frase_diz_o_gesto(balcao):
    base, estado = balcao
    estado["antes"][4] = SEM_PAPEL_SENSOR

    status, body = _imprimir(base)

    assert status == 409
    assert body["ok"] is False
    assert body.get("error") == "Impressora sem papel. Troque a bobina e imprima de novo."
    assert estado["enviado"] == []  # não sai sozinho depois, quando trocarem a bobina


def test_tampa_aberta_depois_do_envio_e_falha_com_o_motivo(balcao):
    base, estado = balcao
    estado["depois"][2] = TAMPA_ABERTA

    status, body = _imprimir(base)

    assert status == 502
    assert body.get("error") == "Tampa da impressora aberta. Feche a tampa e imprima de novo."


def test_trabalho_preso_na_fila_e_falha(balcao):
    base, estado = balcao
    estado["fila"] = [True]

    status, body = _imprimir(base)

    assert status == 502
    assert "parado na fila" in body.get("error", "")


def test_impressora_que_nao_responde_e_enviado_sem_confirmacao_e_nao_pergunta_de_novo(balcao):
    base, estado = balcao
    estado["antes"] = {2: 0x00}  # sem resposta válida: o driver não devolve status
    estado["depois"] = {}

    status, body = _imprimir(base)
    assert status == 200
    assert body["ok"] is True
    assert body.get("paper") == "unconfirmed"
    assert body.get("paper_reason")
    perguntas = len(estado["perguntas"])

    _imprimir(base)

    assert len(estado["perguntas"]) == perguntas  # o silêncio ficou guardado: o balcão não espera de novo

