"""A venda só Pix do PDV que perdeu o prazo do estoque ganha outro (DEV-2026-1264).

O prazo (``payment.timeout`` com ``reason: pix_not_created``) nasce no claim de
cada tentativa do Pix, antes do gateway. Esta varredura é a rede: pedido do PDV
de Pix sozinho, sem QR, sem pagamento confirmado e sem prazo vivo tem o prazo
rearmado, para a reserva nunca ficar presa. Ver
``pos_sale_recovery.rearm_pix_deadlines``.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Rearma o prazo do estoque da venda só Pix do PDV que ficou sem prazo."

    def handle(self, *args, **options):
        from shopman.shop.services.pos_sale_recovery import rearm_pix_deadlines

        rearmed = rearm_pix_deadlines()
        if rearmed:
            self.stdout.write(f"{rearmed} venda(s) só Pix com o prazo rearmado")
