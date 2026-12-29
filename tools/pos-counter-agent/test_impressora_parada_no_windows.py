"""Impressora desligada ou pausada no Windows: nada fica guardado para sair sozinho depois (DEV-2026-1896).

O spooler aceita trabalho com a impressora fora do ar. O agente respondia que deu certo, e o pulso guardado
abria a gaveta quando ela voltava. Aqui o winspool é dublado e guarda o que recebe, como o de verdade.
"""

from __future__ import annotations

import base64
import ctypes
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from types import SimpleNamespace

import counter_agent
import pytest

TOKEN = "token-de-teste-com-tamanho"
PONTEIRO = ctypes.sizeof(ctypes.c_void_p)
#: ``(status, atributos)`` do GetPrinter, medidos num Windows de verdade na CI (28/12/2026).
PARADAS = {"pausada": (0x01, 0x44), "sem cabo": (0x00, 0x444), "fora do ar": (0x80, 0x44)}


@pytest.fixture
def windows(monkeypatch):
    fila = SimpleNamespace(estado=(0x00, 0x44), guardados=[])

    def get_printer(handle, nivel, buffer, tamanho, precisa):
        status, atributos = fila.estado
        dados = status.to_bytes(4, "little") if nivel == 6 else bytes(2 * PONTEIRO) + atributos.to_bytes(4, "little")
        precisa._obj.value = len(dados)
        if buffer is None:
            return False
        ctypes.memmove(buffer, dados, len(dados))
        return True

    def comeca(handle, nivel, documento):
        fila.guardados.append(documento._obj.pDocName)
        return len(fila.guardados)

    def escreve(handle, buffer, tamanho, escritos):
        escritos._obj.value = tamanho
        return True

    def certo(*_):
        return True

    winspool = SimpleNamespace(
        OpenPrinterW=lambda *_: True, ClosePrinter=lambda *_: True, StartPagePrinter=lambda *_: True,
        EndPagePrinter=lambda *_: True, EndDocPrinter=lambda *_: True, ReadPrinter=lambda *_: False,
        GetJobW=certo, GetPrinterW=get_printer, StartDocPrinterW=comeca, WritePrinter=escreve,
    )
    monkeypatch.setattr(ctypes, "WinDLL", lambda nome, **_: winspool, raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 0, raising=False)
    monkeypatch.setattr(counter_agent, "IS_WINDOWS", True)
    monkeypatch.setattr(counter_agent, "_caminho_do_windows", "spooler")
    monkeypatch.setattr(counter_agent, "_status_mudo_ate", 0.0)
    monkeypatch.setattr(counter_agent, "_PRAZO_DO_CAMINHO", 0.05)
    monkeypatch.setattr(counter_agent, "_ler_pino_usb_windows", lambda **_: (None, "sem USB"))
    return fila


@pytest.fixture
def pede(windows):
    config = counter_agent.AgentConfig.from_dict({"queue": "TM-T20", "token": TOKEN})
    handler = type("H", (counter_agent.CounterAgentHandler,), {"config": config})
    servidor = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=servidor.serve_forever, daemon=True).start()

    def chama(rota: str, corpo: dict | None = None) -> tuple[int, dict]:
        dados = None if corpo is None else json.dumps({"token": TOKEN, **corpo}).encode()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{servidor.server_address[1]}{rota}", dados, 10) as resposta:
                return resposta.status, json.loads(resposta.read())
        except urllib.error.HTTPError as recusa:
            return recusa.code, json.loads(recusa.read())

    yield chama
    servidor.shutdown()
    servidor.server_close()


PAPEL = {"title": "comprovante", "payload_b64": base64.b64encode(b"ola\n").decode()}


@pytest.mark.parametrize("parada", PARADAS)
def test_gaveta_e_papel_sao_recusados_e_nada_fica_na_fila(windows, pede, parada):
    windows.estado = PARADAS[parada]

    gaveta, resposta = pede("/kick", {"reason": "venda"})
    assert windows.guardados == [], "o pulso ficou guardado e abre a gaveta sozinho quando a impressora voltar"
    assert gaveta == 502 and "tente de novo" in resposta["detail"], resposta

    papel, resposta = pede("/print", PAPEL)
    assert papel in (409, 502) and "tente de novo" in resposta["detail"], resposta
    assert windows.guardados == []

    saude = pede("/health")[1]
    assert (saude["ok"], saude["reason"]) == (False, resposta["detail"]), "o /health diz pronta com ela parada"


def test_a_impressora_voltou_e_tudo_volta_a_sair(windows, pede):
    windows.estado = PARADAS["sem cabo"]
    pede("/print", PAPEL)
    windows.estado = (0x00, 0x44)

    assert pede("/health")[1]["ok"] is True
    assert pede("/kick", {"reason": "venda"})[0] == 200
    assert "gaveta:venda" in windows.guardados


def test_o_sensor_da_gaveta_nao_enche_a_fila_da_impressora_parada(windows):
    windows.estado = PARADAS["sem cabo"]
    byte, motivo = counter_agent._ler_pino_windows("TM-T20", timeout=0.01)
    assert windows.guardados == [], "cada leitura do sensor ficou guardada na fila"
    assert byte is None and "tente de novo" in motivo


def test_o_trabalho_do_tablet_volta_como_falha_e_nao_como_impresso(windows):
    windows.estado = PARADAS["pausada"]
    try:
        counter_agent.send_raw(b"ola", queue="TM-T20", title="via cozinha")
    except counter_agent.SpoolerError as recusa:
        assert not isinstance(recusa, counter_agent.SpoolerUncertainError), "é falha certa: pode repetir"
    assert windows.guardados == [], "o tablet leu que imprimiu, e o papel ficou guardado na fila"
