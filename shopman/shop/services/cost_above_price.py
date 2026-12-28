"""Que itens à venda custam mais do que se cobra por eles.

O catálogo já sabe o custo vivo e a margem de UM produto (``Product.reference_cost_q``, pelo
``RecipeCostBackend``: revenda pelo Compras, produção pela ficha). Faltava a pergunta sobre a
casa inteira, para alguém ser avisado sem abrir o cadastro item a item.

Item sem custo não é item em ordem: vai em ``unknown``, para quem lê não tomar o silêncio por
"está tudo certo" (ADR-023, sem custo, sem chute).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class CostAbovePrice:
    sku: str
    name: str
    unit: str
    cost_q: int
    price_q: int

    @property
    def loss_q(self) -> int:
        """Quanto se perde em cada unidade vendida."""
        return self.cost_q - self.price_q


@dataclass(frozen=True)
class CostCheck:
    above: tuple[CostAbovePrice, ...]
    #: SKUs à venda sem custo conhecido: não dá para dizer se passam do preço.
    unknown: tuple[str, ...]


def check_cost_against_price(skus: Iterable[str] | None = None) -> CostCheck:
    """Compara custo vivo e preço de tabela do que está à venda; a maior perda primeiro.

    ``skus`` restringe a conferência (os itens de uma entrada, por exemplo). Combo fica de
    fora: o custo dele é o dos componentes, e cada um já é conferido.
    """
    from shopman.offerman.models import Product

    products = Product.objects.filter(is_active=True, is_sellable=True, base_price_q__gt=0, components__isnull=True)
    if skus is not None:
        products = products.filter(sku__in=list(skus))

    above: list[CostAbovePrice] = []
    unknown: list[str] = []
    for product in products.order_by("sku"):
        cost_q = product.reference_cost_q
        if cost_q is None:
            unknown.append(product.sku)
        elif cost_q > product.base_price_q:
            above.append(
                CostAbovePrice(
                    sku=product.sku, name=product.name, unit=product.unit, cost_q=cost_q, price_q=product.base_price_q
                )
            )
    above.sort(key=lambda item: (-item.loss_q, item.sku))
    return CostCheck(above=tuple(above), unknown=tuple(unknown))
