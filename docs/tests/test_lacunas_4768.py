"""Aceite do reparo das três lacunas da auditoria #4768 na ficha DEV-2026-296.

A auditoria do PR #4763 mediu três lacunas na ficha: (1) o contrato exige que
keep_number_with_unit troque tabulação, mas o aceite descrito listava só três casos
sem tab; (2) nenhuma prova executava o aceite; (3) nenhuma prova executava
test_admin_operational_integration.py, que fica fora da lista de pode_tocar.
A ficha histórica é o produto; o código já está no main. Este aceite falha no main
de antes por AssertionError e passa no PR. Não toca banco, rede nem browser.
"""

from __future__ import annotations

import json
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
HISTORICA = RAIZ / "docs/frentes/DEV-2026-296.md"
FICHA = RAIZ / "docs/frentes/DEV-2026-1047.md"
ACEITE_296 = RAIZ / "shopman/backstage/tests/test_quantidade_presa_no_servidor.py"
ACEITE = "docs/tests/test_lacunas_4768.py"


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _cabecalho(caminho: Path) -> dict:
    linhas = _texto(caminho).splitlines()
    assert linhas.count("---") >= 2, "a ficha não tem o cabeçalho delimitado"
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _corpo(caminho: Path) -> str:
    linhas = _texto(caminho).splitlines()
    assert linhas.count("---") >= 2, "a ficha não tem o cabeçalho delimitado"
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return "\n".join(linhas[fim + 1:])


def _provas(caminho: Path = HISTORICA) -> list[dict]:
    return _cabecalho(caminho)["provas"]


def _prova_com(provas: list[dict], *termos: str) -> dict | None:
    return next(
        (prova for prova in provas if all(termo in prova["comando"] for termo in termos)),
        None,
    )


def _trecho(texto: str, inicio: str, fim: str) -> str:
    assert inicio in texto, f"falta o marco {inicio!r} na ficha"
    resto = texto.split(inicio, 1)[1]
    assert fim in resto, f"falta o marco {fim!r} na ficha"
    return resto.split(fim, 1)[0]


def test_lacuna_1_o_aceite_cobre_o_tab():
    ficha = _corpo(HISTORICA)
    contrato = _trecho(ficha, "### Tarefa 2:", "- A tarefa entrega o aceite")
    assert '`"100\\tg"`' in contrato, "o contrato não cita o caso do tab"
    descricao = _trecho(ficha, "- O aceite (tarefa 1)", "- Testes existentes")
    assert "inclusive o tab" in descricao, "o aceite descrito não cita o tab"
    assert '`"100\\tg"`' in descricao, "o aceite descrito não cita o caso do tab"
    prova = _prova_com(_provas(), "keep_number_with_unit", "tab")
    assert prova is not None, "nenhuma prova mede o keep_number_with_unit e o tab"
    aceite = _texto(ACEITE_296)
    assert 'keep_number_with_unit("100\\tg")' in aceite, "o teste não prende o tab"
    assert 'f"100{NBSP}g"' in aceite, "o teste não cobra o espaço não separável do tab"


def test_lacuna_2_uma_prova_executa_o_aceite():
    prova = _prova_com(_provas(), "pytest", "quantidade_presa_no_servidor")
    assert prova is not None, "nenhuma prova roda o aceite por pytest"
    assert "-m pytest" in prova["comando"], "a prova não é uma execução de pytest"


def test_lacuna_3_uma_prova_executa_o_admin():
    prova = _prova_com(_provas(), "pytest", "test_admin_operational_integration.py")
    assert prova is not None, "nenhuma prova roda o test_admin_operational_integration.py por pytest"
    assert "-m pytest" in prova["comando"], "a prova não é uma execução de pytest"


def test_as_provas_da_ficha_medem_o_conserto():
    provas = _provas()
    assert "join_qty" in provas[0]["comando"], "a prova 1 ainda mede o defeito de antes"
    assert 'return f"{_number(grams)} g"' not in provas[0]["comando"], "a prova 1 repete a f-string antiga"
    assert "keep_number_with_unit" in provas[1]["comando"], "a prova 2 não mede o rótulo da conversão"
    assert "13" in provas[6]["afirma"], "a prova 7 não foi atualizada para o universo de hoje"


def test_a_frente_e_o_aceite_estao_registrados():
    cabecalho = _cabecalho(FICHA)
    assert cabecalho["id"] == "DEV-2026-1047"
    assert cabecalho["estado"] == "FECHADA"
    assert cabecalho["trilho"] == "rapido"
    assert cabecalho["aceite"] == [ACEITE]
    assert len(cabecalho["tarefas"]) == 1
    tarefa = cabecalho["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    assert ACEITE in tarefa["pode_tocar"]
    ficha = _texto(FICHA)
    for numero in range(1, 4):
        assert f"- Lacuna {numero}:" in ficha
