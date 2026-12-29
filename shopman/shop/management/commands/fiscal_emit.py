"""
fiscal_emit: pede a NFC-e de um pedido em HOMOLOGAÇÃO e espera o worker emitir.

O "lampejo" ao vivo: pega um pedido concluído, marca ``fiscal.issue_document`` e pede a nota,
como o resto do sistema. Quem chama o emissor e escreve na tarefa é o ``directive-worker``, que
precisa estar no ar. Autorizada, o cupom aparece em ``/fiscal/danfe/<ref>/``.

Requer o adapter fiscal ligado (``SHOPMAN_FISCAL_ADAPTER``) + token e CNPJ emitente
(``FOCUS_NFE_TOKEN`` / ``FOCUS_NFE_CNPJ_EMITENTE`` ou ``Shop.document``).

    python manage.py fiscal_emit --order WHATSAPP-260702-XXXX
    python manage.py fiscal_emit            # escolhe um pedido concluído com itens
"""

from __future__ import annotations

import time

from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Pede a NFC-e de um pedido em homologação, espera o worker emitir e mostra o resultado."

    def add_arguments(self, parser):
        parser.add_argument("--order", dest="order_ref", default="", help="ref do pedido a emitir")
        parser.add_argument("--wait", type=float, default=60, help="segundos à espera do worker (default: 60)")

    def handle(self, *args, **options):
        from shopman.orderman.models import Directive, Order

        from shopman.shop.fiscal import fiscal_pool
        from shopman.shop.services import fiscal as fiscal_service

        backend = fiscal_pool.get_backend()
        if backend is None:
            raise CommandError(
                "Nenhum backend fiscal configurado. Defina "
                "SHOPMAN_FISCAL_ADAPTER=shopman.shop.adapters.fiscal_focusnfe.FocusNFeBackend "
                "(+ FOCUS_NFE_TOKEN e FOCUS_NFE_CNPJ_EMITENTE ou Shop.document)."
            )

        # O comando marca a intenção fiscal à força: só serve para ensaio.
        # Contra a Focus de produção o worker emitiria
        # nota de verdade, com valor fiscal, sobre um pedido escolhido a esmo.
        # Backend que não declara o ambiente conta como produção (falha fechado).
        if getattr(backend, "is_homologation", False) is not True:
            raise CommandError(
                "O backend fiscal não está em homologação: fiscal_emit só emite nota de "
                "ensaio, sem valor fiscal. Aponte a Focus NFe para a homologação "
                "antes de rodar. Em produção a nota sai pela fila, no fluxo do pedido."
            )

        order = self._pick_order(Order, options["order_ref"])
        self.stdout.write(f"  📄 Pedido {order.ref} · total {order.total_q} · {order.items.count()} item(ns)")
        if fiscal_service.has_note(order):
            self._show(order)
            return

        # Marca a intenção fiscal (o operador opta por emitir) e garante um consumidor.
        data = order.data or {}
        data.setdefault("fiscal", {})["issue_document"] = True
        data.setdefault("customer", {}).setdefault("name", "Consumidor Final")
        data.setdefault("payment", {}).setdefault("method", "cash")
        order.data = data
        order.save(update_fields=["data", "updated_at"])

        tasks = Directive.objects.filter(topic="fiscal.emit_nfce", payload__order_ref=order.ref)
        # Tarefa encerrada é história: a esperada é a que nasce agora, ou a que a venda já tinha na fila.
        history = list(tasks.filter(status__in=("done", "failed")).values_list("pk", flat=True))
        fiscal_service.emit(order, homologation_only=True)
        task = tasks.exclude(pk__in=history).order_by("-pk").first()
        if task is None:
            raise CommandError("O pedido não pede nota: confira a situação, o valor e o pagamento.")

        self.stdout.write("  🏛  Nota pedida. Esperando o directive-worker…")
        deadline = time.monotonic() + options["wait"]
        while True:
            task.refresh_from_db()
            if fiscal_service.has_note(order):
                self._show(order)
                return
            if task.status in ("done", "failed") or time.monotonic() >= deadline:
                break
            time.sleep(1)
        if task.status in ("done", "failed"):
            raise CommandError(f"NFC-e não autorizada: {task.last_error or 'a tarefa terminou sem nota'}")
        if task.status == "queued" and not task.attempts:
            raise CommandError("Nenhum worker pegou a tarefa: suba o directive-worker. A nota segue pedida na fila.")
        raise CommandError(f"Ainda sem nota depois de {task.attempts} tentativa(s); a tarefa segue com o worker. {task.last_error}")

    def _show(self, order):
        from shopman.shop.services import fiscal, fiscal_contingency

        order.refresh_from_db()
        note = fiscal.note(order)
        if not fiscal.note_valid(order):
            self.stdout.write(self.style.WARNING("  NFC-e cancelada"))
        elif fiscal_contingency.pending(order):
            self.stdout.write(self.style.WARNING("  ⏳ NFC-e em contingência: a conferência na SEFAZ segue pela fila"))
        else:
            self.stdout.write(self.style.SUCCESS("  ✅ NFC-e autorizada"))
        self.stdout.write(f"     chave:     {note.access_key}")
        self.stdout.write(f"     protocolo: {note.protocol_number}")
        self.stdout.write(f"     nº/série:  {note.number}/{note.series}")
        self.stdout.write(f"     DANFE:     {note.danfe_url}")
        self.stdout.write(f"  🖨  Cupom (lampejo): /fiscal/danfe/{order.ref}/")

    def _pick_order(self, Order, order_ref: str):
        from django.db.models import Exists, OuterRef
        from shopman.fiscalman.models import FiscalDocument

        if order_ref:
            order = Order.objects.filter(ref=order_ref).first()
            if order is None:
                raise CommandError(f"Pedido '{order_ref}' não encontrado.")
            return order
        order = (
            Order.objects.filter(status="completed")
            .exclude(
                Exists(FiscalDocument.objects.filter(reference=OuterRef("ref")).exclude(access_key=""))
            )
            .exclude(items=None)
            .order_by("-created_at")
            .first()
        )
        if order is None:
            raise CommandError("Nenhum pedido concluído sem NFC-e para emitir. Rode o seed antes.")
        return order
