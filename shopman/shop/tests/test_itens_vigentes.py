"""A encomenda editada passa por cada leitor, e cada um devolve os itens novos (DEV-2026-1756, #5979)."""

from __future__ import annotations

import json
from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient
from shopman.guestman.models import Customer
from shopman.offerman.models import Collection, CollectionItem, Product
from shopman.orderman.models import Directive, Order, OrderItem

from shopman.backstage.projections import (
    bi_delivery_timing,
    notification_receipts,
    order_history,
    order_promise_resolution,
    order_queue,
)
from shopman.backstage.projections.bi_delivery_cost import fees_for
from shopman.shop import dynamic_collections, lifecycle
from shopman.shop.adapters import baskets
from shopman.shop.models import KitchenNoteTag
from shopman.shop.omotenashi import context as omotenashi_context
from shopman.shop.policies import preorder_kitchen_policy
from shopman.shop.services import (
    customer_notice,
    customer_orders,
    fomo,
    fulfillment_window,
    notification,
    order_composition,
    order_edit,
    reschedule,
)
from shopman.shop.tests.test_order_edit import (  # noqa: F401
    BAGUETE,
    CROISSANT,
    _encomenda,
    _noop_sku_validator,
    _plan,
    casa,
    vitrine,
)
from shopman.storefront.cart import CartService
from shopman.storefront.concierge import cancellation, tools
from shopman.storefront.concierge.effect_site import ConciergeEffectSite
from shopman.storefront.services import account_export, orders

pytestmark = pytest.mark.django_db


def _linha(sku: str, qty=1, total_q=900, line_id="") -> dict:
    return {"line_id": line_id or sku, "sku": sku, "name": sku.title(), "qty": qty, "unit_price_q": total_q,
            "line_total_q": total_q * qty, "meta": {}}


@pytest.fixture
def trocada(casa):  # noqa: F811
    """Nasceu com 2 baguetes e 1 croissant; a edição tirou as baguetes, somou 2 croissants e pôs 1 brioche e a entrega de R$ 9."""
    order = Order.objects.create(
        ref="ENC-TROCADA", channel_ref="web", status=Order.Status.ACCEPTED, total_q=3300,
        snapshot={"items": [_linha(BAGUETE, 2, 1200), _linha(CROISSANT)]},
        data={"customer_ref": "CLI-1", "customer": {"name": "Ana", "phone": "+5543999990001"},
              "delivery_date": (timezone.localdate() + timedelta(days=3)).isoformat(), "delivery_time_slot": "slot-09"})
    OrderItem.objects.create(order=order, line_id=BAGUETE, sku=BAGUETE, name="Baguete", qty=2, unit_price_q=1200, line_total_q=2400)
    OrderItem.objects.create(order=order, line_id=CROISSANT, sku=CROISSANT, name="Croissant", qty=1, unit_price_q=900, line_total_q=900)
    itens = [_linha(CROISSANT, 3), _linha("BRIOCHE"), _linha("__DELIVERY_FEE__")]
    order.data = {**order.data, order_composition.KEY: order_composition.record(
        order, items=itens, total_q=4500, source="pos_edit", event_id="e:1")}
    order.save(update_fields=["data"])
    return order


def test_o_lembrete_da_vespera_e_o_contexto_do_aviso_levam_os_itens_novos(trocada):
    lembrete = reschedule.schedule_preorder_reminder(trocada).payload["context"]["items_summary"]
    assert "3x Croissant" in lembrete and "Baguete" not in lembrete
    contexto = notification._build_context(trocada, {"order_ref": trocada.ref}, "order_ready")
    assert [item["sku"] for item in contexto["items"]][:2] == [CROISSANT, "BRIOCHE"]


def test_faltou_um_item_oferece_o_que_entrou_e_nao_o_que_saiu(trocada):
    assert {line.line_id for line in customer_notice.missing_lines(trocada)} >= {CROISSANT, "BRIOCHE"}
    assert BAGUETE not in {line.line_id for line in customer_notice.missing_lines(trocada)}


def test_a_revisao_do_aviso_muda_com_os_itens(trocada):
    antes = customer_notice.notice_revision(trocada)
    trocada.data[order_composition.KEY]["items"][0]["qty"] = 1
    assert customer_notice.notice_revision(trocada) != antes


def test_a_hora_de_ir_a_cozinha_sai_do_preparo_dos_itens_novos(trocada, monkeypatch):
    perguntados = []
    politica = SimpleNamespace(prep_minutes_for=lambda skus: perguntados.append(set(skus)) or 10, lead_minutes=5)
    monkeypatch.setattr(preorder_kitchen_policy, "resolve_preorder_kitchen_policy", lambda: politica)
    monkeypatch.setattr(fulfillment_window, "promised_at", lambda order: timezone.now() + timedelta(days=3))
    lifecycle.kitchen_release_at(trocada, timezone.localdate() + timedelta(days=3))
    assert perguntados and CROISSANT in perguntados[0] and BAGUETE not in perguntados[0]


def test_editar_so_os_itens_move_o_despertador_e_refaz_o_lembrete(vitrine, monkeypatch):  # noqa: F811
    _plan(BAGUETE, 3, 10, vitrine)
    order = _encomenda("ENC-ACORDA", qty=2)
    lifecycle._schedule_preorder_activation(order)
    reschedule.schedule_preorder_reminder(order)
    nova_hora = timezone.now() + timedelta(days=2)
    monkeypatch.setattr(lifecycle, "preorder_activation_at", lambda order: (nova_hora, timezone.localdate() + timedelta(days=3)))

    order_edit.edit(order, lines=[{"line_id": "L1", "sku": BAGUETE, "qty": 5}], actor="pos:marina")

    assert Directive.objects.get(topic="preorder.activate").available_at == nova_hora
    lembrete = Directive.objects.get(status="queued", payload__template="preorder_reminder")
    assert "5x" in lembrete.payload["context"]["items_summary"]
    antigo = Directive.objects.get(status="done", payload__template="preorder_reminder")
    assert notification_receipts._skip_reason(antigo.payload["notification_delivery"]["reason"]) == "Os itens mudaram antes do envio."


def test_a_categoria_favorita_sai_dos_itens_novos(trocada):
    for ref, sku in (("paes", BAGUETE), ("folhados", CROISSANT)):
        CollectionItem.objects.create(
            collection=Collection.objects.create(ref=ref, name=ref.title()), product=Product.objects.get(sku=sku), is_primary=True)
    cliente = SimpleNamespace(uuid="c-1")
    Order.objects.filter(pk=trocada.pk).update(handle_type="customer", handle_ref=cliente.uuid)
    assert omotenashi_context._history_signals(cliente) == (0, "folhados")


def test_o_frete_do_bi_e_o_da_edicao(trocada):
    assert fees_for([trocada.ref]) == {trocada.ref: 900}


def test_pedir_de_novo_repete_o_que_ficou(trocada, monkeypatch):
    # Com a sacola cheia, a API devolve o que será repetido para a pessoa escolher.
    monkeypatch.setattr(orders, "get_accessible_order_with_mode", lambda request, ref: (trocada, orders.ACCESS_FULL))
    monkeypatch.setattr(CartService, "has_items", lambda request: True)
    resposta = APIClient().post(reverse("api-order-reorder", args=[trocada.ref]), {}, format="json")
    assert resposta.status_code == 409, resposta.content
    assert [item["sku"] for item in resposta.json()["items"]][:2] == [CROISSANT, "BRIOCHE"]
    assert [row["sku"] for row in customer_orders._reorder_display_items(trocada)][:2] == [CROISSANT, "BRIOCHE"]


def test_vendas_de_hoje_destaques_e_afinidade_contam_os_itens_novos(trocada):
    Product.objects.create(sku="BRIOCHE", name="Brioche", base_price_q=900, is_published=True, is_sellable=True)
    assert (fomo.sold_today(CROISSANT), fomo.sold_today(BAGUETE)) == (3, 0)
    mais_vendidos = dynamic_collections.FeaturedResolver()._top_selling_skus(10)
    assert CROISSANT in mais_vendidos and BAGUETE not in mais_vendidos
    cestas = list(baskets.native_orders(since=timezone.now() - timedelta(hours=1)))
    assert [cesta.skus >= {CROISSANT, "BRIOCHE"} and BAGUETE not in cesta.skus for cesta in cestas] == [True]


def test_o_atalho_da_nota_da_cozinha_sai_dos_itens_novos(trocada):
    for label, sku in (("Bem assado", BAGUETE), ("Morno", CROISSANT)):
        KitchenNoteTag.objects.create(label=label).products.add(Product.objects.get(sku=sku))
    assert order_queue._kitchen_note_tags(trocada) == ("Morno",)


def test_o_historico_acha_o_pedido_pelo_produto_que_ficou(trocada):
    Order.objects.filter(pk=trocada.pk).update(status="completed", completed_at=timezone.now())
    hoje = timezone.localdate()
    achados = {sku: order_history._base_queryset(order_history.HistoryFilters(hoje, hoje, sku=sku)).filter(pk=trocada.pk).exists()
               for sku in (BAGUETE, CROISSANT, "BRIOCHE")}
    assert achados == {BAGUETE: False, CROISSANT: True, "BRIOCHE": True}


def test_o_tempo_de_preparo_do_bi_e_dos_itens_novos(trocada):
    pronto = timezone.now() - timedelta(hours=1)
    Order.objects.filter(pk=trocada.pk).update(status="ready", preparing_at=pronto - timedelta(minutes=20), ready_at=pronto)
    skus = {row.key for row in bi_delivery_timing.build_bi_delivery_timing().prep_by_sku}
    assert {CROISSANT, "BRIOCHE"} <= skus and BAGUETE not in skus


def test_o_aviso_da_promessa_em_risco_marca_a_linha_que_existe(trocada):
    risco = (SimpleNamespace(sku="BRIOCHE", cause="stock"),)
    aviso = order_promise_resolution._notice(SimpleNamespace(order=trocada, risky=risco, permission_reason=""))
    assert aviso.line_ids == ("BRIOCHE",)


def test_a_concierge_resume_e_repete_os_itens_novos(trocada, monkeypatch):
    resumo = cancellation._items_summary(trocada)
    assert "3 × Croissant" in resumo and "Baguete" not in resumo
    monkeypatch.setattr(tools, "repeat_order", lambda ctx: {"ok": True, "code": "repeated", "order_ref": trocada.ref})
    monkeypatch.setattr(tools, "_open_session", lambda ctx: SimpleNamespace(session_key="s", items=[{"sku": CROISSANT}, {"sku": "__DELIVERY_FEE__"}]))
    feito = ConciergeEffectSite._repeat_order(SimpleNamespace(tool_context=None), SimpleNamespace(targets=["s"]))
    assert feito.domain_refs["skipped"] == "BRIOCHE"


def test_a_copia_dos_dados_do_cliente_leva_o_pedido_como_nasceu_e_como_ficou(trocada):
    cliente = Customer.objects.create(ref="CLI-1", first_name="Ana", phone="+5543999990001")
    with account_export.build_account_export(cliente) as artifact:
        pedido, = json.load(artifact)["orders"]
    assert [item["sku"] for item in pedido["snapshot_items"]] == [BAGUETE, CROISSANT]
    assert [item["sku"] for item in pedido.get("current_items", [])] == [CROISSANT, "BRIOCHE", "__DELIVERY_FEE__"]
    assert (pedido["total_q"], pedido.get("current_total_q")) == (3300, 4500)
