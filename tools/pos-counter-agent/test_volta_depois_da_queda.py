"""A luz cai, o disco enche, o relógio erra: o agente volta com o pareamento e tenta de novo (DEV-2026-1914)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import counter_agent
import pytest

CONFIG = {
    "queue": "TM-T20", "token": "t" * 32, "drawer_status": {"query": 1}, "relay_token": "r" * 32,
    "server_url": "https://api.exemplo.test", "station_ref": "pdv-main", "agent_id": "balcao",
}


@pytest.mark.skipif(os.name == "nt", reason="o limite de tamanho do arquivo é do POSIX")
def test_disco_que_enche_no_meio_da_gravacao_nao_leva_o_pareamento(tmp_path):
    """O arquivo só aceita os primeiros bytes, como num disco que encheu ou numa queda no meio da gravação."""
    config = tmp_path / "agent.json"
    config.write_text(json.dumps(CONFIG), encoding="utf-8")
    roteiro = (
        "import resource, signal, counter_agent as agente\n"
        "signal.signal(signal.SIGXFSZ, signal.SIG_IGN)\n"
        "resource.setrlimit(resource.RLIMIT_FSIZE, (20, resource.RLIM_INFINITY))\n"
        "assert agente._gravar_a_gaveta({'proved_at': 'agora'}, None)[1] is False\n"
    )
    ambiente = {**os.environ, "COUNTER_AGENT_CONFIG": str(config), "PYTHONPATH": str(Path(__file__).parent)}
    gravou = subprocess.run([sys.executable, "-c", roteiro], env=ambiente, capture_output=True, text=True, timeout=60)
    assert gravou.returncode == 0, gravou.stderr

    texto = config.read_text(encoding="utf-8")
    assert texto == json.dumps(CONFIG), f"o agent.json ficou cortado, e o balcão perdeu o pareamento: {texto!r}"
    assert os.listdir(tmp_path) == ["agent.json"], "sobrou cópia do token na pasta"


def test_a_gravacao_que_deu_certo_guarda_a_gaveta_e_o_resto(tmp_path, monkeypatch):
    config = tmp_path / "agent.json"
    config.write_text(json.dumps(CONFIG), encoding="utf-8")
    monkeypatch.setattr(counter_agent, "DEFAULT_CONFIG_PATH", config)
    estado, gravou = counter_agent._gravar_a_gaveta({"proved_at": "agora"}, None)
    assert (estado, gravou) == ({"query": 1, "proved_at": "agora"}, True)
    assert json.loads(config.read_text(encoding="utf-8")) == {**CONFIG, "drawer_status": estado}


def test_o_boot_que_nao_acontece_diz_por_que_no_log(tmp_path):
    config, log = tmp_path / "agent.json", tmp_path / "counter-agent.log"
    config.write_text(json.dumps(CONFIG)[:40], encoding="utf-8")
    saiu = subprocess.run(
        [sys.executable, counter_agent.__file__, "--log-file", str(log)],
        env={**os.environ, "COUNTER_AGENT_CONFIG": str(config)}, capture_output=True, timeout=60,
    )
    assert saiu.returncode != 0
    escrito = log.read_text(encoding="utf-8")
    assert "não subiu" in escrito and str(config) in escrito, "o agente some no boot sem dizer por quê"


@pytest.mark.parametrize(("horas", "tenta"), [(-0.5, False), (-2, True), (24 * 365, True)])
def test_falha_gravada_com_o_relogio_errado_nao_para_a_atualizacao(tmp_path, horas, tenta):
    """`horas` à frente do relógio certo: a falha gravada com ele adiantado não pode valer até essa data."""
    pedidos: list[str] = []

    def get(config, path, *, limit, timeout=30.0):
        pedidos.append(path)
        return json.dumps({"build": "bbbbbbbb", "sha256": "b" * 64, "size": 10}).encode()

    estado = tmp_path / "update.json"
    quando = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + horas * 3600))
    estado.write_text(json.dumps({"last_attempt": {"to_build": "bbbbbbbb", "result": "failed", "at": quando}}))
    alvo = tmp_path / "counter_agent.py"
    alvo.write_text("# build atual\n")
    counter_agent.Atualizador(
        counter_agent.AgentConfig.from_dict(CONFIG), alvo=alvo, estado=estado, get=get
    ).verificar()
    assert (counter_agent.RELAY_RELEASE_SOURCE_PATH in pedidos) is tenta, pedidos
