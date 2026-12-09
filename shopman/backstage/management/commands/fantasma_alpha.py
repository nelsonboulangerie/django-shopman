"""A volta diária do fantasma no alpha (DEV-2026-280): o operador e o Watchman, desfeitos.

Chamado pelo ciclo do ``maintenance_worker``. Fora do alpha (``SHOPMAN_ENVIRONMENT``
diferente de ``staging``), com o go-live armado, fora da janela ou já rodado no dia,
volta calado. O contrato e as conferências moram em
``shopman/backstage/services/fantasma_alpha.py``.

O que fica é só o log: uma linha de resumo e uma por conferência que falhou. Quem
lê o log do ``maintenance-worker`` do alpha leva cada falha a ``make intake tipo=achado``.

Uso::

    python manage.py fantasma_alpha            # o que o worker roda
    python manage.py fantasma_alpha --force    # agora, sem a cadência (portões de ambiente valem)
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from shopman.backstage.services import fantasma_alpha


class Command(BaseCommand):
    help = "A volta do fantasma no alpha: operador e Watchman numa transação desfeita (só staging)."

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help="Roda agora, sem a cadência diária.")

    def handle(self, *args, **options):
        logger = fantasma_alpha.logger
        try:
            result = fantasma_alpha.run(force=options["force"])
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
