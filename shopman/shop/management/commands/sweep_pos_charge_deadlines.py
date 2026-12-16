"""A venda do PDV de Pix ou link sozinho que perdeu o prazo do estoque ganha outro (DEV-2026-1264).

O prazo (``payment.timeout`` com ``reason: charge_not_created``) nasce no claim de
cada tentativa, antes do gateway. Esta varredura é a rede: pedido do PDV de Pix
ou link sozinho, sem QR ou link, sem pagamento confirmado e sem prazo vivo tem o
prazo rearmado, para a reserva nunca ficar presa. Ver
``pos_sale_recovery.rearm_charge_deadlines``.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Rearma o prazo do estoque da venda do PDV de Pix ou link sozinho que ficou sem prazo."

    def handle(self, *args, **options):
        from shopman.shop.services.pos_sale_recovery import rearm_charge_deadlines

        rearmed = rearm_charge_deadlines()
        if rearmed:
            self.stdout.write(f"{rearmed} venda(s) de Pix ou link com o prazo rearmado")
