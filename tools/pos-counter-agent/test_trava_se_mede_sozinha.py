"""A trava da gaveta se mede sozinha a cada abertura pelo sistema (DEV-2026-1493).

O dono, 21/12: "em tese, acusou a trava da gaveta, mas... não travou bulhufas...
aceitou vender com a gaveta aberta, sem qualquer objeção!". Um aviso que deixa
vender não é trava. Quem abre a gaveta é o sistema (venda em dinheiro, "Abrir
para testar"): o agente lê o sensor antes e depois do pulso e, com duas aberturas
que concordam, arma a trava sem ninguém tocar em nada. Sensor mudo ou parado é
dito, nunca calado.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import counter_agent  # noqa: E402
from test_trava_da_gaveta import TOKEN, _agente, _chamar  # noqa: E402


def _kick(base: str) -> int:
    return _chamar(base, "/kick", {"token": TOKEN, "reason": "sale"})[0]


def _esperar(condicao, segundos: float = 3.0) -> bool:
    fim = time.monotonic() + segundos
    while time.monotonic() < fim:
        if condicao():
            return True
        time.sleep(0.02)
    return False


def _pulso_abre(monkeypatch, gaveta: dict) -> list[bytes]:
    """O spooler falso: o pulso abre a gaveta, como a gaveta de verdade."""
    pulsos: list[bytes] = []

    def send_raw(payload, *, queue, title=""):
        pulsos.append(payload)
        gaveta["aberta"] = True
        return "job-1"

    monkeypatch.setattr(counter_agent, "send_raw", send_raw)
    monkeypatch.setattr(counter_agent, "_ESPERA_DO_PULSO", 0.01, raising=False)
    return pulsos


def test_duas_aberturas_pelo_sistema_armam_a_trava_sem_ninguem_tocar(monkeypatch, tmp_path):
    gaveta = {"aberta": False}
    httpd, base, cfg = _agente(monkeypatch, tmp_path, gaveta)
    _pulso_abre(monkeypatch, gaveta)
    try:
        assert _kick(base) == 200  # venda 1 em dinheiro
        assert _esperar(lambda: gaveta["aberta"])
        time.sleep(0.2)
        assert _chamar(base, "/health")[1]["drawer_lock"]["calibrated"] is False, "uma abertura só não arma"
        gaveta["aberta"] = False  # o operador fecha

        assert _kick(base) == 200  # venda 2 em dinheiro
        assert _esperar(lambda: _chamar(base, "/health")[1]["drawer_lock"]["calibrated"] is True), (
            "duas aberturas pelo sistema que concordam têm de armar a trava"
        )
        # A gaveta segue aberta: a próxima venda é barrada pela leitura.
        assert {"known": True, "calibrated": True, "open": True, "raw": "0x12"}.items() <= _chamar(base, "/drawer")[1].items()
        gaveta["aberta"] = False
        assert _esperar(lambda: _chamar(base, "/drawer")[1]["open"] is False)
        assert json.loads(cfg.read_text())["drawer_status"] == {"query": 1, "mask": 0x04, "closed_value": 0x04}
    finally:
        httpd.shutdown()


def test_gaveta_ja_aberta_antes_do_pulso_nao_ensina_nada(monkeypatch, tmp_path):
    """Antes e depois iguais não é medida: a gaveta podia estar aberta antes."""
    gaveta = {"aberta": True}
    httpd, base, cfg = _agente(monkeypatch, tmp_path, gaveta)
    _pulso_abre(monkeypatch, gaveta)
    try:
        assert _kick(base) == 200
        assert _kick(base) == 200
        assert _esperar(lambda: _chamar(base, "/health")[1]["drawer_lock"].get("unchanged") == 2)
        saude = _chamar(base, "/health")[1]["drawer_lock"]
        assert saude["calibrated"] is False
        assert "drawer_status" not in json.loads(cfg.read_text())
    finally:
        httpd.shutdown()


def test_sensor_mudo_e_dito_e_o_pulso_para_de_esperar_por_ele(monkeypatch, tmp_path):
    gaveta = {"aberta": False, "sem_resposta": True}
    httpd, base, _cfg = _agente(monkeypatch, tmp_path, gaveta)
    pulsos = _pulso_abre(monkeypatch, gaveta)
    leituras = []
    ler = counter_agent._ler_estado

    def contando(config, *, query):
        leituras.append(query)
        return ler(config, query=query)

    monkeypatch.setattr(counter_agent, "_ler_estado", contando)
    try:
        assert _kick(base) == 200
        assert _chamar(base, "/health")[1]["drawer_lock"].get("unreadable") is False, "uma falha só não condena"
        assert _kick(base) == 200
        assert _chamar(base, "/health")[1]["drawer_lock"].get("unreadable") is True
        antes = len(leituras)
        assert _kick(base) == 200
        time.sleep(0.1)
        assert len(leituras) == antes, "sensor que não responde não atrasa mais o pulso"
        assert len(pulsos) == 3, "a gaveta abre do mesmo jeito"
    finally:
        httpd.shutdown()


def test_estacao_medida_nao_espera_o_sensor_antes_do_pulso(monkeypatch, tmp_path):
    """A estação medida não lê antes do pulso: o sensor lento não segura a gaveta."""
    gaveta = {"aberta": False}
    httpd, base, _cfg = _agente(monkeypatch, tmp_path, gaveta)
    pulsos = _pulso_abre(monkeypatch, gaveta)
    ler = counter_agent._ler_estado
    try:
        assert _chamar(base, "/drawer/calibrate", {"token": TOKEN, "step": "closed"})[1]["ok"] is True
        gaveta["aberta"] = True
        assert _chamar(base, "/drawer/calibrate", {"token": TOKEN, "step": "open"})[1]["ok"] is True
        gaveta["aberta"] = False

        def lento(config, *, query):
            time.sleep(1.5)
            return ler(config, query=query)

        monkeypatch.setattr(counter_agent, "_ler_estado", lento)
        inicio = time.monotonic()
        assert _kick(base) == 200
        assert time.monotonic() - inicio < 0.5, "a estação medida esperou o sensor antes do pulso"
        assert len(pulsos) == 1
    finally:
        httpd.shutdown()


def test_sensor_lento_nao_segura_a_gaveta(monkeypatch, tmp_path):
    """O PDV espera o /kick por 3 s: a leitura antes do pulso desiste antes disso."""
    gaveta = {"aberta": False}
    httpd, base, _cfg = _agente(monkeypatch, tmp_path, gaveta)
    pulsos = _pulso_abre(monkeypatch, gaveta)

    def lento(config, *, query):
        time.sleep(5)
        return None, "a impressora nao devolveu nada"

    monkeypatch.setattr(counter_agent, "_ler_estado", lento)
    try:
        inicio = time.monotonic()
        assert _kick(base) == 200
        assert time.monotonic() - inicio < 2.0, "a leitura do sensor atrasou a gaveta"
        assert len(pulsos) == 1
    finally:
        httpd.shutdown()


def test_sensor_que_responde_antes_e_cala_depois_tambem_nao_informa(monkeypatch, tmp_path):
    gaveta = {"aberta": False}
    httpd, base, _cfg = _agente(monkeypatch, tmp_path, gaveta)
    _pulso_abre(monkeypatch, gaveta)
    ler = counter_agent._ler_estado

    def cala_com_a_gaveta_aberta(config, *, query):
        return (None, "sem resposta") if gaveta["aberta"] else ler(config, query=query)

    monkeypatch.setattr(counter_agent, "_ler_estado", cala_com_a_gaveta_aberta)
    try:
        for _ in (1, 2):
            gaveta["aberta"] = False
            assert _kick(base) == 200
            time.sleep(0.2)
        assert _chamar(base, "/health")[1]["drawer_lock"].get("unreadable") is True
        # Medir na mão, com o sensor consertado, apaga o "não informa".
        monkeypatch.setattr(counter_agent, "_ler_estado", ler)
        gaveta["aberta"] = False
        assert _chamar(base, "/drawer/calibrate", {"token": TOKEN, "step": "closed"})[1]["ok"] is True
        gaveta["aberta"] = True
        assert _chamar(base, "/drawer/calibrate", {"token": TOKEN, "step": "open"})[1]["ok"] is True
        saude = _chamar(base, "/health")[1]["drawer_lock"]
        assert (saude["calibrated"], saude["unreadable"]) == (True, False)
    finally:
        httpd.shutdown()
