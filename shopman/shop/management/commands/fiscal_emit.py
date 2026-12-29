"""
fiscal_emit — emite a NFC-e de um pedido em HOMOLOGAÇÃO, de ponta a ponta.

O "lampejo" ao vivo: pega um pedido concluído, marca ``fiscal.issue_document`` e roda o
handler de emissão contra o Focus NFe (homologação). Ao autorizar, guarda chave/protocolo/
DANFE/QR em ``order.data`` — e o cupom aparece em ``/fiscal/danfe/<ref>/``.

Requer o adapter fiscal ligado (``SHOPMAN_FISCAL_ADAPTER``) + token e CNPJ emitente
(``FOCUS_NFE_TOKEN`` / ``FOCUS_NFE_CNPJ_EMITENTE`` ou ``Shop.document``).

    python manage.py fiscal_emit --order WHATSAPP-260702-XXXX
    python manage.py fiscal_emit            # escolhe um pedido concluído com itens
"""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction


class Command(BaseCommand):
    help = "Emite a NFC-e de um pedido em homologação (ponta a ponta) e mostra o resultado."

    def add_arguments(self, parser):
        parser.add_argument("--order", dest="order_ref", default="", help="ref do pedido a emitir")

    def handle(self, *args, **options):
        from shopman.orderman.models import Directive, Order

        from shopman.shop.fiscal import fiscal_pool
        from shopman.shop.handlers.fiscal import NFCeEmitHandler
        from shopman.shop.services import fiscal as fiscal_service

        backend = fiscal_pool.get_backend()
        if backend is None:
            raise CommandError(
                "Nenhum backend fiscal configurado. Defina "
                "SHOPMAN_FISCAL_ADAPTER=shopman.shop.adapters.fiscal_focusnfe.FocusNFeBackend "
                "(+ FOCUS_NFE_TOKEN e FOCUS_NFE_CNPJ_EMITENTE ou Shop.document)."
            )

        # O comando roda o handler fora da fila e marca a intenção fiscal à
        # força: só serve para ensaio. Contra a Focus de produção ele emitiria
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

        # Marca a intenção fiscal (o operador opta por emitir) e garante um consumidor.
        data = order.data or {}
        data.setdefault("fiscal", {})["issue_document"] = True
        data.setdefault("customer", {}).setdefault("name", "Consumidor Final")
        data.setdefault("payment", {}).setdefault("method", "cash")
        order.data = data
        order.save(update_fields=["data", "updated_at"])

        # A tarefa nasce parada, e o desfecho é gravado aqui: o worker, que pode falar com outro ambiente, nunca a pega.
        with transaction.atomic():
            fiscal_service.emit(order)
            tasks = Directive.objects.select_for_update().filter(payload__order_ref=order.ref)
            directive = tasks.filter(topic="fiscal.emit_nfce").order_by("-id").first()
            if directive is None or directive.status == "running":
                raise CommandError("Directive de emissão não foi criada, ou o worker está com ela.")
            directive.status, directive.attempts, directive.last_error = "failed", 1, "Ensaio interrompido."
            directive.save(update_fields=["status", "attempts", "last_error", "updated_at"])

        self.stdout.write("  🏛  Emitindo contra SEFAZ (homologação)…")
        try:
            NFCeEmitHandler(backend).handle(message=directive, ctx={})
        except Exception as exc:
            tasks.filter(pk=directive.pk).update(error_code="terminal", last_error=str(exc)[:500])
            raise
        ours = tasks.filter(pk__gte=directive.pk, topic__in=("fiscal.emit_nfce", "fiscal.confirm_contingency"))
        ours.update(status="done", error_code="", last_error="")

        note = fiscal_service.note(order)
        key = note.access_key if note is not None else ""
        if not key:
            raise CommandError("Emissão não retornou chave de acesso (ver status/erro acima).")

        self.stdout.write(self.style.SUCCESS("  ✅ NFC-e autorizada em homologação"))
        self.stdout.write(f"     status:    {note.status}")
        self.stdout.write(f"     chave:     {key}")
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
