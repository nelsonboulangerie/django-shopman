"""A trava da gaveta se liga pela tela do PDV, sem terminal (DEV-2026-1483).

A medição só existia como `--drawer-status` no terminal, fora da instalação, e
o dono vendeu com a gaveta aberta sem aviso. Aqui: a tela pede a leitura
fechada, abre a gaveta, pede a aberta; a trava vale na hora e sobrevive à
reinstalação.
"""

from __future__ import annotations

import json
import sys
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import counter_agent  # noqa: E402
from counter_agent import AgentConfig, CounterAgentHandler  # noqa: E402

TOKEN = "token-de-teste-com-tamanho-suficiente"
ORIGIN = "https://sistema.boulangerie.com.br"
#: O que a TM-T20 do balcão respondeu ao `DLE EOT 1`: fechada 0x16, aberta 0x12.
FECHADA, ABERTA = 0x16, 0x12


def _agente(monkeypatch, tmp_path, gaveta: dict):
    """Agente sem medição, com o sensor dublado pelo estado de `gaveta`."""
    cfg = tmp_path / "agent.json"
    cfg.write_text(json.dumps({"queue": "TM-T20", "token": TOKEN, "allowed_origins": [ORIGIN]}))
    monkeypatch.setattr(counter_agent, "DEFAULT_CONFIG_PATH", cfg)
    monkeypatch.setattr(counter_agent, "probe_queue", lambda queue: {"ok": True, "accepting": True, "reason": ""})

    def ler(config, *, query):
        if gaveta.get("sem_resposta"):
            return None, "a impressora nao devolveu nada"
        if query != counter_agent._status_query(1):
            return 0x12, ""
        return (ABERTA if gaveta["aberta"] else FECHADA), ""

    monkeypatch.setattr(counter_agent, "_ler_estado", ler)
    config = AgentConfig.from_dict({**json.loads(cfg.read_text()), "port": 0})
    handler = type("Bound", (CounterAgentHandler,), {"config": config})
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"http://127.0.0.1:{httpd.server_address[1]}", cfg


def _chamar(base: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    """Status e corpo, sem lançar: no main a rota não existe e o 404 é a prova."""
    dados = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=dados, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def test_a_tela_mede_a_gaveta_e_a_trava_liga_na_hora(monkeypatch, tmp_path):
    gaveta = {"aberta": False}
    httpd, base, cfg = _agente(monkeypatch, tmp_path, gaveta)
    try:
        assert _chamar(base, "/health")[1]["drawer_lock"]["calibrated"] is False

        status, corpo = _chamar(base, "/drawer/calibrate", {"token": TOKEN, "step": "closed"})
        assert (status, corpo.get("ok")) == (200, True), corpo
        gaveta["aberta"] = True  # a tela abriu a gaveta pelo livro-caixa
        status, corpo = _chamar(base, "/drawer/calibrate", {"token": TOKEN, "step": "open"})
        assert (status, corpo.get("ok")) == (200, True), corpo

        # Sem reiniciar: a próxima leitura já sabe, e sabe a polaridade certa.
        assert {"known": True, "calibrated": True, "open": True, "raw": "0x12"}.items() <= _chamar(base, "/drawer")[1].items()
        gaveta["aberta"] = False
        from test_trava_se_mede_sozinha import _esperar  # o sensor lê em segundo plano

        assert _esperar(lambda: _chamar(base, "/drawer")[1]["open"] is False)
        assert _chamar(base, "/health")[1]["drawer_lock"]["calibrated"] is True
        # E fica gravada no balcão: o próximo início do agente já sobe armado.
        assert json.loads(cfg.read_text())["drawer_status"] == {"query": 1, "mask": 0x04, "closed_value": 0x04}
    finally:
        httpd.shutdown()


def test_gaveta_que_nao_muda_a_resposta_diz_que_nao_da_e_nao_grava(monkeypatch, tmp_path):
    gaveta = {"aberta": False}
    httpd, base, cfg = _agente(monkeypatch, tmp_path, gaveta)
    try:
        assert _chamar(base, "/drawer/calibrate", {"token": TOKEN, "step": "closed"})[0] == 200
        status, corpo = _chamar(base, "/drawer/calibrate", {"token": TOKEN, "step": "open"})  # nada mudou
        assert (status, corpo.get("ok"), corpo.get("readable")) == (200, False, False), corpo
        assert "igual" in corpo["reason"]
        assert "drawer_status" not in json.loads(cfg.read_text())
        assert _chamar(base, "/drawer")[1]["calibrated"] is False
        gaveta["sem_resposta"] = True  # impressora muda: o motivo chega inteiro
        corpo = _chamar(base, "/drawer/calibrate", {"token": TOKEN, "step": "closed"})[1]
        assert (corpo.get("ok"), corpo.get("reason")) == (False, "a impressora nao devolveu nada"), corpo
    finally:
        httpd.shutdown()


def test_medir_pede_o_token_e_a_ordem_dos_dois_tempos(monkeypatch, tmp_path):
    httpd, base, _cfg = _agente(monkeypatch, tmp_path, {"aberta": False})
    try:
        assert _chamar(base, "/drawer/calibrate", {"token": "errado", "step": "closed"})[0] == 401
        assert _chamar(base, "/drawer/calibrate", {"token": TOKEN, "step": "open"})[0] == 409
        assert _chamar(base, "/drawer/calibrate", {"token": TOKEN, "step": "outro"})[0] == 400
    finally:
        httpd.shutdown()


def test_reinstalar_nao_apaga_a_medicao(tmp_path):
    """O instalador do Admin passa por cima da config: a medição feita no balcão fica."""
    path = tmp_path / "agent.json"
    medida = {"query": 1, "mask": 4, "closed_value": 4}
    path.write_text(json.dumps({"queue": "TM-T20", "token": TOKEN, "allowed_origins": [], "drawer_status": medida}))

    config, _ = counter_agent.write_config(path, queue="TM-T20", origin=ORIGIN, token="token-novo-do-admin-bem-comprido")

    assert config["drawer_status"] == medida
    assert json.loads(path.read_text())["drawer_status"] == medida
