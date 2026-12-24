#!/usr/bin/env python3
"""Hook: nenhum pedido de mudança no Core chega ao dono sem laudo completo (DEV-2026-1640).

Age antes da janela de pergunta (``PreToolUse`` de ``AskUserQuestion`` e do ``wrap_up`` do aplicativo) e no
fim da resposta (``Stop``, sobre ``last_assistant_message``). O laudo mora em ``LAUDOS`` e segue ``MODEL``.
Barrar é sair com 2 e dizer no stderr o que falta.

Regra única: o parágrafo fala em mudar o Core, e ele ou o seguinte pergunta ou pede autorização. Negação não
livra: na dúvida barra, e a saída é reescrever a pergunta. Limite: é regra de texto. Escapa o pedido com verbo
fora de ``_CHANGE``, a mais de um parágrafo da mudança ou entre aspas.

No ``Stop`` o texto já apareceu na tela: a sessão refaz, até ``MAX_BLOCKS`` vezes seguidas; depois o dono é
avisado para desconsiderar o pedido. Erro do próprio guarda libera, e avisa.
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
_CHANGE = re.compile(
    r"\b(?:mud[aeo]|alter(?!n)|corrig|corrij|corre[cç]|consert|mex[aeio]|ajust|acrescent|adicion|inclu(?!siv)|"
    r"cri(?:ar|e|o|ação)\b|modific|refator|remov|remoç)", re.I)
_ASK = re.compile(
    r"\?|(?<!não )\b(?:pe[cç]o|preciso|aguardo|falta|espero|solicito)\b.{0,40}\b(?:autoriza|aprova|sim\b|ok\b)|"
    r"^\W*(?:autorize|aprove|libere)\b", re.I | re.M)


def _core(root: Path) -> re.Pattern:
    """O Core pelo nome, por ``packages/`` ou por um pacote (``refs`` e ``utils`` são palavras comuns demais)."""
    names = [p.name for p in (root / "packages").glob("*/") if p.name not in {"refs", "utils"}]
    return re.compile(r"\bcore\b|\bpackages/|\b(?:" + "|".join(map(re.escape, names or ["core"])) + r")\b", re.I)


def is_request(text: str, root: Path) -> bool:
    core = _core(root)
    parts = [part for part in re.split(r"\n\s*\n", text) if part.strip()]
    return any(
        core.search(part) and _CHANGE.search(part) and _ASK.search("\n".join(parts[index : index + 2]))
        for index, part in enumerate(parts)
    )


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
    """Por que o pedido não pode chegar ao dono, ou ``None`` quando todo laudo citado está completo."""
    names = [name for name in re.findall(r"laudos-core/([\w.-]+\.md)", text) if name != Path(MODEL).name]
    if not names:
        return "o pedido não cita um laudo"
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
    if stop:
        # Citar um pedido, entre aspas ou em bloco de código, não é pedir.
        text = re.sub(r"```.*?```|\"[^\"\n]*\"|“[^”\n]*”", " ", str(payload.get("last_assistant_message") or ""), flags=re.S)
    elif tool == "AskUserQuestion":
        text = " ".join(_strings(given.get("questions"))) + "?"  # a janela inteira é uma pergunta
    elif tool.endswith("wrap_up") and given.get("ask"):
        text = " ".join(_strings(given["ask"])) + "?"
    else:
        return 0, ""
    why = problem(text, root) if is_request(text, root) else None
    session = str(payload.get("session_id") or "")
    if stop and _count(session, why is not None) > MAX_BLOCKS:
        _count(session, False)
        return 0, f"Desconsidere o pedido de mudança no Core acima: {why}."
    return (0, "") if why is None else (2, (
        f"Pedido de mudança no Core barrado: {why}. Modelo: {MODEL}. "
        "Prove primeiro que o Core não resolve; se resolver, retire o pedido e diga isso ao dono. "
        "Se não é pedido de mudança no Core, reescreva a pergunta sem falar em mudar o Core."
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
