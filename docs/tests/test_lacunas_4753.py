"""Aceite do reparo das lacunas da auditoria #4753 na ficha DEV-2026-298.

A auditoria do PR #4746 (árvore 88af8748ef01) mediu três lacunas na ficha da fila de vendas
guardadas do PDV (DEV-2026-298, #3758). A ficha histórica não é editada porque o T2 proíbe uma
ficha FECHADA no PR de código; a correção do escopo e do plano fica registrada na ficha
DEV-2026-1044, que este aceite lê:

1. A tarefa 2 entrega ``test_pos_fila_de_outro_dispositivo.py``, mas o ``pode_tocar`` dela não
   trazia os dois registros de custo que o cálculo de registros derivados exige. O executor não
   podia medir o peso do teste novo sem estourar o escopo T3.
2. O contrato manda reportar a fila na volta da conexão e no relógio de 30 s, mas o plano de
   testes prometia só carga, gravação e resposta ``stale``. Uma implementação que nunca reporte
   na reconexão nem no relógio passava pelos casos listados.
3. O contrato separa as classes inválidas do item, mas o plano prometia só a "lista inválida"
   genérica. Aceitar ``total_q`` booleano, ``captured_at`` sem fuso ou ``status`` desconhecido
   passava pelos testes prometidos.

No main de antes este aceite falha por ``AssertionError``: a ficha nova não existe, o plano dela
não cita a volta nem o relógio e os testes da volta, do relógio e das classes inválidas não estão
na árvore. No PR, ele lê a ficha desta frente, o teste de servidor e o teste do PDV; não toca
banco, rede nem browser.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ / "scripts"))

from check_commitments import registros_derivados  # noqa: E402

NOVA = RAIZ / "docs/frentes/DEV-2026-1044.md"
LEDGER = RAIZ / "docs/coordination/commitments/DEV-2026-1044.json"
ACEITE = "docs/tests/test_lacunas_4753.py"
SERVIDOR = RAIZ / "shopman/backstage/tests/test_pos_offline_queue.py"
SERVIDOR_REL = "shopman/backstage/tests/test_pos_offline_queue.py"
ACEITE_DO_PDV = "shopman/backstage/tests/test_pos_fila_de_outro_dispositivo.py"
REPORT = RAIZ / "surfaces/pos-nuxt/tests/composables/usePosOfflineSales.report.test.ts"
REGISTROS = ("scripts/test-cost-baseline.json", "scripts/test-shard-weights.json")


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _ambiente() -> dict[str, str]:
    """O PYTHONPATH desta árvore: a suíte roda o código do checkout, não o editable da .venv."""
    partes = [str(RAIZ), *sorted(str(p) for p in (RAIZ / "packages").iterdir() if p.is_dir())]
    if atual := os.environ.get("PYTHONPATH"):
        partes.append(atual)
    return {**os.environ, "PYTHONPATH": os.pathsep.join(partes)}


def _sem_comentarios(texto: str, marcador: str) -> str:
    """O código sem comentário: um arquivo só com os títulos em comentário não conta como teste."""
    if marcador == "//":
        texto = re.sub(r"/\*.*?\*/", "", texto, flags=re.S)
        return "\n".join(linha.split("//", 1)[0] for linha in texto.splitlines())
    return "\n".join(linha.split("#", 1)[0] for linha in texto.splitlines())


def _caso(teste: str, titulo: str) -> str:
    """O bloco do `it("<titulo>"` até o próximo `it(`, já sem comentário."""
    assert f'it("{titulo}"' in teste, f"o caso {titulo!r} não é um teste executável"
    resto = teste[teste.index(f'it("{titulo}"'):]
    corte = resto.find("\n  it(")
    return resto if corte == -1 else resto[:corte]


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _tarefa_1() -> dict:
    return _cabecalho(_texto(NOVA))["tarefas"][0]


def _plano_de_testes() -> str:
    texto = _texto(NOVA)
    assert "## Plano de testes" in texto, "a ficha não tem o plano de testes"
    return " ".join(texto.split("\n## Plano de testes", 1)[1].split("\n## ", 1)[0].split())


def test_lacuna_1_o_escopo_traz_os_dois_registros_de_custo():
    pode = _tarefa_1()["pode_tocar"]
    assert set(REGISTROS) <= set(pode), f"fora do pode_tocar: {sorted(set(REGISTROS) - set(pode))}"
    derivados = {d.registro for d in registros_derivados([ACEITE_DO_PDV], list(pode), {ACEITE_DO_PDV: "A"})}
    assert derivados == set(REGISTROS), f"o teste novo puxa {sorted(derivados)}"
    assert derivados <= set(pode), sorted(derivados - set(pode))
    pesos = json.loads(_texto(RAIZ / "scripts/test-shard-weights.json"))["seconds"]
    assert ACEITE_DO_PDV in pesos, "o teste novo não tem peso medido em test-shard-weights.json"
    assert SERVIDOR_REL in pesos, "o teste da fila que o aceite usa também não tem peso medido"
    assert 10 <= pesos[SERVIDOR_REL] <= 90, "o peso da fila não parece medido"


def test_lacuna_2_o_plano_e_o_teste_cobrem_a_volta_e_o_relogio():
    plano = _plano_de_testes()
    # A nota é prosa: o aceite cobra os termos do comportamento, não uma redação literal.
    assert "relógio" in plano and ("30 s" in plano or "30 segundos" in plano), (
        "o plano de testes não promete o relógio de 30 s"
    )
    assert "falha" in plano and "reporte" in plano, "o plano não diz o que o relógio repete"
    assert "volta da conexão" in plano and "repet" in plano, (
        "o plano de testes não promete repetir o reporte que falhou na volta da conexão"
    )
    teste = _sem_comentarios(_texto(REPORT), "//")
    volta = _caso(teste, "na volta da conexão, o reporte que falhou é repetido sem venda nova")
    assert "connection.online = false" in volta and "connection.online = true" in volta, (
        "o teste da volta não derruba e levanta a conexão"
    )
    assert "expect(" in volta, "o caso da volta não afirma nada"
    relogio = _caso(teste, "no relógio de 30 s, a falha de rede não para o reporte")
    assert "vi.advanceTimersByTimeAsync(30_000)" in relogio, "o teste do relógio não avança os 30 s"
    assert "expect(" in relogio, "o caso do relógio não afirma nada"


def test_lacuna_3_o_plano_nomeia_as_classes_invalidas_e_o_teste_as_cobre():
    plano = _plano_de_testes()
    for classe in ("`total_q` booleano, negativo e decimal", "`id` numérico",
                   "`captured_at` sem fuso ou que não é ISO", "`status` desconhecido"):
        assert classe in plano, f"o plano de testes não nomeia {classe}"
    servidor = _sem_comentarios(_texto(SERVIDOR), "#")
    assert "def test_corpo_invalido_e_recusado_sem_gravar" in servidor, (
        "o teste do servidor não tem o caso das classes inválidas"
    )
    assert "[dict(sale, total_q=True)]" in servidor, "o teste do servidor não cobre total_q booleano"
    assert "[dict(sale, total_q=12.5)]" in servidor, "o teste do servidor não cobre total_q decimal"
    assert "[dict(sale, id=7)]" in servidor, "o teste do servidor não cobre id numérico"
    assert '[dict(sale, captured_at="2026-12-09T14:05:00")]' in servidor, (
        "o teste do servidor não cobre captured_at sem fuso"
    )
    assert '[dict(sale, captured_at="não-é-data")]' in servidor, (
        "o teste do servidor não cobre captured_at que não é ISO"
    )
    assert '[dict(sale, status="sent")]' in servidor, "o teste do servidor não cobre status desconhecido"
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q",
         f"{SERVIDOR}::FilaDeclaradaTests::test_corpo_invalido_e_recusado_sem_gravar"],
        cwd=RAIZ, capture_output=True, text=True, timeout=300, env=_ambiente(),
    )
    assert proc.returncode == 0, (proc.stdout + proc.stderr)[-2000:]


def test_a_frente_o_aceite_e_o_compromisso_estao_registrados():
    cabecalho = _cabecalho(_texto(NOVA))
    assert cabecalho["id"] == "DEV-2026-1044"
    assert cabecalho["estado"] == "FECHADA"
    assert cabecalho["trilho"] == "rapido"
    assert cabecalho["aceite"] == [ACEITE]
    assert len(cabecalho["tarefas"]) == 1
    tarefa = cabecalho["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    for caminho in (
        ACEITE,
        ACEITE_DO_PDV,
        "shopman/backstage/tests/test_pos_offline_queue.py",
        "surfaces/pos-nuxt/tests/composables/usePosOfflineSales.report.test.ts",
        "scripts/test-shard-weights.json",
        "docs/coordination/commitments/DEV-2026-1044.json",
    ):
        assert caminho in tarefa["pode_tocar"], f"o pode_tocar da frente não traz {caminho}"
    ficha = _texto(NOVA)
    for numero in (1, 2, 3):
        assert f"Lacuna {numero}:" in ficha, f"a ficha não registra a lacuna {numero}"
    compromisso = json.loads(_texto(LEDGER))
    assert compromisso["estado"] == "FEITO", "o compromisso da frente não está FEITO"
    assert compromisso["prova"] != "-", "o compromisso FEITO está sem prova"
