"""As travas de forma do núcleo de verdade: biblioteca padrão, sem `re`, sem palavra de loja, teto de linhas."""
from pathlib import Path

import pytest

from . import locks

KERNEL = Path(__file__).resolve().parents[2] / "conversational" / "kernel"


def source(name: str) -> str:
    path = KERNEL / name
    assert path.is_file(), f"falta {path}"
    return path.read_text(encoding="utf-8")


def test_contracts_are_the_ones_from_the_plan():
    assert locks.contracts_digest(source("contracts.py")) == locks.CONTRACTS_AST, "`contracts.py` mudou em relação ao plano"


@pytest.mark.parametrize("lock", [locks.imports, locks.system_clock, locks.vocabulary], ids=lambda lock: lock.__name__)
def test_every_kernel_file_keeps_the_lock(lock):
    source("turn.py")
    found = {path.name: lock(path.read_text(encoding="utf-8")) for path in sorted(KERNEL.glob("*.py"))}
    assert not any(found.values()), found


@pytest.mark.parametrize("lock", [locks.size, locks.surface], ids=lambda lock: lock.__name__)
def test_turn_keeps_the_lock(lock):
    assert lock(source("turn.py")) == []
