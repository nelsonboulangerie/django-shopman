"""O token da gaveta chega pela troca do código; o instalador não o leva mais (#5702, DEV-2026-1544).

O comando com código de pareamento e o instalador de dois cliques deixam de levar `--token`. Aqui se
prova o instalador como ele roda no balcão: o token vem do servidor na troca do código; num PC já
instalado, o token guardado segue; e num PC novo em que a troca falha, ele não diz que a gaveta
funciona: diz a causa e onde gerar outro comando.
"""

from __future__ import annotations

import io
import json
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import counter_agent  # noqa: E402

TOKEN = "token-da-gaveta-que-o-admin-guarda"
SERVER = "https://api.boulangerie.com.br"
BEARER = "8f3c6a52-1111-2222-3333-444455556666.segredo-que-o-servidor-devolveu"


class _Resposta(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _install(monkeypatch, tmp_path, responder) -> int:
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
        counter_agent, "_wait_until_listening", lambda config, **kw: {"ok": True, "build": counter_agent.build_id()}
    )

    class Opener:
        def open(self, request, timeout=None):
            return responder(request)

    monkeypatch.setattr(counter_agent.urllib.request, "build_opener", lambda *handlers: Opener())
    return counter_agent.install(
        ["--install", "--queue", "EPSON TM-T20", "--origin", "https://pdv.boulangerie.com.br",
         "--server-url", SERVER, "--station", "pdv-main", "--terminal", "PDV principal", "--pair", "codigo-1234"]
    )


def _config(tmp_path) -> dict:
    return json.loads((tmp_path / "agent.json").read_text(encoding="utf-8"))


def test_o_token_da_gaveta_vem_na_troca_do_codigo(monkeypatch, capsys, tmp_path):
    corpo = json.dumps({"relay_token": BEARER, "agent_token": TOKEN}).encode()

    result = _install(monkeypatch, tmp_path, lambda request: _Resposta(corpo))

    out = capsys.readouterr().out
    assert _config(tmp_path)["token"] == TOKEN, "o token da gaveta não veio do servidor: o PDV levaria 401"
    assert result == 0, out
    assert TOKEN not in out and BEARER not in out
    assert "TOKEN GERADO AQUI" not in out


def test_pc_ja_instalado_segue_com_o_token_guardado_se_a_troca_falha(monkeypatch, capsys, tmp_path):
    counter_agent.write_config(tmp_path / "agent.json", queue="EPSON TM-T20", origin="", token=TOKEN)

    def vencido(request):
        corpo = json.dumps({"error": {"code": "pairing_expired"}}).encode()
        raise urllib.error.HTTPError(request.full_url, 410, "vencido", {}, io.BytesIO(corpo))

    result = _install(monkeypatch, tmp_path, vencido)

    out = capsys.readouterr().out
    assert result == 0, out
    assert _config(tmp_path)["token"] == TOKEN
    assert "A gaveta e a impressão já funcionam" in out


def test_pc_novo_sem_o_token_nao_diz_que_a_gaveta_funciona(monkeypatch, capsys, tmp_path):
    def sem_rede(request):
        raise urllib.error.URLError("getaddrinfo failed")

    result = _install(monkeypatch, tmp_path, sem_rede)

    out = capsys.readouterr().out
    assert "A gaveta e a impressão já funcionam" not in out, "diz que a gaveta funciona com um token que o PDV não tem"
    assert "O PDV AINDA NÃO ABRE A GAVETA NEM IMPRIME AQUI" in out
    assert "este PC não alcançou api.boulangerie.com.br" in out
    assert "Admin › Caixa › Terminais › PDV principal › Baixar o agente e ver como instalar" in out
    assert "✓ Ligado" not in out
    assert result == 1
    assert not [linha for linha in out.splitlines() if "\u2014" in linha or "\u2013" in linha]


def test_servidor_anterior_sem_o_token_num_pc_novo_tambem_avisa(monkeypatch, capsys, tmp_path):
    corpo = json.dumps({"relay_token": BEARER}).encode()

    result = _install(monkeypatch, tmp_path, lambda request: _Resposta(corpo))

    out = capsys.readouterr().out
    assert "o servidor não mandou o token da gaveta" in out, out
    assert result == 1
