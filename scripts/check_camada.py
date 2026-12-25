#!/usr/bin/env python
"""Todo PR de código declara a decisão de camada: onde o problema mora e por que não é remendo.

A regra e o porquê moram em ``scripts/layer_decision.py``. Aqui só a porta do PR: o corpo
tem a seção ``## Camada`` com as três linhas. PR só de documentação (``docs/``, ``*.md``)
não precisa. Isento como no "Ficou de fora": robô, draft, PR aberto antes da trava e o
evento ``merge_group`` (o corpo já foi conferido no PR).

PR que toca o seed (``seed.py`` ou arquivo de ``config/instances/`` que não seja ``.md``) diz
também o que acontece com o alpha, numa linha só: ``Alpha: muda, migração <app>.<NNNN_nome>``
ou ``Alpha: não muda, <motivo>``. Vale para editar, criar, renomear, mover e apagar, e até
para comentário: a trava não adivinha o que é dado. O seed só roda em banco novo. A migração citada tem de existir na árvore do PR; se ela faz o que o seed diz, quem
julga é o revisor.

Uso:
    python scripts/check_camada.py                      # no CI (GITHUB_EVENT_PATH)
    python scripts/check_camada.py --pr 3780            # local, pelo gh (make ready)
    python scripts/check_camada.py --body-file corpo.md # só o texto, sem rede
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from check_ficou_de_fora import exemption  # noqa: E402
from layer_decision import SECTION, TEMPLATE, missing, section  # noqa: E402
from pr_corpo_vivo import CorpoVivoErro, ler_pr, pr_da_ci  # noqa: E402

#: PR aberto antes disto não tinha como conhecer a regra.
CUTOFF = "2026-11-30T18:00:00Z"
ALPHA_CUTOFF = "2026-12-25T00:00:00Z"

SEED, INSTANCES = "config/management/commands/seed.py", "config/instances/"
ALPHA_EXAMPLES = """\
  Alpha: muda, migração backstage.0122_oleo_de_girassol_no_recheio
    (quando uma migração deste PR leva a mudança ao banco do alpha)
  Alpha: não muda, só comentário
    (quando o alpha fica como está; depois da vírgula vai o motivo)"""
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)
_ALPHA = re.compile(r"^Alpha:(.*)$", re.M)
_CHANGES = re.compile(r"muda, migração `?([a-z_][a-z0-9_]*)\.(\d{4}_\w+)`?\.?")
_SAME = re.compile(r"não muda,\s*([^\s<].*)")


def is_code(path: str) -> bool:
    return not (path.startswith("docs/") or path.endswith(".md"))


def problems_in_text(body: str) -> list[str]:
    text = section(body)
    if text is None:
        return [f"o corpo não tem a seção '## {SECTION}'"]
    return missing(text)


def _gh(args: list[str]) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout


def changed_files(repo: str, number: int) -> list[str]:
    """Os caminhos que o PR toca; arquivo renomeado ou movido conta com o nome antigo e o novo."""
    names = ".[] | .filename, (.previous_filename // empty)"
    out = _gh(["api", "--paginate", f"repos/{repo}/pulls/{number}/files", "--jq", names])
    return [line for line in out.splitlines() if line]


def touches_seed(path: str) -> bool:
    return path == SEED or (path.startswith(INSTANCES) and not path.endswith(".md"))


def alpha_problems(body: str, tree: list[str]) -> list[str]:
    """O que falta na linha ``Alpha:``; ``tree`` são os caminhos da árvore do PR."""
    found = [line.strip() for line in _ALPHA.findall(_HTML_COMMENT.sub("", body).replace("\r", ""))]
    if len(found) != 1:
        return ["falta a linha 'Alpha:'" if not found else "há mais de uma linha 'Alpha:'"]
    if _SAME.fullmatch(found[0]):
        return []
    migration = _CHANGES.fullmatch(found[0])
    if migration is None:
        return ["a linha 'Alpha:' não segue nenhum dos dois formatos, ou está sem o motivo"]
    app, name = migration.groups()
    if any(f"/{path}".endswith(f"/{app}/migrations/{name}.py") for path in tree):
        return []
    return [f"a migração {app}.{name} não existe neste PR"]


def _seed_problems(repo: str, number: int, body: str) -> list[str]:
    head = _gh(["api", f"repos/{repo}/pulls/{number}", "--jq", ".head.sha"]).strip()
    tree = _gh(["api", f"repos/{repo}/git/trees/{head}?recursive=1", "--jq", ".tree[].path"])
    return alpha_problems(body, tree.splitlines())


def _pr_from_event() -> dict | None:
    """O PR vivo (API), pelo número do evento: o payload do rerun traz o corpo velho (L197)."""
    return pr_da_ci()


def _pr_from_gh(number: int) -> dict:
    return ler_pr(number, repo=os.environ.get("GITHUB_REPOSITORY", ""))


def _report_alpha(errors: list[str], label: str) -> int:
    if not errors:
        return 0
    print(f"✗ alpha: {label} toca o seed e não diz o que acontece com o alpha:")
    for error in errors:
        print(f"  - {error}")
    print(f"\nO seed só roda em banco novo. Escreva no corpo do PR uma destas linhas:\n{ALPHA_EXAMPLES}")
    return 1


def _report(errors: list[str], label: str) -> int:
    if not errors:
        print(f"camada: {label} declara a camada.")
        return 0
    print(f"✗ camada: {label} não declara a decisão de camada:")
    for error in errors:
        print(f"  - {error}")
    print(f"\nNo corpo do PR:\n## {SECTION}\n{TEMPLATE}")
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Todo PR de código declara a decisão de camada.")
    parser.add_argument("--pr", type=int)
    parser.add_argument("--body-file")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", "nelsonboulangerie/django-shopman"))
    args = parser.parse_args(argv)
    if args.body_file:
        return _report(problems_in_text(Path(args.body_file).read_text()), "corpo")
    try:
        pr = _pr_from_gh(args.pr) if args.pr else _pr_from_event()
    except CorpoVivoErro as exc:
        return _report([f"{exc}. Rode o check de novo; se persistir, o token do job não alcança a API."], "PR")
    if pr is None:
        print("camada: fora de PR (merge_group ou sem evento): nada a conferir.")
        return 0
    label = f"PR #{pr.get('number')}"
    why = exemption(pr)
    if why is None and (pr.get("createdAt") or "") and pr["createdAt"] < CUTOFF:
        why = f"é anterior à trava ({pr['createdAt']})"
    if why:
        print(f"camada: {label} isento: {why}.")
        return 0
    try:
        arquivos = changed_files(args.repo, int(pr["number"]))
        seed = []
        if any(touches_seed(path) for path in arquivos) and not (pr.get("createdAt") or "9") < ALPHA_CUTOFF:
            seed = _seed_problems(args.repo, int(pr["number"]), pr.get("body") or "")
    except subprocess.CalledProcessError as exc:
        return _report([f"não li os arquivos do PR #{pr['number']} pela API: {(exc.stderr or '').strip()[:160]}. "
                        "Rode o check de novo."], label)
    if not any(is_code(path) for path in arquivos):
        print(f"camada: {label} só mexe em documentação: isento.")
        return 0
    return max(_report(problems_in_text(pr.get("body") or ""), label), _report_alpha(seed, label))


if __name__ == "__main__":
    sys.exit(main())
