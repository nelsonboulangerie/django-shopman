"""A trava da gaveta não mente nem cala, e o fato não some (L185; caso A do diagnóstico L183).

O dono, 22/12: "não tive sucesso no teste de vender com a gaveta aberta! não acusou nada".
"""

from __future__ import annotations

import json
import sys
import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

import counter_agent  # noqa: E402
from counter_agent import AgentConfig, CounterAgentHandler  # noqa: E402
from test_trava_da_gaveta import ABERTA, FECHADA, ORIGIN, TOKEN, _chamar  # noqa: E402
from test_trava_se_mede_sozinha import _esperar, _kick, _pulso_abre  # noqa: E402

MEDIDO = {"query": 1, "mask": 0x04, "closed_value": 0x04}
ANTIGA = {"query": 1, "mask": 0x08, "closed_value": 0}  # gravada antes do L185: não arma
FATOS = {
    "contradictions": 2, "contradicted_at": "2026-12-22T10:00:00.000Z",
    "unproven_count": 3, "unproven_at": "2026-12-22T09:00:00.000Z", "proved_at": "2026-12-22T08:00:00.000Z",
}
PRAZO_DA_TELA = 1.0  # `DRAWER_READ_TIMEOUT_MS` do PDV


@pytest.fixture
def balcao(monkeypatch, tmp_path):
    """Sobe o agente de verdade com a trava gravada; o sensor, cada teste dubla."""
    servidores = []

    def subir(medida=MEDIDO):
        cfg = tmp_path / "agent.json"
        cfg.write_text(json.dumps({"queue": "TM-T20", "token": TOKEN, "allowed_origins": [ORIGIN], "drawer_status": medida}))
        monkeypatch.setattr(counter_agent, "DEFAULT_CONFIG_PATH", cfg)
        monkeypatch.setattr(counter_agent, "probe_queue", lambda queue: {"ok": True, "accepting": True, "reason": ""})
        monkeypatch.setattr(counter_agent, "_ESPERA_DO_PULSO", 0.01)
        monkeypatch.setattr(counter_agent, "_JANELA_DA_PROVA", 0.6, raising=False)
        monkeypatch.setattr(counter_agent, "_INTERVALO_DO_SENSOR", 0.05, raising=False)
        handler = type("Bound", (CounterAgentHandler,), {"config": AgentConfig.from_dict(json.loads(cfg.read_text()))})
        servidores.append(ThreadingHTTPServer(("127.0.0.1", 0), handler))
        threading.Thread(target=servidores[-1].serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{servidores[-1].server_address[1]}", cfg

    yield subir
    for httpd in servidores:
        httpd.shutdown()


def _drawer(base: str) -> tuple[float, dict | None]:
    """Quanto o `/drawer` levou e o corpo; `None` se não respondeu."""
    inicio = time.monotonic()
    try:
        with urllib.request.urlopen(base + "/drawer", timeout=PRAZO_DA_TELA * 2) as resp:
            return time.monotonic() - inicio, json.loads(resp.read())
    except OSError:
        return time.monotonic() - inicio, None


def _na_hora(base: str) -> dict:
    levou, corpo = _drawer(base)
    assert corpo is not None and levou < PRAZO_DA_TELA * 0.8, f"o /drawer levou {levou:.1f} s"
    return corpo


def _trava(base: str) -> dict:
    return _chamar(base, "/health")[1]["drawer_lock"]


def test_caso_A_sensor_lento_o_drawer_responde_na_hora_e_ve_a_gaveta_aberta(monkeypatch, balcao):
    def lento(config, *, query):
        time.sleep(1.2)  # o spooler do Windows até a resposta
        return ABERTA, ""

    monkeypatch.setattr(counter_agent, "_ler_estado_sem_fila", lento)
    base, _cfg = balcao()
    respostas = []
    for _ in range(12):
        respostas.append(_na_hora(base))
        assert respostas[-1].get("open") is not False, "com a gaveta aberta, nunca 'fechada'"
        time.sleep(0.2)
    assert any(r.get("known") is True and r.get("open") is True for r in respostas), respostas
    assert all(r["known"] or (r["calibrated"] and r["reason"]) for r in respostas), "todo 'não sei' diz o motivo"
    assert all(r["age_ms"] <= 2500 for r in respostas if r["known"])


def test_caso_A_leitura_presa_vira_nao_sei_e_nao_segura_o_canal(monkeypatch, balcao):
    """`ReadPrinter` preso: "não sei" com o motivo, e a pergunta do papel não fica refém."""
    liberar = threading.Event()

    def presa(config, *, query):
        if query != counter_agent._status_query(1):
            return 0x12, ""  # papel, tampa e erro em ordem
        liberar.wait(10)
        return FECHADA, ""

    monkeypatch.setattr(counter_agent, "_ler_estado_sem_fila", presa)
    monkeypatch.setattr(counter_agent, "_PRAZO_DA_LEITURA", 0.4, raising=False)
    monkeypatch.setattr(counter_agent, "_ESPERA_DO_CANAL", 0.5, raising=False)
    base, _cfg = balcao()
    try:
        for _ in range(4):
            corpo = _na_hora(base)
            assert (corpo["known"], corpo["calibrated"]) == (False, True) and corpo["reason"], corpo
            time.sleep(0.3)
        monkeypatch.setattr(counter_agent, "_status_mudo_ate", 0.0)
        papel = []
        leitor = threading.Thread(target=lambda: papel.append(counter_agent._problema_da_impressora(None)))
        leitor.start()
        leitor.join(3)
        assert papel == [("", False)], "a pergunta do papel ficou presa atrás da leitura abandonada da gaveta"
        liberar.set()
        time.sleep(0.2)
        assert counter_agent._problema_da_impressora(None) == ("", True), "canal ocupado calou o status por 600 s"
    finally:
        liberar.set()


def test_trava_armada_que_nao_ve_a_gaveta_abrir_e_desmentida_ate_a_prova_boa(monkeypatch, balcao):
    gaveta = {"aberta": False, "sensor_travado": True}

    def sensor(config, *, query):
        return (FECHADA if gaveta["sensor_travado"] or not gaveta["aberta"] else ABERTA), ""

    monkeypatch.setattr(counter_agent, "_ler_estado", sensor)
    base, cfg = balcao()
    _pulso_abre(monkeypatch, gaveta)
    assert _kick(base) == 200
    assert _esperar(lambda: _trava(base).get("contradicted") is True), "a gaveta abriu, o sensor leu fechada, e ninguém soube"
    assert _trava(base)["contradictions"] == 1 and _trava(base)["contradicted_at"]
    corpo = _na_hora(base)
    assert (corpo["known"], corpo["calibrated"], corpo.get("contradicted")) == (False, True, True), corpo
    assert json.loads(cfg.read_text())["drawer_status"]["contradicted_at"], "a desconfiança sobrevive ao reinício"

    gaveta.update(aberta=False, sensor_travado=False)  # o cabo voltou: a próxima abertura prova
    assert _kick(base) == 200
    assert _esperar(lambda: _trava(base).get("contradicted") is False)
    assert _esperar(lambda: (_drawer(base)[1] or {}).get("open") is True)
    provada = json.loads(cfg.read_text())["drawer_status"]
    assert provada["proved_at"] > provada["contradicted_at"], "a prova boa não ficou no agent.json"
    assert _trava(base)["proved_at"] == provada["proved_at"]
    gaveta["aberta"] = False  # outra prova boa: `proved_at` não muda, a hora do desmentido fica
    assert _kick(base) == 200
    assert _esperar(lambda: (_drawer(base)[1] or {}).get("open") is True)
    assert json.loads(cfg.read_text())["drawer_status"] == provada
    gaveta["aberta"] = False  # medir de novo não apaga a contagem
    assert _chamar(base, "/drawer/calibrate", {"token": TOKEN, "step": "closed"})[1]["ok"] is True
    gaveta["aberta"] = True
    assert _chamar(base, "/drawer/calibrate", {"token": TOKEN, "step": "open"})[1]["ok"] is True
    assert _trava(base)["contradictions"] == 1, "a medição nova apagou a contagem"


def test_pulso_sem_leitura_nenhuma_e_fato_sem_prova_e_nao_desmente(monkeypatch, balcao):
    gaveta = {"aberta": False, "cabo_solto": True}

    def sensor(config, *, query):
        if gaveta["cabo_solto"] and gaveta["aberta"]:
            return None, "a impressora nao devolveu nada"
        return (ABERTA if gaveta["aberta"] else FECHADA), ""

    monkeypatch.setattr(counter_agent, "_ler_estado", sensor)
    base, cfg = balcao()
    _pulso_abre(monkeypatch, gaveta)
    assert _kick(base) == 200
    assert _esperar(lambda: _trava(base).get("unproven") is True, 5), "a abertura sem leitura ficou só no log"
    trava = _trava(base)
    assert (trava["unproven_count"], trava["contradicted"]) == (1, False) and trava["unproven_at"], trava
    assert json.loads(cfg.read_text())["drawer_status"]["unproven_count"] == 1
    gaveta.update(aberta=False, cabo_solto=False)
    assert _kick(base) == 200
    assert _esperar(lambda: _trava(base).get("unproven") is False, 5)
    assert _trava(base)["unproven_count"] == 1, "a contagem fica"


@pytest.mark.parametrize("caminho", ["tela", "terminal", "sozinha"])
def test_rearme_por_qualquer_caminho_leva_as_contagens_e_as_horas(monkeypatch, balcao, caminho):
    """Um só gravador do estado da gaveta: medir de novo, por onde for, não apaga o fato."""
    gaveta = {"aberta": False}
    monkeypatch.setattr(counter_agent, "_ler_estado", lambda config, *, query: ((ABERTA if gaveta["aberta"] else FECHADA), ""))
    base, cfg = balcao({**ANTIGA, **FATOS})
    if caminho == "tela":
        assert _chamar(base, "/drawer/calibrate", {"token": TOKEN, "step": "closed"})[1]["ok"] is True
        gaveta["aberta"] = True
        assert _chamar(base, "/drawer/calibrate", {"token": TOKEN, "step": "open"})[1]["ok"] is True
    elif caminho == "terminal":
        monkeypatch.setattr(counter_agent, "_ler_pelo_windows", lambda queue, query: counter_agent._ler_estado(None, query=query))
        enters = iter((False, True))
        monkeypatch.setattr("builtins.input", lambda _: gaveta.update(aberta=next(enters)) or "")
        assert counter_agent._drawer_status_windows() == 0
    else:
        _pulso_abre(monkeypatch, gaveta)
        for _ in (1, 2):
            gaveta["aberta"] = False
            assert _kick(base) == 200
            time.sleep(0.3)
    gravado = json.loads(cfg.read_text())["drawer_status"]
    assert gravado == {**MEDIDO, **FATOS}, f"o rearme pela {caminho} perdeu o fato: {gravado}"
    if caminho != "terminal":  # o terminal grava para o próximo início do agente
        trava = _trava(base)
        assert (trava["contradictions"], trava["unproven_count"], trava["contradicted"]) == (2, 3, True), trava


def test_calibracao_sem_leitura_valida_na_abertura_diz_o_motivo_do_leitor(monkeypatch, balcao):
    """Revisor do #5698: a abertura sem byte de status não é "responde igual"."""
    gaveta = {"aberta": False}
    lixo = (None, "a resposta 0x02 nao e status da impressora")
    monkeypatch.setattr(counter_agent, "_ler_estado", lambda config, *, query: lixo if gaveta["aberta"] else (FECHADA, ""))
    base, _cfg = balcao(ANTIGA)
    assert _chamar(base, "/drawer/calibrate", {"token": TOKEN, "step": "closed"})[1]["ok"] is True
    gaveta["aberta"] = True
    corpo = _chamar(base, "/drawer/calibrate", {"token": TOKEN, "step": "open"})[1]
    assert corpo["ok"] is False and corpo["reason"] == lixo[1], corpo
