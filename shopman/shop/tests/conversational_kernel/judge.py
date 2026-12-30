"""Roda todas as provas contra um núcleo e devolve o que reprovou: é como o juiz do juiz mede as provas."""
from __future__ import annotations

from .conversations import cases, run_proof
from .invariants import story

# Medido em 29/12 com os núcleos de mentira (`provas-taxa-por-mutante.log`, na pasta do Chefe): nenhum defeito
# foi pego em 12 mil histórias e perdido em 4 mil; o mais raro aparece em 24 de cada 4 mil. Com 4 mil, um defeito
# que apareça em 1 de cada mil histórias ainda é pego 98 vezes em 100.
STORY_SEEDS = range(3000)        # as histórias do núcleo de verdade
MUTANT_SEEDS = range(1500)       # as histórias de cada núcleo de mentira: basta a primeira que reprova


def failed_proofs(turn) -> dict[str, str]:
    """Nome da conversa -> a primeira linha do porquê, para cada conversa que o núcleo reprova."""
    failed = {}
    for name, item, variant in cases():
        try:
            run_proof(item, variant, turn)
        except KeyboardInterrupt:
            raise
        except BaseException as error:      # a queda (`Crash`) que vaza do núcleo também é reprovação
            failed[name] = f"{type(error).__name__}: {str(error).strip().splitlines()[0] if str(error).strip() else ''}"
    return failed


def first_bad_story(turn, seeds=MUTANT_SEEDS, mark: str = "") -> tuple[int, str] | None:
    """(semente, porquê) da primeira história que o núcleo reprova com a marca `[mark]`; `None` se nenhuma."""
    for seed in seeds:
        try:
            story(turn, seed)
        except KeyboardInterrupt:
            raise
        except BaseException as error:
            reason = f"{type(error).__name__}: {error}"
            if not mark or f"[{mark}]" in reason:
                return seed, reason
    return None
