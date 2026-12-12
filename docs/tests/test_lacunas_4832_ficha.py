"""Aceite só de docs das dez lacunas da auditoria #4832 na ficha DEV-2026-307.

O corpo da issue traz cinco lacunas e os dois comentários, outras cinco. As lacunas 1 a 7 e 9 já
estavam no `main` desde o #4852 e viram trava; a 8 (a derivação do marcador da pilha) e a 10 (o
relatório fechado velho) ganham a trava que faltava. Este arquivo falha por `AssertionError` no main
de antes e passa com a ficha corrigida.

Lê só `docs/`, `scripts/` e os testes; não toca Django, banco, rede nem código de produção.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = Path(os.environ.get("LACUNAS_4832_FICHA") or RAIZ / "docs/frentes/DEV-2026-307.md")
FICHA_DO_REPARO = RAIZ / "docs/frentes/DEV-2026-1062.md"
COMPROMISSO = RAIZ / "docs/coordination/commitments/DEV-2026-1062.json"
PILHA = RAIZ / "scripts/run_storefront_journeys.sh"
COMPARACAO = RAIZ / "scripts/run_experience_compare.sh"
CLOCK = RAIZ / "shopman/shop/tests/e2e/test_experience_compare_clock.py"
JORNADA = RAIZ / "surfaces/storefront-nuxt/tests/pages/test_03_encomenda_fechada.test.ts"
RELATORIO = "surfaces/storefront-nuxt/scripts/experience-compare-report.mjs"
EXPORT = 'if [[ "${STORE_CLOSED}" == "1" ]]; then export JOURNEY_STORE_CLOSED=1; fi'
GUARDA = 'if [[ "${STORE_CLOSED}" == "1" ]]; then'
DERIVACAO = 'STORE_CLOSED="${JOURNEYS_STORE_CLOSED:-0}"'
ABERTA = "2026-12-09T10:00:00-03:00"
FECHADA = "2026-12-09T10:02:00-03:00"

LACUNAS = (
    (1, "corpo, linha 81", ("test_experience_compare_clock.py", "quatro rodadas", "oito registros")),
    (2, "corpo, linha 205", ("JOURNEYS_CLOSING_IN_MINUTES", "os dois nomes")),
    (3, "corpo, linha 209", ("aberta", "addsFromMenu")),
    (4, "corpo, linha 238", ("&&", "seed_experience", "clock")),
    (5, "corpo, linha 45", ("preflight da nuvem", "aceite da jornada")),
    (6, "comentário, linha 266", ("JOURNEY_STORE_CLOSED=1", "test_a_pilha_exporta_o_marcador_da_jornada_fechada")),
    (7, "comentário, linha 247", ("depois das duas versões", "node")),
    (8, "comentário, linha 225", ("STORE_CLOSED", "JOURNEYS_STORE_CLOSED", "derivação")),
    (9, "comentário, linha 207", ("depois das duas versões", "capturas")),
    (10, "comentário, linha 275", ("rm -rf", "${OUT}/fechada", "relatório fechado")),
)


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho}"
    return caminho.read_text(encoding="utf-8")


def _sem_comentarios(texto: str) -> str:
    """O TypeScript sem `//` nem `/* */`: leitura comentada não prova caso nem entrada."""
    texto = re.sub(r"/\*.*?\*/", "", texto, flags=re.S)
    return "\n".join(linha.split("//", 1)[0] for linha in texto.splitlines())


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _decisao(texto: str, numero: int) -> str:
    marcador = f"- Lacuna {numero} ("
    inicio = texto.find(marcador)
    assert inicio >= 0, f"a ficha não separa a lacuna {numero}"
    fim = texto.find("\n- Lacuna ", inicio + 1)
    return " ".join(texto[inicio:fim if fim >= 0 else len(texto)].split())


def _bloco_da_guarda() -> str:
    """As linhas reais do guarda da pilha, mais o export do marcador, para executar em bash."""
    linhas = _texto(PILHA).splitlines()
    inicio = next((i for i, linha in enumerate(linhas) if linha.startswith("STORE_CLOSED=")), None)
    assert inicio is not None, "a pilha não deriva STORE_CLOSED de JOURNEYS_STORE_CLOSED"
    assert linhas[inicio].strip() == DERIVACAO, "a pilha não usa JOURNEYS_STORE_CLOSED como fonte"
    fim = next((i for i in range(inicio, len(linhas)) if not linhas[i].strip()), None)
    assert fim is not None, "o guarda da pilha não fecha"
    bloco = linhas[inicio:fim]
    assert any(linha.strip() == GUARDA for linha in bloco), "o guarda da pilha não é o do STORE_CLOSED"
    export = next((linha for linha in linhas if "export JOURNEY_STORE_CLOSED=1" in linha), None)
    assert export is not None, "a pilha não exporta JOURNEY_STORE_CLOSED"
    return "\n".join([*bloco, export, 'printf "%s" "${JOURNEY_STORE_CLOSED:-}"'])


def _roda_guarda(tmp_path: Path, *, relogio: bool = True, minutos: bool = True) -> subprocess.CompletedProcess:
    """Executa o guarda real com o ambiente que o `run_storefront_journeys.sh` recebe."""
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "JOURNEYS_STORE_CLOSED": "1"}
    if relogio:
        env["TEST_STACK_CONTROL_DIR"] = str(tmp_path / "controle")
    if minutos:
        env["JOURNEYS_CLOSING_IN_MINUTES"] = "1"
    return subprocess.run(
        ["bash", "-c", _bloco_da_guarda()],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


def _rodar_comparacao(tmp_path: Path, saida: Path, *, falha_seed: bool = False) -> subprocess.CompletedProcess:
    """A árvore falsa do aceite da comparação: o script real, a pilha, o node e o python falsos."""
    raiz = tmp_path / "arvore"
    for pasta in ("scripts", "surfaces/storefront-nuxt/app", "surfaces/storefront-nuxt/scripts", "bin"):
        (raiz / pasta).mkdir(parents=True)
    (raiz / RELATORIO).write_text("")
    (raiz / "scripts/run_experience_compare.sh").write_text(_texto(COMPARACAO), encoding="utf-8")
    jornadas = raiz / "scripts/run_storefront_journeys.sh"
    jornadas.write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'if [[ -e "${EXPERIENCE_OUT}/fechada/relatorio.html" || -e "${EXPERIENCE_OUT}/relatorio.html" ]]; then\n'
        '  printf "%s\\n" "${EXPERIENCE_OUT}" >> "${FAKE_STALE_LOG}"\n'
        "fi\n"
        'printf "pilha %s %s\\n" "${EXPERIENCE_SCENE}" "${EXPERIENCE_VARIANT}" >> "${FAKE_SEQ_LOG}"\n'
        'printf "%s\\n" "$*" >> "${FAKE_LOG}"\n'
        'bash -c "${JOURNEYS_AFTER_SEED}"\n'
    )
    node = raiz / "bin/node"
    node.write_text(
        "#!/usr/bin/env bash\n"
        'printf "relatorio %s\\n" "${@: -1}" >> "${FAKE_SEQ_LOG}"\n'
        "printf '%s\\n' \"$*\" >> \"${FAKE_NODE_LOG}\"\n"
        "exit 0\n"
    )
    python = raiz / "python"
    python.write_text(
        f"#!{sys.executable}\nimport os, subprocess, sys\n"
        "if sys.argv[1:2] == ['-c']:\n"
        "    raise SystemExit(subprocess.call([sys.executable] + sys.argv[1:]))\n"
        "if os.environ.get('FAKE_SEED_FAIL') == '1' and os.environ.get('EXPERIENCE_SCENE') == 'fechada':\n"
        "    raise SystemExit(1)\n"
        "raise SystemExit(0)\n"
    )
    for executavel in (jornadas, node, python):
        executavel.chmod(0o755)
    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{raiz / 'bin'}{os.pathsep}{env['PATH']}",
            "DATABASE_URL": "postgres://localhost:1/nao-usado",
            "EXPERIENCE_SKIP_BUILD": "1",
            "EXPERIENCE_REFS": "prova-e2e",
            "EXPERIENCE_NOW": ABERTA,
            "EXPERIENCE_OUT": str(saida),
            "FAKE_LOG": str(tmp_path / "rodadas.log"),
            "FAKE_NODE_LOG": str(tmp_path / "node.log"),
            "FAKE_STALE_LOG": str(tmp_path / "relatorio-velho.log"),
            "FAKE_SEQ_LOG": str(tmp_path / "sequencia.log"),
            "FAKE_SEED_FAIL": "1" if falha_seed else "0",
            "PYTHON": str(python),
        }
    )
    return subprocess.run(
        ["bash", str(raiz / "scripts/run_experience_compare.sh")],
        cwd=raiz,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_as_dez_decisoes_estao_na_ficha():
    texto = _texto(FICHA)
    assert "## Decisões da auditoria #4832" in texto, "a ficha não registra a decisão da auditoria"
    for numero, origem, fragmentos in LACUNAS:
        trecho = _decisao(texto, numero)
        assert f"Lacuna {numero} ({origem})" in trecho, f"a ficha não separa a lacuna {numero}"
        for fragmento in fragmentos:
            assert fragmento in trecho, f"a lacuna {numero} não decide {fragmento!r}"


def test_lacuna_1_o_teste_do_relogio_esta_no_escopo():
    tarefas = _cabecalho(_texto(FICHA))["tarefas"]
    execucao = next(t for t in tarefas if t["papel"] == "execucao")
    assert "shopman/shop/tests/e2e/test_experience_compare_clock.py" in execucao["pode_tocar"]
    texto = _texto(CLOCK)
    assert '("antes", "fechada", "a")' in texto
    assert '("depois", "fechada", "b")' in texto
    assert '{"2026-12-09T10:02:00-03:00"}' in texto
    assert '{("03-encomenda-outro-dia",)}' in texto
    assert 'assert {r["fechada"] for r in fechadas} == {"1"}' in texto


def test_lacuna_2_a_pilha_exige_as_duas_variaveis(tmp_path):
    sem_relogio = _roda_guarda(tmp_path, relogio=False)
    assert sem_relogio.returncode == 2, sem_relogio.stdout
    assert "TEST_STACK_CONTROL_DIR" in sem_relogio.stderr
    sem_minutos = _roda_guarda(tmp_path, minutos=False)
    assert sem_minutos.returncode == 2, sem_minutos.stdout
    assert "JOURNEYS_CLOSING_IN_MINUTES" in sem_minutos.stderr


def test_lacuna_3_o_aceite_da_jornada_tem_o_caminho_aberto():
    texto = _sem_comentarios(_texto(JORNADA))
    assert "aberta:" in texto
    assert "addsFromMenu" in texto
    assert "expect(chamadas).not.toContain('goto /menu')" in texto
    assert not re.search(r"\b(?:it|test|describe)\.skip\b", texto), "a jornada não pode pular o caso aberto"


def test_lacuna_4_o_seed_e_o_clock_vao_com_e_comercial(tmp_path):
    saida = tmp_path / "saida"
    proc = _rodar_comparacao(tmp_path, saida, falha_seed=True)
    assert proc.returncode != 0, "a falha do seed tem de derrubar a comparação"
    assert (saida / "controle" / "clock").read_text(encoding="utf-8") == ABERTA


def test_lacuna_5_a_prova_executa_o_aceite_real():
    texto = _sem_comentarios(_texto(JORNADA))
    assert "import('../e2e/journeys/03-encomenda-outro-dia.spec')" in texto
    assert "estado.teste!.fn" in texto
    assert "addsFromMenu" in texto
    assert "preflight da nuvem" in _texto(FICHA)
    assert "B, casa fechada" not in _texto(FICHA)


def test_lacuna_6_a_pilha_real_exporta_o_marcador(tmp_path):
    proc = _roda_guarda(tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == "1", "a pilha real não exportou JOURNEY_STORE_CLOSED=1"


def _node_roda() -> bool:
    """O sandbox do `revisor.py provar` não lê o node de `/opt/homebrew`; a CI lê."""
    try:
        return subprocess.run(["node", "-e", ""], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _relatorio_real_publica(tmp_path: Path, *, auditoria: str, playwright: str) -> None:
    """Executa o relatório real sobre uma rodada mínima e cobra os dois fatos no Markdown.

    O `audit.json` de cada passo traz a regra `regra-do-audit`; o `playwright.json` traz a
    jornada `01-jornada` aprovada. Se o relatório parar de ler qualquer uma das duas
    entradas, o Markdown deixa de citar a regra ou o status, mesmo que os nomes continuem
    em strings ou comentários.
    """
    if not _node_roda():
        return
    saida = tmp_path / "relatorio"
    passo = saida / "a" / "01-jornada" / "passo-1"
    outra = saida / "a" / "02-outra" / "passo-1"
    passo.mkdir(parents=True)
    outra.mkdir(parents=True)
    (saida / "a" / "rodada.json").write_text(
        json.dumps({"startedAt": "2026-12-09T10:00:00-03:00", "customer": "cliente-da-prova", "refs": ["prova-4980"]}),
        encoding="utf-8",
    )
    (saida / "a" / playwright).write_text(
        json.dumps(
            {
                "suites": [
                    {
                        "specs": [
                            {"file": "01-jornada.spec.ts", "tests": [{"results": [{"status": "passed"}]}]},
                            {"file": "02-outra.spec.ts", "tests": [{"results": [{"status": "failed"}]}]},
                        ]
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    (outra / auditoria).write_text(
        json.dumps({"step": "passo-1", "url": "/outra", "viewports": {}}),
        encoding="utf-8",
    )
    (passo / auditoria).write_text(
        json.dumps(
            {
                "step": "passo-1",
                "url": "/prova-audit",
                "viewports": {
                    "375": {
                        "axe": [
                            {
                                "id": "regra-do-audit",
                                "impact": "serious",
                                "nodes": 1,
                                "help": "achado gravado no audit.json",
                            }
                        ]
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    proc = subprocess.run(
        ["node", str(RAIZ / RELATORIO), str(saida)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    markdown = (saida / "relatorio.md").read_text(encoding="utf-8")
    assert "regra-do-audit" in markdown, "o relatório real não publicou o achado lido de audit.json"
    assert "## 01-jornada (A: passou · B: -)" in markdown, (
        "o relatório real não publicou o status aprovado lido de playwright.json"
    )
    assert "## 02-outra (A: falhou · B: -)" in markdown, (
        "o relatório real não publicou o status reprovado lido de playwright.json"
    )


def test_lacunas_7_e_9_o_relatorio_roda_depois_do_laco(tmp_path):
    saida = tmp_path / "saida"
    proc = _rodar_comparacao(tmp_path, saida)
    assert proc.returncode == 0, proc.stderr
    sequencia = (tmp_path / "sequencia.log").read_text(encoding="utf-8").splitlines()
    assert sequencia == [
        "pilha aberta a",
        "pilha aberta b",
        f"relatorio {saida}",
        "pilha fechada a",
        "pilha fechada b",
        f"relatorio {saida}/fechada",
    ], sequencia
    relatorios = [linha for linha in (tmp_path / "node.log").read_text(encoding="utf-8").splitlines() if linha]
    assert len(relatorios) == 2, relatorios
    assert {linha.rsplit(" ", 1)[-1] for linha in relatorios} == {str(saida), str(saida / "fechada")}
    # A auditoria #4980: o node falso confere a chamada, e o relatório real é executado sobre
    # uma rodada mínima; as capturas e os fatos vêm do audit.json e o status, do playwright.json.
    _relatorio_real_publica(tmp_path, auditoria="audit.json", playwright="playwright.json")


def test_lacuna_8_o_guarda_deriva_o_marcador(tmp_path):
    proc = _roda_guarda(tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == "1", "STORE_CLOSED=0 com JOURNEYS_STORE_CLOSED=1 não pode passar"
    assert DERIVACAO in _texto(PILHA)


def test_lacuna_10_a_rodada_apaga_o_relatorio_fechado_antes(tmp_path):
    saida = tmp_path / "saida"
    (saida / "fechada").mkdir(parents=True)
    velho = saida / "fechada" / "relatorio.html"
    velho.write_text("verde de ontem", encoding="utf-8")
    proc = _rodar_comparacao(tmp_path, saida)
    assert proc.returncode == 0, proc.stderr
    assert not (tmp_path / "relatorio-velho.log").exists(), "o relatório velho estava visível durante uma rodada"
    assert not velho.exists(), "o relatório fechado de uma execução anterior não pode sobreviver"


def test_a_ficha_do_reparo_e_o_compromisso_estao_fechados():
    cabecalho = _cabecalho(_texto(FICHA_DO_REPARO))
    assert cabecalho["trilho"] == "rapido"
    assert cabecalho["estado"] == "FECHADA"
    assert cabecalho["aceite"] == ["docs/tests/test_lacunas_4832_ficha.py"]
    compromisso = json.loads(_texto(COMPROMISSO))
    assert compromisso["estado"] == "FEITO"
    assert "#4832" in compromisso["prova"]
