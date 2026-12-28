"""O pedido novo toca também com o Gestor noutra tela (DEV-2026-1760).

O som morava só no painel. No detalhe de um pedido, em Entregas, no Histórico ou no
Catálogo, o pedido novo chegava mudo, com o prazo do aceite correndo. A leitura leve
dessas telas passa a dizer QUAIS pedidos novos pedem alguém, na régua do painel.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from shopman.orderman.models import Directive, Order, OrderItem
from shopman.payman.models import PaymentIntent

from shopman.backstage.projections.order_queue import build_two_zone_queue
from shopman.shop.directives import IFOOD_STATUS_CALLBACK
from shopman.shop.models import Channel
from shopman.shop.services import ifood_accept_sync

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web", "ifood")]


def _order(ref, status="new", channel="web", external_ref="", **data):
    order = Order.objects.create(
        ref=ref, channel_ref=channel, external_ref=external_ref, session_key=f"s-{ref}", status=status, total_q=1500,
        data={"customer": {"name": "Ana"}, "fulfillment_type": "pickup", "payment": {"method": "cash"},
              "availability_decision": {"approved": True, "decisions": []}, **data},
    )
    OrderItem.objects.create(order=order, line_id="1", sku="PAO", name="Pão", qty=1, unit_price_q=1500, line_total_q=1500)
    return order


@pytest.fixture
def counts(client):
    Channel.objects.filter(ref="web").update(config={
        "confirmation": {"mode": "manual"},
        "payment": {"method": ["pix", "card", "cash"], "timing": "at_commit", "timeout_minutes": 10},
    })
    client.force_login(get_user_model().objects.create_superuser("marina", password="x"))
    return lambda: client.get("/api/v1/backstage/orders/rail-counts/").json()


def test_a_leitura_fora_do_painel_diz_quais_novos_pedem_alguem(counts):
    _order("WEB-1")
    _order("WEB-2")
    _order("WEB-3", "preparing")
    _order("WEB-PIX", payment={"method": "pix", "amount_q": 1500, "intent_ref": "INT-1"})
    PaymentIntent.objects.create(
        ref="INT-1", order_ref="WEB-PIX", method="pix", amount_q=1500, status="pending",
        expires_at=timezone.now() + timedelta(minutes=10),
    )

    read = counts()

    on_board = [card.ref for card in build_two_zone_queue().intake if card.attention]
    assert read.get("new_attention") == on_board
    assert on_board == ["WEB-1", "WEB-2"]  # o que só espera o Pix cair não toca
    assert read.get("service_day") == timezone.localdate().isoformat()
    assert (read["intake"], read["exit"]) == (3, 0)


def test_a_leitura_segue_leve_com_muitos_pedidos_novos(counts):
    """Ela responde a cada aviso do canal de pedidos: o custo não cresce com a fila."""
    def cost():
        with CaptureQueriesContext(connection) as queries:
            counts()
        return len(queries)

    _order("WEB-0")
    counts()
    one = cost()
    for index in range(1, 10):
        _order(f"WEB-{index}")

    assert cost() == one


def test_o_pedido_aceito_deixa_de_pedir_alguem(counts):
    order = _order("WEB-1")
    assert counts().get("new_attention") == ["WEB-1"]

    Order.objects.filter(pk=order.pk).update(status="accepted")

    assert counts().get("new_attention") == []


def _ifood(ref, status="preparing", **ifood):
    now = timezone.now()
    return _order(
        ref, status, channel="ifood", external_ref=f"remote-{ref}",
        payment={"method": "external", "gateway": "ifood", "status": "paid"},
        ifood={"delivered_by": "IFOOD", "confirm_by": (now + timedelta(minutes=5)).isoformat(), **ifood},
    )


def _negotiation(state="open"):
    now = timezone.now()
    return {"handshake_pending": True, "handshakes": {"d-1": {
        "state": state, "settlements": {}, "received_at": (now - timedelta(minutes=2)).isoformat(),
        "raw": {
            "id": "d-1", "action": "CANCELLATION", "handshakeType": "AFTER_DELIVERY",
            "expiresAt": (now + timedelta(minutes=8)).isoformat(), "timeoutAction": "ACCEPT_CANCELLATION",
            "acceptCancellationReasons": ["CUSTOMER_SATISFACTION"],
        },
    }}}


def _accept_failed(order):
    Directive.objects.create(
        topic=IFOOD_STATUS_CALLBACK, dedupe_key=ifood_accept_sync.dedupe_key(order.ref),
        payload={"order_ref": order.ref, "ifood_order_id": order.external_ref, "status": "accepted"},
        status="failed", attempts=5, last_error="iFood 503", error_code="terminal",
    )


def test_o_pedido_aceito_que_volta_a_pedir_alguem_tambem_toca_fora_do_painel(counts):
    """A negociação (até do pedido concluído), o aceite que não chegou ao iFood e a reserva
    perdida nascem com o Gestor em qualquer tela. O que é só etapa segue por conta do painel."""
    _ifood("IFD-NEG", "completed", **_negotiation())
    _ifood("IFD-RESPONDIDA", "completed", **_negotiation("queued"))
    _accept_failed(_ifood("IFD-SEM-ACEITE"))
    _order("WEB-RISCO", "accepted", is_preorder=True,
           delivery_date=(timezone.localdate() + timedelta(days=1)).isoformat(),
           hold_ids=[{"sku": "PAO", "hold_id": "hold:999999", "qty": 1.0}])
    _order("WEB-ETAPA", "accepted")

    read = counts()

    asked = {row["ref"]: row["attention"] for row in read.get("other_attention") or []}
    assert asked == {"IFD-NEG": "negotiation", "IFD-SEM-ACEITE": "ifood_accept", "WEB-RISCO": "promise"}
    queue = build_two_zone_queue(user=get_user_model().objects.get(username="marina"))
    on_board = {card.ref: card.attention_since_iso for card in (
        *queue.prep, *queue.preorders, *queue.ifood_negotiation_orders,
    )}
    assert {row["ref"]: row["attention_since_iso"] for row in read["other_attention"]} == {
        ref: on_board[ref] for ref in asked
    }
    assert read["new_attention"] == []


def test_a_leitura_segue_leve_com_o_painel_cheio(counts):
    """O pedido aceito que não pede ninguém não monta cartão, e não custa consulta."""
    def cost():
        with CaptureQueriesContext(connection) as queries:
            counts()
        return len(queries)

    _ifood("IFD-0", **_negotiation())
    counts()
    one = cost()
    for index in range(1, 6):
        _order(f"WEB-{index}", "preparing")
        _ifood(f"IFD-{index}")

    assert cost() == one
