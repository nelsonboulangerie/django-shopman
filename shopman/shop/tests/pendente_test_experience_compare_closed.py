"""A comparação A/B mede a encomenda com a loja fechada (#3575).

Monta uma árvore falsa com o ``scripts/run_experience_compare.sh`` de verdade e um
``scripts/run_storefront_journeys.sh`` que registra o ambiente de cada rodada. ``node`` e
``PYTHON`` falsos deixam o teste sem banco, sem rede e sem browser. Contra o ``main`` o
script só roda as duas rodadas da loja aberta: a cena fechada não existe.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[3]
HELPER = """
import json, os, sys
from pathlib import Path
clock = Path(os.environ["TEST_STACK_CONTROL_DIR"]) / "clock"
with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps({
        "fase": sys.argv[1],
        "variante": os.environ.get("EXPERIENCE_VARIANT"),
        "cena": os.environ.get("EXPERIENCE_SCENE"),
        "saida": os.environ.get("EXPERIENCE_OUT"),
        "fechada": os.environ.get("JOURNEYS_STORE_CLOSED"),
        "fechando": os.environ.get("JOURNEYS_CLOSING_IN_MINUTES"),
        "jornada_fechada": os.environ.get("JOURNEY_STORE_CLOSED"),
        "argumentos": sys.argv[2:],
        "controle": os.environ.get("TEST_STACK_CONTROL_DIR"),
        "texto": clock.read_text(encoding="utf-8"),
    }) + "\\n")
"""


@pytest.fixture
def arvore(tmp_path):
    """A árvore falsa e o runner: o script de verdade e as jornadas que só registram."""
    raiz = tmp_path / "arvore"
    for pasta in ("scripts", "surfaces/storefront-nuxt/app", "surfaces/storefront-nuxt/scripts", "bin"):
        (raiz / pasta).mkdir(parents=True)
    (raiz / "surfaces/storefront-nuxt/scripts/experience-compare-report.mjs").write_text("")
    (raiz / "scripts/run_experience_compare.sh").write_bytes((RAIZ / "scripts/run_experience_compare.sh").read_bytes())
    (raiz / "bin/node").write_text('#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> "${FAKE_NODE_LOG}"\nexit 0\n')
    python = raiz / "python"
    python.write_text(
        f"#!{sys.executable}\nimport os, subprocess, sys\n"
        "if sys.argv[1:2] == ['-c']:\n"
        "    raise SystemExit(subprocess.call([sys.executable] + sys.argv[1:]))\n"
        "if os.environ.get('FAKE_SEED_FAIL') == '1':\n"
        "    raise SystemExit(1)\n"
        "raise SystemExit(0)\n"
    )
    helper = raiz / "registra.py"
    helper.write_text(HELPER)
    jornadas = raiz / "scripts/run_storefront_journeys.sh"
    jornadas.write_text(
        "#!/usr/bin/env bash\nset -euo pipefail\n"
        f'"{sys.executable}" "{helper}" antes "$@"\n'
        'bash -c "${JOURNEYS_AFTER_SEED}"\n'
        f'"{sys.executable}" "{helper}" depois "$@"\n'
    )
    for executavel in (raiz / "bin/node", python, jornadas):
        executavel.chmod(0o755)
    log = tmp_path / "execucoes.jsonl"
    node_log = tmp_path / "node.log"

    def roda(instante, saida, extra=None):
        log.write_text("")
        node_log.write_text("")
        env = os.environ.copy()
        env.update(
            {
                "PATH": f"{raiz / 'bin'}{os.pathsep}{env['PATH']}",
                "EXPERIENCE_SKIP_BUILD": "1",
                "EXPERIENCE_REFS": "prova-e2e",
                "EXPERIENCE_NOW": instante,
                "EXPERIENCE_OUT": str(saida),
                "DATABASE_URL": "postgres://localhost/nao-usado",
                "PYTHON": str(python),
                "FAKE_LOG": str(log),
                "FAKE_NODE_LOG": str(node_log),
            }
        )
        env.pop("EXPERIENCE_SCENES", None)
        env.update(extra or {})
        proc = subprocess.run(
            ["bash", str(raiz / "scripts/run_experience_compare.sh")],
            cwd=raiz,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        return proc, log, node_log

    return roda


def _registros(log: Path) -> list[dict]:
    return [json.loads(linha) for linha in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


def test_a_comparacao_roda_a_cena_fechada_nas_duas_versoes(arvore, tmp_path):
    saida = tmp_path / "saida"
    instante = "2026-12-09T10:00:00-03:00"
    proc, log, node_log = arvore(instante, saida)
    assert proc.returncode == 0, proc.stderr
    registros = _registros(log)
    rodadas = [r for r in registros if r["fase"] == "depois"]
    assert len(rodadas) == 4, f"quatro rodadas (aberta A/B e fechada A/B), veio {len(rodadas)}: {proc.stderr}"
    assert [(r["cena"], r["variante"]) for r in rodadas] == [
        ("aberta", "a"),
        ("aberta", "b"),
        ("fechada", "a"),
        ("fechada", "b"),
    ], proc.stderr

    antes = [r for r in registros if r["fase"] == "antes"]
    assert {r["texto"] for r in antes} == {instante}, "o seed das duas cenas lê o instante aberto"

    abertas = [r for r in rodadas if r["cena"] == "aberta"]
    assert {r["texto"] for r in abertas} == {instante}
    assert {r["saida"] for r in abertas} == {str(saida)}
    assert {r["fechada"] for r in abertas} == {None}
    assert {tuple(r["argumentos"]) for r in abertas} == {()}

    fechadas = [r for r in rodadas if r["cena"] == "fechada"]
    assert {r["texto"] for r in fechadas} == {"2026-12-09T10:02:00-03:00"}
    assert {r["saida"] for r in fechadas} == {str(saida / "fechada")}
    assert {r["fechada"] for r in fechadas} == {"1"}
    assert {r["fechando"] for r in fechadas} == {"1"}
    assert {tuple(r["argumentos"]) for r in fechadas} == {("03-encomenda-outro-dia",)}

    relatorios = [linha for linha in node_log.read_text(encoding="utf-8").splitlines() if linha]
    assert len(relatorios) == 2, relatorios
    assert {linha.rsplit(" ", 1)[-1] for linha in relatorios} == {str(saida), str(saida / "fechada")}


def test_o_ambiente_nao_contamina_a_cena_aberta(arvore, tmp_path):
    """Quem já exporta a pilha fechada não muda a cena aberta: o script limpa os três."""
    saida = tmp_path / "saida"
    proc, log, _ = arvore(
        "2026-12-09T10:00:00-03:00",
        saida,
        {"JOURNEYS_STORE_CLOSED": "1", "JOURNEYS_CLOSING_IN_MINUTES": "5", "JOURNEY_STORE_CLOSED": "1"},
    )
    assert proc.returncode == 0, proc.stderr
    rodadas = [r for r in _registros(log) if r["fase"] == "depois"]
    abertas = [r for r in rodadas if r["cena"] == "aberta"]
    assert {r["fechada"] for r in abertas} == {None}
    assert {r["fechando"] for r in abertas} == {None}
    assert {r["jornada_fechada"] for r in abertas} == {None}
    fechadas = [r for r in rodadas if r["cena"] == "fechada"]
    assert {r["fechada"] for r in fechadas} == {"1"}
    assert {r["fechando"] for r in fechadas} == {"1"}


def test_o_relogio_fixo_governa_o_localtime_do_seed(tmp_path):
    """O seed fecha a casa pelo ``timezone.localtime()``; o relógio fixo tem de valer nele."""
    from django.utils import timezone

    from config import test_clock

    clock = tmp_path / "clock"
    clock.write_text("2026-12-09T10:00:00-03:00", encoding="utf-8")
    original = timezone.now
    test_clock.install(clock)
    try:
        assert timezone.localtime().strftime("%Y-%m-%d %H:%M") == "2026-12-09 10:00"
    finally:
        timezone.now = original
        test_clock._state["path"] = None


def test_a_pilha_recusa_a_cena_fechada_sem_o_relogio_fixo():
    """A pilha da casa que fecha exige o arquivo do relógio; sem ele, para antes do banco."""
    env = os.environ.copy()
    env.update(
        {
            "DATABASE_URL": "postgres://localhost:1/nao-usado",
            "JOURNEYS_STORE_CLOSED": "1",
            "JOURNEYS_CLOSING_IN_MINUTES": "1",
            "JOURNEYS_SKIP_BUILD": "1",
            "JOURNEYS_WITH_GESTOR": "0",
            "PYTHON": sys.executable,
        }
    )
    env.pop("TEST_STACK_CONTROL_DIR", None)
    proc = subprocess.run(
        ["bash", str(RAIZ / "scripts/run_storefront_journeys.sh")],
        cwd=RAIZ,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 2, proc.stderr
    assert "TEST_STACK_CONTROL_DIR" in proc.stderr


def test_a_pilha_recusa_a_cena_fechada_sem_os_minutos_de_fechamento(tmp_path):
    """Com o relógio presente e sem JOURNEYS_CLOSING_IN_MINUTES, a pilha para antes do banco."""
    env = os.environ.copy()
    env.update(
        {
            "DATABASE_URL": "postgres://localhost:1/nao-usado",
            "JOURNEYS_STORE_CLOSED": "1",
            "JOURNEYS_SKIP_BUILD": "1",
            "JOURNEYS_WITH_GESTOR": "0",
            "TEST_STACK_CONTROL_DIR": str(tmp_path / "controle"),
            "PYTHON": sys.executable,
        }
    )
    env.pop("JOURNEYS_CLOSING_IN_MINUTES", None)
    proc = subprocess.run(
        ["bash", str(RAIZ / "scripts/run_storefront_journeys.sh")],
        cwd=RAIZ,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 2, proc.stderr
    assert "JOURNEYS_CLOSING_IN_MINUTES" in proc.stderr


def test_a_pilha_exporta_o_marcador_da_jornada_fechada():
    """A cena fechada só mede o desvio se a pilha real marcar a jornada de verdade."""
    texto = (RAIZ / "scripts/run_storefront_journeys.sh").read_text(encoding="utf-8")
    assert "if false" not in texto
    linhas = [linha for linha in texto.splitlines() if not linha.lstrip().startswith("#")]
    assert any(
        'if [[ "${STORE_CLOSED}" == "1" ]]; then export JOURNEY_STORE_CLOSED=1; fi' in linha
        for linha in linhas
    ), "o marcador tem de ser exportado no código, não num comentário"


def test_a_falha_do_seed_nao_grava_o_clock_fechado(arvore, tmp_path):
    """Se o seed falha, o clock não vira o instante fechado e a comparação sai vermelha."""
    saida = tmp_path / "saida"
    instante = "2026-12-09T10:00:00-03:00"
    proc, log, _ = arvore(instante, saida, {"FAKE_SEED_FAIL": "1"})
    assert proc.returncode != 0, "a falha do seed tem de derrubar a comparação"
    antes = [r for r in _registros(log) if r["fase"] == "antes"]
    assert len(antes) == 4, f"as quatro rodadas começam, e o seed falha em todas: {proc.stderr}"
    assert (saida / "controle" / "clock").read_text(encoding="utf-8") == instante
