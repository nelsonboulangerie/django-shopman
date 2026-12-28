"""Management command: ifood_poll (WP-2).

Polls the iFood Order Module event stream and ingests new orders.

    python manage.py ifood_poll              # one tick
    python manage.py ifood_poll --watch      # loop every 30s (iFood cadence)
    python manage.py ifood_poll --watch --interval 30

Run one instance per merchant. Idempotency is durable (webhook_idempotency), so
a crash-restart never double-ingests. Meant to run alongside the directive
worker (``process_directives --watch``) which delivers the status callbacks.
"""

from __future__ import annotations

import logging
import signal
import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections
from django.utils import timezone

from shopman.shop.services import ifood_events, ifood_poll_health

logger = logging.getLogger(__name__)

#: A consulta que voltou sem resposta do iFood se repete em 10 s, e não no intervalo inteiro (#6121). A recusa da borda
#: (Akamai) não chega ao iFood, então não gasta a cadência de 30 s dele. Com 30 s, três recusas seguidas já passavam dos
#: 2 min do aviso crítico sem nada parado: foi o que abriu os de 23, 27 e 28/12/2026, fechados em até 1 min.
UNANSWERED_INTERVAL = 10
#: Repetições curtas seguidas: cobrem os 2 min do aviso. Depois volta a cadência, para não martelar um iFood fora do ar.
UNANSWERED_REPEATS = 8


class Command(BaseCommand):
    help = "Poll the iFood event stream and ingest orders. Use --watch for a 30s loop."

    def add_arguments(self, parser):
        parser.add_argument(
            "--watch",
            action="store_true",
            default=False,
            help="Loop continuously instead of polling once.",
        )
        parser.add_argument(
            "--interval",
            type=int,
            default=30,
            help="Seconds between polls when --watch (iFood recommends 30s).",
        )

    def handle(self, *args, **opts):
        watch = bool(opts["watch"])
        interval = max(int(opts["interval"]), 1)

        if not watch:
            self._tick()
            return

        self._stop = False

        def _graceful(signum, frame):
            self._stop = True
            self.stdout.write(self.style.WARNING("\nifood_poll: stopping…"))

        signal.signal(signal.SIGINT, _graceful)
        signal.signal(signal.SIGTERM, _graceful)

        self.stdout.write(f"ifood_poll: watching (every {interval}s). Ctrl-C to stop.")
        unanswered = 0
        while not self._stop:
            # Higiene de conexão: após o idle o Postgres persistente pode ter sido
            # derrubado pelo pooler; sem fronteira de request o Django não recicla
            # sozinho. Reconecta limpo antes do tick (senão o tick falharia calado
            # até um restart).
            close_old_connections()
            # Um tick que falha (rede, iFood fora do ar) loga e NUNCA derruba o
            # loop — senão o worker crash-loopa e dispara o alerta de restart.
            started_at = timezone.now()
            try:
                self._tick()
            except Exception:
                logger.exception("ifood_poll: tick falhou (loop continua)")
            unanswered = 0 if self._answered_since(started_at) else unanswered + 1
            for _ in range(self._pause(interval, unanswered)):
                if self._stop:
                    break
                time.sleep(1)

    @staticmethod
    def _answered_since(started_at) -> bool:
        """O iFood respondeu a esta volta? É o mesmo sinal de vida que o aviso lê (``ifood_poll_health``)."""
        try:
            if not ifood_events.polling_configured():
                return True  # sem credencial não há o que repetir
            last = ifood_poll_health.last_success()
        except Exception:
            logger.exception("ifood_poll: sinal de vida não lido; segue na cadência")
            return True
        return last is not None and last >= started_at

    @staticmethod
    def _pause(interval: int, unanswered: int) -> int:
        """Segundos até a próxima volta: curta enquanto faltar resposta, até o teto de repetições."""
        return min(interval, UNANSWERED_INTERVAL) if 0 < unanswered <= UNANSWERED_REPEATS else interval

    def _tick(self) -> None:
        summary = ifood_events.run_once()
        if summary["polled"] or summary["failed"]:
            style = self.style.SUCCESS if not summary["failed"] else self.style.WARNING
            self.stdout.write(style(
                f"polled={summary['polled']} ingested={summary['ingested']} "
                f"deduped={summary['deduped']} ignored={summary['ignored']} "
                f"failed={summary['failed']} acked={summary['acked']}"
            ))
