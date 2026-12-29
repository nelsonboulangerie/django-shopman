"""Fechar a venda não pode pagar por trabalho que não é da venda (DEV-2026-1959).

Medido em 28/12/2026: a comanda com um café e um pão, em dinheiro, levou 4.374 ms no
alpha e 521 idas ao banco. Cada ida custa uns 8 ms lá, e o operador só vê o troco e a
gaveta quando o servidor responde. Uma centena delas conferia, uma transação por tipo e
por etapa do pedido, avisos que não existiam; outra leva baixava o insumo do café, que a
ADR-040 manda sair pelo worker.

Trava as duas pontas: o que não é da venda não roda no fechamento, e nada se perde por
isso (o insumo sai, o aviso aberto fecha).
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from shopman.cashman import services as cash
from shopman.cashman.models import Entry, Shift, Terminal
from shopman.craftsman.models import ProductionMode, Recipe, RecipeItem
from shopman.offerman.models import Listing, ListingItem, Product
from shopman.orderman import dispatch
from shopman.orderman.models import Directive, Order, Session
from shopman.stockman import stock
from shopman.stockman.models import Move, Position, PositionKind, Quant

from shopman.backstage.models import KDSInstance, KDSTicket, OperatorAlert, POSTab
from shopman.backstage.tests.pos_test_runtime import bind_station, run_worker
from shopman.backstage.tests.test_pos_counter_handoff_integration import POS_TRANSITIONS
from shopman.shop.handlers.made_to_order import MadeToOrderConsumeHandler
from shopman.shop.models import Channel, Shop
from shopman.shop.services import kds
from shopman.shop.services import pos as pos_service
from shopman.shop.services.pos_intent import POS_SALE_INTENT_VERSION, pos_session_revision

pytestmark = pytest.mark.django_db

CLOSE_URL = "/api/v1/backstage/pos/sale/close/"
CONSUME = "stock.consume_made_to_order"

#: Sem aviso aberto, cada uma das quatro etapas (aceito, em preparo, pronto e concluído)
#: pergunta uma vez por tabela; as outras duas leituras são do pagamento e da nota.
AVISOS_NO_MAXIMO = 10


@pytest.fixture
def balcao(client):
    Shop.objects.create(name="Nelson", brand_name="Nelson")
    Channel.objects.create(
        ref="pdv", name="PDV", is_active=True,
        config={
            "confirmation": {"mode": "immediate"},
            "payment": {"method": "cash", "timing": "external"},
            "stock": {"check_on_commit": False, "allow_untracked": False},
            "lifecycle": {"transitions": POS_TRANSITIONS},
        },
    )
    listing = Listing.objects.create(ref="pdv", name="PDV", is_active=True)
    for sku, name, price in (("SP", "Espresso", 800), ("CRO", "Croissant", 1200)):
        product = Product.objects.create(
            sku=sku, name=name, base_price_q=price, is_published=True, is_sellable=True,
        )
        ListingItem.objects.create(listing=listing, product=product, price_q=price)
    recipe = Recipe.objects.create(
        ref="espresso", name="Espresso", output_sku="SP", batch_size=Decimal("1"), is_active=True,
        production_mode=ProductionMode.MADE_TO_ORDER,
    )
    RecipeItem.objects.create(recipe=recipe, input_sku="CAFE-GRAO", quantity=Decimal("7"), unit="g")
    vitrine = Position.objects.create(ref="loja", name="Loja", kind=PositionKind.PHYSICAL, is_saleable=True)
    deposito = Position.objects.create(ref="deposito", name="Depósito", kind=PositionKind.PHYSICAL, is_saleable=False)
    stock.receive(quantity=Decimal("20"), sku="CRO", position=vitrine, target_date=date.today(), reason="fornada")
    stock.receive(quantity=Decimal("1000"), sku="CAFE-GRAO", position=deposito, reason="compra")
    KDSInstance.objects.create(ref="cafes", name="Cafés", type="prep")
    POSTab.objects.create(ref="00000077", label="77")

    operator = get_user_model().objects.create_user(username="marina", password="x", is_staff=True)
    operator.user_permissions.add(
        Permission.objects.get(content_type=ContentType.objects.get_for_model(Shift), codename="operate_pos"),
    )
    client.force_login(operator)
    terminal = Terminal.default()
    bind_station(client, terminal.ref)
    cash.open_shift(operator=operator, terminal=terminal, float_q=10000)
    return client


@pytest.fixture
def fecha(balcao, django_capture_on_commit_callbacks):
    """Fecha em dinheiro a comanda que a cozinha já entregou; devolve o pedido e o SQL do fechamento."""

    def close() -> tuple[Order, list[str]]:
        session = pos_service.open_pos_tab(channel_ref="pdv", tab_ref="77", actor="pos:marina", operator_username="marina")
        key = session.session_key
        payload = {
            "items": [
                {"line_id": "L-1", "sku": "SP", "name": "Espresso", "qty": 1, "unit_price_q": 800},
                {"line_id": "L-2", "sku": "CRO", "name": "Croissant", "qty": 1, "unit_price_q": 1200},
            ],
            "fulfillment_type": "pickup", "payment_method": "cash", "payment_collection": "terminal",
            "tab_ref": "77", "tab_session_key": key,
        }
        pos_service.save_pos_tab(channel_ref="pdv", payload=dict(payload), actor="pos:marina", operator_username="marina")
        pos_service.fire_pos_tab(channel_ref="pdv", session_key=key, actor="pos:marina", operator_username="marina")
        for ticket in KDSTicket.objects.filter(session_key=key):
            kds.complete_ticket(ticket, actor="kds:cafes")
        body = {
            **payload, "intent_version": POS_SALE_INTENT_VERSION, "client_request_id": "venda-consultas-1",
            "expected_total_q": 2000, "expected_revision": pos_session_revision(Session.objects.get(session_key=key)),
        }
        with CaptureQueriesContext(connection) as ctx, django_capture_on_commit_callbacks(execute=True):
            response = balcao.post(CLOSE_URL, data=json.dumps(body), content_type="application/json")
        assert response.status_code == 200, response.content
        return Order.objects.get(ref=response.json()["order_ref"]), [q["sql"] for q in ctx.captured_queries]

    return close


def _leituras_de_aviso(sql: list[str]) -> list[str]:
    return [q for q in sql if q.startswith("SELECT") and ('FROM "backstage_operatoralert"' in q or 'FROM "shop_usernotification"' in q)]


def test_a_venda_sem_aviso_nao_confere_aviso_por_aviso(fecha):
    _order, sql = fecha()

    avisos = _leituras_de_aviso(sql)
    assert len(avisos) <= AVISOS_NO_MAXIMO, (
        f"fechar a venda leu {len(avisos)} vezes avisos que não existem (teto {AVISOS_NO_MAXIMO})"
    )


def test_o_insumo_do_cafe_sai_pelo_worker_e_nao_no_fechamento(fecha):
    order, _sql = fecha()

    assert not Move.objects.filter(metadata__source="sale").exists(), "a venda esperou a baixa do insumo do café"
    # O que é da venda está pronto na resposta: o dinheiro entrou, e o pão é de quem comprou.
    assert Entry.objects.filter(kind=Entry.Kind.SALE, order_ref=order.ref).count() == 1
    assert stock.available("CRO") == 19

    # E o insumo sai uma vez, nas passadas seguintes do worker.
    run_worker()
    assert Directive.objects.get(topic=CONSUME, dedupe_key=order.ref).status == "done"
    assert Quant.objects.get(sku="CAFE-GRAO").quantity == 993
    assert Move.objects.filter(metadata__source="sale", metadata__order_ref=order.ref).count() == 1


def test_a_transacao_lenta_nao_traz_a_baixa_do_insumo_para_dentro_da_venda(
    fecha, monkeypatch, django_capture_on_commit_callbacks,
):
    """No alpha a venda leva 4 s: quando a transação grava, a hora da directive já passou."""
    started = []
    monkeypatch.setattr(
        MadeToOrderConsumeHandler, "handle",
        _seen(MadeToOrderConsumeHandler.handle, started),
    )
    with monkeypatch.context() as slow:
        slow.setattr(dispatch, "timezone", SimpleNamespace(now=lambda: timezone.now() + timedelta(minutes=1)))
        order, _sql = fecha()
        assert started == [], "a baixa do insumo começou dentro da venda"
        # Quem a agenda é o aceite, no worker, e a transação dele também pode ser lenta.
        Directive.objects.filter(topic="order.lifecycle_phase").update(available_at=timezone.now())
        with django_capture_on_commit_callbacks(execute=True):
            call_command("process_directives", topics=["order.lifecycle_phase"], limit=1, verbosity=0)

    directive = Directive.objects.get(topic=CONSUME, dedupe_key=order.ref)
    assert started == ["signal_dispatch"], "o relógio adiantado tem de levar o despacho até a directive"
    assert (directive.status, directive.attempts) == ("queued", 0)
    assert not Move.objects.filter(metadata__source="sale").exists(), "a venda esperou a baixa do insumo do café"
    assert Entry.objects.filter(kind=Entry.Kind.SALE, order_ref=order.ref).count() == 1

    # Devolvida, ela fica com a hora em que nasceu, que só o relógio adiantado deu por vencida.
    Directive.objects.filter(pk=directive.pk).update(available_at=timezone.now())
    for _ in range(2):
        call_command("process_directives", topics=[CONSUME], limit=50, verbosity=0)
    directive.refresh_from_db()
    assert (directive.status, directive.attempts) == ("done", 1)
    assert Quant.objects.get(sku="CAFE-GRAO").quantity == 993
    assert Move.objects.filter(metadata__source="sale", metadata__order_ref=order.ref).count() == 1


def _seen(handle, started: list[str]):
    def observed(self, *, message, ctx):
        started.append(ctx["actor"])
        return handle(self, message=message, ctx=ctx)

    return observed


def test_o_aviso_aberto_do_pedido_continua_fechando_com_quem_e_quando(balcao, django_capture_on_commit_callbacks):
    order = Order.objects.create(ref="PDV-AVISO", channel_ref="pdv", status=Order.Status.READY, total_q=2000, data={})
    seu = OperatorAlert.objects.create(type="stock_hold_gap", severity="warning", message="x", order_ref=order.ref)
    alheio = OperatorAlert.objects.create(type="stock_hold_gap", severity="warning", message="x", order_ref="PDV-OUTRO")

    with django_capture_on_commit_callbacks(execute=True):
        order.transition_status(Order.Status.COMPLETED, actor="pos:marina")

    seu.refresh_from_db()
    alheio.refresh_from_db()
    assert seu.resolved_at is not None and seu.resolved_by == "order-status:pos:marina"
    assert alheio.resolved_at is None
