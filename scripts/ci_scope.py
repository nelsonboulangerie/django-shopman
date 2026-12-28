#!/usr/bin/env python
"""Escopo da CI: o que um PR mexe decide o que roda NO PR.

Regra aprovada pelo dono em 17/11/2026: no ``pull_request`` roda só o leve
(lint, typecheck e os testes do que o PR mexe); as suítes pesadas rodam no
``merge_group``, que testa a árvore exata que pousa no ``main``. Nada chega ao
``main`` sem a suíte inteira: a fila continua sendo o portão.

Este script só CLASSIFICA. Recebe a lista de arquivos do PR (o
``dorny/paths-filter`` a entrega no job de escopo) e escreve, no formato do
``$GITHUB_OUTPUT``:

``full``      true quando não há como saber o alcance: evento que não é
              ``pull_request``, lista vazia, ou arquivo de infraestrutura
              (workflow, script, Makefile, Dockerfile, raiz de ``surfaces/``,
              qualquer pasta que esta tabela não conhece). Liga todo o leve.
``code``      algum arquivo que não é documentação.
``python``    algum arquivo das suítes Python (``packages/``, ``shopman/``,
              ``config/``, ``tools/``, ``manage.py``, ``locale/``).
``surfaces``  ``all`` ou a lista JSON de diretórios de ``surfaces/`` que o PR
              tocou, com o ``operator-kit`` sempre junto (os guardrails dele
              leem os apps irmãos).
``surface_readers`` true só no ``pull_request`` que mexe em ``surfaces/``: liga os testes
              Python que leem as telas (``local_ci.py readers surfaces``), e só eles.
``heavy``     true fora do ``pull_request``: a fila, o push e o disparo manual.
``docs_only`` true só no ``merge_group`` cujo grupo inteiro mexe SÓ em ``docs/``
              (decisão do dono, 04/12/2026, "Pode pular, ok"). Quem liga os
              portões pesados que não leem ``docs/`` pula neste caso; os que
              leem (suítes Python de shop, backstage e storefront, Admin/Unfold,
              Storefront E2E, ``operator-kit``) continuam rodando. Lista vazia
              ou qualquer arquivo fora de ``docs/`` é ``false``: na dúvida, roda.

Desconhecido vira ``full``, nunca "pula": errar para o lado de rodar custa
minutos; errar para o lado de pular solta código sem teste.

    CI_EVENT=pull_request CI_FILES='["docs/a.md"]' python scripts/ci_scope.py
"""

from __future__ import annotations

import json
import os
import sys

#: Prefixos das suítes Python. Tudo que mora aqui liga Testes, Admin e CSP.
PYTHON_PREFIXES = ("packages/", "shopman/", "config/", "tools/", "locale/")
PYTHON_FILES = {"manage.py"}

#: Pastas que não são código nem infraestrutura: ninguém as importa nem as
#: empacota. Mudança só aqui é tratada como documentação.
DOC_PREFIXES = ("docs/", "evidence/", "prototypes/")


def is_doc(path: str) -> bool:
    return path.startswith(DOC_PREFIXES) or path.endswith(".md")


def is_docs_only_group(event: str, files: list[str]) -> bool:
    """Grupo da fila só de ``docs/``. Estrito: ``*.md`` fora de ``docs/`` não conta."""
    return event == "merge_group" and bool(files) and all(f.startswith("docs/") for f in files)


def classify(event: str, files: list[str]) -> dict[str, str]:
    heavy = event != "pull_request"
    full = heavy or not files
    python = False
    code = False
    surfaces: set[str] = set()

    for path in files:
        if is_doc(path):
            continue
        code = True
        if path.startswith(PYTHON_PREFIXES) or path in PYTHON_FILES:
            python = True
            continue
        parts = path.split("/")
        if parts[0] == "surfaces" and len(parts) > 2:
            surfaces.add(parts[1])
            continue
        # Workflow, script, Makefile, Dockerfile, constraints, `.do/`, a raiz
        # de `surfaces/` (registry, contratos, Dockerfile.surface) e qualquer
        # pasta nova: alcance desconhecido, roda todo o leve.
        full = True

    surface_readers = not heavy and any(f.startswith("surfaces/") and not is_doc(f) for f in files)
    if surfaces:
        surfaces.add("operator-kit")

    docs_only = is_docs_only_group(event, files)
    if docs_only:
        # O `operator-kit` lê `docs/` (ledger de componentes); os apps não.
        surfaces = {"operator-kit"}

    def flag(value: bool) -> str:
        return "true" if value else "false"

    return {
        "full": flag(full),
        "heavy": flag(heavy),
        "docs_only": flag(docs_only),
        "code": flag(full or code),
        "python": flag(full or python),
        "surface_readers": flag(surface_readers),
        "surfaces": "all" if full and not docs_only else json.dumps(sorted(surfaces)),
    }


def main() -> int:
    event = os.environ.get("CI_EVENT", "")
    raw = os.environ.get("CI_FILES", "") or "[]"
    files = json.loads(raw)
    if not isinstance(files, list) or not all(isinstance(f, str) for f in files):
        print(f"CI_FILES não é lista JSON de caminhos: {raw[:200]}", file=sys.stderr)
        return 2
    scope = classify(event, files)
    for key, value in scope.items():
        print(f"{key}={value}")
    print(f"[ci-scope] {event}: {len(files)} arquivo(s) → {scope}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
