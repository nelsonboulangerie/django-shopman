"""O PR como ele está AGORA, lido pela API, para toda trava que confere o corpo (DEV-2026-1512, L197).

O payload do evento é o retrato da hora do push, e o "Re-run" de um job o reaproveita: o corpo corrigido
seguia reprovado, o PR caía da fila (`failed_checks`, #5120) e só um evento novo destravava. Todo check que
lê corpo, título ou autor do PR passa por aqui, nunca por `github.event.pull_request`: do evento só vem o
NÚMERO, que não muda.

Sem conseguir ler, levanta `CorpoVivoErro` com a causa: a trava reprova dizendo isso, nunca lê corpo velho
nem vazio. No `merge_group` não há PR no evento (o corpo já foi conferido no PR): `pr_da_ci` devolve `None`.
"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable, Mapping
from pathlib import Path

CAMPOS = "body,title,author,createdAt,isDraft,number"


class CorpoVivoErro(OSError):
    """Não deu para ler o PR pela API."""


def ler_pr(numero: int, *, repo: str = "", run: Callable = subprocess.run) -> dict:
    """Corpo, título, autor, data, draft e número do PR `numero`, pelo `gh` (token do job em `GH_TOKEN`)."""
    cmd = ["gh", "pr", "view", str(numero), *(["--repo", repo] if repo else []), "--json", CAMPOS]
    try:
        done = run(cmd, capture_output=True, text=True)
    except OSError as exc:
        raise CorpoVivoErro(f"não consegui rodar o gh para ler o corpo do PR #{numero}: {exc}") from exc
    if done.returncode != 0:
        raise CorpoVivoErro(f"não li o corpo do PR #{numero} pela API: {(done.stderr or '').strip()[:160]}")
    try:
        info = json.loads(done.stdout)
    except ValueError as exc:
        raise CorpoVivoErro(f"a API devolveu o PR #{numero} ilegível: {exc}") from exc
    info["body"] = info.get("body") or ""
    info["author"] = (info.get("author") or {}).get("login", "")
    return info


def numero_do_evento(env: Mapping[str, str] = os.environ) -> int | None:
    """O número do PR no evento da CI, ou `None` (merge_group, ou fora da CI). Só o número: o resto é velho."""
    if env.get("GITHUB_EVENT_NAME") == "merge_group" or not env.get("GITHUB_EVENT_PATH"):
        return None
    try:
        pr = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_text()).get("pull_request") or {}
    except (OSError, ValueError) as exc:
        raise CorpoVivoErro(f"não li o evento da CI: {exc}") from exc
    numero = pr.get("number")
    if not isinstance(numero, int):
        raise CorpoVivoErro("o evento da CI não traz o número do PR: sem ele não sei qual corpo ler")
    return numero


def pr_da_ci(env: Mapping[str, str] = os.environ, run: Callable = subprocess.run) -> dict | None:
    """O PR VIVO da CI pelo número do evento; `None` onde não há PR no evento."""
    numero = numero_do_evento(env)
    if numero is None:
        return None
    return ler_pr(numero, repo=env.get("GITHUB_REPOSITORY", ""), run=run)
