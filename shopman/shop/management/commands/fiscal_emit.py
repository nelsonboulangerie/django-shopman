"""
fiscal_emit: pede a NFC-e de um pedido em HOMOLOGAÇÃO, ou mostra a que ele já tem.

Quem emite é o ``directive-worker``. O pedido que já tem nota ou tarefa só é mostrado, em qualquer
ambiente, como está gravado. Emitida, o cupom aparece em ``/fiscal/danfe/<ref>/``.

Requer o adapter fiscal ligado (``SHOPMAN_FISCAL_ADAPTER``) + token e CNPJ emitente
(``FOCUS_NFE_TOKEN`` / ``FOCUS_NFE_CNPJ_EMITENTE`` ou ``Shop.document``).

    python manage.py fiscal_emit --order WHATSAPP-260702-XXXX
    python manage.py fiscal_emit            # escolhe um pedido concluído com itens
"""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction


class Command(BaseCommand):
    help = "Pede a NFC-e de um pedido em homologação, ou mostra a que ele já tem."

    def add_arguments(self, parser):
        parser.add_argument("--order", dest="order_ref", default="", help="ref do pedido a emitir")

    def handle(self, *args, **options):
        from shopman.orderman.models import Directive, Order

        from shopman.shop.services import fiscal as fiscal_service
        from shopman.shop.services import fiscal_contingency

        order = self._pick_order(Order, options["order_ref"])
        tasks = Directive.objects.filter(topic__startswith="fiscal.", payload__order_ref=order.ref).order_by("-pk")
        with transaction.atomic():
            # Travado e relido: o worker grava a nota e a contingência no mesmo pedido.
            order = Order.objects.select_for_update().get(pk=order.pk)
            note, task = fiscal_service.note(order), tasks.first()
            key = note.access_key if note is not None else ""
            if not key and task is None:
                self._ask(order)
                task = tasks.first()
                if task is None:
                    raise CommandError("O pedido não pede nota: confira a situação, o valor e o pagamento.")
        self.stdout.write(f"  📄 Pedido {order.ref} · total {order.total_q} · {order.items.count()} item(ns)")
        if key:
            waiting = fiscal_contingency.pending(order) and fiscal_service.note_valid(order)
            situation = "em contingência (a conferência se vê no Gestor)" if waiting else note.get_status_display()
            self.stdout.write(f"     situação:  {situation}")
            self.stdout.write(f"     chave:     {key}")
            self.stdout.write(f"     nº/série:  {note.number}/{note.series}")
        elif task.status in ("queued", "running"):
            self.stdout.write(f"  Nota pedida; quem emite é o worker. Rode de novo com --order {order.ref} para ver.")
        if task and task.status in ("done", "failed"):
            self.stdout.write(f"     tarefa:    {task.topic} {task.status} {task.last_error}")

    def _ask(self, order):
        from shopman.shop.fiscal import fiscal_pool
        from shopman.shop.services import fiscal as fiscal_service

        backend = fiscal_pool.get_backend()
        if backend is None:
            raise CommandError(
                "Nenhum backend fiscal configurado. Defina "
                "SHOPMAN_FISCAL_ADAPTER=shopman.shop.adapters.fiscal_focusnfe.FocusNFeBackend "
                "(+ FOCUS_NFE_TOKEN e FOCUS_NFE_CNPJ_EMITENTE ou Shop.document)."
            )

        # O comando marca a intenção fiscal à
        # força: só serve para ensaio. Contra a Focus de produção ele emitiria
        # nota de verdade, com valor fiscal, sobre um pedido escolhido a esmo.
        # Backend que não declara o ambiente conta como produção (falha fechado).
        if getattr(backend, "is_homologation", False) is not True:
            raise CommandError(
                "O backend fiscal não está em homologação: fiscal_emit só emite nota de "
                "ensaio, sem valor fiscal. Aponte a Focus NFe para a homologação "
                "antes de rodar. Em produção a nota sai pela fila, no fluxo do pedido."
            )

        # Marca a intenção fiscal (o operador opta por emitir) e garante um consumidor.
        data = order.data or {}
        data.setdefault("fiscal", {})["issue_document"] = True
        data["fiscal"]["homologation_only"] = True  # o ensaio é do pedido: vale também no "Reprocessar NFC-e"
        data.setdefault("customer", {}).setdefault("name", "Consumidor Final")
        data.setdefault("payment", {}).setdefault("method", "cash")
        order.data = data
        order.save(update_fields=["data", "updated_at"])

        fiscal_service.emit(order)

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
