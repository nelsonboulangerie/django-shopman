"""O byte do sensor só sai válido da fonte, e só o pino da gaveta mede (L185, caso B do L183).

A medição gravava o XOR do byte inteiro, e byte que não é status passava cru por um
caminho e não por outro. Aqui o mesmo byte inválido entra pela impressora (um pty de
verdade no Linux, a DLL dublada no Windows) e nenhum caminho o recebe: `/drawer`,
`/drawer/calibrate`, `--drawer-status` e a medição sozinha a cada pulso.
"""

from __future__ import annotations

import ctypes
import json
import os
import pty
import select
import sys
import threading
import time
import tty
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent))

import counter_agent  # noqa: E402
from counter_agent import AgentConfig, CounterAgentHandler  # noqa: E402
from test_trava_da_gaveta import ABERTA, FECHADA, ORIGIN, TOKEN, _chamar  # noqa: E402

MEDIDO = {"query": 1, "mask": 0x04, "closed_value": 0x04}
LIXO = 0x02  # bit 4 desligado: não é status ESC/POS


@pytest.fixture
def agente(monkeypatch, tmp_path):
    """Sobe o agente de verdade com a medição dada; devolve a base e o `agent.json`."""
    servidores = []
    cfg = tmp_path / "agent.json"
    monkeypatch.setattr(counter_agent, "DEFAULT_CONFIG_PATH", cfg)
    monkeypatch.setattr(counter_agent, "probe_queue", lambda queue: {"ok": True, "accepting": True, "reason": ""})
    monkeypatch.setattr(counter_agent, "_ESPERA_DO_PULSO", 0.01)

    def subir(medida=None):
        raw = {"queue": "TM-T20", "token": TOKEN, "allowed_origins": [ORIGIN]}
        cfg.write_text(json.dumps({**raw, "drawer_status": medida} if medida else raw))
        handler = type("Bound", (CounterAgentHandler,), {"config": AgentConfig.from_dict(json.loads(cfg.read_text()))})
        servidores.append(ThreadingHTTPServer(("127.0.0.1", 0), handler))
        threading.Thread(target=servidores[-1].serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{servidores[-1].server_address[1]}"

    yield subir, cfg
    for httpd in servidores:
        httpd.shutdown()


@pytest.fixture
def impressora_linux(monkeypatch):
    """Uma impressora do outro lado de um pty: responde a cada `DLE EOT n` com `responde[0](n)`."""
    mestre, escravo = pty.openpty()
    tty.setraw(escravo)
    responde = [lambda n: FECHADA]
    parar = threading.Event()

    def atender():
        while not parar.is_set():
            if select.select([mestre], [], [], 0.05)[0]:
                pedido = os.read(mestre, 3)
                if pedido[:2] == b"\x10\x04":
                    os.write(mestre, bytes([responde[0](pedido[2])]))

    threading.Thread(target=atender, daemon=True).start()
    monkeypatch.setattr(counter_agent, "IS_WINDOWS", False)
    caminho = Path(os.ttyname(escravo))  # o sensor da gaveta pode ler depois que o teste fecha o pty
    monkeypatch.setattr(counter_agent, "_dispositivos_possiveis", lambda: [caminho])
    yield responde
    parar.set()
    time.sleep(0.1)
    os.close(mestre)
    os.close(escravo)


def _windows_falso(monkeypatch, spooler, usb):
    """A DLL do Windows dublada: `spooler()` e `usb()` dão o byte cru da impressora (`None`: nada)."""

    def devolve(fonte, buf, lido):
        byte = fonte()
        if byte is None:
            return False
        ctypes.memmove(buf, bytes([byte]), 1)
        lido._obj.value = 1
        return True

    def ok(*_):
        return True

    dlls = {
        "winspool.drv": SimpleNamespace(
            OpenPrinterW=lambda *a: True, StartDocPrinterW=lambda *a: 1, StartPagePrinter=ok,
            EndPagePrinter=lambda *a: True, EndDocPrinter=lambda *a: True, ClosePrinter=lambda *a: True,
            GetPrinterW=lambda *a: False, WritePrinter=lambda *a: True, ReadPrinter=lambda h, buf, n, lido: devolve(spooler, buf, lido),
        ),
        "kernel32": SimpleNamespace(
            CreateFileW=lambda *a: 7, WriteFile=lambda *a: True, CloseHandle=lambda *a: True,
            ReadFile=lambda h, buf, n, lido, ov: devolve(usb, buf, lido),
        ),
    }
    monkeypatch.setattr(ctypes, "WinDLL", lambda nome, **k: dlls[nome], raising=False)
    monkeypatch.setattr(counter_agent, "_caminho_usb_windows", lambda: ("USB001", ""))
    monkeypatch.setattr(counter_agent, "_caminho_do_windows", "spooler", raising=False)
    monkeypatch.setattr(counter_agent, "IS_WINDOWS", True)


def _enters(monkeypatch, gaveta: dict) -> None:
    """O `--drawer-status`: o primeiro Enter é com a gaveta fechada, o segundo aberta."""
    enters = iter((False, True))
    monkeypatch.setattr("builtins.input", lambda _: gaveta.update(aberta=next(enters)) or "")


def test_byte_que_nao_e_status_nao_chega_a_nenhum_caminho(monkeypatch, agente, impressora_linux, capsys):
    subir, cfg = agente
    impressora_linux[0] = lambda n: LIXO
    corpo = _chamar(subir(MEDIDO), "/drawer")[1]
    assert (corpo["known"], corpo["calibrated"]) == (False, True) and "status" in corpo["reason"], corpo

    corpo = _chamar(subir(), "/drawer/calibrate", {"token": TOKEN, "step": "closed"})[1]
    assert (corpo["ok"], corpo["readable"]) == (False, False), corpo

    _enters(monkeypatch, {})
    assert counter_agent.drawer_status([]) == 1
    assert "respondeu:" not in capsys.readouterr().out, "o --drawer-status leu o byte inválido como status"

    gaveta = {"aberta": False}  # a medição sozinha: fechada antes do pulso, lixo depois
    impressora_linux[0] = lambda n: LIXO if gaveta["aberta"] else FECHADA
    monkeypatch.setattr(counter_agent, "send_raw", lambda payload, *, queue, title="": gaveta.update(aberta=True) or "j")
    base = subir()
    for _ in (1, 2):
        gaveta["aberta"] = False
        assert _chamar(base, "/kick", {"token": TOKEN, "reason": "sale"})[0] == 200
        time.sleep(0.4)
    trava = _chamar(base, "/health")[1]["drawer_lock"]
    assert (trava["calibrated"], trava["unreadable"]) == (False, True), trava
    assert "drawer_status" not in json.loads(cfg.read_text())


def test_so_o_pino_da_gaveta_mede_pela_impressora_de_verdade(monkeypatch, agente, impressora_linux):
    """Outro bit muda junto (impressora ocupada): isso não é a gaveta e não arma."""
    subir, cfg = agente
    gaveta = {"aberta": False}
    impressora_linux[0] = lambda n: (FECHADA | 0x08) if gaveta["aberta"] else FECHADA
    monkeypatch.setattr(counter_agent, "send_raw", lambda payload, *, queue, title="": gaveta.update(aberta=True) or "j")
    base = subir()
    for _ in (1, 2):
        gaveta["aberta"] = False
        assert _chamar(base, "/kick", {"token": TOKEN, "reason": "sale"})[0] == 200
        time.sleep(0.4)
    assert _chamar(base, "/health")[1]["drawer_lock"]["calibrated"] is False, "armou num bit que não é a gaveta"
    gaveta["aberta"] = False
    base = subir()
    assert _chamar(base, "/drawer/calibrate", {"token": TOKEN, "step": "closed"})[1]["ok"] is True
    gaveta["aberta"] = True
    corpo = _chamar(base, "/drawer/calibrate", {"token": TOKEN, "step": "open"})[1]
    assert corpo["ok"] is False and "pino da gaveta" in corpo["reason"] and "igual" not in corpo["reason"], corpo


def test_medicao_antiga_e_desarmada_pelos_dois_caminhos(agente, impressora_linux):
    """"Armada" é uma definição só: `/health` e `/drawer` dizem o mesmo da medição de outro bit."""
    subir, _cfg = agente
    base = subir({"query": 1, "mask": 0x08, "closed_value": 0})
    assert _chamar(base, "/health")[1]["drawer_lock"]["calibrated"] is False, "o /health diz armada sem o pino"
    corpo = _chamar(base, "/drawer")[1]
    assert (corpo["known"], corpo["calibrated"]) == (False, False) and "Meça a gaveta de novo" in corpo["reason"], corpo
    assert AgentConfig(queue="TM-T20", token=TOKEN, drawer_status=MEDIDO).estado_da_gaveta(LIXO) is None


def test_windows_byte_invalido_do_spooler_tenta_o_usb_em_todo_caminho(monkeypatch, agente, capsys):
    subir, cfg = agente
    gaveta = {"aberta": False}
    _windows_falso(monkeypatch, spooler=lambda: LIXO, usb=lambda: ABERTA if gaveta["aberta"] else FECHADA)
    corpo = _chamar(subir(MEDIDO), "/drawer")[1]
    assert (corpo.get("known"), corpo.get("open")) == (True, False), corpo

    _enters(monkeypatch, gaveta)
    assert counter_agent._drawer_status_windows() == 0, capsys.readouterr().out
    assert json.loads(cfg.read_text())["drawer_status"] == MEDIDO

    gaveta["aberta"] = False
    base = subir()
    assert _chamar(base, "/drawer/calibrate", {"token": TOKEN, "step": "closed"})[1]["ok"] is True
    gaveta["aberta"] = True
    assert _chamar(base, "/drawer/calibrate", {"token": TOKEN, "step": "open"})[1]["ok"] is True


def test_windows_spooler_mudo_custa_um_prazo_so_uma_vez(monkeypatch):
    """A fila simulada: o spooler sem volta devolve vazio até o prazo; o USB responde."""
    perguntas = []
    _windows_falso(monkeypatch, spooler=lambda: perguntas.append("spooler"), usb=lambda: FECHADA)
    config = AgentConfig(queue="TM-T20", token=TOKEN)
    for prazo in (1.5, 0.3, 0.3):
        inicio = time.monotonic()
        assert counter_agent._ler_estado(config, query=b"\x10\x04\x01") == (FECHADA, "")
        assert time.monotonic() - inicio < prazo, f"a leitura levou {time.monotonic() - inicio:.1f} s"
