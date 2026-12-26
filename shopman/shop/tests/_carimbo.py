"""Separa o que o autor do fato gravou do que a plataforma acrescenta a todo fato.

Teste de conteúdo compara ``conteudo(payload)`` e confere ``carimbo(payload)`` à parte. Chave
nova da plataforma entra em ``DA_PLATAFORMA``, e nenhum teste de conteúdo muda.
"""

from __future__ import annotations

from shopman.shop.fact_context import KEY

DA_PLATAFORMA = frozenset({KEY})


def conteudo(payload: dict) -> dict:
    return {key: value for key, value in payload.items() if key not in DA_PLATAFORMA}


def carimbo(payload: dict) -> dict:
    return payload.get(KEY) or {}
