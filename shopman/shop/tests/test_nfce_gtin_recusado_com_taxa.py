"""GTIN recusado numa nota com taxa de entrega: só o item apontado perde o código (TFISC, 28/12/2026).

A SEFAZ aponta o item pelo número dele na nota, e a taxa de entrega não é item: vira frete
ou, na nota presencial, outras despesas. O leitor do ``nItem`` pulava a taxa como frete e
contava a taxa como outras despesas. Com a taxa antes de um produto (entrega escolhida, e
depois mais um item na sacola), a recusa caía no produto vizinho, que perdia o GTIN certo.
"""

from __future__ import annotations

import copy

import pytest
from shopman.fiscalman.contracts import FiscalDocumentResult
from shopman.offerman.models import Product
from shopman.orderman.models import Directive, Order

from shopman.shop.adapters.fiscal_focusnfe import _document_result
from shopman.shop.handlers.fiscal import NFCeEmitHandler
from shopman.shop.models import Channel
from shopman.shop.services.fiscal import _intermediary_freight_item
from shopman.shop.tests.fiscal_document_support import access_key_for

pytestmark = pytest.mark.django_db

REF = "ORD-GTIN-TAXA"
GTINS = {"GELEIA": "3088542500285", "AGUA": "7896064200011", "SUCO": "7891000100103"}


class _Sefaz:
    """Recusa o GTIN do item de número ``refuses`` da nota, uma vez; depois autoriza."""

    def __init__(self, refuses: int):
        self.refuses = refuses
        self.sent: list[dict] = []

    def emit(self, *, reference, items, **kwargs):
        self.sent.append({item["sku"]: item.get("gtin") for item in copy.deepcopy(items)})
        if len(self.sent) == 1:
            return _document_result({
                "status": "erro_autorizacao", "status_sefaz": "890",
                "mensagem_sefaz": f"Rejeicao: GTIN inexistente no CCG [nItem:{self.refuses}]",
            })
        return FiscalDocumentResult(success=True, access_key=access_key_for(reference), status="authorized")


@pytest.mark.parametrize("as_other_expense", [True, False], ids=["outras-despesas", "frete"])
@pytest.mark.parametrize("fee_at", [0, 1, 2, 3])
@pytest.mark.parametrize("refused", [1, 2, 3])
def test_so_o_item_apontado_perde_o_gtin_onde_quer_que_a_taxa_esteja(as_other_expense, fee_at, refused):
    Channel.objects.create(ref="web", name="Loja online")
    Order.objects.create(ref=REF, channel_ref="web", status=Order.Status.ACCEPTED, total_q=3800)
    items = []
    for sku, gtin in GTINS.items():
        Product.objects.create(sku=sku, name=sku.title(), metadata={"social": {"gtin": gtin}})
        items.append({"sku": sku, "name": sku.title(), "gtin": gtin, "total_q": 1000})
    items.insert(fee_at, _intermediary_freight_item(800, as_other_expense=as_other_expense))
    directive = Directive.objects.create(
        topic="fiscal.emit_nfce", attempts=1,
        payload={"order_ref": REF, "items": items, "payment": {"method": "cash", "amount_q": 3800}},
    )
    sefaz = _Sefaz(refused)

    NFCeEmitHandler(sefaz).handle(message=directive, ctx={})

    culprit = list(GTINS)[refused - 1]
    resent = {sku: sefaz.sent[1][sku] for sku in GTINS}
    assert resent == {**GTINS, culprit: ""}, "outro produto perdeu o GTIN certo"
    marked = [product.sku for product in Product.objects.all() if product.metadata.get("gtin_nf_rejected")]
    assert marked == [culprit]
