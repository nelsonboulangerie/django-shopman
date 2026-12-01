"""Os prazos da conversa com a equipe (handoff, #3583); roda no ``maintenance_worker``.

Aviso ao dono (``ChannelConfig.confirmation.concierge_handoff_escalate_minutes``, 10 por
padrão): o cliente escreveu e ninguém da equipe pegou o cartão no sino; vai também ao bolso
do dono (Web Push). Volta à Concierge (``..._return_minutes``, 120): nenhuma atividade da
equipe; a mesma devolução do Admin, com nota no histórico. Só com a casa aberta. Nenhuma
chamada de modelo.
"""

import json

from django.core.management.base import BaseCommand

from shopman.storefront.concierge.handoff_deadlines import sweep


class Command(BaseCommand):
    help = "Aplica os prazos da conversa com a equipe (aviso ao dono e volta à Concierge)."

    def handle(self, *args, **options):
        self.stdout.write(json.dumps(sweep(), sort_keys=True))
