"""Aceite só de docs das quatro lacunas da auditoria #4816 na ficha DEV-2026-304.

A lacuna 1 manda a recusa de vitrine externa sem saída; a 2 já está resolvida no main e vira trava; a 3
não declara os seis registros derivados no `pode_tocar` da execução; a 4 não diz que o guarda O1 lê o
`BoolOp` inteiro e os dois ramos do `IfExp`.

No `main` de antes (673ae5e9d) este arquivo falha por `AssertionError`; com a ficha corrigida, passa.
Não toca código, Django, banco nem rede.
"""

from __future__ import annotations

import json
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-304.md"
FICHA_DO_REPARO = RAIZ / "docs/frentes/DEV-2026-1061.md"
COMPROMISSO = RAIZ / "docs/coordination/commitments/DEV-2026-1061.json"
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


def _trecho(texto: str, inicio: str, fim: str) -> str:
    """O trecho entre dois marcadores, com espaços normalizados: o ponto exato do contrato."""
    assert inicio in texto, f"a ficha não tem {inicio!r}"
    depois = texto.split(inicio, 1)[1]
    assert fim in depois, f"a ficha não tem {fim!r} depois de {inicio!r}"
    return " ".join(depois.split(fim, 1)[0].split())


def _decisao(texto: str, numero: int) -> str:
    marcador = f"- Lacuna {numero} ("
    inicio = texto.find(marcador)
    assert inicio >= 0, f"a ficha não separa a lacuna {numero}"
    fim = texto.find("\n- Lacuna ", inicio + 1)
    return " ".join(texto[inicio:fim if fim >= 0 else len(texto)].split())


def test_lacuna_1_a_recusa_diz_o_que_resolve():
    contrato = _trecho(_texto(FICHA), "## Contrato", "## Constituição")
    assert f'"{FRASE}"' in contrato, "o contrato não repete a frase com saída"


def test_lacuna_2_o_aceite_trava_a_recusa_honesta():
    aceite = _cabecalho(_texto(FICHA))["aceite"]
    assert "shopman/backstage/tests/test_o1_recusa_honesta.py" in aceite


def test_lacuna_3_a_tarefa_de_execucao_tem_os_seis_registros():
    tarefas = _cabecalho(_texto(FICHA))["tarefas"]
    execucao = next(t for t in tarefas if t["papel"] == "execucao")
    faltam = sorted(set(REGISTROS) - set(execucao["pode_tocar"]))
    assert not faltam, f"a tarefa 2 não autoriza {faltam}"


def test_lacuna_4_o_guarda_ve_os_dois_lados():
    contrato = _trecho(
        _texto(FICHA),
        "- `scripts/check_refusal_has_detail.py`:",
        "- `scripts/constitution-baseline.json`:",
    )
    assert "todos os operandos" in contrato, "o contrato não diz que o BoolOp é lido inteiro"
    assert "dois ramos" in contrato, "o contrato não diz que o IfExp é lido inteiro"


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
    assert cabecalho["aceite"] == ["docs/tests/test_lacunas_4816_ficha.py"]
    compromisso = json.loads(_texto(COMPROMISSO))
    assert compromisso["estado"] == "FEITO"
    assert "#4816" in compromisso["prova"]
