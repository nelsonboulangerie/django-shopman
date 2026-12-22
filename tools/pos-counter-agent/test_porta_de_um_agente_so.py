"""No Windows a porta 47811 é de um agente só, e o segundo diz porta ocupada e quem a segura (#5621, DEV-2026-1546)."""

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

LIVRE = ("127.0.0.1", 0)


def _api():
    assert hasattr(counter_agent, "_servidor_exclusivo"), "no Windows dois agentes ainda escutam a mesma porta"
    return counter_agent._servidor_exclusivo


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setattr(counter_agent, "IS_WINDOWS", True)
    # Fora do Windows a opção não existe: uma real e inofensiva faz o papel dela e se lê de volta.
    monkeypatch.setattr(counter_agent.socket, "SO_EXCLUSIVEADDRUSE", socket.SO_KEEPALIVE, raising=False)


@pytest.fixture
def ocupada():
    primeiro = socket.socket()
    primeiro.bind(LIVRE)
    primeiro.listen()
    yield ("127.0.0.1", primeiro.getsockname()[1])
    primeiro.close()


def test_no_windows_a_porta_liga_exclusiva_e_sem_reuseaddr(windows, monkeypatch):
    httpd = _api()(ThreadingHTTPServer)(LIVRE, BaseHTTPRequestHandler)
    try:
        assert httpd.socket.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE), "SO_EXCLUSIVEADDRUSE não foi pedido"
        assert not httpd.socket.getsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR)
    finally:
        httpd.server_close()
    monkeypatch.setattr(counter_agent, "IS_WINDOWS", False)
    assert _api()(ThreadingHTTPServer) is ThreadingHTTPServer  # Linux e macOS não mudam


def test_segundo_agente_falha_alto_e_nunca_tenta_o_bind_de_antes(windows, monkeypatch, caplog, ocupada):
    _api()
    sem_exclusividade = []

    class Contado(ThreadingHTTPServer):
        def __init__(self, *args):
            if type(self) is Contado:
                sem_exclusividade.append(args)
            super().__init__(*args)

    monkeypatch.setattr(counter_agent, "_quem_ocupa_a_porta", lambda porta: "PID 4242 (pythonw.exe)")
    with caplog.at_level(logging.ERROR, logger=counter_agent.logger.name), pytest.raises(OSError):
        counter_agent._ligar_a_porta(Contado, ocupada, BaseHTTPRequestHandler, prazo=0.2)
    assert "porta ocupada" in caplog.text and "PID 4242 (pythonw.exe)" in caplog.text
    assert not sem_exclusividade, "com alguém escutando, tentou ligar sem a exclusividade"
    assert counter_agent._alguem_escuta(ocupada) is True


def test_exclusividade_recusada_sem_ninguem_escutando_liga_como_antes(windows, monkeypatch, caplog):
    _api()

    def recusa(server_class):
        return type("Recusa", (server_class,), {"__init__": lambda self, *a: (_ for _ in ()).throw(OSError(10048, "x"))})

    monkeypatch.setattr(counter_agent, "_servidor_exclusivo", recusa)
    with caplog.at_level(logging.WARNING, logger=counter_agent.logger.name):
        httpd = counter_agent._ligar_a_porta(ThreadingHTTPServer, LIVRE, BaseHTTPRequestHandler, prazo=0.2)
    httpd.server_close()
    assert type(httpd) is ThreadingHTTPServer and "ligada como antes" in caplog.text


def test_quem_ocupa_a_porta_no_windows_diz_o_pid_e_o_programa(windows, monkeypatch):
    _api()
    netstat = b"".join(f"  TCP  127.0.0.1:47811  0.0.0.0:0  LISTENING  {pid}\r\n".encode() for pid in (4242, 5151, 6161))
    tasklist = {"4242": b'"pythonw.exe","4242"', "5151": b'"python.exe","5151"', "6161": b"INFO: No tasks are running."}

    def run(cmd, **kwargs):
        return SimpleNamespace(stdout=netstat if cmd[0] == "netstat" else tasklist[cmd[2].split()[-1]])

    monkeypatch.setattr(counter_agent.subprocess, "run", run)
    assert counter_agent._quem_ocupa_a_porta(47811) == (
        "PID 4242 (pythonw.exe), PID 5151 (python.exe), PID 6161 (programa não identificado)"
    )


def test_doctor_reprova_dois_agentes_na_mesma_porta_e_so_eles(windows, monkeypatch, capsys, tmp_path):
    _api()
    cfg = tmp_path / "agent.json"
    cfg.write_text('{"queue": "TM-T20", "token": "token-de-teste-longo", "port": 47811, '
                   '"drawer_status": {"query": 1, "mask": 4, "closed_value": 4}}')
    for nome, valor in {"DEFAULT_CONFIG_PATH": cfg, "probe_queue": lambda q: {"ok": True},
                        "_wait_until_listening": lambda c, **k: {"build": counter_agent.build_id()},
                        "_servico_ativo": lambda n: n == counter_agent.SERVICE_NAME,
                        "_programa_do_pid": lambda pid: "pythonw.exe"}.items():
        monkeypatch.setattr(counter_agent, nome, valor)
    for ouvintes, codigo in ((["4242"], 0), (["4242", "5151"], 1)):
        monkeypatch.setattr(counter_agent, "_windows_listener_pids", lambda porta, o=ouvintes: o)
        assert counter_agent.doctor() == codigo
    assert "mais de um: PID 4242 (pythonw.exe), PID 5151 (pythonw.exe)" in capsys.readouterr().out
