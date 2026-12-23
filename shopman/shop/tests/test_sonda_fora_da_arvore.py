"""As sondas do gate de runtime não nascem dentro de ``scripts/``.

Sonda em ``scripts/`` some no meio de quem varre a pasta em paralelo (xdist):
``FileNotFoundError`` em ``test_do_spec_apply.py``, que derrubou o #5788 na fila.

Aqui os testes do gate rodam de verdade, e cada vez que o gate sobe se confere
se há arquivo novo em ``scripts/``.
"""

from __future__ import annotations

import inspect
import subprocess
from pathlib import Path

from shopman.shop.tests import test_runtime_gate as gate_tests

ROOT = Path(__file__).resolve().parents[3]


def test_no_new_file_in_scripts_while_the_runtime_gate_probes_run(tmp_path, monkeypatch):
    real_run = subprocess.run

    def files_in_scripts() -> set[str]:
        # pelo disco, sem git: a prova da ficha roda numa caixa em que o git não lista
        return {
            str(path.relative_to(ROOT))
            for path in (ROOT / "scripts").rglob("*")
            if "__pycache__" not in path.parts
        }

    before = files_in_scripts()
    during: list[set[str]] = []

    def spy(*args, **kwargs):
        during.append(files_in_scripts() - before)
        return real_run(*args, **kwargs)

    monkeypatch.setattr(gate_tests.subprocess, "run", spy)

    for name, test in sorted(vars(gate_tests).items()):
        if not name.startswith("test_runtime_gate_"):
            continue
        kwargs = {}
        if "tmp_path" in inspect.signature(test).parameters:
            kwargs["tmp_path"] = tmp_path / name
            kwargs["tmp_path"].mkdir()
        test(**kwargs)

    assert during, "nenhum teste subiu o gate: esta prova não mediu nada"
    new_files = sorted(set().union(*during))
    assert new_files == [], f"sonda escrita dentro da árvore do repositório: {new_files}"
