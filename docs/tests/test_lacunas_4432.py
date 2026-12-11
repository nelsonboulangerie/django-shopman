"""Aceite do reparo da lacuna #4432 na ficha fechada DEV-2026-230.

A auditoria do PR #4424 mediu que a prova 18 da ficha DEV-2026-230 só procura constantes, uma
condição parcial e a frase de uma docstring: ela continua verde se a ligação entre
`registros_derivados` e `check_scope` deixar de admitir ou de contabilizar os quatro registros do
orquestrador. O comportamento do `main` está certo; faltava o teste que o executa. A ficha fechada
não é reescrita para registrar decisão (#4991): a decisão vive na ficha do reparo, e a trava mora
em `scripts/tests/test_check_commitments.py`.

No main de antes este aceite falha por `AssertionError` (a ficha do reparo e o teste-trava não
existem). No PR ele passa e executa a T3 contra `check_scope`.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-1085.md"
FICHA_AUDITADA = RAIZ / "docs/frentes/DEV-2026-230.md"
LEDGER = RAIZ / "docs/coordination/commitments/DEV-2026-1085.json"
TESTES = RAIZ / "scripts/tests/test_check_commitments.py"
ACEITE = "docs/tests/test_lacunas_4432.py"

TESTE_ADMITE = "def test_t3_admite_os_quatro_registros_derivados_do_orquestrador()"
TESTE_CONTA = "def test_t3_conta_as_linhas_dos_registros_derivados_no_teto()"


def _cabecalho(caminho: Path) -> dict:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    linhas = caminho.read_text(encoding="utf-8").splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _secao(caminho: Path, titulo: str) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    texto = caminho.read_text(encoding="utf-8")
    inicio = texto.find(titulo)
    assert inicio >= 0, f"a ficha {caminho.name} não tem a seção {titulo}"
    resto = texto[inicio + len(titulo):]
    fim = resto.find("\n## ")
    return " ".join((resto if fim < 0 else resto[:fim]).split())


def _check_scope():
    sys.path.insert(0, str(RAIZ))
    from scripts import check_commitments as guard

    return guard


def test_a_lacuna_vira_teste_trava_que_executa_a_t3():
    texto = TESTES.read_text(encoding="utf-8")
    assert TESTE_ADMITE in texto, "a T3 não tem o teste que admite os quatro registros derivados"
    assert TESTE_CONTA in texto, "a T3 não tem o teste que conta as linhas dos registros derivados"
    decisao = _secao(FICHA, "## Lacunas da auditoria #4432")
    assert "teste-trava" in decisao
    assert "não há defeito" in decisao.lower()
    assert "DEV-2026-230" in decisao

    guard = _check_scope()
    fonte = "shopman/shop/services/pedido.py"
    tarefa = {"n": 1, "pode_tocar": [fonte], "teto_linhas": 10}
    derivados = {d.registro for d in guard.registros_derivados([fonte], [fonte], {fonte: "M"})}
    assert derivados == set(guard.REGISTROS_ORQUESTRADOR)
    arquivos = [fonte, *sorted(derivados)]
    fora = guard.check_scope("DEV-2026-230", tarefa, arquivos, None)
    assert len(fora) == 4 and all("fora do pode_tocar" in erro for erro in fora)
    assert guard.check_scope("DEV-2026-230", tarefa, arquivos, None,
                             derivados=frozenset(derivados)) == []
    linhas = {fonte: 1, **dict.fromkeys(derivados, 3)}
    erros = guard.check_scope("DEV-2026-230", tarefa, arquivos, linhas,
                              derivados=frozenset(derivados))
    assert len(erros) == 1 and "13 linhas adicionadas" in erros[0]


def test_a_ficha_do_reparo_entra_fechada_e_o_compromisso_feito():
    ficha = _cabecalho(FICHA)
    assert ficha["id"] == "DEV-2026-1085"
    assert ficha["tipo"] == "reparo"
    assert ficha["estado"] == "FECHADA"
    assert ficha["trilho"] == "rapido"
    assert ficha["aceite"] == [ACEITE]
    tarefa = ficha["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    assert ACEITE in tarefa["pode_tocar"]
    assert "scripts/tests/test_check_commitments.py" in tarefa["pode_tocar"]
    assert any("test_check_commitments.py::" in prova["comando"] and "pytest" in prova["comando"]
               for prova in ficha["provas"]), "nenhuma prova roda o teste-trava"

    ledger = json.loads(LEDGER.read_text(encoding="utf-8"))
    assert ledger["id"] == "DEV-2026-1085"
    assert ledger["estado"] == "FEITO"
    assert "trilho rápido" in ledger["prova"]


def test_a_ficha_fechada_nao_foi_reescrita_e_a_decisao_vive_no_reparo():
    auditada = _cabecalho(FICHA_AUDITADA)
    assert auditada["estado"] == "FECHADA"
    assert "REGISTROS_ORQUESTRADOR" in auditada["provas"][17]["comando"]
    decisao = _secao(FICHA, "## Lacunas da auditoria #4432")
    assert "#4991" in decisao
    assert "teste-trava" in decisao
