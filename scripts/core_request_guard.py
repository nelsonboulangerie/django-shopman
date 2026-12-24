#!/usr/bin/env python3
"""Hook: nenhum pedido de mudança no Core chega ao dono sem laudo completo (DEV-2026-1640).

Não adivinha intenção: ao dono, só se pergunta citando o Core (Core, ``packages/`` ou um pacote) para mudá-lo. Exige laudo
a janela de pergunta que o cita em qualquer campo, e a resposta que o cita no parágrafo da pergunta ou no de antes.
Limite: escapa o pedido que não cita o Core nem o pacote pelo nome, ou que o cita a mais de um parágrafo.
Barrar é sair com 2. No ``Stop`` o texto já apareceu: a sessão refaz, até ``MAX_BLOCKS`` vezes seguidas; depois o dono é
avisado para desconsiderar a pergunta. Erro do próprio guarda libera, e avisa.
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from pathlib import Path

LAUDOS = ("docs/coordination/laudos-core", "~/Dev/Claude/.chefe-trabalho/laudos-core")
MODEL = "docs/coordination/laudos-core/MODELO.md"
SECTIONS = (
    "O que o Core já oferece", "De quem é o dado", "Todos os chamadores", "Porta única na implementação",
    "Por que é geral", "O melhor argumento contra", "Conclusão",
)
MAX_BLOCKS = 3

_REF = re.compile(r"([\w./-]+\.\w+):(\d+)")
_ASK = re.compile(r"\?|\b(?:autoriz[ae]|aprov[ae]|seu (?:sim|ok)|sua (?:autorização|aprovação|palavra))\b", re.I)


def _core(root: Path) -> re.Pattern:
    """``refs`` e ``utils`` só contam como ``packages/refs``: sozinhas são palavras comuns ("Refs #12")."""
    names = [re.escape(p.name) for p in (root / "packages").glob("*/") if p.name not in {"refs", "utils"}]
    return re.compile(r"\bpackages/|\b(?:" + "|".join(["core(?! web vitals)", *names]) + r")\b", re.I)


def asks_about_core(text: str, root: Path) -> bool:
    """A resposta pergunta ou pede autorização, e cita o Core nesse parágrafo ou no de antes."""
    core, parts = _core(root), re.split(r"\n\s*\n", text)
    return any(_ASK.search(part) and core.search("\n".join(parts[max(0, i - 1) : i + 1])) for i, part in enumerate(parts))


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


def _count(session: str, blocked: bool) -> int:
    """Quantas vezes seguidas o ``Stop`` desta sessão foi barrado, contando esta."""
    note = Path(tempfile.gettempdir()) / ("shopman-pedido-core-" + (re.sub(r"[^\w-]", "", session) or "sem-sessao"))
    if not blocked:
        note.unlink(missing_ok=True)
        return 0
    count = (int(note.read_text() or 0) if note.exists() else 0) + 1
    note.write_text(str(count))
    return count


def run(payload: dict, root: Path) -> tuple[int, str]:
    """(código de saída, texto): 2 barra e fala com a sessão; 0 com texto avisa o dono."""
    tool, given = str(payload.get("tool_name") or ""), payload.get("tool_input") or {}
    stop = payload.get("hook_event_name") == "Stop"
    text = str(payload.get("last_assistant_message") or "")
    if tool == "AskUserQuestion" or tool.endswith("wrap_up"):
        text = "\n".join(_strings(given.get("questions" if tool == "AskUserQuestion" else "ask")))
    asks = asks_about_core(text, root) if stop else _core(root).search(text)
    why = problem(text, root) if asks else None
    session = str(payload.get("session_id") or "")
    if stop and _count(session, why is not None) > MAX_BLOCKS:
        _count(session, False)
        return 0, f"Desconsidere a pergunta acima que cita o Core: {why}."
    return (0, "") if why is None else (2, (
        f"Pergunta que cita o Core barrada: {why}. Modelo: {MODEL}. Se o laudo mostrar que o Core já resolve, "
        "retire o pedido. Se não é pedido de mudança no Core, faça a pergunta sem citar o Core."
    ))


def main() -> int:
    try:
        payload = json.load(sys.stdin)
        root = Path(os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd") or ".")
        code, text = run(payload, root)
    except Exception as error:  # o guarda quebrado não prende a sessão, e não se cala
        code, text = 0, f"O guarda do pedido de Core falhou ({type(error).__name__}: {error}) e não conferiu esta mensagem."
    if text:
        print(text if code else json.dumps({"systemMessage": text}, ensure_ascii=False), file=sys.stderr if code else None)
    return code


if __name__ == "__main__":
    sys.exit(main())
