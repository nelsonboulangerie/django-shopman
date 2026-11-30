"""A decisão de camada: três linhas escritas ANTES de mudar código.

Por que existe (dono, 30/11/2026): "parece que o seu DNA é gambiarrento, você quer ir pelo
caminho mais curto... tenho que ficar te lembrando, te observando, te corrigindo SEMPRE".
O padrão medido: diante de um defeito, o agente conserta onde o sintoma aparece, em vez de
perguntar em que camada o problema mora e o que a base já resolve. Na Concierge isso deu 31
consertos em 8 dias no caminho errado, com o framework ao lado sem uso
(`docs/research/2026-11-30-concierge-clausulas-petreas.md`). O CLAUDE.md já dizia tudo
isso; lembrete não basta. Aqui a pergunta vira trava, em três portas, com a mesma regra:

- ``scripts/layer_decision_guard.py``: hook do Claude Code que barra o primeiro
  ``Edit``/``Write`` de código da sessão até a decisão estar escrita;
- ``scripts/check_camada.py``: a seção ``## Camada`` no corpo do PR de código (CI e
  ``make ready``).

Stdlib só.
"""

from __future__ import annotations

import re

SECTION = "Camada"
FIELDS = (
    ("Camada", "onde o problema mora: pacote do Core, framework, orquestrador, adaptador ou superfície"),
    ("A base já resolve", "o que o Core ou o framework já oferecem para isto, com o arquivo"),
    ("Por que não é remendo", "por que a mudança fica na camada certa, e não onde o sintoma apareceu"),
)
MIN_CHARS = 15

PRINCIPLES = (
    "Core enxuto, agnóstico e flexível. Conserte na base, nunca no sintoma. "
    "Confie no Core: se parece que ele não resolve, procure onde ele já resolve. "
    "Mínimo por desenho, não por preguiça. Nada de remendo."
)

TEMPLATE = "\n".join(f"{name}: <{hint}>" for name, hint in FIELDS)

_HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*#*\s*$")
_COMMENT = re.compile(r"<!--.*?-->", re.S)

_LINE = {name: re.compile(rf"^\s*[-*]?\s*\**{re.escape(name)}\**\s*:\s*(.*)$", re.I | re.M) for name, _ in FIELDS}


def missing(text: str) -> list[str]:
    """Os campos ausentes ou rasos (menos de ``MIN_CHARS`` letras). Vazio = a decisão está escrita."""
    problems = []
    for name, _hint in FIELDS:
        match = _LINE[name].search(text or "")
        value = (match.group(1) if match else "").strip()
        if not match:
            problems.append(f"falta a linha '{name}:'")
        elif len(value) < MIN_CHARS or value.startswith("<"):
            problems.append(f"'{name}:' está vazia ou rasa (escreva pelo menos {MIN_CHARS} caracteres)")
    return problems


def section(body: str, title: str = SECTION) -> str | None:
    """O texto da seção ``## <title>`` do corpo, sem comentários HTML; ``None`` se não existe."""
    out: list[str] | None = None
    for line in _COMMENT.sub("", body or "").splitlines():
        heading = _HEADING.match(line)
        if heading:
            if out is not None:
                break
            if heading.group(1).strip().rstrip(":").lower() == title.lower():
                out = []
            continue
        if out is not None:
            out.append(line)
    return None if out is None else "\n".join(out).strip()
