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

    # 8. O CQMO é preparado na hora (dono, 17/12/2026: "gratina na hora [...]
    #    ele deve estar entre os itens que são 'preparados na hora', se há
    #    pré-preparos (ou pré montagens), é um problema da produção").
    _cqmo_preparado_na_hora()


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


def _cqmo_preparado_na_hora() -> None:
    """A ficha "Na hora" do CQMO gasta os insumos crus; não há montado nem pronto.

    O pré-preparo é da Produção (o bechamel, em lote): a venda baixa um nível
    da ficha, e nenhuma peça fora do catálogo fica entre o croque e o insumo.
    """
    from shopman.buyman.models import Material
    from shopman.offerman.models import Product
    from shopman.stockman.models import Quant

    from shopman.shop.services import availability, made_to_order

    cqmo = Product.objects.get(sku="CQMO")
    ficha = Recipe.objects.get(output_sku="CQMO", is_active=True)
    assert ficha.production_mode == ProductionMode.MADE_TO_ORDER

    # 1. Sem montado: cada insumo da ficha é insumo comprado, produto do
    #    catálogo (o pão) ou pré-preparo da Produção (saída em grama).
    pre_preparos = {
        r.output_sku for r in Recipe.objects.exclude(pk=ficha.pk) if (r.meta or {}).get("output_unit") == "g"
    }
    conhecidos = set(Material.objects.values_list("sku", flat=True)) | set(Product.objects.values_list("sku", flat=True))
    insumos = {item.input_sku for item in ficha.items.all()}
    escondidos = sorted(insumos - conhecidos - pre_preparos)
    assert not escondidos, f"o CQMO gasta peça fora do catálogo e da compra: {escondidos}"
    # Nem ficha órfã: o que o seed rende é produto do catálogo ou pré-preparo.
    orfas = sorted(
        r.ref for r in Recipe.objects.all()
        if r.output_sku not in conhecidos and r.output_sku not in pre_preparos
    )
    assert not orfas, f"ficha que rende peça fora do catálogo: {orfas}"

    # 2. A vitrine não abre CQMO pronto, e a venda não depende de pronto.
    pronto = Quant.objects.filter(sku="CQMO", position__is_saleable=True, _quantity__gt=0)
    assert not pronto.exists(), list(pronto.values_list("batch", "_quantity"))
    assert availability.check("CQMO", Decimal("1"))["ok"], cqmo.availability_policy

    # 3. A venda vai à Lanches e baixa os insumos crus da ficha.
    assert _fire("SEED-CQMO", ["CQMO"], prep_only=True) == {"Lanches": ["CQMO"]}
    record = made_to_order.consume(_venda_de_cqmo("CQMO-L70-1"))
    baixados = {item["sku"] for line in record["lines"] if line["sku"] == "CQMO" and "option" not in line for item in line["items"]}
    assert baixados == insumos
