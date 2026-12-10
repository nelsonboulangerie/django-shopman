"""O relógio da comparação A/B é o mesmo nas rodadas de cada cena (#3574, #3575).

Monta uma árvore falsa com o ``scripts/run_experience_compare.sh`` de verdade e um
``scripts/run_storefront_journeys.sh`` que registra o ``clock`` antes e depois do seed (com
o ``mtime`` atrasado, como o seed demorado). ``node`` e ``PYTHON`` falsos deixam o teste
sem banco e sem rede.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

RAIZ = Path(__file__).resolve().parents[4]
HELPER = """
import json, os, sys
from pathlib import Path
clock = Path(os.environ["TEST_STACK_CONTROL_DIR"]) / "clock"; estado = clock.stat()
if sys.argv[1] == "atrasar":
    os.utime(clock, (estado.st_atime, estado.st_mtime - 3600))
else:
    with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as log:
        log.write(json.dumps({"fase": sys.argv[1], "variante": os.environ.get("EXPERIENCE_VARIANT"), "cena": os.environ.get("EXPERIENCE_SCENE"), "fechada": os.environ.get("JOURNEYS_STORE_CLOSED"), "argumentos": sys.argv[2:], "controle": os.environ.get("TEST_STACK_CONTROL_DIR"), "texto": clock.read_text(encoding="utf-8"), "mtime": estado.st_mtime}) + "\\n")
"""


@pytest.fixture
def arvore(tmp_path):
    """A árvore falsa e o runner: o script de verdade e as jornadas que só registram."""
    raiz = tmp_path / "arvore"
    for pasta in ("scripts", "surfaces/storefront-nuxt/app", "surfaces/storefront-nuxt/scripts", "bin"):
        (raiz / pasta).mkdir(parents=True)
    (raiz / "surfaces/storefront-nuxt/scripts/experience-compare-report.mjs").write_text("")
    (raiz / "scripts/run_experience_compare.sh").write_bytes((RAIZ / "scripts/run_experience_compare.sh").read_bytes())
    (raiz / "bin/node").write_text("#!/usr/bin/env bash\nexit 0\n")
    python = raiz / "python"
    python.write_text(f"#!{sys.executable}\nimport subprocess, sys\nif sys.argv[1:2] == ['-c']:\n    raise SystemExit(subprocess.call([sys.executable] + sys.argv[1:]))\nraise SystemExit(0)\n")
    (helper := raiz / "registra.py").write_text(HELPER)
    jornadas = raiz / "scripts/run_storefront_journeys.sh"
    jornadas.write_text(
        "#!/usr/bin/env bash\nset -euo pipefail\n"
        f'"{sys.executable}" "{helper}" antes "$@"\n'
        f'"{sys.executable}" "{helper}" atrasar\n'
        'bash -c "${JOURNEYS_AFTER_SEED}"\n'
        f'"{sys.executable}" "{helper}" depois "$@"\n'
    )
    for executavel in (raiz / "bin/node", python, jornadas):
        executavel.chmod(0o755)
    log = tmp_path / "execucoes.jsonl"

    def roda(instante=None, extra=None):
        log.write_text("")
        env = os.environ.copy()
        env.update({"PATH": f"{raiz / 'bin'}{os.pathsep}{env['PATH']}", "EXPERIENCE_SKIP_BUILD": "1", "EXPERIENCE_REFS": "prova-e2e", "DATABASE_URL": "postgres://localhost/nao-usado", "PYTHON": str(python), "FAKE_LOG": str(log)})
        env.pop("EXPERIENCE_NOW", None)
        env.pop("EXPERIENCE_OUT", None)
        if instante is not None:
            env["EXPERIENCE_NOW"] = instante
        env.update(extra or {})
        return subprocess.run(["bash", str(raiz / "scripts/run_experience_compare.sh")], cwd=raiz, env=env, capture_output=True, text=True, timeout=120), log

    return roda


def _registros(log: Path) -> list[dict]:
    return [json.loads(linha) for linha in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


def test_as_quatro_rodadas_gravam_o_mesmo_instante(arvore):
    instante = "2026-12-09T10:00:00-03:00"
    proc, log = arvore(instante)
    assert proc.returncode == 0, proc.stderr
    registros = _registros(log)
    assert [(r["fase"], r["cena"], r["variante"]) for r in registros] == [
        ("antes", "aberta", "a"), ("depois", "aberta", "a"),
        ("antes", "aberta", "b"), ("depois", "aberta", "b"),
        ("antes", "fechada", "a"), ("depois", "fechada", "a"),
        ("antes", "fechada", "b"), ("depois", "fechada", "b"),
    ]
    assert {r["texto"] for r in registros if r["fase"] == "antes"} == {instante}
    abertas = [r for r in registros if r["fase"] == "depois" and r["cena"] == "aberta"]
    fechadas = [r for r in registros if r["fase"] == "depois" and r["cena"] == "fechada"]
    assert {r["texto"] for r in abertas} == {instante}
    assert {r["texto"] for r in fechadas} == {"2026-12-09T10:02:00-03:00"}
    assert {tuple(r["argumentos"]) for r in fechadas} == {("03-encomenda-outro-dia",)}
    assert {r["fechada"] for r in fechadas} == {"1"}
    controles = {r["controle"] for r in registros}
    assert len(controles) == 1 and controles.pop().startswith("/")
    from django.utils import timezone

    from config.test_clock import offset_for

    clock = Path(registros[-1]["controle"]) / "clock"
    assert abs(timezone.now() + offset_for(clock) - datetime.fromisoformat("2026-12-09T10:02:00-03:00")) < timedelta(seconds=60)


@pytest.mark.parametrize("instante", ["2026-12-09T10:00:00-0300", "2026-02-30T10:00:00-03:00"])
def test_recusa_instante_invalido(arvore, instante):
    proc, log = arvore(instante)
    assert proc.returncode == 2
    assert _registros(log) == []
    assert "2026-12-09T10:00:00-03:00" in proc.stderr


@pytest.mark.parametrize("instante", ["2026-12-09T10:00-03:00", "2026-12-09T13:00:00Z", "2026-12-09T14:00:00+01:00"])
def test_aceita_as_formas_do_django(arvore, instante):
    proc, log = arvore(instante)
    assert proc.returncode == 0, proc.stderr
    esperado = {instante, (datetime.fromisoformat(instante) + timedelta(minutes=2)).isoformat()}
    assert {r["texto"] for r in _registros(log)} == esperado


def test_saida_relativa_e_padrao_sem_experience_now(arvore):
    proc, log = arvore("2026-12-09T10:00:00-03:00", {"EXPERIENCE_OUT": "saida"})
    assert proc.returncode == 0, proc.stderr
    assert all(Path(r["controle"]).is_absolute() for r in _registros(log))
    proc, log = arvore()
    assert proc.returncode == 0, proc.stderr
    hoje = datetime.now(ZoneInfo("America/Sao_Paulo")).date().isoformat()
    assert {r["texto"] for r in _registros(log)} == {f"{hoje}T10:00:00-03:00", f"{hoje}T10:02:00-03:00"}
