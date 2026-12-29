"""Um canal só de texto: põe a resposta neutra do turno em mensagens. Outro canal mostraria botões."""
from __future__ import annotations

from collections.abc import Callable

from shopman.shop.conversational.turn import Reply


def messages(reply: Reply, as_read: Callable[[str], str] | None = None) -> list[str]:
    """As mensagens ao cliente; com ``as_read``, as mesmas como a IA as relê depois."""
    clean = as_read or (lambda text: text)
    block = (lambda b: b.read or clean(b.text)) if as_read else (lambda b: b.text)
    shown = [b for b in reply.blocks if not b.alone]
    body = [block(b) for b in shown if not b.asks]  # a sacola antes, para a pergunta ficar por último
    body += [*map(clean, reply.house), clean(" ".join(reply.parts)), *(block(b) for b in shown if b.asks)]
    if reply.choices:
        rows = "\n".join(f"{n}. {clean(o.label)}" for n, o in enumerate(reply.choices.options, 1)) + (f"\n{reply.choices.more}" if reply.choices.more else "")
        body.append("\n".join(x for x in ("" if reply.parts else clean(reply.choices.title), rows) if x))
    found = ["\n\n".join(x for x in body if x)] if any(body) else []
    return [*found, *[block(b) for b in reply.blocks if b.alone]]
