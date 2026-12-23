"""O vocabulário fechado da gaveta do PDV: uma fonte para o livro, o alerta e o fato da venda.

A trava desligada (``drawer_lock_off``), o sensor cego (``drawer_sensor_blind``) e o fato da
gaveta que liberou a venda (``drawer_gate``, DEV-2026-1528) falam as mesmas causas. O backstage
lê os textos daqui; o intent da venda normaliza o fato por aqui.
"""

from __future__ import annotations

import math

#: Por que a trava da gaveta NÃO está armada num balcão que abre a gaveta por
#: software. Cada causa tem um gesto diferente, e a frase do alerta diz qual.
DRAWER_LOCK_OFF_CAUSES = {
    "never_measured": "esta estação nunca mediu a gaveta. No PDV, com a gaveta fechada, toque em Ligar a trava",
    "agent_outdated": "o agente deste balcão está desatualizado. Atualize no computador do balcão: abra Admin › Caixa › Terminais › o terminal › “Baixar o agente e ver como instalar” e toque em “Baixar instalador”",
    "agent_unreachable": "o agente deste balcão não respondeu. Confira se o computador do balcão está ligado e reinicie-o",
    "sensor_mute": "a impressora deste balcão não informa se a gaveta está aberta. O conserto é no equipamento do balcão; depois, no PDV, toque em Medir de novo",
}

#: Por que a trava ARMADA não age (DEV-2026-1526), com a linha do livro e o alerta de cada causa.
DRAWER_BLIND_CAUSES = {
    "no_answer": (
        "Sensor da gaveta parou de responder",
        "o sensor foi medido nesta estação e agora não responde ({reason}). "
        "As vendas seguem, mas sem a trava. Confira o cabo da gaveta na impressora.",
    ),
    "pulse_unseen": (
        "Sensor da gaveta não viu a abertura pelo sistema",
        "o sistema abriu a gaveta e o sensor não leu aberta ({reason}). As vendas seguem, mas começam mesmo "
        "com a gaveta aberta. Confira o cabo da gaveta na impressora e, no PDV, toque em Testar a gaveta.",
    ),
}

#: O fato da gaveta que liberou a venda (``Order.data.pos.drawer_gate``, ``sale.payload.drawer``).
DRAWER_GATE_LOCKS = frozenset({"armed", "off", "pending", "not_applicable"})
DRAWER_GATE_READINGS = frozenset({"open", "closed"})
DRAWER_GATE_CAUSES = frozenset(
    {"read_closed", "closed_after_block", "manager_override", "sensor_lost", "not_checked"}
    | DRAWER_BLIND_CAUSES.keys()
    | DRAWER_LOCK_OFF_CAUSES.keys()
)
UNKNOWN = "unknown"


def normalize_drawer_gate(raw) -> dict:
    """O fato como a tela o leu, por vocabulário fechado: o que não é dele vira ``unknown``.

    É auditoria, não regra: nunca levanta e nunca recusa a venda. A idade passa como veio,
    sem teto, se for um inteiro não negativo; reescrever um fato seria pior que não saber.
    """
    raw = raw if isinstance(raw, dict) else {}
    return {
        "lock": _closed(raw.get("lock"), DRAWER_GATE_LOCKS),
        "reading": _closed(raw.get("reading"), DRAWER_GATE_READINGS),
        "cause": _closed(raw.get("cause"), DRAWER_GATE_CAUSES),
        "age_ms": _age_ms(raw.get("age_ms")),
    }


def _closed(value, vocabulary: frozenset) -> str:
    return value if isinstance(value, str) and value in vocabulary else UNKNOWN


def _age_ms(value) -> int | str:
    if isinstance(value, bool):
        return UNKNOWN
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        value = int(value)
    return value if isinstance(value, int) and value >= 0 else UNKNOWN
