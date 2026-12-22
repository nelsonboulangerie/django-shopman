"""O agente do balcão se atualiza sozinho pelo relay, até o build que o servidor espera (#5618, DEV-2026-1539).

A instalação no PC do caixa é a parte ruim, e o pdv-main rodou meses um build antigo porque só uma
visita o trocava. Aqui se prova, executando: o download vai pela rota fixa com a credencial do relay
e é conferido (sha256 e tamanho) antes de tocar no arquivo que roda; o build novo sobe de verdade, e
só fica se responder no /health com o próprio carimbo; o que sai ao subir ou não responde no prazo
volta ao anterior com o motivo; nada disso fica calado no /health nem na telemetria; e a troca espera
o balcão ficar livre.
"""

from __future__ import annotations

import hashlib
import json
import socket
import sys
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent))

import counter_agent  # noqa: E402

BEARER = "8f3c6a52-1111-2222-3333-444455556666.segredo-do-relay"
ANTIGO = b"# o agente que esta no balcao\nprint('antigo')\n"

#: Um agente mínimo que sobe de verdade: responde no /health o carimbo do próprio arquivo.
NOVO_QUE_SOBE = b'''import hashlib, json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

BUILD = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()[:8]


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"build": BUILD}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


HTTPServer(("127.0.0.1", int(sys.argv[sys.argv.index("--port") + 1])), H).serve_forever()
'''
NOVO_QUE_QUEBRA = b'import sys\nsys.exit("quebrou ao subir: falta o modulo da impressora")\n'
NOVO_QUE_CALA = b"import time\ntime.sleep(60)\n"


def _api():
    assert hasattr(counter_agent, "Atualizador"), "o agente não se atualiza sozinho: só uma visita ao balcão o troca"
    return counter_agent.Atualizador


def _porta_livre() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _release(fonte: bytes) -> dict:
    sha256 = hashlib.sha256(fonte).hexdigest()
    return {"build": sha256[:8], "sha256": sha256, "size": len(fonte)}


@pytest.fixture
def servidor():
    """O backstage dublado: as duas rotas fixas, só com a credencial do relay."""
    estado = {"release": {}, "fonte": b"", "pedidos": []}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            estado["pedidos"].append((self.path, self.headers.get("Authorization")))
            if self.headers.get("Authorization") != f"Bearer {BEARER}":
                self.send_response(401)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if self.path == "/api/v1/backstage/print-agent/release/":
                corpo = json.dumps(estado["release"]).encode()
            elif self.path == "/api/v1/backstage/print-agent/release/source/":
                corpo = estado["fonte"]
            else:
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(corpo)))
            self.end_headers()
            self.wfile.write(corpo)

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    estado["url"] = f"http://127.0.0.1:{httpd.server_address[1]}"
    yield estado
    httpd.shutdown()
    httpd.server_close()


def _balcao(tmp_path, servidor, *, port: int = 47811, token: str = BEARER, **kwargs):
    alvo = tmp_path / "counter_agent.py"
    alvo.write_bytes(ANTIGO)
    config = SimpleNamespace(server_url=servidor["url"], relay_token=token, host="127.0.0.1", port=port)
    return _api()(config, alvo=alvo, estado=tmp_path / "atualizacao.json", **kwargs), alvo


def _gravar_ha(estado: Path, *, horas: float) -> None:
    """Põe a última tentativa gravada `horas` atrás."""
    import time

    dados = json.loads(estado.read_text())
    dados["last_attempt"]["at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - horas * 3600))
    estado.write_text(json.dumps(dados))


def test_baixa_pela_rota_autenticada_e_confere_o_sha256_antes_de_trocar(tmp_path, servidor):
    atualizador, alvo = _balcao(tmp_path, servidor)
    servidor["release"] = _release(NOVO_QUE_SOBE)
    servidor["fonte"] = NOVO_QUE_SOBE[:-1] + b"#"  # o mesmo tamanho, outro conteúdo
    assert atualizador.verificar() is False
    assert alvo.read_bytes() == ANTIGO, "o arquivo que roda mudou antes da conferência"
    tentativa = atualizador.snapshot()["last_attempt"]
    assert tentativa["result"] == "failed" and "não confere com o sha256" in tentativa["reason"]
    assert [caminho for caminho, _ in servidor["pedidos"]] == [
        "/api/v1/backstage/print-agent/release/",
        "/api/v1/backstage/print-agent/release/source/",
    ]
    assert {auth for _, auth in servidor["pedidos"]} == {f"Bearer {BEARER}"}

    servidor["fonte"] = NOVO_QUE_SOBE
    assert atualizador.verificar() is False  # o mesmo build espera 1 h, contada do que ficou gravado
    _gravar_ha(tmp_path / "atualizacao.json", horas=2)
    assert atualizador.verificar() is True
    assert alvo.read_bytes() == ANTIGO  # baixado e conferido; a troca só com a porta livre

    (tmp_path / "outro").mkdir()
    outro, _ = _balcao(tmp_path / "outro", servidor, token="credencial-errada-com-tamanho")
    with pytest.raises(counter_agent.RelayTransportError) as recusa:
        outro.verificar()
    assert "HTTP 401" in str(recusa.value) and "credencial-errada" not in str(recusa.value)


def test_build_novo_que_responde_fica_e_o_anterior_fica_guardado(tmp_path, servidor, monkeypatch):
    port = _porta_livre()
    monkeypatch.setattr(sys, "argv", ["counter_agent.py", "--port", str(port)])
    atualizador, alvo = _balcao(tmp_path, servidor, port=port)
    servidor["release"], servidor["fonte"] = _release(NOVO_QUE_SOBE), NOVO_QUE_SOBE
    assert atualizador.verificar() is True
    filho = atualizador.trocar_e_provar()
    try:
        assert filho is not None, atualizador.snapshot()
        assert alvo.read_bytes() == NOVO_QUE_SOBE
        assert alvo.with_name("counter_agent.py.bak").read_bytes() == ANTIGO
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as resposta:
            assert json.load(resposta)["build"] == _release(NOVO_QUE_SOBE)["build"]
    finally:
        if filho is not None:
            filho.kill()
            filho.wait(timeout=10)
    tentativa = atualizador.snapshot()["last_attempt"]
    assert tentativa["result"] == "ok"
    assert tentativa["from_build"] == hashlib.sha256(ANTIGO).hexdigest()[:8]
    assert tentativa["to_build"] == _release(NOVO_QUE_SOBE)["build"]
    gravado = json.loads((tmp_path / "atualizacao.json").read_text())
    assert gravado["last_attempt"] == tentativa  # o processo novo lê daqui o que aconteceu


@pytest.mark.parametrize(
    ("fonte", "prazo", "motivo"),
    [
        (NOVO_QUE_QUEBRA, 10.0, "saiu ao subir (código 1): quebrou ao subir: falta o modulo da impressora"),
        (NOVO_QUE_CALA, 1.5, "não respondeu no /health em 1.5 s"),
    ],
    ids=["sai-ao-subir", "nao-responde"],
)
def test_build_novo_que_nao_sobe_volta_o_anterior_e_diz_o_motivo(tmp_path, servidor, monkeypatch, fonte, prazo, motivo):
    port = _porta_livre()
    monkeypatch.setattr(sys, "argv", ["counter_agent.py", "--port", str(port)])
    atualizador, alvo = _balcao(tmp_path, servidor, port=port, prazo=prazo)
    servidor["release"], servidor["fonte"] = _release(fonte), fonte
    assert atualizador.verificar() is True
    assert atualizador.trocar_e_provar() is None
    assert alvo.read_bytes() == ANTIGO, "o build que não subiu ficou no balcão"
    tentativa = atualizador.snapshot()["last_attempt"]
    assert tentativa["result"] == "failed" and motivo in tentativa["reason"], tentativa
    reiniciado = _api()(atualizador.config, alvo=alvo, estado=tmp_path / "atualizacao.json", get=atualizador.get)
    assert reiniciado.verificar() is False  # nem reiniciando: a janela de 1 h vem do gravado


def test_build_novo_que_nao_pega_a_porta_volta_o_anterior_e_o_antigo_segue(tmp_path, servidor, monkeypatch):
    """Outro processo segura a porta: o novo não sobe, o arquivo volta e o motivo fica gravado."""
    ocupante = socket.socket()
    ocupante.bind(("127.0.0.1", 0))
    ocupante.listen()
    port = ocupante.getsockname()[1]
    monkeypatch.setattr(sys, "argv", ["counter_agent.py", "--port", str(port)])
    try:
        atualizador, alvo = _balcao(tmp_path, servidor, port=port, prazo=10.0)
        monkeypatch.setattr(atualizador, "build_na_porta", lambda host, porta: "")  # o ocupante não responde
        servidor["release"], servidor["fonte"] = _release(NOVO_QUE_SOBE), NOVO_QUE_SOBE
        assert atualizador.verificar() is True
        assert atualizador.trocar_e_provar() is None
    finally:
        ocupante.close()
    assert alvo.read_bytes() == ANTIGO
    tentativa = atualizador.snapshot()["last_attempt"]
    assert tentativa["result"] == "failed" and "saiu ao subir" in tentativa["reason"], tentativa
    assert "address already in use" in tentativa["reason"].lower() or "10048" in tentativa["reason"], tentativa


class _Prova:
    """Um atualizador de mentira para o laço do serve: a prova falha uma vez e depois passa."""

    def __init__(self, provas, eventos):
        self.provas, self.eventos = list(provas), eventos
        self.voltou_ao_anterior = False
        self.alvo = Path("counter_agent.py")

    def trocar_e_provar(self):
        filho = self.provas.pop(0)
        self.eventos.append(("prova", filho))
        return filho


def test_o_antigo_so_sai_depois_que_o_novo_prova_o_health(monkeypatch):
    _api()
    eventos: list = []
    novo = object()
    prova = _Prova([None, novo], eventos)
    monkeypatch.setattr(counter_agent, "Atualizador", lambda config: prova)
    monkeypatch.setattr(counter_agent, "_servir", lambda config, atualizador: eventos.append(("serve",)) or "trocar")
    monkeypatch.setattr(counter_agent, "_passar_a_vez", lambda filho, alvo: eventos.append(("sai", filho)))
    config = counter_agent.AgentConfig.from_dict(
        {"queue": "TM-T20", "token": "token-de-teste-com-tamanho", "server_url": "https://api.exemplo.test",
         "station_ref": "pdv-main", "agent_id": "balcao", "relay_token": BEARER}
    )
    counter_agent.serve(config)
    # A prova que falhou devolve a porta ao antigo; ele só passa a vez ao novo que respondeu.
    assert eventos == [("serve",), ("prova", None), ("serve",), ("prova", novo), ("sai", novo)]


def _estado_trying(tmp_path, *, novo: bytes) -> Path:
    estado = tmp_path / "atualizacao.json"
    estado.write_text(json.dumps({"expected": hashlib.sha256(novo).hexdigest()[:8], "last_attempt": {
        "from_build": hashlib.sha256(ANTIGO).hexdigest()[:8], "to_build": hashlib.sha256(novo).hexdigest()[:8],
        "result": "trying", "reason": "", "at": "2026-12-22T15:00:00Z"}}))
    return estado


def test_morreu_durante_a_troca_volta_o_anterior_antes_de_servir(tmp_path, servidor, monkeypatch):
    _api()
    alvo = tmp_path / "counter_agent.py"
    alvo.write_bytes(NOVO_QUE_SOBE)  # o novo, ainda sem prova, ficou no disco
    alvo.with_name("counter_agent.py.bak").write_bytes(ANTIGO)
    estado = _estado_trying(tmp_path, novo=NOVO_QUE_SOBE)
    config = SimpleNamespace(server_url=servidor["url"], relay_token=BEARER, host="127.0.0.1", port=47811)

    monkeypatch.setenv("COUNTER_AGENT_EM_PROVA", hashlib.sha256(NOVO_QUE_SOBE).hexdigest()[:8])
    em_prova = counter_agent.Atualizador(config, alvo=alvo, estado=estado)
    assert em_prova.voltou_ao_anterior is False and alvo.read_bytes() == NOVO_QUE_SOBE  # é o novo subindo
    monkeypatch.delenv("COUNTER_AGENT_EM_PROVA")

    atualizador = counter_agent.Atualizador(config, alvo=alvo, estado=estado)
    assert atualizador.voltou_ao_anterior is True
    assert alvo.read_bytes() == ANTIGO
    tentativa = json.loads(estado.read_text())["last_attempt"]
    assert tentativa["result"] == "failed" and tentativa["reason"] == "morreu durante a troca"

    eventos: list = []
    monkeypatch.setattr(counter_agent, "Atualizador", lambda cfg: atualizador)
    monkeypatch.setattr(counter_agent, "_reexecutar", lambda alvo: eventos.append(("reexecuta", alvo)))
    monkeypatch.setattr(counter_agent, "_servir", lambda *args: eventos.append(("serve",)) or "fim")
    counter_agent.serve(counter_agent.AgentConfig.from_dict(
        {"queue": "TM-T20", "token": "token-de-teste-com-tamanho", "server_url": "https://api.exemplo.test",
         "station_ref": "pdv-main", "agent_id": "balcao", "relay_token": BEARER}
    ))
    assert eventos == [("reexecuta", alvo)]  # roda o anterior antes de servir com o não provado


def test_servidor_antigo_recusa_update_e_o_relay_segue_de_pe(tmp_path, servidor, monkeypatch):
    """Rollback do servidor: o `expected` gravado por um servidor novo não põe `update` no claim."""
    atualizador, _alvo = _balcao(tmp_path, servidor)
    (tmp_path / "atualizacao.json").write_text(json.dumps({"expected": "e546a21b", "checked_at": "x"}))
    servidor["release"] = None  # rota que o servidor antigo não tem

    def get_404(config, path, *, limit):
        raise counter_agent.RelayTransportError("servidor respondeu HTTP 404")

    atualizador.get = get_404
    with pytest.raises(counter_agent.RelayTransportError):
        atualizador.verificar()
    assert atualizador.conhece_o_servidor() is False

    claims: list = []

    def post_do_servidor_antigo(config, path, payload, **kwargs):
        claims.append(payload)
        if "update" in payload:  # o serializer estrito do servidor antigo
            raise counter_agent.RelayTransportError("servidor respondeu HTTP 400")
        return 204, None

    monkeypatch.setattr(counter_agent, "probe_queue", lambda queue: {"ok": True})
    worker = counter_agent.RelayWorker(
        counter_agent.AgentConfig.from_dict(
            {"queue": "TM-T20", "token": "token-de-teste-com-tamanho", "server_url": "https://api.exemplo.test",
             "station_ref": "pdv-main", "agent_id": "balcao", "relay_token": BEARER}
        ),
        journal=counter_agent.RelayJournal(tmp_path / "print-relay.sqlite3"),
        post=post_do_servidor_antigo,
        atualizador=atualizador,
    )
    assert worker.poll_once() is False  # buscou trabalho e o servidor antigo aceitou
    assert claims and "update" not in claims[-1]


def test_health_sem_relay_traz_as_chaves_do_update_vazias(monkeypatch):
    _api()
    monkeypatch.setattr(counter_agent, "probe_queue", lambda queue: {"ok": True, "accepting": True, "reason": ""})
    config = counter_agent.AgentConfig.from_dict({"queue": "TM-T20", "token": "token-de-teste-com-tamanho", "port": 0})
    handler = type("Bound", (counter_agent.CounterAgentHandler,), {"config": config})
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{httpd.server_address[1]}/health", timeout=5) as resposta:
            update = json.load(resposta)["update"]
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert update == {"enabled": False, "running": counter_agent.build_id(), "expected": "", "checked_at": "",
                      "last_attempt": {}}


def test_health_e_telemetria_dizem_o_build_rodando_o_esperado_e_a_ultima_tentativa(tmp_path, servidor, monkeypatch):
    atualizador, _alvo = _balcao(tmp_path, servidor)
    servidor["release"], servidor["fonte"] = _release(NOVO_QUE_QUEBRA), b"x" * len(NOVO_QUE_QUEBRA)
    config = counter_agent.AgentConfig.from_dict({"queue": "TM-T20", "token": "token-de-teste-com-tamanho", "port": 0})
    worker = counter_agent.RelayWorker(
        counter_agent.AgentConfig.from_dict(
            {"queue": "TM-T20", "token": "token-de-teste-com-tamanho", "server_url": "https://api.exemplo.test",
             "station_ref": "pdv-main", "agent_id": "balcao", "relay_token": BEARER}
        ),
        journal=None,
        atualizador=atualizador,
    )
    assert "update" not in worker._metadata()  # o servidor ainda não disse o esperado: pode ser o antigo
    atualizador.verificar()
    assert worker._metadata()["update"]["expected"] == _release(NOVO_QUE_QUEBRA)["build"]
    assert worker._metadata()["update"]["last_attempt"]["result"] == "failed"

    monkeypatch.setattr(counter_agent, "probe_queue", lambda queue: {"ok": True, "accepting": True, "reason": ""})
    handler = type("Bound", (counter_agent.CounterAgentHandler,), {"config": config, "atualizador": atualizador})
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{httpd.server_address[1]}/health", timeout=5) as resposta:
            update = json.load(resposta)["update"]
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert update["enabled"] is True
    assert update["running"] == counter_agent.build_id()
    assert update["expected"] == _release(NOVO_QUE_QUEBRA)["build"]
    assert "não confere" in update["last_attempt"]["reason"]


def test_a_troca_espera_o_balcao_ficar_livre(tmp_path, servidor):
    atualizador, _alvo = _balcao(tmp_path, servidor)
    servidor["release"], servidor["fonte"] = _release(NOVO_QUE_SOBE), NOVO_QUE_SOBE

    diario = counter_agent.RelayJournal(tmp_path / "print-relay.sqlite3")
    job = SimpleNamespace(job_ref="job-1", payload_sha256="a" * 64, lease_token="l" * 32, attempt=1)
    diario.record_claimed(job)
    assert counter_agent._trabalho_em_andamento(diario.path) is True  # a posse ainda não chegou ao spooler

    paradas: list = []
    httpd = SimpleNamespace(shutdown=lambda: paradas.append("porta"))
    stop = threading.Event()

    def ocupado():
        stop.set()  # uma volta só da vigia
        return counter_agent._trabalho_em_andamento(diario.path)

    counter_agent._vigia_da_versao(atualizador, httpd, stop, ocupado, espera=0)
    assert paradas == [] and atualizador.pedido is False

    diario.begin_spooling("job-1")
    diario.set_result("job-1", "submitted_to_spooler", spooler_job_id="7")
    assert counter_agent._trabalho_em_andamento(diario.path) is False
    counter_agent._vigia_da_versao(atualizador, httpd, threading.Event(), lambda: False, espera=0)
    assert paradas == ["porta"] and atualizador.pedido is True
