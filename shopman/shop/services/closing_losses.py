"""A perda que o fechamento baixa é do dia fechado, que o motivo diz; o movimento guarda a hora do toque."""

from __future__ import annotations

from datetime import date, timedelta

from django.db.models import Q

EXPIRED = "perda_vencido:"
NONCONFORMING = "perda_nao_conformidade:"
_PREFIXES = (EXPIRED, NONCONFORMING)

#: Toda perda baixada por um fechamento, de qualquer dia.
CLOSING_LOSS = Q(reason__startswith=EXPIRED) | Q(reason__startswith=NONCONFORMING)


def loss_day(reason: str) -> date | None:
    """O dia que o fechamento baixou; ``None`` se a baixa não é de fechamento."""
    prefix = next((p for p in _PREFIXES if reason.startswith(p)), None)
    return date.fromisoformat(reason.removeprefix(prefix)) if prefix else None


def losses_of(first: date, last: date) -> Q:
    """As perdas dos fechamentos de ``first`` a ``last``, baixadas a qualquer hora."""
    days = [first + timedelta(days=n) for n in range((last - first).days + 1)]
    return Q(reason__in=[f"{prefix}{day}" for prefix in _PREFIXES for day in days])
