"""Aceite de contrato das lacunas 1 e 3 da auditoria #4840 na ficha DEV-2026-307.

Esta parte 1 trava o contrato que a ficha 307 passa a registrar: a pilha deriva `STORE_CLOSED`
antes da trava e exporta `JOURNEY_STORE_CLOSED=1` no caminho válido, a ficha decide a recusa de
23:58 e 23:59, e a prova do componente volta ao cabeçalho com o vitest e a linha ativa de amanhã
marcado. O comportamento da meia-noite no runner e o aceite completo entram na parte 2, no PR
#4984, que fecha a #4840.

No `main` de antes este aceite falha por `AssertionError`: a ficha não tem a seção da auditoria
#4840 e o cabeçalho não cita `menuDayFirst.test.ts`. Nada toca banco, rede ou browser.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = Path(os.environ.get("LACUNAS_4840_FICHA") or RAIZ / "docs/frentes/DEV-2026-307.md")
PILHA = RAIZ / "scripts/run_storefront_journeys.sh"
COMPONENTE = RAIZ / "surfaces/storefront-nuxt/tests/pages/menuDayFirst.test.ts"
VITEST_CONFIG = RAIZ / "surfaces/storefront-nuxt/vitest.config.ts"

DERIVACAO = 'STORE_CLOSED="${JOURNEYS_STORE_CLOSED:-0}"'
GUARDA = 'if [[ "${STORE_CLOSED}" == "1" ]]; then'
SECAO = "## Decisões da auditoria #4840"
MEIA_NOITE = "2026-12-09T23:59:00-03:00"
MEIA_NOITE_MENOS_UM = "2026-12-09T23:58:00-03:00"
ACEITA_TARDE = "2026-12-09T23:57:00-03:00"


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _secao(texto: str) -> str:
    """Só a seção da auditoria #4840: as lacunas da #4832 também começam com "- Lacuna N ("."""
    inicio = texto.find(SECAO)
    assert inicio >= 0, "a ficha 307 não registra as decisões da auditoria #4840"
    fim = texto.find("\n## ", inicio + len(SECAO))
    return texto[inicio:fim if fim >= 0 else len(texto)]


def _decisao(texto: str, numero: int) -> str:
    trecho = _secao(texto)
    marcador = f"- Lacuna {numero} ("
    inicio = trecho.find(marcador)
    assert inicio >= 0, f"a ficha 307 não separa a lacuna {numero} da auditoria #4840"
    fim = trecho.find("\n- Lacuna ", inicio + 1)
    return " ".join(trecho[inicio:fim if fim >= 0 else len(trecho)].split())


def _bloco_da_guarda() -> str:
    """As linhas reais da derivação e da trava da pilha, para executar em bash."""
    linhas = _texto(PILHA).splitlines()
    inicio = next((i for i, linha in enumerate(linhas) if linha.startswith("STORE_CLOSED=")), None)
    assert inicio is not None, "a pilha não deriva STORE_CLOSED de JOURNEYS_STORE_CLOSED"
    assert linhas[inicio].strip() == DERIVACAO, "a pilha não usa JOURNEYS_STORE_CLOSED como fonte"
    fim = next((i for i in range(inicio, len(linhas)) if not linhas[i].strip()), None)
    assert fim is not None, "a trava da pilha não fecha"
    bloco = linhas[inicio:fim]
    assert any(linha.strip() == GUARDA for linha in bloco), "a trava da pilha não é a do STORE_CLOSED"
    return "\n".join(bloco)


def _bloco_do_marcador() -> str | None:
    """O bloco real do seed da casa que fecha, com o export do marcador no lugar em que ele vive."""
    linhas = _texto(PILHA).splitlines()
    inicio = next(
        (i for i, linha in enumerate(linhas) if linha.strip() == 'if [[ -n "${JOURNEYS_CLOSING_IN_MINUTES:-}" ]]; then'),
        None,
    )
    if inicio is None:
        return None
    fim = next((i for i in range(inicio + 1, len(linhas)) if linhas[i] == "fi"), None)
    if fim is None:
        return None
    bloco = linhas[inicio:fim + 1]
    if not any("export JOURNEY_STORE_CLOSED=1" in linha for linha in bloco):
        return None
    return "\n".join(bloco)


def _roda_guarda(tmp_path: Path) -> subprocess.CompletedProcess:
    """Executa a derivação, a trava e o bloco real do seed no caminho válido, sem banco."""
    marcador = _bloco_do_marcador()
    if marcador is None:
        return subprocess.CompletedProcess(
            args=[],
            returncode=1,
            stdout="",
            stderr="o export do marcador não está no bloco real do seed da casa que fecha",
        )
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "PYTHON_BIN": shutil.which("true") or "true",
        "JOURNEYS_STORE_CLOSED": "1",
        "TEST_STACK_CONTROL_DIR": str(tmp_path / "controle"),
        "JOURNEYS_CLOSING_IN_MINUTES": "1",
    }
    fragmento = "\n".join([_bloco_da_guarda(), marcador, 'printf "%s" "${JOURNEY_STORE_CLOSED:-}"'])
    return subprocess.run(
        ["bash", "-c", f"set -euo pipefail\n{fragmento}"],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_lacuna_1_o_caminho_valido_da_pilha_exporta_o_marcador(tmp_path):
    """A trava deriva STORE_CLOSED e, com todos os parâmetros, exporta JOURNEY_STORE_CLOSED=1."""
    trecho = _decisao(_texto(FICHA), 1)
    assert DERIVACAO in trecho, "a ficha não registra a derivação de STORE_CLOSED"
    assert "caminho válido" in trecho, "a ficha não manda aceitar o caminho válido, além das recusas"
    proc = _roda_guarda(tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert "Banco e seed" in proc.stdout, "o bloco real do seed da casa que fecha não rodou"
    assert proc.stdout.splitlines()[-1] == "1", "a trava real não exportou JOURNEY_STORE_CLOSED=1 no caminho válido"


def test_lacuna_2_a_ficha_decide_a_meia_noite():
    """A ficha separa o que recusa (23:58 e 23:59) do que ainda cabe no dia (23:57)."""
    trecho = _decisao(_texto(FICHA), 2)
    assert MEIA_NOITE in trecho, "a ficha não registra o caso da meia-noite"
    assert MEIA_NOITE_MENOS_UM in trecho, "a ficha não registra o caso que também muda o dia"
    assert ACEITA_TARDE in trecho, "a ficha não registra o caso que ainda cabe no dia"
    assert "antes de qualquer rodada" in trecho, "a ficha não decide recusar antes das rodadas"


def test_lacuna_3_a_prova_do_componente_volta_ao_cabecalho():
    """O teste real da B1 volta ao cabeçalho e roda no vitest com as dependências instaladas."""
    texto = _texto(FICHA)
    trecho = _decisao(texto, 3)
    assert "menuDayFirst.test.ts" in trecho, "a ficha não registra a prova do componente"
    assert "vitest" in trecho, "a ficha não diz que a prova executa o vitest"
    provas = _cabecalho(texto)["provas"]
    da_b1 = [prova for prova in provas if "menuDayFirst.test.ts" in prova["comando"]]
    assert da_b1, "a prova que exercita menuDayFirst.test.ts saiu do cabeçalho"
    assert all("vitest" in prova["comando"] for prova in da_b1), "a prova do componente não executa o vitest"
    assert any("node_modules" in prova["comando"] and "else" in prova["comando"] for prova in da_b1), (
        "a prova não separa a execução com dependências do sandbox sem elas"
    )
    assert any("data-state" in prova["comando"] and "checked" in prova["comando"] for prova in da_b1), (
        "a prova não confere que amanhã fica marcado na folha"
    )
    assert any("it.skip" in prova["comando"] for prova in da_b1), (
        "a prova não recusa o caso pulado"
    )
    assert any(".not.toBe" in prova["comando"] and "unchecked" in prova["comando"] for prova in da_b1), (
        "a prova não recusa o oposto de amanhã marcado"
    )
    config = _texto(VITEST_CONFIG)
    assert "'tests/pages/**/*.test.ts'" in config, "o teste do componente não está na suíte que roda no preflight"
    componente = _texto(COMPONENTE)
    for fragmento in ("data-menu-day-sheet", "Hoje já encerramos.", "Encomendar para amanhã", "data-menu-day-option"):
        assert fragmento in componente, f"o teste do componente não cobre {fragmento!r}"
