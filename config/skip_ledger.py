"""Plugin de pytest: grava os testes PULADOS da rodada num JSON, para a fila cruzar com o gate PostgreSQL (#5714).

Ligado por `SHOPMAN_SKIP_LEDGER_DIR` e `-p config.skip_ledger`. Cada processo (e worker do xdist) grava o seu
arquivo, mesmo sem pulado; nodeids a partir da raiz do repositório, como o gate coleta. Só stdlib.
"""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

ENV_DIR = "SHOPMAN_SKIP_LEDGER_DIR"
ENV_ACTIVE = "SHOPMAN_SKIP_LEDGER_ACTIVE"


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
    if not out_dir:
        return
    # Um pytest que um TESTE abre por subprocesso (as sondas do gate, um teste de script) herda o ambiente: o que
    # ele pula é sonda, não suíte. Só a rodada de fora e os workers dela (o xdist) anotam.
    if not hasattr(config, "workerinput"):
        if os.environ.get(ENV_ACTIVE):
            return
        os.environ[ENV_ACTIVE] = str(os.getpid())
    config.pluginmanager.register(SkipLedger(config, Path(out_dir)), "shopman-skip-ledger")
