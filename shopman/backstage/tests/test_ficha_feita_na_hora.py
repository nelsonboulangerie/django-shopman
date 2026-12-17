"""O modo de produção das fichas do seed, e o que ele decide na cozinha (ADR-040).

Irmã de ``test_massa_de_cada_peca.py``. Toda ficha do seed é a VIGENTE do SKU
(``is_active`` é só vigente × arquivada). O modo de produção diz o resto: "Na
hora" (montagem e bebida) nunca é planejado, vai à estação de preparo e a venda
baixa os insumos; "Em lote" é planejado, sai por ordem de produção e, na venda,
é separação. As derivas são silenciosas (café que não baixa grão, croque que
entra no plano, pão pronto que toca o KDS no balcão), por isso a lista é fechada
aqui, pelo ref da ficha, e o roteamento é provado com o seed inteiro.

⚠️ Roda o seed inteiro de propósito: ler a tabela do seed provaria que a tabela
concorda consigo mesma.
"""

from __future__ import annotations

import importlib
from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.management import call_command
from shopman.craftsman.models import ProductionMode, Recipe

pytestmark = pytest.mark.django_db

#: FONTE ÚNICA: a lista mora na migração que leva o modo ao banco já semeado
#: (``shop.0104``); o seed que montar outra coisa na venda reprova aqui.
NA_HORA = set(importlib.import_module("shopman.shop.migrations.0104_fichas_na_hora_vigentes").MADE_TO_ORDER_RECIPE_REFS) | {
    # Nasceu depois da migração (migração aplicada é história): o Melon Iced
    # Sando, montado na hora como o Jambon-Beurre (dono, 21/11/2026, #2925).
    "melon-iced-sando",
}


def _fire(session_key: str, skus: list[str], *, prep_only: bool) -> dict[str, list[str]]:
    from shopman.shop.adapters import get_adapter
    from shopman.shop.adapters import kds as kds_adapter
    from shopman.shop.services.kds import _fire_lines_locked

    lines = [
        {"line_id": f"L{index}", "sku": sku, "name": sku, "qty": 1, "notes": "", "meta": {}}
        for index, sku in enumerate(skus)
    ]
    tickets = _fire_lines_locked(
        session_key=session_key, lines=lines, get_adapter=get_adapter, kds_adapter=kds_adapter, prep_only=prep_only,
    )
    return {str(ticket.kds_instance.name): sorted(item["sku"] for item in ticket.items) for ticket in tickets}


def test_modo_de_producao_do_seed_e_o_roteamento_da_cozinha(monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "Seed-Feita-Na-Hora-2026!")
    call_command("seed", verbosity=0)

    # 1. Toda ficha do seed é vigente; nada fica desligado para sair do plano.
    arquivadas = sorted(Recipe.objects.filter(is_active=False).values_list("ref", flat=True))
    assert not arquivadas, f"ficha arquivada no seed (o modo de produção é que tira do plano): {arquivadas}"

    # 2. "Na hora" é exatamente a montagem e a bebida.
    na_hora = set(Recipe.objects.filter(production_mode=ProductionMode.MADE_TO_ORDER).values_list("ref", flat=True))
    assert na_hora == NA_HORA

    # 3. Nenhuma marca antiga sobrou.
    assert not [r.ref for r in Recipe.objects.all() if {"made_to_order", "made_to_order_marked_by"} & set(r.meta or {})]

    # 4. Todo SKU "Na hora" tem estação de preparo: senão a cozinha nunca o vê.
    from shopman.backstage.models import KDSInstance
    from shopman.shop.services.kds import kitchen_routes_for_skus

    skus = sorted(Recipe.objects.filter(production_mode=ProductionMode.MADE_TO_ORDER).values_list("output_sku", flat=True))
    routes = kitchen_routes_for_skus(skus)
    prep_stations = set(KDSInstance.objects.filter(type="prep", is_active=True).values_list("name", flat=True))
    sem_preparo = sorted(sku for sku in skus if (routes.get(sku) or {}).get("station") not in prep_stations)
    assert not sem_preparo, f"feito na hora sem estação de preparo: {sem_preparo}"

    # 5. O defeito medido em 20/10/2026, fechado: no balcão presencial o café e
    #    o croque viravam NADA e o pão pronto virava ticket em Encomendas.
    balcao = _fire("SEED-BALCAO", ["SP", "CQMO", "BAT", "HOD", "AGUA-MINERAL-PRATA-310", "SDLA"], prep_only=True)
    assert balcao == {"Cafés": ["SP"], "Lanches": ["CQMO"]}

    # 6. No pedido remoto, o que se separa vai à Separação (Encomendas), sempre
    #    do mesmo tipo: em lote e revenda nunca caem em estação de preparo.
    remoto = _fire("SEED-REMOTO", ["SP", "CQMO", "BAT", "HOD", "AGUA-MINERAL-PRATA-310"], prep_only=False)
    assert remoto == {
        "Cafés": ["SP"],
        "Lanches": ["CQMO"],
        "Separação": ["AGUA-MINERAL-PRATA-310", "BAT", "HOD"],
    }

    # 7. O Melon Iced Sando vai à mesma bancada do Jambon-Beurre: montagem na hora
    #    nos Lanches, no balcão e no remoto (dono, 21/11/2026, #2925).
    rotas = kitchen_routes_for_skus(["MELSA", "JB"])
    assert rotas["MELSA"]["station"] == rotas["JB"]["station"] == "Lanches"
    assert _fire("SEED-MELSA", ["MELSA", "JB"], prep_only=True) == {"Lanches": ["JB", "MELSA"]}

    # 8. O CQMO é montado antes e gratinado na hora (dono, 17/12/2026: "não se
    #    compra, mas se prepara [...] eles devem ter estoque com validade").
    _cqmo_sai_do_montado_com_validade()


def _venda_de_cqmo(ref: str):
    from shopman.orderman.models import Order, OrderItem

    order = Order.objects.create(
        ref=ref, channel_ref="pdv", session_key=f"SESS-{ref}", status=Order.Status.ACCEPTED,
        total_q=2400, data={}, snapshot={"items": [{"line_id": "1", "sku": "CQMO", "qty": 1}]},
    )
    OrderItem.objects.create(
        order=order, line_id="1", sku="CQMO", name="Croque Monsieur", qty=1, unit_price_q=2400, line_total_q=2400,
    )
    return order


def _saldo(sku: str) -> Decimal:
    from shopman.stockman.models import Quant

    return sum((q.quantity for q in Quant.objects.filter(sku=sku)), Decimal("0"))


def _cqmo_sai_do_montado_com_validade() -> None:
    """A Cozinha monta o croque em lote, com validade; a venda "Na hora" gasta um.

    Sem montado, a venda segue e o aviso diz o gesto que existe (O1): o lote se
    registra na Produção, porque o montado não se conta no Estoque.
    """
    from shopman.offerman.models import Product
    from shopman.stockman import stock
    from shopman.stockman.models import Batch, Quant
    from shopman.stockman.services.movements import StockMovements

    from shopman.backstage.models import OperatorAlert
    from shopman.shop.services import made_to_order

    # 1. O montado é fornada (em lote), rende peça e tem validade: a do CQMO.
    montado = Recipe.objects.filter(output_sku__icontains="MONTADO", name__icontains="Croque Monsieur").first()
    assert montado is not None, "o seed não declara o Croque Monsieur montado"
    assert montado.production_mode == ProductionMode.BATCH
    meta = montado.meta or {}
    assert meta.get("output_unit") == "un"
    assert meta.get("shelf_life_days") == Product.objects.get(sku="CQMO").shelf_life_days
    assert meta.get("requires_batch_tracking") is True

    # 2. O CQMO continua "Na hora" (Lanches gratina) e gasta UM montado.
    cqmo = Recipe.objects.get(output_sku="CQMO", is_active=True)
    assert cqmo.production_mode == ProductionMode.MADE_TO_ORDER
    linha = cqmo.items.filter(input_sku=montado.output_sku).first()
    assert linha is not None and linha.quantity == Decimal("1") and linha.unit == "un"

    # 3. O seed abre o dia com montado em lote, e o lote vence pela ficha.
    lote = Batch.objects.filter(sku=montado.output_sku).first()
    assert lote is not None and lote.expiry_date == lote.production_date + timedelta(days=meta["shelf_life_days"])
    antes = _saldo(montado.output_sku)
    assert antes > 0

    # 4. Vender um CQMO com o montado em estoque baixa um montado.
    made_to_order.consume(_venda_de_cqmo("CQMO-L64-1"))
    assert _saldo(montado.output_sku) == antes - 1
    assert not OperatorAlert.objects.filter(type="stock_sale_ingredient_short", message__contains=montado.output_sku).exists()

    # 5. Sem montado, a venda segue e o aviso diz o que fazer (O1): registrar o
    #    lote na Produção, nunca contar no Estoque o que não tem contagem.
    for quant in Quant.objects.filter(sku=montado.output_sku):
        StockMovements.adjust(quant, Decimal("0"), reason="Os montados do dia acabaram")
    made_to_order.consume(_venda_de_cqmo("CQMO-L64-2"))
    aviso = OperatorAlert.objects.get(type="stock_sale_ingredient_short", message__contains=montado.output_sku)
    assert "Registre na Produção o lote de Croque Monsieur montado." in aviso.message
    assert "Conte o" not in aviso.message
    assert "—" not in aviso.message

    # 6. O montado vencido não sai na venda: a validade vale na baixa.
    ontem = lote.production_date - timedelta(days=1)
    vencido = Batch.objects.create(
        ref="MONTADO-L64-VENCIDO", sku=montado.output_sku, production_date=ontem, expiry_date=ontem,
    )
    stock.receive(
        quantity=Decimal("3"), sku=montado.output_sku, position=Quant.objects.filter(sku=montado.output_sku).first().position,
        batch=vencido.ref, reason="Montado de ontem", kind="make",
    )
    record = made_to_order.consume(_venda_de_cqmo("CQMO-L64-3"))
    assert _saldo(montado.output_sku) == Decimal("3")
    assert montado.output_sku in {falta["sku"] for falta in record.get("shortfalls", [])}
