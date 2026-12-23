"""O desfecho da ligação dos tablets é UM estado, com uma frase por estado (#5750, DEV-2026-1572).

O #5747 fez a página e o `.cmd` avisarem quando o instalador vai sem o código de ligação. Aqui a prova do lado do
agente, sobre a tabela da ficha: "Ligado" só quando a reserva ligou (agora, ou já estava configurada); "faltou o
código de ligação" só quando o código de fato faltou; código recusado diz a causa.
"""

from __future__ import annotations

import io
import itertools
import json
import sys
import urllib.error
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

import counter_agent  # noqa: E402

TOKEN = "token-de-teste-com-tamanho-suficiente"
BEARER = "8f3c6a52-1111-2222-3333-444455556666.segredo-do-servidor"
SERVER = "https://api.boulangerie.com.br"
FRASE = "Tablets ainda NÃO ligados: faltou o código de ligação."
BASE = ["--install", "--queue", "EPSON TM-T20", "--origin", "https://pdv.boulangerie.com.br", "--token", TOKEN,
        "--terminal", "PDV principal"]
PARCIAL = ["--server-url", SERVER, "--station", "pdv-main", "--agent-id", "a1"]
PAIR = [*PARCIAL, "--pair", "codigo-1234"]
CAMINHO = "Admin › Caixa › Terminais › PDV principal › Baixar o agente e ver como instalar"


class _Resposta(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _aceita(request):
    return _Resposta(json.dumps({"relay_token": BEARER, "agent_token": TOKEN}).encode())


def _vencido(request):
    raise urllib.error.HTTPError(request.full_url, 410, "x", {}, io.BytesIO(b'{"error": {"code": "pairing_expired"}}'))


def _funcao():
    funcao = getattr(counter_agent, "_desfecho_da_ligacao", None)
    assert funcao is not None, "o agente não calcula o desfecho da ligação como um estado só"
    return funcao


def _tabela() -> dict:
    tabela = getattr(counter_agent, "DESFECHOS", None)
    assert tabela, "o agente não tem a tabela estado → frase"
    return tabela


def _install(monkeypatch, tmp_path, argv, *, reserva_anterior=False, responder=_aceita) -> tuple[int, str]:
    for nome, valor in {
        "IS_WINDOWS": False, "IS_MACOS": False, "INSTALL_DIR": tmp_path / "inst", "LEGACY_CONFIG_PATHS": (),
        "DEFAULT_CONFIG_PATH": tmp_path / "agent.json", "list_queues": lambda: ["EPSON TM-T20"],
        "stop_legacy_service": lambda: None, "_autostart_linux": lambda target: None,
        "_wait_until_listening": lambda config, **kw: {"ok": True, "build": counter_agent.build_id()},
    }.items():
        monkeypatch.setattr(counter_agent, nome, valor)
    monkeypatch.setattr(counter_agent.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(counter_agent.urllib.request, "build_opener", lambda *h: type("O", (), {"open": lambda s, r, timeout=None: responder(r)})())
    if reserva_anterior:
        counter_agent.write_config(
            tmp_path / "agent.json", queue="EPSON TM-T20", origin="", token=TOKEN, server_url=SERVER,
            station_ref="pdv-main", agent_id="a1", relay_token=BEARER,
        )
    return counter_agent.install(argv), ""


# (nome, argumentos, reserva anterior, responder, estado, "Ligado"?, frase dos tablets?, causa na tela)
LINHAS = [
    ("pair aceito", [*BASE, *PAIR], False, _aceita, "ligada_agora", True, False, ""),
    ("pair aceito sobre reserva antiga", [*BASE, *PAIR], True, _aceita, "ligada_agora", True, False, ""),
    ("sem nada, reserva antiga", BASE, True, _aceita, "ja_estava_ligada", True, False, ""),
    ("sem nada, sem reserva", BASE, False, _aceita, "sem_codigo", False, True, ""),
    # rodada 1 do revisor: dados parciais do relay sem o código
    ("dados parciais sem pair", [*BASE, *PARCIAL], False, _aceita, "sem_codigo", False, True, "A RESERVA NÃO LIGOU"),
    ("dados parciais sem pair, reserva antiga", [*BASE, *PARCIAL], True, _aceita, "relay_falhou", False, False,
     "A reserva que já estava configurada aqui segue como estava"),
    ("pair vencido, sem reserva", [*BASE, *PAIR], False, _vencido, "codigo_recusado", False, False,
     "passou da validade de 10 minutos"),
    # rodada 2 do revisor: reserva antiga e pair recusado
    ("pair vencido, reserva antiga", [*BASE, *PAIR], True, _vencido, "codigo_recusado", False, False,
     "A reserva que já estava configurada aqui segue como estava"),
]


@pytest.mark.parametrize("nome,argv,reserva,responder,estado,ligado,tablets,causa", LINHAS, ids=[x[0] for x in LINHAS])
def test_cada_linha_da_tabela_diz_a_sua_frase(monkeypatch, capsys, tmp_path, nome, argv, reserva, responder, estado, ligado, tablets, causa):
    result, _ = _install(monkeypatch, tmp_path, argv, reserva_anterior=reserva, responder=responder)

    out = capsys.readouterr().out
    assert result == 0, out
    assert (tmp_path / "inst" / "counter_agent.py").is_file(), "a gaveta e a impressão não foram instaladas"
    assert ("✓ Ligado:" in out) is ligado, out
    assert ("Ligado" in out) is ligado, out
    assert (FRASE in out) is tablets, out
    if not ligado:
        assert "✓ Gaveta e impressão instaladas: impressora EPSON TM-T20 · gaveta" in out, out
    if tablets:
        assert CAMINHO in out, out
    assert causa in out, out
    assert "\u2014" not in out and "\u2013" not in out, "travessão em texto visível"


@pytest.mark.parametrize("nome,argv,reserva,responder,estado,ligado,tablets,causa", LINHAS, ids=[x[0] for x in LINHAS])
def test_o_estado_da_linha_e_o_da_funcao_pura(nome, argv, reserva, responder, estado, ligado, tablets, causa):
    pair = "--pair" in argv
    tem_motivo = estado in {"codigo_recusado", "relay_falhou"} or bool(causa)
    assert _funcao()(pair_informado=pair, relay_motivo="x" if tem_motivo else "", reserva_no_config=reserva) == estado


def test_a_funcao_cobre_toda_combinacao_das_entradas_sem_else_generico():
    estados = set()
    for pair, motivo, reserva in itertools.product([False, True], ["", "causa"], [False, True]):
        estado = _funcao()(pair_informado=pair, relay_motivo=motivo, reserva_no_config=reserva)
        assert estado in _tabela(), (pair, motivo, reserva, estado)
        estados.add(estado)
    assert estados == set(_tabela()), "estado na tabela que nenhuma combinação alcança"
    assert {nome[4] for nome in LINHAS} == set(_tabela()), "estado sem linha de aceite"


def test_ligado_so_nos_dois_estados_em_que_a_reserva_esta_ligada():
    com_ligado = {e for e, d in _tabela().items() if "Ligado" in d.linha}
    assert com_ligado == {"ligada_agora", "ja_estava_ligada"}
    assert {e for e, d in _tabela().items() if d.aviso_tablets} == {"sem_codigo"}


def test_a_frase_e_a_mesma_do_instalador_cmd():
    """O agente é um arquivo solto e não importa o servidor: este teste lê o texto do `.cmd` e trava as duas pontas."""
    assert getattr(counter_agent, "TABLETS_NAO_LIGADOS", None) == FRASE
    cmd = Path(__file__).resolve().parents[2] / "shopman" / "backstage" / "projections" / "pos_agent.py"
    assert FRASE in cmd.read_text(encoding="utf-8"), "o .cmd do #5747 mudou a frase: alinhe o agente"
