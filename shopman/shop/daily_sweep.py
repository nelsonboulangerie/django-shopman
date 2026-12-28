"""A vez da varredura que roda uma vez por dia no ciclo de manutenção.

Reservar o dia antes de varrer perdia o dia inteiro quando o processo morria no meio (#5924). Aqui a varredura pega
uma vez curta, que impede dois processos de varrer juntos na troca de um deploy, e só o fim dela marca o dia. Quem
morre no meio deixa a vez vencer, e um ciclo seguinte refaz.
"""

from __future__ import annotations

from django.core.cache import cache
from django.utils import timezone

DAY_SECONDS = 24 * 60 * 60
#: Maior que o prazo de um passo do ``maintenance_worker`` (300 s, mais 120 s do watchdog): a vez não vence com a
#: varredura dela ainda rodando.
TURN_SECONDS = 15 * 60


class DailySweep:
    def __init__(self, name: str):
        self._done = f"{name}:{timezone.localdate():%Y-%m-%d}"
        self._turn = f"{self._done}:turn"

    def take_turn(self) -> bool:
        """``True`` quando a varredura de hoje ainda não terminou e ninguém está nela."""
        return not cache.get(self._done) and cache.add(self._turn, True, TURN_SECONDS)

    def finish(self) -> None:
        """A varredura chegou ao fim: a próxima é amanhã."""
        cache.set(self._done, True, DAY_SECONDS)

    def redo(self) -> None:
        """Ficou aviso por dar: o próximo ciclo varre de novo."""
        cache.delete_many([self._done, self._turn])
