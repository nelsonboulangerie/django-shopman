"""Sem `--pair` o agente instala a gaveta e a impressão e NUNCA diz "Ligado" (#5750, DEV-2026-1572).

O #5747 fez a página e o `.cmd` avisarem quando o instalador vai sem o código de ligação. Aqui a prova do lado do
agente: rodado sem o código, ele diz numa frase de tela que os tablets ainda não foram ligados e como ligar.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import counter_agent  # noqa: E402

TOKEN = "token-de-teste-com-tamanho-suficiente"
FRASE = "Tablets ainda NÃO ligados: faltou o código de ligação."
SEM_PAIR = ["--install", "--queue", "EPSON TM-T20", "--origin", "https://pdv.boulangerie.com.br", "--token", TOKEN,
            "--terminal", "PDV principal"]


def _install(monkeypatch, tmp_path, *argv) -> int:
    for nome, valor in {
        "IS_WINDOWS": False, "IS_MACOS": False, "INSTALL_DIR": tmp_path / "inst", "LEGACY_CONFIG_PATHS": (),
        "DEFAULT_CONFIG_PATH": tmp_path / "agent.json", "list_queues": lambda: ["EPSON TM-T20"],
        "stop_legacy_service": lambda: None, "_autostart_linux": lambda target: None,
        "_wait_until_listening": lambda config, **kw: {"ok": True, "build": counter_agent.build_id()},
    }.items():
        monkeypatch.setattr(counter_agent, nome, valor)
    monkeypatch.setattr(counter_agent.shutil, "which", lambda name: f"/usr/bin/{name}")
    return counter_agent.install(list(argv))


def test_sem_pair_instala_a_gaveta_e_diz_que_os_tablets_nao_foram_ligados(monkeypatch, capsys, tmp_path):
    result = _install(monkeypatch, tmp_path, *SEM_PAIR)

    out = capsys.readouterr().out
    assert result == 0, out
    assert (tmp_path / "inst" / "counter_agent.py").is_file(), "a gaveta e a impressão não foram instaladas"
    assert json.loads((tmp_path / "agent.json").read_text(encoding="utf-8"))["token"] == TOKEN
    assert FRASE in out, out
    assert "Admin › Caixa › Terminais › PDV principal › Baixar o agente e ver como instalar" in out, out
    assert "Ligado" not in out, out
    assert "já funcionam" not in out, out
    assert "Reserva ligada" not in out, out
    assert "\u2014" not in out and "\u2013" not in out, "travessão em texto visível"


def test_sem_pair_com_dados_parciais_do_relay_nao_diz_ligado(monkeypatch, capsys, tmp_path):
    """Achado do revisor: `--server-url` sem `--pair` tem motivo de reserva desligada e também não diz "Ligado"."""
    result = _install(
        monkeypatch, tmp_path, *SEM_PAIR, "--server-url", "https://api.exemplo.com.br", "--station", "pdv-main",
        "--agent-id", "a1",
    )

    out = capsys.readouterr().out
    assert result == 0, out
    assert FRASE in out, out
    assert "Ligado" not in out, out
    assert "A RESERVA NÃO LIGOU" in out, out


def test_com_pair_o_ligado_continua_dito(monkeypatch, capsys, tmp_path):
    """Contraprova: o aviso dos tablets é só do caminho sem código; com a reserva configurada, "Ligado" segue."""
    counter_agent.write_config(
        tmp_path / "agent.json", queue="EPSON TM-T20", origin="", token=TOKEN, server_url="https://api.boulangerie.com.br",
        station_ref="pdv-main", agent_id="a1", relay_token="8f3c6a52-1111-2222-3333-444455556666.segredo-do-servidor",
    )

    result = _install(monkeypatch, tmp_path, *SEM_PAIR)

    out = capsys.readouterr().out
    assert result == 0 and "✓ Ligado:" in out and FRASE not in out, out


def test_a_frase_e_a_mesma_do_instalador_cmd():
    """O agente é um arquivo solto e não importa o servidor: este teste lê o texto do `.cmd` e trava as duas pontas."""
    assert getattr(counter_agent, "TABLETS_NAO_LIGADOS", None) == FRASE
    cmd = Path(__file__).resolve().parents[2] / "shopman" / "backstage" / "projections" / "pos_agent.py"
    assert FRASE in cmd.read_text(encoding="utf-8"), "o .cmd do #5747 mudou a frase: alinhe o agente"
