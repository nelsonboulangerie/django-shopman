"""O agente diz qual início automático ficou de pé no Windows: task, startup ou none (#5735, DEV-2026-1552).

Em 22/12 o PC do caixa reiniciou às 17h45 e o agente não voltou sozinho. O instalador cai para a pasta
Inicializar quando o agendador recusa a tarefa, e ninguém sabia qual dos dois ficou, nem se nenhum. Aqui o
Windows é dublado (schtasks e a pasta), e cada modo fica gravado, conferido no boot, no /health e na
telemetria, esta só com o servidor que disse aceitar o campo.
"""

from __future__ import annotations

import json
import shutil
import sys
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent))

import counter_agent  # noqa: E402


def _api():
    assert hasattr(counter_agent, "_conferir_inicio_automatico"), "ninguém sabe qual início automático ficou de pé"
    return counter_agent._conferir_inicio_automatico


@pytest.fixture
def windows(monkeypatch, tmp_path):
    """O Windows dublado: `tarefa["criar"]` e `tarefa["existe"]` dizem o que o schtasks responde."""
    tarefa = {"criar": 0, "existe": True}

    def run(cmd, **kwargs):
        if cmd[:2] == ["schtasks", "/create"]:
            tarefa["existe"] = tarefa["criar"] == 0
            return SimpleNamespace(returncode=tarefa["criar"], stdout=b"ERRO: Acesso negado.")
        if cmd[:2] == ["schtasks", "/query"]:
            xml = counter_agent._windows_task_xml(tmp_path / "inst" / "counter_agent.py").encode("utf-16")
            return SimpleNamespace(returncode=0, stdout=xml) if tarefa["existe"] else SimpleNamespace(returncode=1)
        return SimpleNamespace(returncode=0, stdout=b"")

    monkeypatch.setattr(counter_agent, "IS_WINDOWS", True)
    monkeypatch.setattr(counter_agent, "INSTALL_DIR", tmp_path / "inst")
    monkeypatch.setattr(counter_agent, "_windows_startup_dir", lambda: tmp_path / "Startup")
    monkeypatch.setattr(counter_agent, "_stop_running_windows_agent", lambda port: None)
    monkeypatch.setattr(counter_agent, "_start_windows_agent", lambda target, launcher: None)
    monkeypatch.setattr(counter_agent.subprocess, "run", run)
    (tmp_path / "inst").mkdir()
    return tarefa, tmp_path / "inst" / "counter_agent.py"


def test_tarefa_agendada_fica_como_task(windows):
    tarefa, alvo = windows
    conferir = _api()

    counter_agent._autostart_windows(alvo)

    assert json.loads((counter_agent.INSTALL_DIR / "inicio-automatico.json").read_text())["mode"] == "task"
    assert conferir()["mode"] == "task"


def test_agendador_recusado_cai_para_a_pasta_inicializar_como_startup(windows):
    tarefa, alvo = windows
    conferir = _api()
    tarefa["criar"] = 1

    counter_agent._autostart_windows(alvo)

    estado = conferir()
    assert estado["mode"] == "startup"
    assert "o agendador recusou a tarefa (ERRO: Acesso negado.)" in estado["reason"]


def test_sem_tarefa_nem_pasta_inicializar_fica_none_com_o_motivo(windows, monkeypatch, capsys):
    tarefa, alvo = windows
    conferir = _api()
    tarefa["criar"] = 1

    def negado(*args):
        raise PermissionError("pasta Inicializar bloqueada")

    monkeypatch.setattr(shutil, "copyfile", negado)
    counter_agent._autostart_windows(alvo)

    assert "o agente NÃO volta sozinho" in capsys.readouterr().out
    estado = conferir()
    assert estado["mode"] == "none"
    assert "o agendador recusou a tarefa" in estado["reason"] and "PermissionError" in estado["reason"]


def test_o_boot_confere_no_sistema_e_ve_a_tarefa_que_sumiu(windows):
    tarefa, alvo = windows
    conferir = _api()
    counter_agent._autostart_windows(alvo)
    tarefa["existe"] = False  # alguém apagou a tarefa no Agendador

    estado = conferir()

    assert (estado["mode"], estado["reason"]) == ("none", "a tarefa agendada sumiu")
    assert json.loads((counter_agent.INSTALL_DIR / "inicio-automatico.json").read_text())["mode"] == "none"


def test_health_e_telemetria_dizem_o_modo_so_ao_servidor_que_aceita(monkeypatch):
    _api()
    monkeypatch.setattr(counter_agent, "INICIO_AUTOMATICO", {"mode": "none", "reason": "x", "checked_at": "y"})
    config = counter_agent.AgentConfig.from_dict({"queue": "TM-T20", "token": "token-de-teste-com-tamanho",
                                                  "server_url": "https://api.exemplo.test", "station_ref": "pdv-main",
                                                  "agent_id": "balcao", "relay_token": "relay-de-teste-com-tamanho"})
    aceita = {"autostart": False}
    atualizador = SimpleNamespace(conhece_o_servidor=lambda: False, servidor_aceita=lambda campo: aceita.get(campo, False))
    worker = counter_agent.RelayWorker(config, journal=None, atualizador=atualizador)

    assert "autostart" not in worker._metadata()  # servidor que não disse aceitar recusaria o campo
    aceita["autostart"] = True
    assert worker._metadata()["autostart"]["mode"] == "none"

    monkeypatch.setattr(counter_agent, "probe_queue", lambda queue: {"ok": True, "accepting": True, "reason": ""})
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), type("Bound", (counter_agent.CounterAgentHandler,), {"config": config}))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{httpd.server_address[1]}/health", timeout=5) as resposta:
            assert json.load(resposta)["autostart"] == {"mode": "none", "reason": "x", "checked_at": "y"}
    finally:
        httpd.shutdown()
        httpd.server_close()
