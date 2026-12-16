"""A pilha das jornadas começa no relógio dela, não na hora em que a rodada cai (#3294).

A agenda do GitHub atrasa horas a rodada da madrugada, e depois das 23h da casa nada mais
se retira hoje (o corte do dia): na hora real, quase toda jornada reprovava. O
``scripts/run_storefront_journeys.sh`` de verdade roda aqui com um ``PYTHON`` falso, que
registra o que o seed recebe e para a pilha logo depois dele: sem banco, sem rede e sem
navegador.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

RAIZ = Path(__file__).resolve().parents[3]
CASA = ZoneInfo("America/Sao_Paulo")
PYTHON_FALSO = """
import json, os, sys
from pathlib import Path
if "seed" in sys.argv:
    controle = os.environ.get("TEST_STACK_CONTROL_DIR")
    clock = Path(controle) / "clock" if controle else None
    with open(os.environ["FAKE_LOG"], "w", encoding="utf-8") as log:
        json.dump({
            "argumentos": sys.argv[1:],
            "controle": controle,
            "texto": clock.read_text(encoding="utf-8") if clock and clock.exists() else None,
        }, log)
    raise SystemExit(3)
raise SystemExit(0)
"""


@pytest.fixture
def pilha(tmp_path):
    """Roda a pilha de verdade até o seed e devolve o que o seed recebeu."""
    raiz = tmp_path / "arvore"
    (raiz / "scripts").mkdir(parents=True)
    (raiz / "scripts/run_storefront_journeys.sh").write_bytes((RAIZ / "scripts/run_storefront_journeys.sh").read_bytes())
    python = tmp_path / "python"
    python.write_text(f"#!{sys.executable}\n{PYTHON_FALSO}")
    python.chmod(0o755)
    log = tmp_path / "seed.json"

    def roda(extra=None, sem=("TEST_STACK_CONTROL_DIR", "JOURNEYS_NOW", "JOURNEYS_CLOSING_IN_MINUTES")):
        env = os.environ.copy()
        for nome in sem:
            env.pop(nome, None)
        env.update(
            {
                "DATABASE_URL": "postgres://localhost:1/nao-usado",
                "JOURNEYS_SKIP_BUILD": "1",
                "JOURNEYS_WITH_GESTOR": "0",
                "JOURNEYS_LOG_DIR": str(tmp_path / "logs"),
                "PYTHON": str(python),
                "FAKE_LOG": str(log),
            }
        )
        env.update(extra or {})
        proc = subprocess.run(
            ["bash", str(raiz / "scripts/run_storefront_journeys.sh")],
            cwd=raiz, env=env, capture_output=True, text=True, timeout=120,
        )
        assert proc.returncode == 3, f"a pilha tinha de chegar ao seed: {proc.stderr}"
        return json.loads(log.read_text(encoding="utf-8"))

    return roda


def test_sem_relogio_o_seed_comeca_hoje_as_19h_na_casa(pilha, tmp_path):
    seed = pilha()
    assert seed["controle"] == str(tmp_path / "logs" / "controle"), "o seed tem de rodar no relógio da pilha"
    hoje = datetime.now(CASA).date().isoformat()
    assert seed["texto"] == f"{hoje}T19:00:00-03:00"

    from config.test_clock import offset_for

    agora_na_pilha = (datetime.now(UTC) + offset_for(Path(seed["controle"]) / "clock")).astimezone(CASA)
    inicio = datetime.fromisoformat(seed["texto"])
    assert timedelta(0) <= agora_na_pilha - inicio < timedelta(minutes=2), "o relógio anda a partir da gravação"


def test_journeys_now_escolhe_o_instante(pilha):
    seed = pilha({"JOURNEYS_NOW": "2026-12-09T15:30:00-03:00"})
    assert seed["texto"] == "2026-12-09T15:30:00-03:00"


def test_a_casa_que_fecha_tambem_comeca_no_relogio_da_pilha(pilha):
    """A J5 fecha a casa daqui a N minutos: perto da meia-noite real, o seed recusaria."""
    seed = pilha({"JOURNEYS_CLOSING_IN_MINUTES": "7"})
    assert "--closing-in-minutes" in seed["argumentos"]
    assert seed["texto"] is not None and seed["texto"].endswith("T19:00:00-03:00")


def test_quem_ja_traz_o_relogio_segue_com_o_dele(pilha, tmp_path):
    controle = tmp_path / "comparacao"
    controle.mkdir()
    (controle / "clock").write_text("2026-12-09T10:00:00-03:00", encoding="utf-8")
    seed = pilha({"TEST_STACK_CONTROL_DIR": str(controle)}, sem=("JOURNEYS_NOW", "JOURNEYS_CLOSING_IN_MINUTES"))
    assert seed["controle"] == str(controle)
    assert seed["texto"] == "2026-12-09T10:00:00-03:00"
