"""No Windows a porta 47811 é de um agente só (#5621, DEV-2026-1546).

O ``HTTPServer`` ligava com ``SO_REUSEADDR``, e no Windows isso deixa um segundo agente escutar a mesma
porta: cada pedido do PDV caía num deles sem regra. Aqui se prova o bind exclusivo no Windows, o segundo
agente falhando alto com "porta ocupada" e quem a segura, a volta ao bind de antes quando ninguém escuta
(o balcão nunca fica sem agente por causa da trava) e o ``--doctor`` dizendo quem está na porta.
"""

from __future__ import annotations

import logging
import socket
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent))

import counter_agent  # noqa: E402


def _api(nome: str):
    assert hasattr(counter_agent, nome), "no Windows dois agentes ainda escutam a mesma porta"
    return getattr(counter_agent, nome)


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setattr(counter_agent, "IS_WINDOWS", True)
    # Num sistema sem a opção, uma opção real e inofensiva faz o papel dela: dá para ler de volta.
    monkeypatch.setattr(counter_agent.socket, "SO_EXCLUSIVEADDRUSE", socket.SO_KEEPALIVE, raising=False)


def test_no_windows_a_porta_liga_exclusiva_e_sem_reuseaddr(windows):
    classe = _api("_servidor_exclusivo")(ThreadingHTTPServer)

    httpd = classe(("127.0.0.1", 0), BaseHTTPRequestHandler)
    try:
        assert classe.allow_reuse_address is False
        assert httpd.socket.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE), "SO_EXCLUSIVEADDRUSE não foi pedido"
        assert not httpd.socket.getsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR)
    finally:
        httpd.server_close()


def test_fora_do_windows_nada_muda(monkeypatch):
    monkeypatch.setattr(counter_agent, "IS_WINDOWS", False)
    assert _api("_servidor_exclusivo")(ThreadingHTTPServer) is ThreadingHTTPServer


def test_segundo_agente_falha_alto_com_porta_ocupada_e_quem_a_segura(windows, monkeypatch, caplog):
    _api("_servidor_exclusivo")
    monkeypatch.setattr(counter_agent, "_quem_ocupa_a_porta", lambda porta: "PID 4242 (pythonw.exe)")
    primeiro = socket.socket()
    primeiro.bind(("127.0.0.1", 0))
    primeiro.listen()
    porta = primeiro.getsockname()[1]
    try:
        with caplog.at_level(logging.ERROR, logger=counter_agent.logger.name), pytest.raises(OSError):
            counter_agent._ligar_a_porta(ThreadingHTTPServer, ("127.0.0.1", porta), BaseHTTPRequestHandler, prazo=0.2)
    finally:
        primeiro.close()
    assert "porta ocupada" in caplog.text
    assert "PID 4242 (pythonw.exe)" in caplog.text


def test_exclusividade_recusada_sem_ninguem_escutando_liga_como_antes(windows, monkeypatch, caplog):
    def recusa(server_class):
        class Recusa(server_class):
            def __init__(self, *args, **kwargs):
                raise OSError(10048, "resto de conexão fechada")

        return Recusa

    _api("_servidor_exclusivo")
    monkeypatch.setattr(counter_agent, "_servidor_exclusivo", recusa)

    with caplog.at_level(logging.WARNING, logger=counter_agent.logger.name):
        httpd = counter_agent._ligar_a_porta(ThreadingHTTPServer, ("127.0.0.1", 0), BaseHTTPRequestHandler, prazo=0.2)
    httpd.server_close()
    assert type(httpd) is ThreadingHTTPServer
    assert "ligada como antes" in caplog.text


def test_quem_ocupa_a_porta_no_windows_diz_o_pid_e_o_programa(windows, monkeypatch):
    _api("_servidor_exclusivo")
    netstat = (
        b"  TCP    127.0.0.1:47811        0.0.0.0:0              LISTENING       4242\r\n"
        b"  TCP    127.0.0.1:47811        0.0.0.0:0              LISTENING       5151\r\n"
    )
    tasklist = {"4242": b'"pythonw.exe","4242","Console","1","20.000 K"\r\n', "5151": b'"python.exe","5151","Console","1","9.000 K"\r\n'}

    def run(cmd, **kwargs):
        if cmd[0] == "netstat":
            return SimpleNamespace(stdout=netstat)
        return SimpleNamespace(stdout=tasklist[cmd[2].split()[-1]])

    monkeypatch.setattr(counter_agent.subprocess, "run", run)
    assert counter_agent._quem_ocupa_a_porta(47811) == "PID 4242 (pythonw.exe), PID 5151 (python.exe)"


def test_doctor_reprova_dois_agentes_na_mesma_porta(windows, monkeypatch, capsys, tmp_path):
    _api("_servidor_exclusivo")
    cfg = tmp_path / "agent.json"
    cfg.write_text('{"queue": "TM-T20", "token": "token-de-teste-longo", "port": 47811}')
    monkeypatch.setattr(counter_agent, "DEFAULT_CONFIG_PATH", cfg)
    monkeypatch.setattr(counter_agent, "_wait_until_listening", lambda c, **k: {"build": counter_agent.build_id()})
    monkeypatch.setattr(counter_agent, "probe_queue", lambda q: {"ok": True})
    monkeypatch.setattr(counter_agent, "_windows_listener_pids", lambda porta: ["4242", "5151"])
    monkeypatch.setattr(counter_agent, "_programa_do_pid", lambda pid: "pythonw.exe")

    codigo = counter_agent.doctor()

    saida = capsys.readouterr().out
    assert "mais de um: PID 4242 (pythonw.exe), PID 5151 (pythonw.exe)" in saida
    assert codigo == 1
