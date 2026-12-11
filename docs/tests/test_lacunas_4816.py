"""Aceite do reparo das quatro lacunas da auditoria #4816 na ficha DEV-2026-304.

A auditoria do PR #4808 publicou três lacunas no corpo da #4816 e uma quarta em comentário da
mesma issue. A lacuna 1 muda a copy da recusa de vitrine externa não configurada, que hoje diz o
que aconteceu e para; a 2 já está resolvida no main e vira trava; a 3 amplia o `pode_tocar` da
tarefa de execução para os seis registros que os portões derivam; a 4 trava os dois lados do
`BoolOp` e do `IfExp` no guarda O1.

No `main` de antes este arquivo falha por `AssertionError` porque a seção de decisões, a frase
com saída, os seis registros e os casos do guarda ainda não existem. No PR, passa.

Não toca Django, banco nem rede: lê as fichas e os testes citados.
"""

from __future__ import annotations

import json
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-304.md"
FICHA_DO_REPARO = RAIZ / "docs/frentes/DEV-2026-1056.md"
COMPROMISSO = RAIZ / "docs/coordination/commitments/DEV-2026-1056.json"
CATALOGO = RAIZ / "shopman/backstage/services/catalog.py"
TESTE_O1 = RAIZ / "shopman/backstage/tests/test_o1_recusa_honesta.py"
GUARDA = RAIZ / "scripts/tests/test_constitution_guards.py"
FRASE = (
    "Mudança aplicada, mas este canal não tem vitrine externa configurada. "
    "Peça ao suporte técnico para configurar a vitrine externa."
)
REGISTROS = (
    "docs/architecture/orchestrator-units.json",
    "docs/architecture/orchestrator-inventory.json",
    "docs/architecture/orchestrator-unit.schema.json",
    "docs/architecture/orchestrator-instance-debt.json",
    "scripts/test-shard-weights.json",
    "scripts/test-cost-baseline.json",
)
# (número, origem na issue, fragmentos que a decisão precisa ter)
LACUNAS = (
    (1, "corpo, linha 148", ("Peça ao suporte técnico para configurar a vitrine externa",)),
    (2, "corpo, linha 175", ("test_o1_recusa_honesta.py", "aceite")),
    (3, "corpo, linha 34", ("pode_tocar", "test-shard-weights.json", "test-cost-baseline.json")),
    (4, "comentário, linha 155", ("BoolOp", "todos os operandos", "IfExp", "dois ramos")),
)


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _decisao(texto: str, numero: int) -> str:
    """O trecho da decisão da lacuna ``numero``, até a próxima lacuna."""
    marcador = f"- Lacuna {numero} ("
    inicio = texto.find(marcador)
    assert inicio >= 0, f"a ficha não separa a lacuna {numero}"
    fim = texto.find("\n- Lacuna ", inicio + 1)
    return " ".join(texto[inicio:fim if fim >= 0 else len(texto)].split())


def test_lacuna_1_a_recusa_diz_o_que_resolve():
    catalogo = _texto(CATALOGO)
    ficha = _texto(FICHA)
    assert f'"{FRASE}"' in catalogo, "o código não diz o que resolve na vitrine externa"
    assert f'"{FRASE}"' in ficha, "a ficha não repete a frase que o código usa"


def test_lacuna_2_o_aceite_trava_a_recusa_honesta():
    aceite = _cabecalho(_texto(FICHA))["aceite"]
    assert "shopman/backstage/tests/test_o1_recusa_honesta.py" in aceite
    o1 = _texto(TESTE_O1)
    assert "server_error" in o1, "o aceite não cobre o 500 JSON"
    assert "reverse_geocode" in o1, "o aceite não cobre o geocoding"


def test_lacuna_3_a_tarefa_de_execucao_tem_os_seis_registros():
    tarefas = _cabecalho(_texto(FICHA))["tarefas"]
    execucao = next(t for t in tarefas if t["papel"] == "execucao")
    faltam = sorted(set(REGISTROS) - set(execucao["pode_tocar"]))
    assert not faltam, f"a tarefa 2 não autoriza {faltam}"


def test_lacuna_4_o_guarda_ve_os_dois_lados():
    ficha = _texto(FICHA)
    assert "todos os operandos" in ficha, "a ficha não diz que o BoolOp é lido inteiro"
    assert "dois ramos" in ficha, "a ficha não diz que o IfExp é lido inteiro"
    guarda = _texto(GUARDA)
    assert "'Falha.' or str(exc)" in guarda, "o teste não cobre o segundo operando do BoolOp"
    assert "str(exc) if ok else 'Falha.'" in guarda, "o teste não cobre o ramo body do IfExp"


def test_as_quatro_decisoes_estao_na_ficha():
    texto = _texto(FICHA)
    assert "## Decisões da auditoria #4816" in texto, "a ficha não registra a decisão da auditoria"
    for numero, origem, fragmentos in LACUNAS:
        trecho = _decisao(texto, numero)
        assert f"Lacuna {numero} ({origem})" in trecho, f"a ficha não separa a lacuna {numero}"
        for fragmento in fragmentos:
            assert fragmento in trecho, f"a lacuna {numero} não decide {fragmento!r}"


def test_a_ficha_do_reparo_e_o_compromisso_estao_fechados():
    cabecalho = _cabecalho(_texto(FICHA_DO_REPARO))
    assert cabecalho["trilho"] == "rapido"
    assert cabecalho["estado"] == "FECHADA"
    assert cabecalho["aceite"] == ["docs/tests/test_lacunas_4816.py"]
    compromisso = json.loads(_texto(COMPROMISSO))
    assert compromisso["estado"] == "FEITO"
    assert "#4816" in compromisso["prova"]
