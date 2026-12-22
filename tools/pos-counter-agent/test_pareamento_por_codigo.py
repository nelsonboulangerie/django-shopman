"""O comando completo liga a reserva com um código de uma vez, sem colar segredo (DEV-2026-1508).

No balcão Windows o dono rodou o comando do Admin, colou o segredo no prompt
oculto e levou duas vezes "relay requer URL HTTPS sem credenciais e token com ao
menos 16 caracteres": o console entregou um texto curto, a frase culpava a URL,
e a instalação inteira abortava, gaveta junto. Aqui o comando leva o código, o
instalador o troca pela credencial sem perguntar nada, e, se a troca falhar,
a gaveta e a impressão se instalam assim mesmo, com a causa exata e o caminho do
Admin para gerar outro.
"""

from __future__ import annotations

import builtins
import io
import json
import sys
import urllib.error
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

import counter_agent  # noqa: E402

TOKEN = "token-de-teste-com-tamanho-suficiente"
ORIGIN = "https://pdv.boulangerie.com.br"
SERVER = "https://api.boulangerie.com.br"
CODE = "codigo-de-uma-vez-1234"
BEARER = "8f3c6a52-1111-2222-3333-444455556666.segredo-que-o-servidor-devolveu"


def _install(monkeypatch, tmp_path, responder):
    """Roda o instalador como o dono rodou, com o servidor do pareamento dublado."""
    monkeypatch.setattr(counter_agent, "IS_WINDOWS", False)
    monkeypatch.setattr(counter_agent, "IS_MACOS", False)
    monkeypatch.setattr(counter_agent, "INSTALL_DIR", tmp_path / "inst")
    monkeypatch.setattr(counter_agent, "DEFAULT_CONFIG_PATH", tmp_path / "agent.json")
    monkeypatch.setattr(counter_agent, "LEGACY_CONFIG_PATHS", ())
    monkeypatch.setattr(counter_agent, "list_queues", lambda: ["EPSON TM-T20"])
    monkeypatch.setattr(counter_agent.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(counter_agent, "stop_legacy_service", lambda: None)
    monkeypatch.setattr(counter_agent, "_autostart_linux", lambda target: None)
    monkeypatch.setattr(
        counter_agent,
        "_wait_until_listening",
        lambda config, **kwargs: {"ok": True, "build": counter_agent.build_id()},
    )

    def nao_pergunta(*args, **kwargs):
        raise AssertionError("o instalador perguntou algo: o comando completo não pede nada")

    monkeypatch.setattr(builtins, "input", nao_pergunta)
    getpass = sys.modules.get("getpass")
    if getpass is not None:
        monkeypatch.setattr(getpass, "getpass", nao_pergunta)

    pedidos: list = []

    class Opener:
        def open(self, request, timeout=None):
            pedidos.append(request)
            return responder(request)

    monkeypatch.setattr(counter_agent.urllib.request, "build_opener", lambda *handlers: Opener())
    result = counter_agent.install(
        [
            "--install",
            "--queue",
            "EPSON TM-T20",
            "--token",
            TOKEN,
            "--origin",
            ORIGIN,
            "--server-url",
            SERVER,
            "--station",
            "pdv-main",
            "--terminal",
            "PDV principal",
            "--pair",
            CODE,
        ]
    )
    return result, pedidos


class _Resposta(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _recusa(code: str, status: int):
    def responder(request):
        body = json.dumps({"detail": "recusado", "error": {"code": code}}).encode()
        raise urllib.error.HTTPError(request.full_url, status, "recusado", {}, io.BytesIO(body))

    return responder


def test_codigo_valido_liga_a_reserva_num_comando_so_sem_perguntar_nada(monkeypatch, capsys, tmp_path):
    result, pedidos = _install(
        monkeypatch, tmp_path, lambda request: _Resposta(json.dumps({"relay_token": BEARER}).encode())
    )

    out = capsys.readouterr().out
    assert result == 0, out
    config = json.loads((tmp_path / "agent.json").read_text(encoding="utf-8"))
    assert config["relay_token"] == BEARER
    assert config["server_url"] == SERVER
    assert config["station_ref"] == "pdv-main"
    assert config["token"] == TOKEN and config["queue"] == "EPSON TM-T20"
    [pedido] = pedidos
    assert pedido.full_url == SERVER + "/api/v1/backstage/print-agent/pair/"
    assert json.loads(pedido.data) == {"code": CODE, "station": "pdv-main"}
    assert BEARER not in out
    linha = next(line for line in out.splitlines() if line.startswith("✓ Ligado:"))
    assert "EPSON TM-T20" in linha and "gaveta" in linha and "Reserva ligada (PDV principal)" in linha
    _sem_travessao(out)


def _caminho_local_instalado(tmp_path) -> dict:
    assert (tmp_path / "inst" / "counter_agent.py").is_file(), "o agente não foi copiado: a gaveta ficou de fora"
    config = json.loads((tmp_path / "agent.json").read_text(encoding="utf-8"))
    assert config["queue"] == "EPSON TM-T20" and config["token"] == TOKEN
    assert "relay_token" not in config
    return config


def _sem_travessao(texto: str) -> None:
    """O dono lê esta saída no Prompt de Comando: nenhum travessão em texto visível."""
    linhas = [line for line in texto.splitlines() if "\u2014" in line or "\u2013" in line]
    assert not linhas, linhas


def _diz_a_causa_e_onde_gerar_outro(out: str, causa: str) -> None:
    assert "A gaveta e a impressão já funcionam" in out, out
    assert f"A reserva não ligou porque {causa}" in out, out
    assert "Admin › Caixa › Terminais › PDV principal › Baixar o agente e ver como instalar" in out, out
    assert "token com ao menos 16 caracteres" not in out
    _sem_travessao(out)


def test_codigo_vencido_instala_a_gaveta_e_diz_que_venceu(monkeypatch, capsys, tmp_path):
    result, _ = _install(monkeypatch, tmp_path, _recusa("pairing_expired", 410))

    captured = capsys.readouterr()
    assert result == 0, captured.err
    _caminho_local_instalado(tmp_path)
    _diz_a_causa_e_onde_gerar_outro(captured.out, "o código do comando passou da validade de 10 minutos")


def test_codigo_ja_usado_instala_a_gaveta_e_diz_que_ja_foi_usado(monkeypatch, capsys, tmp_path):
    result, _ = _install(monkeypatch, tmp_path, _recusa("pairing_used", 409))

    captured = capsys.readouterr()
    assert result == 0, captured.err
    _caminho_local_instalado(tmp_path)
    _diz_a_causa_e_onde_gerar_outro(captured.out, "o código do comando já foi usado")


@pytest.mark.parametrize(
    "code,status,causa",
    [
        ("pairing_replaced", 409, "um comando mais novo foi gerado depois deste"),
        ("pairing_unknown", 404, "o servidor não reconhece este código para este terminal"),
        ("terminal_inactive", 409, "este terminal está desativado no Admin"),
        ("pairing_rate_limited", 429, "houve tentativas demais deste endereço"),
    ],
)
def test_cada_outra_recusa_instala_a_gaveta_e_diz_a_sua_causa(monkeypatch, capsys, tmp_path, code, status, causa):
    result, _ = _install(monkeypatch, tmp_path, _recusa(code, status))

    captured = capsys.readouterr()
    assert result == 0, captured.err
    _caminho_local_instalado(tmp_path)
    _diz_a_causa_e_onde_gerar_outro(captured.out, causa)


def test_sem_internet_instala_a_gaveta_e_diz_que_nao_alcancou_o_servidor(monkeypatch, capsys, tmp_path):
    def sem_rede(request):
        raise urllib.error.URLError("getaddrinfo failed")

    result, _ = _install(monkeypatch, tmp_path, sem_rede)

    captured = capsys.readouterr()
    assert result == 0, captured.err
    _caminho_local_instalado(tmp_path)
    _diz_a_causa_e_onde_gerar_outro(captured.out, "este PC não alcançou api.boulangerie.com.br")
    assert "rode o mesmo comando de novo" in captured.out


def test_reserva_que_ja_existia_segue_quando_o_codigo_novo_falha(monkeypatch, capsys, tmp_path):
    counter_agent.write_config(
        tmp_path / "agent.json",
        queue="EPSON TM-T20",
        origin=ORIGIN,
        token=TOKEN,
        server_url=SERVER,
        station_ref="pdv-main",
        agent_id="agente-estavel",
        relay_token="relay-antigo-com-tamanho-suficiente",
    )

    result, _ = _install(monkeypatch, tmp_path, _recusa("pairing_expired", 410))

    out = capsys.readouterr().out
    assert result == 0, out
    config = json.loads((tmp_path / "agent.json").read_text(encoding="utf-8"))
    assert config["relay_token"] == "relay-antigo-com-tamanho-suficiente"
    assert config["agent_id"] == "agente-estavel"
    assert "A reserva que já estava configurada aqui segue como estava" in out
