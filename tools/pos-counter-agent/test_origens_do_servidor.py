"""A origem que o balcão aceita segue o servidor, sem reinstalar (#5602, DEV-2026-1542).

Em 01/12/2026 o PDV saiu de `pdv.boulangerie.com.br` para `sistema.boulangerie.com.br/pdv`, e todo
balcão instalado antes passou a recusar o PDV: só uma visita resolvia (HELP-0001). Aqui se prova,
pela porta local de verdade: o agente com relay relê as origens do servidor, aceita o endereço novo
sem tocar no `agent.json`, deixa de aceitar o que o servidor tirou, ignora o que não é origem web e,
quando o servidor não responde, segue com a última lista boa.
"""

from __future__ import annotations

import json
import sys
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent))

import counter_agent  # noqa: E402

TOKEN = "token-de-teste-com-tamanho-suficiente"
ANTIGA = "https://pdv.boulangerie.com.br"
NOVA = "https://sistema.boulangerie.com.br"
BEARER = "8f3c6a52-1111-2222-3333-444455556666.segredo-do-relay"


def _api():
    assert hasattr(counter_agent, "OrigensDoServidor"), "a origem do balcão só muda reinstalando o agente"
    return counter_agent.OrigensDoServidor


@pytest.fixture
def balcao(monkeypatch, tmp_path):
    """O agente instalado com a origem antiga, a porta local no ar e o servidor dublado."""
    servidor = {"resposta": {"allowed_origins": [NOVA]}, "pedidos": []}

    def get(config, path, *, limit):
        servidor["pedidos"].append((path, config.relay_token))
        if isinstance(servidor["resposta"], Exception):
            raise servidor["resposta"]
        return json.dumps(servidor["resposta"]).encode()

    monkeypatch.setattr(counter_agent, "send_raw", lambda payload, *, queue, title="": "job-1")
    monkeypatch.setattr(counter_agent, "probe_queue", lambda queue: {"ok": True, "accepting": True, "reason": ""})
    config = counter_agent.AgentConfig.from_dict({"queue": "TM-T20", "token": TOKEN, "port": 0, "allowed_origins": [ANTIGA]})
    classe = getattr(counter_agent, "OrigensDoServidor", None)  # a falta dela é a assertion de cada teste
    origens = classe(SimpleNamespace(server_url="https://api.exemplo.test", relay_token=BEARER), get=get) if classe else None
    handler = type(
        "Bound", (counter_agent.CounterAgentHandler,), {"config": config, "origens_do_servidor": origens}
    )
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}", origens, servidor
    httpd.shutdown()
    httpd.server_close()


def _kick(base: str, origin: str) -> tuple[int, str | None]:
    request = urllib.request.Request(
        base + "/kick",
        data=json.dumps({"token": TOKEN, "reason": "venda"}).encode(),
        headers={"Content-Type": "application/json", "Origin": origin},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, response.headers.get("Access-Control-Allow-Origin")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers.get("Access-Control-Allow-Origin")


def test_o_endereco_novo_do_sistema_passa_a_abrir_a_gaveta_sem_reinstalar(balcao):
    base, origens, servidor = balcao
    _api()
    assert _kick(base, NOVA)[0] == 403  # antes de reler: o balcão instalado antes recusa
    assert origens.reler() == (NOVA,)
    assert _kick(base, NOVA) == (200, NOVA)
    assert _kick(base, ANTIGA) == (200, ANTIGA)  # o que o agent.json já tinha segue valendo
    assert servidor["pedidos"] == [("/api/v1/backstage/print-agent/origins/", BEARER)]
    with urllib.request.urlopen(base + "/health", timeout=5) as response:
        assert json.load(response)["server_origins"] == [NOVA]

    servidor["resposta"] = {"allowed_origins": []}
    origens.reler()
    assert _kick(base, NOVA)[0] == 403  # o servidor tirou: sai na leitura seguinte


def test_so_origem_web_bem_formada_entra(balcao):
    _base, origens, servidor = balcao
    _api()
    servidor["resposta"] = {
        "allowed_origins": [f"{NOVA}/", "https://x.test/pdv", "javascript:alert(1)", "https://u:p@y.test", 7, NOVA]
    }
    assert origens.reler() == (NOVA,)


def test_servidor_que_nao_responde_mantem_a_ultima_lista_boa(balcao):
    base, origens, servidor = balcao
    _api()
    origens.reler()
    servidor["resposta"] = counter_agent.RelayTransportError("não foi possível alcançar o servidor do relay")

    class UmaVolta:
        voltas = 0

        def wait(self, _segundos):
            self.voltas += 1
            return self.voltas > 1

    counter_agent._vigia_das_origens(origens, UmaVolta())  # a falha vai ao log e a vigia não morre
    assert len(servidor["pedidos"]) == 2
    assert origens.atual() == (NOVA,)
    assert _kick(base, NOVA)[0] == 200
