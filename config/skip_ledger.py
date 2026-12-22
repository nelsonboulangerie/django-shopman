"""Plugin de pytest: grava os testes PULADOS de uma rodada num JSON (#5714).

A fila roda a suíte em SQLite (os shards e a matriz `Testes`) e o gate de runtime roda
em PostgreSQL. Um teste que se pula no SQLite e não é coletado no gate não roda em CI
nenhuma. Ler o código atrás de "quem pula pelo banco" sempre deixa outra saída (uma
condição numa constante, um helper); o fato está na rodada. Este plugin anota o que
pulou, e `scripts/reconcile_skips.py` confere cada um contra a coleta do gate.

Ligado só por ambiente, para não mudar nada em rodada local:

    SHOPMAN_SKIP_LEDGER_DIR=/caminho PYTEST_ADDOPTS="-p config.skip_ledger" make test-shop

Cada processo (o principal e cada worker do xdist) grava o próprio arquivo, mesmo sem
pulado nenhum: o arquivo existir prova que o plugin rodou. Os nodeids saem relativos à
raiz do repositório, a mesma forma que o gate coleta, também quando a rodada é a de um
pacote (`cd packages/<x> && pytest`). Só stdlib: carrega também na suíte sem Django.
"""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

ENV_DIR = "SHOPMAN_SKIP_LEDGER_DIR"


def _repo_root(start: Path) -> Path:
    """A raiz do checkout (onde mora `.git`, pasta ou arquivo de worktree)."""
    for candidate in (start, *start.parents):
        if (candidate / ".git").exists():
            return candidate
    return start


def _reason(longrepr) -> str:
    return str(longrepr[2] if isinstance(longrepr, tuple) and len(longrepr) == 3 else longrepr)


class SkipLedger:
    def __init__(self, config, out_dir: Path) -> None:
        self.rootpath = Path(str(config.rootpath)).resolve()
        self.repo_root = _repo_root(self.rootpath)
        self.out_dir = out_dir
        self.skipped: dict[str, str] = {}
        self.reports = 0

    def _from_repo_root(self, nodeid: str) -> str:
        """`nodeid` relativo à raiz do repositório, como o gate o coleta."""
        path, sep, rest = nodeid.partition("::")
        try:
            path = (self.rootpath / path).resolve().relative_to(self.repo_root).as_posix()
        except ValueError:
            pass
        return f"{path}{sep}{rest}"

    def pytest_runtest_logreport(self, report) -> None:
        if report.when == "call" or report.skipped:
            self.reports += 1
        # xfail também chega como `skipped`; ele roda, então não é pulado.
        if report.skipped and report.when in {"setup", "call"} and not hasattr(report, "wasxfail"):
            self.skipped[self._from_repo_root(report.nodeid)] = _reason(report.longrepr)

    def pytest_collectreport(self, report) -> None:
        # Módulo pulado inteiro na coleta (`pytest.skip(..., allow_module_level=True)`): não gera
        # report de teste, e no xdist só o worker o vê.
        if report.skipped:
            self.skipped[self._from_repo_root(report.nodeid)] = _reason(report.longrepr)

    def pytest_sessionfinish(self, session) -> None:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "rootpath": str(self.rootpath),
            "reports": self.reports,
            "skipped": [{"nodeid": nodeid, "reason": reason} for nodeid, reason in sorted(self.skipped.items())],
        }
        target = self.out_dir / f"ledger-{os.getpid()}-{uuid.uuid4().hex[:8]}.json"
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


def pytest_configure(config) -> None:
    out_dir = os.environ.get(ENV_DIR, "").strip()
    if out_dir:
        config.pluginmanager.register(SkipLedger(config, Path(out_dir)), "shopman-skip-ledger")
