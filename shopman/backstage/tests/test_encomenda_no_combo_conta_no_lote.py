"""A encomenda dentro de um combo conta ao abrir, fechar e reduzir o lote (DEV-2026-1955)."""

# A fixture ``ficha`` vem do teste irmão e entra como parâmetro de cada teste.
# ruff: noqa: F811

from decimal import Decimal as D

import pytest
from shopman.craftsman.models import WorkOrder
from shopman.offerman.models import Product, ProductComponent
from shopman.orderman.models import Order, OrderItem

from shopman.backstage.services import production
from shopman.backstage.tests.test_iniciar_lote_leva_a_reserva import (  # noqa: F401 (fixtures)
    SKU,
    _fechar,
    _hoje,
    _iniciar,
    _planejar,
    ficha,
)
from shopman.shop.handlers import production_order_sync as sync
from shopman.shop.services import order_composition

pytestmark = pytest.mark.django_db
COMBO = "COMBO-CAFE"


@pytest.fixture
def combo(ficha):
    """O combo leva duas baguetes e um café, que a produção não faz."""
    produto = Product.objects.create(sku=COMBO, name="Combo do café", unit="un", base_price_q=3000)
    cafe = Product.objects.create(sku="CAFE", name="Café", unit="un", base_price_q=800)
    ProductComponent.objects.create(parent=produto, component=Product.objects.get(sku=SKU), qty=D("2"))
    ProductComponent.objects.create(parent=produto, component=cafe, qty=D("1"))
    return ficha


def _pedido(ref, **linhas):
    order = Order.objects.create(
        ref=ref, channel_ref="web", status="accepted", total_q=0, data={"delivery_date": _hoje().isoformat()}
    )
    for n, (sku, qty) in enumerate(linhas.items(), start=1):
        OrderItem.objects.create(
            order=order, line_id=f"L{n}", sku=sku.replace("_", "-"), name=sku, qty=qty, unit_price_q=0, line_total_q=0
        )
    return order


def _recusa(gesto, *args) -> production.ProductionOrderShortError:
    try:
        gesto(*args)
    except production.ProductionOrderShortError as recusa:
        return recusa
    raise AssertionError("o lote passou sem perguntar quem fica sem")


def test_abrir_com_menos_do_que_os_combos_pedem_pergunta_quem_fica_sem(combo):
    lote = _planejar(combo, 10, _hoje())
    pedido = _pedido("COMBO-1", COMBO_CAFE=5)

    recusa = _recusa(_iniciar, lote, 4)

    assert (recusa.required, recusa.requested) == (D("10"), D("4"))
    assert recusa.orders == ((pedido.ref, D("10")),)
    lote.refresh_from_db()
    assert lote.status == WorkOrder.Status.PLANNED, "sem a confirmação, nada abre"


def test_fechar_soma_o_pao_avulso_e_o_do_combo(combo):
    lote = _planejar(combo, 10, _hoje())
    _iniciar(lote, 10)
    pedido = _pedido("COMBO-2", COMBO_CAFE=3, BAGUETE=1)

    recusa = _recusa(_fechar, lote, 6)

    assert recusa.required == D("7"), "3 combos com 2 baguetes, mais 1 avulsa"
    assert recusa.orders == ((pedido.ref, D("7")),)
    assert recusa.order_lines == ((pedido.ref, "L1", "6"), (pedido.ref, "L2", "1"))


def test_reduzir_o_plano_ve_a_encomenda_do_combo(combo):
    lote = _planejar(combo, 10, _hoje())
    _pedido("COMBO-3", COMBO_CAFE=5)

    recusa = production._check_linked_order_coverage(
        recipe_id=combo.pk, quantity="4", target_date_value=_hoje().isoformat(), position_ref="producao", operator_ref="",
        work_order_id=lote.pk,
    )

    assert recusa is not None and recusa.required == D("10")


def test_o_pedido_do_combo_se_liga_ao_lote_e_se_solta_quando_o_combo_sai(combo, django_capture_on_commit_callbacks):
    lote = _planejar(combo, 10, _hoje())
    pedido = _pedido("COMBO-4", COMBO_CAFE=1)

    sync.link_order_to_work_orders(order=pedido)
    pedido.refresh_from_db()
    lote.refresh_from_db()
    assert pedido.data.get("awaiting_wo_refs") == [lote.ref]
    assert sync.order_requirement_for_work_order(lote) == D("2")

    cafe = {"line_id": "L1", "sku": "CAFE", "name": "Café", "qty": 1, "unit_price_q": 800, "line_total_q": 800}
    pedido.data = {
        **pedido.data,
        "adjustment": order_composition.record(pedido, items=[cafe], total_q=800, source="teste", event_id="1"),
    }
    pedido.save(update_fields=["data"])
    with django_capture_on_commit_callbacks(execute=True):
        sync.queue_order_items_resync(order=pedido, previous_skus=[COMBO])
    pedido.refresh_from_db()
    lote.refresh_from_db()
    assert "awaiting_wo_refs" not in pedido.data
    assert not lote.meta.get("committed_order_refs")
