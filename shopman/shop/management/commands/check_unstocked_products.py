"""Item vendido fora do balcão que nunca teve saldo vira aviso (DEV-2026-1869).

Sem nenhum registro no estoque, o item não tem limite de venda: a loja aceita qualquer
quantidade e o pedido nasce sem reserva. Deixar passar é decisão da casa; o que faltava era
alguém saber. No PDV quem vende vê a prateleira, então o aviso é só dos outros canais de venda.

Um aviso só, com a lista:

* item novo na lista reabre o aviso; item resolvido só sai do texto;
* sem item nenhum, o aviso se fecha sozinho;
* fechado à mão, não volta no mesmo dia pelos mesmos itens.

Ficam de fora o feito na hora e o que a casa vende por encomenda sem limite (``demand_ok``). No
pacote, quem tem saldo é o componente: é ele que aparece.

Uso:
    python manage.py check_unstocked_products
    python manage.py check_unstocked_products --dry-run
"""

from __future__ import annotations

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

ALERT_TYPE = "product_without_stock_control"
ACTOR = "sistema: todo item vendido fora do balcão tem estoque"

#: Quantos itens a mensagem nomeia antes de resumir.
NAMED = 10


def unstocked_products() -> dict[str, str]:
    """``{sku: nome}`` do que se vende fora do balcão sem nunca ter tido saldo, por nome."""
    from shopman.offerman.models import AvailabilityPolicy, Product, ProductComponent
    from shopman.stockman.models import Quant

    from shopman.shop.adapters.production import get_made_to_order_skus
    from shopman.shop.services.channel_switch import pos_channel_ref
    from shopman.shop.services.fiscal_catalog import selling_channel_refs

    selling = {"is_active": True, "is_published": True, "is_sellable": True}
    sold = set(
        Product.objects.filter(
            **selling,
            listing_items__is_published=True,
            listing_items__is_sellable=True,
            listing_items__listing__is_active=True,
            listing_items__listing__ref__in=selling_channel_refs() - {pos_channel_ref()},
        ).values_list("pk", flat=True)
    )
    parts = ProductComponent.objects.filter(parent__in=sold).values_list("parent_id", "component_id")
    bundles = {parent for parent, _component in parts}
    products = Product.objects.filter(pk__in=(sold - bundles) | {component for _parent, component in parts}).exclude(
        availability_policy=AvailabilityPolicy.DEMAND_OK
    )
    rows = {
        sku: name
        for sku, name, metadata in products.order_by("name", "sku").values_list("sku", "name", "metadata")
        if not (metadata or {}).get("made_to_order")
    }
    known = set(Quant.objects.filter(sku__in=rows).values_list("sku", flat=True)) | get_made_to_order_skus(list(rows))
    return {sku: name for sku, name in rows.items() if sku not in known}


class Command(BaseCommand):
    help = "Avisa quando um item vendido fora do balcão nunca teve saldo no estoque."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Só lista, não avisa.")

    def handle(self, *args, **options):
        from shopman.shop.adapters import alert as alert_adapter
        from shopman.shop.services.observability import create_operator_alert

        found = unstocked_products()
        self.stdout.write(f"check_unstocked_products: {len(found)} item(ns) à venda sem controle de estoque")
        for sku, name in found.items():
            self.stdout.write(f"  {sku}: {name}")
        if options["dry_run"]:
            return

        rows = alert_adapter.rows_with_detail(ALERT_TYPE, resolved_since=timezone.now() - timedelta(days=1))
        open_rows = [(pk, set(detail.split())) for pk, _born, done, detail in rows if done is None]
        if not found:
            for pk, _told in open_rows:
                alert_adapter.resolve_pk(pk, actor=ACTOR)
            return
        detail = " ".join(sorted(found))
        if open_rows:
            pk, told = open_rows[-1]
            if told != set(found):
                alert_adapter.revise(
                    pk, message=self._message(found), technical_detail=detail, reopen=bool(set(found) - told)
                )
            return
        closed_today = {sku for _pk, _born, _done, skus in rows for sku in skus.split()}
        if set(found) <= closed_today:
            return
        create_operator_alert(
            type=ALERT_TYPE, severity="warning", message=self._message(found), technical_detail=detail, stamp_dedupe=False,
        )

    def _message(self, found: dict[str, str]) -> str:
        names = list(found.values())
        named = ", ".join(names[:NAMED])
        if len(names) > NAMED:
            named = f"{named} e mais {len(names) - NAMED}"
        head = (
            "1 item está à venda fora do balcão e nunca teve saldo"
            if len(names) == 1
            else f"{len(names)} itens estão à venda fora do balcão e nunca tiveram saldo"
        )
        return (
            f"{head}: {named}. O sistema aceita qualquer quantidade. "
            "O que se compra: lance na Contagem do Compras (zero vale). "
            "O que é feito aqui: planeje o primeiro lote na Produção. Ou tire da venda no Catálogo."
        )
