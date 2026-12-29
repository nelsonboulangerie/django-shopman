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
        from shopman.craftsman.protocols.inventory import AvailabilityResult, MaterialStatus

        from shopman.shop.services.receiving_position import uncounted_material_skus

        materials = list(materials)
        skus = {need.sku for need in materials}
        uncounted = uncounted_material_skus(skus)
        on_hand = self._on_hand_for_recipe(sorted(skus - uncounted))
        items = [
            # O que a casa não conta nunca falta: há sempre o que a ficha pede.
            MaterialStatus(need.sku, need.quantity, need.quantity if need.sku in uncounted else on_hand[need.sku])
            for need in materials
        ]
        return AvailabilityResult(all_available=all(item.sufficient for item in items), materials=items)

    @staticmethod
    def _on_hand_for_recipe(skus):
        """O que a ficha PODE consumir de cada insumo, a mesma régua de quem consome.

        O consumo sai só das posições de produção e estoque (a vitrine fica de
        fora, salvo ``CONSUME_FROM_SALEABLE_POSITIONS``; ver
        ``craftsman.contrib.stockman.handlers.consumable_quants``). Contar a
        vitrine aqui deixaria o guardrail aprovar o que o consumo depois não
        acha: o pote exposto para venda não é o pote da massa.

        As leituras são por posição de venda e por embalagem, nunca por insumo.
        """
        from shopman.craftsman.conf import get_setting
        from shopman.stockman import stock
        from shopman.stockman.models import Position

        from shopman.shop.services.package_opening import openable_contents

        on_hand = stock.available_many(skus)
        if not get_setting("CONSUME_FROM_SALEABLE_POSITIONS"):
            for position in Position.objects.filter(is_saleable=True):
                for sku, exposed in stock.available_many(skus, position=position).items():
                    on_hand[sku] -= exposed
            on_hand = {sku: max(quantity, 0) for sku, quantity in on_hand.items()}
        # O que ainda está fechado na embalagem também serve: o fechamento da
        # fornada abre o necessário (``shop/services/package_opening.py``).
        for sku, content in openable_contents(skus).items():
            on_hand[sku] += content
        return on_hand
