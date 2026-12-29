"""O fundo de troco do turno, e o que NÃO é movimento de caixa.

O livro não edita (``cashman.Entry``), e o pacote só grava ``float_in`` ao abrir o turno. A
correção do fundo digitado errado entra então como ``cash_in`` ou ``cash_out`` da diferença,
marcada em ``payload["event"]``: ela é FUNDO, não entrada nem saída de caixa. Quem lê o livro
pergunta aqui, e não ao ``kind``; ``test_leitores_do_livro`` reprova o leitor que não pergunta.
"""

from __future__ import annotations

#: A marca da linha de correção (``Entry.payload["event"]``).
CORRECTION_EVENT = "float_correction"


def is_correction(entry) -> bool:
    """A linha é a correção do fundo? Vale para o lançamento e para o evento do B.I."""
    return (entry.payload or {}).get("event") == CORRECTION_EVENT


def is_movement(entry) -> bool:
    """Isto é movimento de caixa (entrada ou saída, com comprovante)? A única resposta da casa."""
    return entry.kind in ("cash_in", "cash_out") and not is_correction(entry)


def float_q(entries) -> int:
    """O fundo que vale: o declarado na abertura e as correções dele."""
    return sum(int(entry.amount_q) for entry in entries if entry.kind == "float_in" or is_correction(entry))
