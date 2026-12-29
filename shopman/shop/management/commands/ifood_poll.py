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
import os
import signal
import sys
import threading
import time
import traceback

from django.core.management.base import BaseCommand
from django.db import close_old_connections
from django.utils import timezone
from shopman.orderman.management.commands.process_directives import Watchdog
from shopman.utils.formatting import format_local

from shopman.shop.services import ifood_edge, ifood_events, ifood_poll_health

logger = logging.getLogger(__name__)

#: A consulta que voltou sem resposta do iFood se repete em 10 s, e não no intervalo inteiro (#6121). A recusa da borda
#: (Akamai) não chega ao iFood, então não gasta a cadência de 30 s dele. Com 30 s, três recusas seguidas já passavam dos
#: 2 min do aviso crítico sem nada parado: foi o que abriu os de 23, 27 e 28/12/2026, fechados em até 1 min.
UNANSWERED_INTERVAL = 10
#: Repetições curtas seguidas: cobrem os 2 min do aviso. Depois volta a cadência, para não martelar um iFood fora do ar.
UNANSWERED_REPEATS = 8
#: Laço sem dar um passo por este tempo está preso: o processo sai e a plataforma sobe outro. Cada ida ao iFood renova
#: o prazo (``ifood_edge.on_progress``), então iFood lento ou fora do ar nunca encerra o processo.
STUCK_SECONDS = 300
#: Quanto a saída espera o aviso ser gravado. O que prendeu o laço pode ser o banco: a saída nunca depende dele.
RECORD_SECONDS = 10
#: O marcador do aviso da sonda ``ifood_polling`` (``check_watchman_alerts.marker``).
ALERT_MARKER = "watchman:ifood_polling:fim"


def record_stuck(where: str) -> None:
    """Põe a causa no aviso de pedidos parados: no que já está aberto, ou num novo.

    É o aviso da sonda ``ifood_polling``, com o mesmo marcador: ela o fecha quando o iFood volta a responder.
    """
    from shopman.shop.adapters import alert as alert_adapter
    from shopman.shop.services.observability import create_operator_alert

    fact = f"Às {format_local(timezone.now(), '{clock}')} o sistema viu a leitura dos pedidos presa e a reiniciou sozinho."
    detail = f"ifood_poll: {STUCK_SECONDS} s sem dar um passo; processo encerrado. Onde estava:\n{where}"
    for pk, _ref, _message in alert_adapter.open_rows("ifood_poll_stale"):
        before = alert_adapter.get(pk).technical_detail
        alert_adapter.revise(
            pk, amend=lambda text: text.replace("\n\nDedupe:", f" {fact}\n\nDedupe:"),
            technical_detail=f"{detail}\n\n{before}",
        )
        return
    create_operator_alert(
        type="ifood_poll_stale", severity="critical", technical_detail=detail,
        message=f"{fact} O que fazer: conferir no Portal do Parceiro do iFood se há pedido novo esperando aceite.",
        dedupe_key=ALERT_MARKER, paging_key=ALERT_MARKER,
    )


def _exit_stuck(code: int) -> None:
    """A saída do cão de guarda: grava onde o laço parou, com prazo, e encerra o processo."""
    frame = sys._current_frames().get(threading.main_thread().ident)
    where = "".join(traceback.format_stack(frame)[-8:]) if frame else "desconhecido"
    logger.critical("ifood_poll: laço preso em:\n%s", where)
    record = threading.Thread(target=record_stuck, args=(where,), daemon=True)
    record.start()
    record.join(RECORD_SECONDS)
    os._exit(code)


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
        watchdog = Watchdog("ifood_poll", exit_func=_exit_stuck).start()
        before, ifood_edge.on_progress = ifood_edge.on_progress, lambda: watchdog.feed(STUCK_SECONDS)
        try:
            self._loop(interval)
        finally:
            ifood_edge.on_progress = before
            watchdog.stop()

    def _loop(self, interval: int) -> None:
        unanswered = 0
        while not self._stop:
            ifood_edge.on_progress()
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
                ifood_edge.on_progress()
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
