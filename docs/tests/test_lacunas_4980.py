"""Aceite do reparo das lacunas da auditoria #4980 no reparo da #4832.

A auditoria do PR #4977 mediu duas lacunas no aceite da ficha DEV-2026-1062:

1. O `test_lacunas_7_e_9` de `docs/tests/test_lacunas_4832_ficha.py` executa a
   comparação com um `node` falso e confere a ordem e os argumentos, mas não lê o
   relatório real. Se `experience-compare-report.mjs` parar de ler `audit.json` ou
   `playwright.json`, o aceite continua verde e o relatório publicado perde as
   capturas e os fatos, contra a decisão da lacuna 9 e o K5.
2. Nenhuma prova da ficha DEV-2026-1062 executa o Vitest do aceite da jornada. Se
   `menuDayFirst.test.ts` ou `test_03_encomenda_fechada.test.ts` quebrar na coleta,
   todas as provas declaradas continuam verdes.

No main de antes este aceite falha por `AssertionError`: a trava antiga não cita as
duas entradas do relatório e a ficha 1062 não tem prova do Vitest. No PR a trava
confere o relatório real e a ficha ganha a prova condicional: executa o Vitest
quando as dependências estão instaladas e, sem elas, prende o hash dos dois
arquivos.

Lê só `docs/`, `scripts/` e os testes; não toca Django, banco, rede nem código de
produção.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
NOVA = RAIZ / "docs/frentes/DEV-2026-1119.md"
HISTORICA = RAIZ / "docs/frentes/DEV-2026-1062.md"
FICHA_307 = RAIZ / "docs/frentes/DEV-2026-307.md"
ACEITE_ANTIGO = RAIZ / "docs/tests/test_lacunas_4832_ficha.py"
RELATORIO = RAIZ / "surfaces/storefront-nuxt/scripts/experience-compare-report.mjs"
MENU = RAIZ / "surfaces/storefront-nuxt/tests/pages/menuDayFirst.test.ts"
JORNADA = RAIZ / "surfaces/storefront-nuxt/tests/pages/test_03_encomenda_fechada.test.ts"
LEDGER = RAIZ / "docs/coordination/commitments/DEV-2026-1119.json"
ACEITE = "docs/tests/test_lacunas_4980.py"
LEITURAS = (
    "readJson(join(root, journey, step, 'audit.json'))",
    "readJson(join(root, 'playwright.json'))",
)


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _prova(comando_contem: str) -> dict:
    provas = _cabecalho(_texto(HISTORICA)).get("provas") or []
    achadas = [prova for prova in provas if comando_contem in prova["comando"]]
    assert achadas, f"nenhuma prova da ficha 1062 contém {comando_contem!r}"
    return achadas[0]


def _corpo_do_relatorio(texto: str) -> str:
    """O `run(variant)` do relatório real, sem os comentários do topo do arquivo."""
    inicio = texto.index("function run (variant) {")
    fim = texto.index("\n}\n", inicio)
    return texto[inicio:fim]


def test_lacuna_1_a_trava_le_o_relatorio_real():
    bloco = _texto(ACEITE_ANTIGO).split("def test_lacunas_7_e_9", 1)[1].split("\ndef ", 1)[0]
    assert "audit.json" in bloco, "a trava antiga não confere o audit.json"
    assert "playwright.json" in bloco, "a trava antiga não confere o playwright.json"
    assert "_texto(RAIZ / RELATORIO)" in bloco, "a trava antiga não lê o relatório real"
    corpo = _corpo_do_relatorio(_texto(RELATORIO))
    for leitura in LEITURAS:
        assert leitura in corpo, f"o relatório real não lê {leitura!r}"
    assert "journeys[journey]" in corpo, "o relatório não publica os passos lidos do audit.json"
    assert "results:" in corpo, "o relatório não publica os resultados lidos do playwright.json"


def test_lacuna_2_a_ficha_1062_executa_o_vitest():
    prova = _prova("vitest run tests/pages/menuDayFirst.test.ts")
    comando = prova["comando"]
    assert "tests/pages/test_03_encomenda_fechada.test.ts" in comando, (
        "a prova não executa o aceite da jornada"
    )
    assert "if [ -d surfaces/storefront-nuxt/node_modules ]" in comando, (
        "a prova não decide entre executar e prender o hash"
    )
    assert "hashlib.sha256" in comando, "o fallback sem dependências não confere o hash"
    assert hashlib.sha256(MENU.read_bytes()).hexdigest() in comando, (
        "o fallback não prende o hash de menuDayFirst.test.ts"
    )
    assert hashlib.sha256(JORNADA.read_bytes()).hexdigest() in comando, (
        "o fallback não prende o hash de test_03_encomenda_fechada.test.ts"
    )
    assert "preflight da nuvem" in _texto(FICHA_307), "a ficha 307 não mantém a promessa da prova"


def test_a_frente_o_aceite_e_o_compromisso_estao_registrados():
    cabecalho = _cabecalho(_texto(NOVA))
    assert cabecalho["id"] == "DEV-2026-1119"
    assert cabecalho["estado"] == "FECHADA"
    assert cabecalho["trilho"] == "rapido"
    assert cabecalho["aceite"] == [ACEITE]
    tarefa = cabecalho["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    for caminho in (
        ACEITE,
        "docs/frentes/DEV-2026-1119.md",
        "docs/frentes/DEV-2026-1062.md",
        "docs/tests/test_lacunas_4832_ficha.py",
        "docs/coordination/commitments/DEV-2026-1119.json",
    ):
        assert caminho in tarefa["pode_tocar"], f"{caminho} fora do pode_tocar"
    compromisso = json.loads(_texto(LEDGER))
    assert compromisso["estado"] == "FEITO", "o compromisso da frente não está FEITO"
    assert "#4980" in compromisso["prova"], "a prova do compromisso não cita a issue"
