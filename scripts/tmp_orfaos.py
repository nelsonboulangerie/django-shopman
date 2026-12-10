"""Pastas temporárias órfãs dos scripts de agente (DEV-2026-1010).

Processo morto (kill, queda da máquina) não chega ao `finally`, e o `mkdtemp` do script fica no
TMPDIR para sempre: `shopman-revisor-*` (cópia do head, ~190 MB cada) e `esteira-*` (worktree
descartável). Esta é a única régua de quem é órfão: pasta de verdade (nunca link) da pasta-mãe,
com o prefixo de um dos scripts e modificada há mais de 12 h. Só stdlib; quem chama decide a
pasta-mãe (o teste passa a de `tmp_path`).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

PREFIXOS = ("shopman-revisor-", "esteira-")
IDADE_MAX = 12 * 3600


def achar(prefixos=PREFIXOS, base: str | Path | None = None, agora: float | None = None) -> list[Path]:
    """Pastas órfãs de `base` (padrão: o TMPDIR): prefixo próprio e mtime anterior a 12 h."""
    raiz = Path(base if base is not None else tempfile.gettempdir())
    corte = (time.time() if agora is None else agora) - IDADE_MAX
    achadas = []
    try:
        filhos = sorted(raiz.iterdir())
    except OSError:
        return achadas
    for p in filhos:
        try:
            if p.name.startswith(tuple(prefixos)) and not p.is_symlink() and p.is_dir() and p.lstat().st_mtime < corte:
                achadas.append(p)
        except OSError:
            continue
    return achadas


def tamanho(pasta: Path) -> int:
    total = 0
    for d, _dirs, files in os.walk(pasta, followlinks=False):
        for f in files:
            try:
                total += os.lstat(os.path.join(d, f)).st_size
            except OSError:
                pass
    return total


def abertos() -> tuple[str, ...] | None:
    """Caminhos abertos por qualquer processo (diretório corrente e arquivo aberto). None se o `lsof` não
    respondeu: na dúvida, tudo está em uso."""
    try:
        r = subprocess.run(["lsof", "-Fn"], capture_output=True, text=True)
    except OSError:
        return None
    return tuple(ln[1:] for ln in r.stdout.splitlines() if ln.startswith("n/")) or None


def em_uso(pasta: Path, vivos) -> bool:
    """O `lsof` devolve o caminho real (no macOS o TMPDIR passa por link: /var é /private/var): compara pelos dois."""
    if vivos is None:
        return True
    nomes = {str(pasta), os.path.realpath(pasta)}
    return any(c == n or c.startswith(n + os.sep) for c in vivos for n in nomes)


def varrer(prefixos=PREFIXOS, base: str | Path | None = None, agora: float | None = None,
           vivos=abertos) -> list[Path]:
    """Apaga as órfãs e devolve as que saíram. Revisor ou esteira que passa de 12 h ainda vive: pasta com processo
    dentro (cwd ou arquivo aberto) fica. Erro de uma pasta não para as outras."""
    saiu = []
    candidatas = achar(prefixos, base, agora)
    if not candidatas:
        return saiu
    abertas = vivos()
    for p in candidatas:
        if em_uso(p, abertas):
            continue
        shutil.rmtree(p, ignore_errors=True)
        if not p.exists():
            saiu.append(p)
    return saiu
