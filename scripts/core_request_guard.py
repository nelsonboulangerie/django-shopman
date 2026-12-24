#!/usr/bin/env python3
"""Hook: nenhum pedido de mudança no Core chega ao dono sem laudo completo (DEV-2026-1640).

Age antes da janela de pergunta (``PreToolUse`` de ``AskUserQuestion`` e do ``wrap_up`` do aplicativo) e no
fim da resposta (``Stop``, sobre ``last_assistant_message``). Pedido é frase que pede autorização e fala em
mudar o Core, ``packages/`` ou um pacote dele; mencionar o Core não é pedir. O laudo mora em ``LAUDOS`` e segue
``docs/coordination/laudos-core/MODELO.md``. Barrar é sair com 2 e dizer no stderr o que falta.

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

_CITED = re.compile(r"laudos-core/([\w.-]+\.md)")
_REF = re.compile(r"([\w./-]+\.\w+):(\d+)")
_CHANGE = re.compile(
    r"\b(?:mud|alter|corrig|corrij|corre[cç]|consert|mex|edit|ajust|modific|acrescent|adicion|inclu|cri[ae]|remov|"
    r"tir[ae]r?\b|troc|renom|refator|implement|toc[ao]|toque|escrev|grav[ae]|coloc|p[oô]r\b|abr[aei]|pr\b|patch)", re.I)
_GRANT = re.compile(r"\b(?:autoriz(?:a|e|o|ar|am|ação)|aprov(?:a|e|o|ar|ação)|permite|libera)\b", re.I)
_MAY = re.compile(r"\b(?:posso|podemos|pode)\b", re.I)
_PLEA = re.compile(
    r"\b(?:pe[cç]o|preciso|aguardo|falta|espero|solicito)\b.{0,40}\b(?:autoriza|aprova|sim\b|ok\b|palavra)|"
    r"^\W*(?:autorize|aprove|libere)\b", re.I)
_NOT_BEFORE = re.compile(r"\b(?:não|nem|nada|nenhuma?|sem|retiro|retirei|dispensa)\b[^,;:]{0,20}$", re.I)
_NOT_NEEDED = re.compile(r"\bnão (?:é|era|será|seria|foi) (?:mais )?(?:necess|precis)", re.I)


def _core(root: Path) -> re.Pattern:
    """O Core pelo nome, por ``packages/`` ou por um pacote (``refs`` e ``utils`` são palavras comuns demais)."""
    names = [p.name for p in (root / "packages").glob("*/") if p.name not in {"refs", "utils"}]
    return re.compile(r"\bcore\b|\bpackages/|\b(?:" + "|".join(map(re.escape, names or ["core"])) + r")\b", re.I)


def _changes(sentence: str) -> bool:
    """A frase fala em mudar algo, e não em deixar de mudar."""
    found = _CHANGE.finditer(sentence)
    return not _NOT_NEEDED.search(sentence) and any(not _NOT_BEFORE.search(sentence[: m.start()]) for m in found)


def is_request(text: str, root: Path, *, asked: bool = False) -> bool:
    """``asked``: o texto já é uma pergunta ao dono (janela própria); basta uma opção que mude o Core."""
    core = _core(root)
    if not asked:  # citar um pedido, entre aspas ou em código, não é pedir
        text = re.sub(r"```.*?```|`[^`\n]*`|\"[^\"\n]*\"|“[^”\n]*”|\*\*", " ", text, flags=re.S)
    sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+|\n+", text) if part.strip()]
    wants = [bool(core.search(s)) and _changes(s) for s in sentences]
    if asked:
        return any(wants)
    for index, sentence in enumerate(sentences):
        question = sentence.endswith("?") and bool(_GRANT.search(sentence) or _MAY.search(sentence))
        plea = _PLEA.search(sentence) and not re.search(r"\bnão (?:pe[cç]o|preciso|aguardo|falta)\b", sentence, re.I)
        # "Preciso mudar o Craftsman. Autoriza?": a pergunta curta é sobre a frase de antes.
        before = index > 0 and len(sentence.split()) <= 5 and wants[index - 1]
        if (question or plea) and (wants[index] or before):
            return True
    return False


def laudo_problems(text: str, root: Path) -> list[str]:
    """O que falta no laudo; vazio quando ele sustenta o pedido."""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    found = {title.strip().lower(): body.strip() for title, body in re.findall(r"^## (.+)\n((?:(?!## ).*\n?)*)", text, re.M)}
    problems = [f"falta a seção '{name}'" for name in SECTIONS if not found.get(name.lower())]
    if problems:
        return problems
    offers, callers, door, _, _, end = (found[SECTIONS[i].lower()] for i in (0, 2, 3, 4, 5, 6))
    refs = _REF.findall(offers)
    if not any(path.startswith("packages/") for path, _line in refs):
        problems.append(f"'{SECTIONS[0]}' não cita arquivo:linha de packages/")
    for path, line in refs:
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
    names = [name for name in _CITED.findall(text) if name != Path(MODEL).name]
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
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        return [text for item in value for text in _strings(item)]
    return [value] if isinstance(value, str) else []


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
        text = str(payload.get("last_assistant_message") or "")
    elif tool == "AskUserQuestion":
        text = "\n".join(_strings(given.get("questions")))
    elif tool.endswith("wrap_up"):
        text = "\n".join(_strings(given.get("ask")))
    else:
        return 0, ""
    why = problem(text, root) if is_request(text, root, asked=not stop) else None
    session = str(payload.get("session_id") or "")
    blocks = _count(session, why is not None) if stop else 0
    if why is None:
        return 0, ""
    if blocks > MAX_BLOCKS:
        _count(session, False)
        return 0, f"Desconsidere o pedido de mudança no Core acima: {why}."
    return 2, (
        f"Pedido de mudança no Core barrado: {why}. Modelo: {MODEL}. "
        "Prove primeiro que o Core não resolve; se resolver, retire o pedido e diga isso ao dono."
    )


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
