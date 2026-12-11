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
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-307.md"
FICHA_DO_REPARO = RAIZ / "docs/frentes/DEV-2026-1062.md"
COMPROMISSO = RAIZ / "docs/coordination/commitments/DEV-2026-1062.json"
PILHA = RAIZ / "scripts/run_storefront_journeys.sh"
COMPARACAO = RAIZ / "scripts/run_experience_compare.sh"
JORNADA = RAIZ / "surfaces/storefront-nuxt/tests/pages/test_03_encomenda_fechada.test.ts"
RELATORIO = "surfaces/storefront-nuxt/scripts/experience-compare-report.mjs"
EXPORT = 'if [[ "${STORE_CLOSED}" == "1" ]]; then export JOURNEY_STORE_CLOSED=1; fi'
DERIVACAO = 'STORE_CLOSED="${JOURNEYS_STORE_CLOSED:-0}"'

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
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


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


def _rodar_comparacao(tmp_path: Path, saida: Path) -> subprocess.CompletedProcess:
    """A árvore falsa do aceite da comparação: o script real, a pilha, o node e o python falsos."""
    raiz = tmp_path / "arvore"
    for pasta in ("scripts", "surfaces/storefront-nuxt/app", "surfaces/storefront-nuxt/scripts", "bin"):
        (raiz / pasta).mkdir(parents=True)
    (raiz / RELATORIO).write_text("")
    (raiz / "scripts/run_experience_compare.sh").write_bytes(COMPARACAO.read_bytes())
    jornadas = raiz / "scripts/run_storefront_journeys.sh"
    jornadas.write_text(
        "#!/usr/bin/env bash\nset -euo pipefail\nprintf '%s\\n' \"$*\" >> \"${FAKE_LOG}\"\n"
    )
    node = raiz / "bin/node"
    node.write_text("#!/usr/bin/env bash\nexit 0\n")
    python = raiz / "python"
    python.write_text(
        f"#!{sys.executable}\nimport subprocess, sys\n"
        "if sys.argv[1:2] == ['-c']:\n"
        "    raise SystemExit(subprocess.call([sys.executable] + sys.argv[1:]))\n"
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
            "EXPERIENCE_NOW": "2026-12-09T10:00:00-03:00",
            "EXPERIENCE_OUT": str(saida),
            "FAKE_LOG": str(tmp_path / "rodadas.log"),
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


def test_lacuna_2_a_pilha_exige_as_duas_variaveis():
    texto = _texto(PILHA)
    assert "JOURNEYS_STORE_CLOSED=1 exige TEST_STACK_CONTROL_DIR" in texto
    assert "JOURNEYS_STORE_CLOSED=1 exige JOURNEYS_CLOSING_IN_MINUTES" in texto


def test_lacuna_3_o_aceite_da_jornada_tem_o_caminho_aberto():
    texto = _texto(JORNADA)
    assert "aberta:" in texto
    assert "addsFromMenu" in texto
    assert "expect(chamadas).not.toContain('goto /menu')" in texto


def test_lacuna_4_o_seed_e_o_clock_vao_com_e_comercial():
    texto = _texto(COMPARACAO)
    assert "--cohort ${cohort}${EXPERIMENT_ARGS} && printf" in texto
    assert 'printf \'%s\' \'${scene_now}\' > \'${CONTROL}/clock\'' in texto


def test_lacuna_5_a_prova_nao_e_so_grep():
    texto = _texto(FICHA)
    assert "preflight da nuvem" in texto
    assert "aceite da jornada" in texto
    assert "B, casa fechada" not in texto, "a prova não executável do componente não volta"


def test_lacuna_6_a_pilha_real_exporta_o_marcador():
    assert EXPORT in _texto(PILHA)


def test_lacunas_7_e_9_o_relatorio_roda_depois_do_laco():
    linhas = _texto(COMPARACAO).splitlines()
    inicio = next(i for i, linha in enumerate(linhas) if "for variant in a b; do" in linha)
    fim = next(i for i in range(inicio, len(linhas)) if linhas[i].strip() == "done")
    relatorio = next(i for i, linha in enumerate(linhas) if "node \"${STORE_DIR}/scripts/experience-compare-report.mjs\"" in linha)
    assert inicio < fim < relatorio, "o relatório tem de rodar depois das duas versões"


def test_lacuna_8_o_guarda_deriva_o_marcador():
    texto = _texto(PILHA)
    assert DERIVACAO in texto, "o STORE_CLOSED tem de ser derivado de JOURNEYS_STORE_CLOSED, não fixado"
    assert EXPORT in texto


def test_lacuna_10_a_rodada_apaga_o_relatorio_fechado_antigo(tmp_path):
    saida = tmp_path / "saida"
    (saida / "fechada").mkdir(parents=True)
    velho = saida / "fechada" / "relatorio.html"
    velho.write_text("verde de ontem", encoding="utf-8")
    proc = _rodar_comparacao(tmp_path, saida)
    assert proc.returncode == 0, proc.stderr
    assert not velho.exists(), "o relatório fechado de uma execução anterior não pode sobreviver"


def test_a_ficha_do_reparo_e_o_compromisso_estao_fechados():
    cabecalho = _cabecalho(_texto(FICHA_DO_REPARO))
    assert cabecalho["trilho"] == "rapido"
    assert cabecalho["estado"] == "FECHADA"
    assert cabecalho["aceite"] == ["docs/tests/test_lacunas_4832_ficha.py"]
    compromisso = json.loads(_texto(COMPROMISSO))
    assert compromisso["estado"] == "FEITO"
    assert "#4832" in compromisso["prova"]
