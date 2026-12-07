#!/usr/bin/env python3
"""Imprime a base do diff do PR, a mesma do ``check_adr015``, para os gates escritos em shell.

No ``pull_request`` o checkout é o merge do PR sobre o ``main``, e o ``pull_request.base.sha`` do
evento fica parado: se o ``main`` andou, o diff contra ele soma ao PR o que veio do ``main`` (#4015).
``resolve_diff_base`` resolve a base certa (pai 1 do merge, ``merge_group.base_sha`` na fila). Sem
base, sai com 1 e nada no stdout: "não sei o que o PR mudou" nunca vira "nada mudou".

    base="$(python3 scripts/diff_base.py)"
"""

from __future__ import annotations

import sys
from pathlib import Path

from check_adr015 import resolve_diff_base


def main() -> int:
    base, description = resolve_diff_base(Path.cwd())
    print(f"diff_base: {description}", file=sys.stderr)
    if base is None:
        return 1
    print(base)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
