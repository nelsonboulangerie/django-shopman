"""Aceite das três lacunas da auditoria #4840 na ficha DEV-2026-307.

A auditoria do PR #4836 mediu três lacunas na ficha que descreve a comparação A/B da encomenda
com a loja fechada:

1. A ficha manda acrescentar a trava de ``STORE_CLOSED`` sem inicializar a variável; com
   ``set -u`` o caminho válido da pilha terminaria em ``unbound variable``. Os aceites só
   exercitavam as duas recusas e procuravam a linha literal.
2. ``EXPERIENCE_NOW=2026-12-09T23:59:00-03:00`` passava pela validação do runner, mas o
   fechamento de um minuto caía no dia seguinte e o seed recusava. A ficha não decidia o
   resultado dessa classe de entrada.
3. A ficha afirmava como fato que a tela da B1 já abre a folha, marca amanhã e confirma, mas
   tinha removido a prova que exercitava ``menuDayFirst.test.ts``; o aceite da jornada com um
   ``Page`` falso podia passar sem os componentes reais.

No ``main`` de antes este aceite falha por ``AssertionError``: a ficha não tem a seção nova, o
runner aceita a meia-noite e o cabeçalho não traz a prova do componente. No PR ele lê a ficha
real, executa a trava da pilha no caminho válido e roda a comparação numa árvore falsa, sem
banco, rede ou browser.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = Path(os.environ.get("LACUNAS_4840_FICHA") or RAIZ / "docs/frentes/DEV-2026-307.md")
FICHA_DO_REPARO = RAIZ / "docs/frentes/DEV-2026-1066.md"
COMPROMISSO = RAIZ / "docs/coordination/commitments/DEV-2026-1066.json"
ACEITE = "docs/tests/test_lacunas_4840_ficha.py"
PILHA = RAIZ / "scripts/run_storefront_journeys.sh"
COMPARACAO = RAIZ / "scripts/run_experience_compare.sh"
COMPONENTE = RAIZ / "surfaces/storefront-nuxt/tests/pages/menuDayFirst.test.ts"
VITEST_CONFIG = RAIZ / "surfaces/storefront-nuxt/vitest.config.ts"
GUIA = RAIZ / "docs/guides/comparacao-ab-supervisionada.md"

DERIVACAO = 'STORE_CLOSED="${JOURNEYS_STORE_CLOSED:-0}"'
GUARDA = 'if [[ "${STORE_CLOSED}" == "1" ]]; then'
EXPORT = 'if [[ "${STORE_CLOSED}" == "1" ]]; then export JOURNEY_STORE_CLOSED=1; fi'
SECAO = "## Decisões da auditoria #4840"
ABERTA = "2026-12-09T10:00:00-03:00"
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


def _rodar_comparacao(tmp_path: Path, instante: str) -> tuple[subprocess.CompletedProcess, Path, Path, Path]:
    """A árvore falsa do aceite: o runner real, a pilha e o node falsos, sem banco nem browser."""
    raiz = tmp_path / "arvore"
    for pasta in ("scripts", "surfaces/storefront-nuxt/app", "surfaces/storefront-nuxt/scripts", "bin"):
        (raiz / pasta).mkdir(parents=True)
    (raiz / "surfaces/storefront-nuxt/scripts/experience-compare-report.mjs").write_text("", encoding="utf-8")
    (raiz / "scripts/run_experience_compare.sh").write_bytes(_texto(COMPARACAO).encode("utf-8"))
    jornadas = raiz / "scripts/run_storefront_journeys.sh"
    jornadas.write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'printf "%s %s\\n" "${EXPERIENCE_SCENE}" "${EXPERIENCE_VARIANT}" >> "${FAKE_LOG}"\n'
        'bash -c "${JOURNEYS_AFTER_SEED}"\n',
        encoding="utf-8",
    )
    node = raiz / "bin/node"
    node.write_text('#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> "${FAKE_NODE_LOG}"\nexit 0\n', encoding="utf-8")
    npx = raiz / "bin/npx"
    npx.write_text('#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> "${FAKE_BUILD_LOG}"\nexit 0\n', encoding="utf-8")
    python = raiz / "python"
    python.write_text(
        f"#!{sys.executable}\nimport subprocess, sys\n"
        "if sys.argv[1:2] == ['-c']:\n"
        "    raise SystemExit(subprocess.call([sys.executable] + sys.argv[1:]))\n"
        "raise SystemExit(0)\n",
        encoding="utf-8",
    )
    for executavel in (jornadas, node, npx, python):
        executavel.chmod(0o755)
    log = tmp_path / "rodadas.log"
    build_log = tmp_path / "build.log"
    saida = tmp_path / "saida"
    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{raiz / 'bin'}{os.pathsep}{env['PATH']}",
            "DATABASE_URL": "postgres://localhost/nao-usado",
            "EXPERIENCE_REFS": "prova-e2e",
            "EXPERIENCE_NOW": instante,
            "EXPERIENCE_OUT": str(saida),
            "FAKE_LOG": str(log),
            "FAKE_NODE_LOG": str(tmp_path / "node.log"),
            "FAKE_BUILD_LOG": str(build_log),
            "PYTHON": str(python),
        }
    )
    proc = subprocess.run(
        ["bash", str(raiz / "scripts/run_experience_compare.sh")],
        cwd=raiz,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    return proc, log, build_log, saida


def _rodadas(log: Path) -> list[str]:
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def test_lacuna_1_o_caminho_valido_da_pilha_exporta_o_marcador(tmp_path):
    """A trava deriva STORE_CLOSED e, com todos os parâmetros, exporta JOURNEY_STORE_CLOSED=1."""
    trecho = _decisao(_texto(FICHA), 1)
    assert DERIVACAO in trecho, "a ficha não registra a derivação de STORE_CLOSED"
    assert "caminho válido" in trecho, "a ficha não manda aceitar o caminho válido, além das recusas"
    proc = _roda_guarda(tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert "Banco e seed" in proc.stdout, "o bloco real do seed da casa que fecha não rodou"
    assert proc.stdout.splitlines()[-1] == "1", "a trava real não exportou JOURNEY_STORE_CLOSED=1 no caminho válido"


def test_lacuna_2_a_meia_noite_e_recusada_antes_das_rodadas(tmp_path):
    """O runner recusa 23:59 antes de qualquer cena e mantém 10:00 nas quatro rodadas."""
    trecho = _decisao(_texto(FICHA), 2)
    assert MEIA_NOITE in trecho, "a ficha não registra o caso da meia-noite"
    assert MEIA_NOITE_MENOS_UM in trecho, "a ficha não registra o caso que também muda o dia"
    assert ACEITA_TARDE in trecho, "a ficha não registra o caso que ainda cabe no dia"
    assert "antes de qualquer rodada" in trecho, "a ficha não decide recusar antes das rodadas"
    for nome, instante in (("23h59", MEIA_NOITE), ("23h58", MEIA_NOITE_MENOS_UM)):
        caso = tmp_path / nome
        (caso / "saida").mkdir(parents=True)
        anterior = caso / "saida" / "relatorio.html"
        anterior.write_text("relatorio da rodada anterior", encoding="utf-8")
        proc, log, build, saida = _rodar_comparacao(caso, instante)
        assert proc.returncode == 2, (proc.stdout, proc.stderr)
        assert "meia-noite" in proc.stderr, proc.stderr
        assert "Use um instante mais cedo no mesmo dia." in proc.stderr, proc.stderr
        assert _rodadas(log) == [], "a comparação rodou uma cena antes de recusar o instante"
        assert (saida / "relatorio.html").read_text(encoding="utf-8") == "relatorio da rodada anterior", (
            "a recusa apagou o relatório da rodada anterior"
        )
        assert not build.exists() or build.read_text(encoding="utf-8") == "", "a recusa gastou o build antes de parar"
    ok, log_ok, build_ok, _ = _rodar_comparacao(tmp_path / "dia", ABERTA)
    assert ok.returncode == 0, (ok.stdout, ok.stderr)
    assert _rodadas(log_ok) == ["aberta a", "aberta b", "fechada a", "fechada b"]
    assert build_ok.exists() and build_ok.read_text(encoding="utf-8"), "o caminho válido não buildou a loja"
    tarde, log_tarde, build_tarde, _ = _rodar_comparacao(tmp_path / "tarde", ACEITA_TARDE)
    assert tarde.returncode == 0, (tarde.stdout, tarde.stderr)
    assert _rodadas(log_tarde) == ["aberta a", "aberta b", "fechada a", "fechada b"]
    assert build_tarde.exists() and build_tarde.read_text(encoding="utf-8"), "23:57 não buildou a loja"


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
    config = _texto(VITEST_CONFIG)
    assert "'tests/pages/**/*.test.ts'" in config, "o teste do componente não está na suíte que roda no preflight"
    componente = _texto(COMPONENTE)
    for fragmento in ("data-menu-day-sheet", "Hoje já encerramos.", "Encomendar para amanhã", "data-menu-day-option"):
        assert fragmento in componente, f"o teste do componente não cobre {fragmento!r}"


def test_a_ficha_do_reparo_e_o_compromisso_estao_fechados():
    cabecalho = _cabecalho(_texto(FICHA_DO_REPARO))
    assert cabecalho["id"] == "DEV-2026-1066"
    assert cabecalho["tipo"] == "reparo"
    assert cabecalho["estado"] == "FECHADA"
    assert cabecalho["trilho"] == "rapido"
    assert cabecalho["aceite"] == [ACEITE]
    assert len(cabecalho["tarefas"]) == 1
    tarefa = cabecalho["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    for caminho in (
        ACEITE,
        "docs/frentes/DEV-2026-1066.md",
        "docs/frentes/DEV-2026-307.md",
        "docs/coordination/commitments/DEV-2026-1066.json",
        "scripts/run_experience_compare.sh",
        "docs/guides/comparacao-ab-supervisionada.md",
    ):
        assert caminho in tarefa["pode_tocar"], f"{caminho} fora do pode_tocar"
    compromisso = json.loads(_texto(COMPROMISSO))
    assert compromisso["estado"] == "FEITO"
    assert "#4840" in compromisso["prova"]
