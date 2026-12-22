"""O token da gaveta chega pela troca do código; o instalador não o leva mais (#5702, DEV-2026-1544).

Vale o token do Admin, gravado com a origem dele (`token_source`): o da troca vence o do comando; o PC
já instalado segue com o dele; e o token gerado aqui nunca vira "a gaveta já funciona", nem na segunda
tentativa com o mesmo código vencido.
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
BEARER = "8f3c6a52-1111-2222-3333-444455556666.segredo-que-o-servidor-devolveu"
COMANDO = ["--install", "--queue", "EPSON TM-T20", "--origin", "https://pdv.boulangerie.com.br", "--server-url",
           "https://api.boulangerie.com.br", "--station", "pdv-main", "--terminal", "PDV principal", "--pair", "codigo-1234"]


class _Resposta(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _troca(**corpo):
    return lambda request: _Resposta(json.dumps(corpo).encode())


def _vencido(request):
    raise urllib.error.HTTPError(request.full_url, 410, "x", {}, io.BytesIO(b'{"error": {"code": "pairing_expired"}}'))


def _install(monkeypatch, tmp_path, responder, *extra) -> int:
    for nome, valor in {
        "IS_WINDOWS": False, "IS_MACOS": False, "INSTALL_DIR": tmp_path / "inst", "LEGACY_CONFIG_PATHS": (),
        "DEFAULT_CONFIG_PATH": tmp_path / "agent.json", "list_queues": lambda: ["EPSON TM-T20"],
        "stop_legacy_service": lambda: None, "_autostart_linux": lambda target: None,
        "_wait_until_listening": lambda config, **kw: {"ok": True, "build": counter_agent.build_id()},
    }.items():
        monkeypatch.setattr(counter_agent, nome, valor)
    monkeypatch.setattr(counter_agent.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(counter_agent.urllib.request, "build_opener", lambda *h: type("O", (), {"open": lambda s, r, timeout=None: responder(r)})())
    return counter_agent.install([*COMANDO, *extra])


def _gravado(tmp_path) -> dict:
    return json.loads((tmp_path / "agent.json").read_text(encoding="utf-8"))


def test_o_token_da_gaveta_vem_na_troca_do_codigo(monkeypatch, capsys, tmp_path):
    result = _install(monkeypatch, tmp_path, _troca(relay_token=BEARER, agent_token=TOKEN))

    out = capsys.readouterr().out
    assert _gravado(tmp_path)["token"] == TOKEN, "o token da gaveta não veio do servidor: o PDV levaria 401"
    assert (result, _gravado(tmp_path)["token_source"]) == (0, "pairing"), out
    assert TOKEN not in out and BEARER not in out and "TOKEN GERADO AQUI" not in out


def test_o_token_da_troca_vence_o_token_antigo_do_comando(monkeypatch, capsys, tmp_path):
    result = _install(monkeypatch, tmp_path, _troca(relay_token=BEARER, agent_token=TOKEN), "--token", "token-velho-de-comando-antigo")

    assert _gravado(tmp_path)["token"] == TOKEN, "gravou o token velho do comando e o PDV leva 401"
    assert result == 0, capsys.readouterr().out


def test_pc_ja_instalado_segue_com_o_token_guardado_se_a_troca_falha(monkeypatch, capsys, tmp_path):
    counter_agent.write_config(tmp_path / "agent.json", queue="EPSON TM-T20", origin="", token=TOKEN)

    result = _install(monkeypatch, tmp_path, _vencido)

    out = capsys.readouterr().out
    assert (result, _gravado(tmp_path)["token"]) == (0, TOKEN), out
    assert "A gaveta e a impressão já funcionam" in out


def test_pc_novo_sem_o_token_nao_diz_que_a_gaveta_funciona_nem_na_segunda_vez(monkeypatch, capsys, tmp_path):
    for _vez in (1, 2):  # o .cmd manda abrir de novo: a segunda vez acha o agent.json com o token gerado aqui
        result = _install(monkeypatch, tmp_path, _vencido)
        out = capsys.readouterr().out
        assert "A gaveta e a impressão já funcionam" not in out, "diz que a gaveta funciona com um token que o PDV não tem"
        assert "✓ Ligado" not in out and result == 1, out
        assert "O PDV AINDA NÃO ABRE A GAVETA NEM IMPRIME AQUI" in out and "passou da validade" in out
        assert "Admin › Caixa › Terminais › PDV principal › Baixar o agente e ver como instalar" in out
        assert not [linha for linha in out.splitlines() if "\u2014" in linha or "\u2013" in linha]
    assert _gravado(tmp_path)["token_source"] == "generated"

    assert _install(monkeypatch, tmp_path, _troca(relay_token=BEARER, agent_token=TOKEN)) == 0  # comando novo
    assert (_gravado(tmp_path)["token"], _gravado(tmp_path)["token_source"]) == (TOKEN, "pairing")


def test_servidor_anterior_sem_o_token_num_pc_novo_tambem_avisa(monkeypatch, capsys, tmp_path):
    result = _install(monkeypatch, tmp_path, _troca(relay_token=BEARER))

    assert "o servidor não mandou o token da gaveta" in capsys.readouterr().out
    assert result == 1
