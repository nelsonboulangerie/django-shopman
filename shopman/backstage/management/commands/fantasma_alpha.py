"""A volta diária do fantasma no alpha (DEV-2026-280): o operador e o Watchman, desfeitos.

Chamado pelo ciclo do ``maintenance_worker``. Fora do alpha (``SHOPMAN_ENVIRONMENT``
diferente de ``staging``), com o go-live armado, fora da janela ou já rodado no dia,
volta calado. O contrato e as conferências moram em
``shopman/backstage/services/fantasma_alpha.py``.

O resultado de cada volta também fica no banco do alpha (``FantasmaAlphaRun``): o log
continua com uma linha de resumo e uma por conferência que falhou, e ``--resultado``
imprime o fato guardado depois de um redeploy. Quem lê o log do ``maintenance-worker``
do alpha leva cada falha a ``make intake tipo=achado``.

A volta troca as portas que saem do processo por gravadores enquanto roda, e um adaptador
importado pela primeira vez no meio dela (``from urllib.request import urlopen``) guardaria o
gravador (#5647). Por isso a volta pede um processo novo (``renew_after_cycle``): o
``maintenance_worker`` a roda por último e se reexecuta quando o ciclo acaba.

Uso::

    python manage.py fantasma_alpha            # a volta (o que o worker roda)
    python manage.py fantasma_alpha --force    # agora, sem a cadência (portões de ambiente valem)
    python manage.py fantasma_alpha --resultado
    python manage.py fantasma_alpha --resultado --dia 2026-12-09
"""

from __future__ import annotations

import json
from datetime import date

from django.core.management.base import BaseCommand, CommandError

from shopman.backstage.services import fantasma_alpha


class Command(BaseCommand):
    help = "A volta do fantasma no alpha: operador e Watchman numa transação desfeita (só staging)."

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help="Roda agora, sem a cadência diária.")
        parser.add_argument(
            "--resultado", action="store_true", help="Mostra o resultado durável da última volta e sai."
        )
        parser.add_argument("--dia", metavar="AAAA-MM-DD", help="Com --resultado, o dia local a consultar.")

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
