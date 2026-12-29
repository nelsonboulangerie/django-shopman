"""
Inventory availability backend — answers Craftsman's read-only InventoryProtocol
via Stockman (Buyman WP-B5b).

Craftsman's ingredient-availability guardrails (over-plan on adjust, missing-on-
finish, shortage status on suggestions) are dormant until CRAFTSMAN["INVENTORY_BACKEND"]
points here. It only READS: for each MaterialNeed it asks Stockman how much of that
sku is on hand. The stock ledger is written elsewhere (signal-path). Lazy imports
keep the module loadable without Stockman/Craftsman (ADR-001).
"""

from __future__ import annotations


class InventoryAvailabilityBackend:
    """Read-only ingredient availability over Stockman (InventoryProtocol)."""

    def available(self, materials):
        """Cabe no estoque? A massa que falta vale pelos insumos da ficha dela.

        É a conta de abrir e fechar o lote (``shop/services/production_needs``): a casa não
        registra massa em estoque, e medir só o SKU dela recusava todo ajuste do plano.
        """
        result = self._measure(materials)
        if result.all_available:
            return result

        from shopman.shop.services.production_needs import planned_needs
        from shopman.shop.services.receiving_position import in_house_material_skus

        if not in_house_material_skus(status.sku for status in result.materials if not status.sufficient):
            return result
        # O preparo que sai do saldo já foi medido por quem o abriu.
        return self._measure([need for need in planned_needs(materials) if not need.in_stock])

    def _measure(self, materials):
        from shopman.craftsman.protocols.inventory import AvailabilityResult, MaterialStatus

        from shopman.shop.services.receiving_position import uncounted_material_skus

        uncounted = uncounted_material_skus(need.sku for need in materials)
        items = []
        all_available = True
        for need in materials:
            # O que a casa não conta nunca falta: há sempre o que a ficha pede.
            on_hand = need.quantity if need.sku in uncounted else self._on_hand_for_recipe(need.sku)
            if on_hand < need.quantity:
                all_available = False
            items.append(
                MaterialStatus(sku=need.sku, needed=need.quantity, available=on_hand)
            )
        return AvailabilityResult(all_available=all_available, materials=items)

    @staticmethod
    def _on_hand_for_recipe(sku):
        """O que a ficha PODE consumir — a mesma régua de quem consome.

        O consumo sai só das posições de produção e estoque (a vitrine fica de
        fora, salvo ``CONSUME_FROM_SALEABLE_POSITIONS``; ver
        ``craftsman.contrib.stockman.handlers.consumable_quants``). Contar a
        vitrine aqui deixaria o guardrail aprovar o que o consumo depois não
        acha: o pote exposto para venda não é o pote da massa.
        """
        from shopman.craftsman.conf import get_setting
        from shopman.stockman import stock
        from shopman.stockman.models import Position

        from shopman.shop.services.package_opening import openable_content

        on_hand = stock.available(sku)
        if not get_setting("CONSUME_FROM_SALEABLE_POSITIONS"):
            for position in Position.objects.filter(is_saleable=True):
                on_hand -= stock.available(sku, position=position)
            on_hand = max(on_hand, 0)
        # O que ainda está fechado na embalagem também serve: o fechamento da
        # fornada abre o necessário (``shop/services/package_opening.py``).
        return on_hand + openable_content(sku)
