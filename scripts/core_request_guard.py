#!/usr/bin/env python3
"""Hook: nenhuma janela de pergunta que cite o Core chega ao dono sem laudo completo (DEV-2026-1640).

Age em ``PreToolUse`` de ``AskUserQuestion`` e do ``wrap_up`` do aplicativo (``ask`` e ``actions``). Não adivinha
intenção: citou o Core, ``packages/`` ou o nome de um pacote em qualquer campo, exige laudo. Barrar é sair com 2 e dizer
no stderr o que falta. Erro do próprio guarda libera, e avisa.

Limites: não barra a pergunta feita só em texto corrido, nem a que não cita o Core ou o pacote pelo nome.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

LAUDOS = ("docs/coordination/laudos-core", "~/Dev/Claude/.chefe-trabalho/laudos-core")
MODEL = "docs/coordination/laudos-core/MODELO.md"
SECTIONS = (
    "O que o Core já oferece", "De quem é o dado", "Todos os chamadores", "Porta única na implementação",
    "Por que é geral", "O melhor argumento contra", "Conclusão",
)

_REF = re.compile(r"([\w./-]+\.\w+):(\d+)")


def _core(root: Path) -> re.Pattern:
    """``refs`` e ``utils`` só contam como ``packages/refs``: sozinhas são palavras comuns ("Refs #12")."""
    names = [re.escape(p.name) for p in (root / "packages").glob("*/") if p.name not in {"refs", "utils"}]
    return re.compile(r"\bpackages/|\b(?:" + "|".join(["core(?! web vitals)", *names]) + r")\b", re.I)


def laudo_problems(text: str, root: Path) -> list[str]:
    """O que falta no laudo; vazio quando ele sustenta o pedido."""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    found = {title.strip().lower(): body.strip() for title, body in re.findall(r"^## (.+)\n((?:(?!## ).*\n?)*)", text, re.M)}
    if problems := [f"falta a seção '{name}'" for name in SECTIONS if not found.get(name.lower())]:
        return problems
    offers, callers, door, _, _, end = (found[SECTIONS[i].lower()] for i in (0, 2, 3, 4, 5, 6))
    if not any(path.startswith("packages/") for path, _line in _REF.findall(offers)):
        problems.append(f"'{SECTIONS[0]}' não cita arquivo:linha de packages/")
    for path, line in _REF.findall(text):
        target = root / path
        if not target.is_file() or not 1 <= int(line) <= len(target.read_text(errors="replace").splitlines()):
            problems.append(f"{path}:{line} não existe")
    if not re.search(r"```\w*\n\$ .+\n.+", callers):
        problems.append(f"'{SECTIONS[2]}' não traz o comando ('$ ...') com a saída dele")
    resolves = re.search(r"^Resolve:\s*(sim|não)\b", door, re.M | re.I)
    if resolves is None:
        problems.append(f"'{SECTIONS[3]}' não diz 'Resolve: sim' ou 'Resolve: não'")
    elif resolves.group(1).lower() == "sim" or not re.match(r"pedir\b", end, re.I):
        problems.append("o próprio laudo conclui que não é para pedir: resolva pela porta única, sem mudar o Core")
    return problems


def problem(text: str, root: Path) -> str | None:
    """Por que a pergunta não pode chegar ao dono, ou ``None`` quando todo laudo citado está completo."""
    names = [name for name in re.findall(r"laudos-core/([\w.-]+\.md)", text) if name != Path(MODEL).name]
    if not names:
        return "ela não cita um laudo"
    for name in names:
        path = next((p for p in (root / LAUDOS[0] / name, Path(LAUDOS[1]).expanduser() / name) if p.is_file()), None)
        if path is None:
            return f"o laudo {name} não existe"
        if problems := laudo_problems(path.read_text(encoding="utf-8"), root):
            return f"no laudo {name}: {'; '.join(problems)}"
    return None


def _strings(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    inside = value.values() if isinstance(value, dict) else value if isinstance(value, list) else ()
    return [text for item in inside for text in _strings(item)]


def run(payload: dict, root: Path) -> str | None:
    """O que dizer à sessão ao barrar, ou ``None`` para deixar passar."""
    tool, given = str(payload.get("tool_name") or ""), payload.get("tool_input") or {}
    if tool == "AskUserQuestion":
        fields = given.get("questions")
    elif tool.endswith("wrap_up"):
        fields = [given.get("ask"), given.get("actions")]
    else:
        return None
    text = "\n".join(_strings(fields))
    why = problem(text, root) if _core(root).search(text) else None
    return why and (
        f"Pergunta que cita o Core barrada: {why}. Modelo: {MODEL}. Se o laudo mostrar que o Core já resolve, "
        "retire o pedido. Se não é pedido de mudança no Core, faça a pergunta sem citar o Core."
    )


def main() -> int:
    try:
        payload = json.load(sys.stdin)
        why = run(payload, Path(os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd") or "."))
    except Exception as error:  # o guarda quebrado não prende a sessão, e não se cala
        warning = f"O guarda do pedido de Core falhou ({type(error).__name__}: {error}) e não conferiu esta pergunta."
        print(json.dumps({"systemMessage": warning}, ensure_ascii=False))
        return 0
    if why:
        print(why, file=sys.stderr)
    return 2 if why else 0


if __name__ == "__main__":
    sys.exit(main())
