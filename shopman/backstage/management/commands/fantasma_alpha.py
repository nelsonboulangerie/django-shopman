"""A volta diária do fantasma no alpha (DEV-2026-280): o operador e o Watchman, desfeitos.

Chamado pelo ciclo do ``maintenance_worker``. Fora do alpha (``SHOPMAN_ENVIRONMENT``
diferente de ``staging``), com o go-live armado, fora da janela ou já rodado no dia,
volta calado. O contrato e as conferências moram em
``shopman/backstage/services/fantasma_alpha.py``.

O resultado de cada volta também fica no banco do alpha (``FantasmaAlphaRun``): o log
continua com uma linha de resumo e uma por conferência que falhou, e ``--resultado``
imprime o fato guardado depois de um redeploy. Quem lê o log do ``maintenance-worker``
do alpha leva cada falha a ``make intake tipo=achado``.

A volta troca as portas que saem do processo por gravadores enquanto roda. Por isso o
``maintenance_worker`` não a roda no próprio processo: chama ``--processo-proprio``, que
roda a volta num filho (fork) e espera. Um adaptador importado pela primeira vez no meio
da volta (``from urllib.request import urlopen``) guardaria o gravador até o worker
reiniciar, e o envio dele viraria anotação, calado (#5647). Fork, e não um
``manage.py`` novo: o worker do alpha tem 0,5 GB, e um Django novo ao lado dele não cabe
com folga.

Uso::

    python manage.py fantasma_alpha            # a volta, neste processo
    python manage.py fantasma_alpha --processo-proprio   # o que o worker roda
    python manage.py fantasma_alpha --force    # agora, sem a cadência (portões de ambiente valem)
    python manage.py fantasma_alpha --resultado
    python manage.py fantasma_alpha --resultado --dia 2026-12-09
"""

from __future__ import annotations

import gc
import json
import os
import signal
import sys
from collections.abc import Callable
from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.db import connections
from django.utils import timezone

from shopman.backstage.services import fantasma_alpha
from shopman.shop.management.commands.maintenance_worker import _rss_peaks_mb
from shopman.shop.services.observability import operational_event


class Command(BaseCommand):
    help = "A volta do fantasma no alpha: operador e Watchman numa transação desfeita (só staging)."

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help="Roda agora, sem a cadência diária.")
        parser.add_argument(
            "--resultado", action="store_true", help="Mostra o resultado durável da última volta e sai."
        )
        parser.add_argument("--dia", metavar="AAAA-MM-DD", help="Com --resultado, o dia local a consultar.")
        parser.add_argument(
            "--processo-proprio",
            action="store_true",
            help="Roda a volta num processo filho e espera (o que o maintenance_worker usa).",
        )

    def handle(self, *args, **options):
        if options["resultado"]:
            dia = options["dia"]
            if dia:
                try:
                    dia = date.fromisoformat(dia)
                except ValueError as exc:
                    raise CommandError(f"--dia inválido: {dia!r} (use AAAA-MM-DD)") from exc
            record = fantasma_alpha.resultado(dia)
            if record is None:
                self.stdout.write("fantasma_alpha: nenhum resultado guardado")
                return
            self.stdout.write(json.dumps(record, ensure_ascii=False, indent=2, default=str))
            return
        if options["dia"]:
            raise CommandError("--dia só vale com --resultado.")
        if options["processo_proprio"]:
            self._volta_em_processo_proprio(force=options["force"])
            return
        self._volta(force=options["force"])

    def _volta(self, *, force: bool) -> None:
        logger = fantasma_alpha.logger
        try:
            result = fantasma_alpha.run(force=force)
        except Exception as exc:  # o ciclo do worker segue; a falha vira linha
            logger.warning("fantasma_alpha: falhou volta: %s: %s", type(exc).__name__, exc)
            return
        if not result["ran"]:
            return
        # A palavra "desfeita" só sai quando a sonda conferiu que nada sobrou; com sobra, o
        # resumo diz o contrário, e a linha WARNING abaixo diz o quê.
        sobrou = any(c["name"] == "transacao_desfeita" and not c["ok"] for c in result["checks"])
        resumo = ", ".join(
            f"{c['name']}={'ok' if c['ok'] else 'falhou'}" for c in result["checks"] if c["name"] != "transacao_desfeita"
        )
        logger.info(
            "fantasma_alpha: volta simulada, %s (%s); portas externas chamadas: %s",
            "o desfazer FALHOU, algo ficou gravado" if sobrou else "desfeita sem sobra",
            resumo,
            ", ".join(result["external_calls"]) or "nenhuma",
        )
        for check in result["checks"]:
            if not check["ok"]:
                logger.warning("fantasma_alpha: falhou %s: %s", check["name"], check["detail"])

    def _volta_em_processo_proprio(self, *, force: bool) -> None:
        """A volta num processo filho: nada que ela troca fica no processo de quem chamou.

        Sem volta a fazer (``fantasma_alpha.skip_reason``, que inclui a reserva já tomada) nem abre o
        filho; quem toma a reserva de 20 min é o filho. O filho morto por sinal deixa o sinal na linha do dia. Saída diferente de zero vira
        ``CommandError``: o worker registra a falha e o ciclo segue.
        """
        # A decisão de não rodar fica com o pai, que sobrevive: o dia fora da janela, já feito ou no
        # teto de voltas interrompidas não abre filho nenhum (a mesma regra que o filho confere).
        if fantasma_alpha.skip_reason(timezone.now(), force=force):
            return
        def volta_no_filho() -> None:
            self._volta(force=force)
            # O pico do filho, o par do `maintenance_worker.rss_peak` (conta as páginas divididas com o pai).
            operational_event("fantasma_alpha.child_rss_peak", peak_mb=round(_rss_peaks_mb()[0], 1))

        codigo = em_processo_proprio(volta_no_filho)
        if codigo < 0:
            # Morto por sinal (a falta de memória mata com SIGKILL): o filho não grava mais nada.
            # Quem viu é o pai, e o fato vai para a linha que a volta deixou antes de começar.
            fantasma_alpha.interrompida(sinal=-codigo)
        if codigo != 0:
            raise CommandError(f"fantasma_alpha: a volta no processo próprio saiu com código {codigo}")


def em_processo_proprio(alvo: Callable[[], None]) -> int:
    """Roda ``alvo`` num filho (fork) e devolve o código de saída dele.

    Antes do fork o pai fecha as conexões e o pool do banco: o filho não herda socket
    nenhum de banco e abre os seus. O Redis (redis-py) e o Sentry refazem os seus pelo
    pid. O filho sai por ``os._exit``, sem destrutor nem ``atexit`` do pai. Se a espera
    do pai for interrompida (o prazo do worker), o filho morre junto.

    O heap do pai é congelado no fork (``gc.freeze``, o que a documentação do ``gc`` pede
    para fork sem exec): a coleta do filho não toca os objetos herdados e não copia as
    páginas do pai. Só o pai descongela.
    """
    for conexao in connections.all(initialized_only=True):
        conexao.close()
        if conexao.alias in getattr(conexao, "_connection_pools", {}):
            conexao.close_pool()
    sys.stdout.flush()
    sys.stderr.flush()
    pid = None
    gc.freeze()
    try:
        pid = os.fork()
    finally:
        if pid != 0:  # o pai (e o fork que falhou); o filho segue congelado
            gc.unfreeze()
    if pid == 0:  # o filho
        codigo = 1
        try:
            alvo()
            codigo = 0
        except BaseException:
            fantasma_alpha.logger.exception("fantasma_alpha: a volta no processo próprio levantou")
        finally:
            try:
                _antes_de_sair()
            finally:
                os._exit(codigo)  # nem o flush que falha devolve o filho ao ciclo do worker
    try:
        _, status = os.waitpid(pid, 0)
    except BaseException:
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
        # Quem matou o filho (o prazo do worker) foi o pai: o sinal vai para a linha antes de relançar.
        try:
            fantasma_alpha.interrompida(sinal=signal.SIGKILL)
        except Exception:
            fantasma_alpha.logger.warning("fantasma_alpha: não consegui gravar o sinal da volta morta", exc_info=True)
        raise
    return os.waitstatus_to_exitcode(status)


def _antes_de_sair() -> None:
    """O filho entrega o que ainda está em buffer (saída e Sentry) antes do ``os._exit``."""
    try:
        import sentry_sdk

        sentry_sdk.flush(timeout=2)
    except Exception:  # noqa: BLE001  # o Sentry que não entrega não segura o filho; fica a linha no log
        fantasma_alpha.logger.warning("fantasma_alpha: o filho saiu sem entregar o Sentry", exc_info=True)
    sys.stdout.flush()
    sys.stderr.flush()
