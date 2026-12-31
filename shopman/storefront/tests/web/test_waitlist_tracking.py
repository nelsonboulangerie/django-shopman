"""Fila de espera no acompanhamento e no board (WP-P2E F2 — superfícies).

O acompanhamento é a superfície que SEMPRE existe. A notificação pode não
chegar (janela do WhatsApp fechada, número trocado) e mesmo assim o prazo
corre — então a tela tem que dizer sozinha em que fase da fila o pedido está.
Do lado do Gestor, pedido esperando fornada não pode se parecer com pedido
travado: sem selo, alguém cutuca o que não deve.
"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from shopman.orderman.models import Order
from shopman.stockman.models import Hold, HoldStatus, Position, PositionKind, Quant
from shopman.stockman.services.holds import (
    QUALITY_GRADE_POLICY_VERSION,
    QUALITY_GRADE_POLICY_VERSION_METADATA_KEY,
)

from shopman.shop.services import waitlist
from shopman.shop.services.customer_orders import ORDER_ACCESS_SESSION_KEY

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]

SKU = "PAO-DE-FILA"
TOMORROW = timedelta(days=1)


def _fermata_order(ref: str = "T-1", qty: str = "2") -> Order:
    position, _ = Position.objects.get_or_create(
        ref="loja",
        defaults={"name": "Loja Principal", "kind": PositionKind.PHYSICAL, "is_saleable": True},
    )
    quant, _ = Quant.objects.get_or_create(
        sku=SKU, position=position, target_date=date.today() + TOMORROW, batch="",
        defaults={"metadata": {}},
    )
    quant._quantity = Decimal("10")
    quant.save(update_fields=["_quantity"])
    order = Order.objects.create(ref=ref, channel_ref="web", status="new", total_q=1000)
    hold = Hold.objects.create(
        sku=SKU, quant=quant, quantity=Decimal(qty),
        target_date=date.today() + TOMORROW, status=HoldStatus.PENDING,
        expires_at=None,
        metadata={
            "reference": f"order:{ref}",
            "planned": True,
            QUALITY_GRADE_POLICY_VERSION_METADATA_KEY: QUALITY_GRADE_POLICY_VERSION,
        },
    )
    order.data = {
        "hold_ids": [{"sku": SKU, "hold_id": hold.hold_id, "qty": float(hold.quantity)}],
    }
    order.save(update_fields=["data"])
    return order


def _materialize(order: Order) -> None:
    hold = Hold.objects.get(metadata__reference=f"order:{order.ref}")
    physical, _ = Quant.objects.get_or_create(
        sku=SKU,
        position=hold.quant.position,
        target_date=None,
        batch=f"{SKU}-MATERIALIZED",
        defaults={"metadata": {}},
    )
    physical._quantity = hold.quantity
    physical.save(update_fields=["_quantity"])
    hold.quant = physical
    hold.expires_at = timezone.now() + timedelta(minutes=30)
    hold.save(update_fields=["quant", "expires_at"])


class TestTrackingSpeaksTheQueueWithoutTheNotification:
    def test_waiting_says_it_is_waiting_and_for_which_batch(self):
        from shopman.storefront.presentation.order_tracking import build_order_tracking

        proj = build_order_tracking(_fermata_order())

        assert proj.waitlist_state == waitlist.FERMATA
        assert proj.waitlist_deadline is None, "esperar a fornada não tem relógio"
        assert "Nada foi cobrado" in proj.copy.waitlist_waiting_message

    def test_waiting_says_each_thing_once(self):
        """A frase principal e o cartão da fila não repetem um ao outro.

        Os dois ficam na mesma tela. A frase diz onde a reserva está e para
        quando é a fornada (como previsão, e sempre "fila de espera":
        COPY-WAITLIST-001); o cartão diz o aviso para confirmar e que nada foi
        cobrado. Antes os dois prometiam o aviso e os dois diziam a data.
        """
        from shopman.storefront.presentation.order_tracking import build_order_tracking

        proj = build_order_tracking(_fermata_order("T-UMA-VOZ"))

        assert proj.promise.message == "Sua reserva está na fila de espera da fornada prevista para amanhã."
        assert "Avisamos" not in proj.promise.message
        assert proj.copy.waitlist_waiting_message == (
            "Quando a fornada ficar pronta, avisamos para você confirmar. Nada foi cobrado ainda."
        )
        # A data já está na frase principal: a linha "Fornada prevista para …" do cartão não nasce.
        assert proj.waitlist_planned_for_display is None

    def test_the_card_keeps_the_batch_date_when_the_main_sentence_does_not_say_it(self):
        from shopman.storefront.presentation.order_tracking import (
            _queue_sentence_dates_the_batch,
            build_copy,
        )

        copy = build_copy("TRACKING")

        assert _queue_sentence_dates_the_batch(
            "Sua reserva está na fila de espera da fornada prevista para hoje, 15h às 15h30.", copy
        )
        assert not _queue_sentence_dates_the_batch("Sua reserva está na fila de espera da fornada.", copy)
        assert not _queue_sentence_dates_the_batch("Falta só o pagamento.", copy)

    def test_the_open_window_carries_the_deadline_to_the_screen(self):
        from shopman.storefront.presentation.order_tracking import build_order_tracking

        order = _fermata_order("T-2")
        _materialize(order)
        waitlist.open_window(SKU, qty_available=Decimal("5"))
        order.refresh_from_db()

        proj = build_order_tracking(order)

        assert proj.waitlist_state == waitlist.CONFIRMING
        assert proj.waitlist_deadline, (
            "sem o prazo na tela, o cliente só saberia pela notificação que pode não ter chegado"
        )

    def test_an_order_outside_the_queue_says_nothing_about_it(self):
        from shopman.storefront.presentation.order_tracking import build_order_tracking

        order = Order.objects.create(ref="T-3", channel_ref="web", status="new", total_q=100)

        proj = build_order_tracking(order)

        assert proj.waitlist_state == "none"


@pytest.mark.parametrize("method", ["pix", "card"])
class TestTheChargeThatWaitsForTheQueueDidNotFail:
    """Na fila, a cobrança falta de propósito: ela nasce quando o cliente confirma a vaga.

    O pedido com cartão lia "Não conseguimos preparar o pagamento. Tente gerar o
    pagamento de novo", ao lado de "Nada foi cobrado ainda", e essa frase escondia o
    chamado para confirmar. O Pix tinha a mesma falha depois de uma cobrança recusada.
    """

    @staticmethod
    def _order(method: str, *, state: str, status: str = "new", **payment) -> Order:
        order = _fermata_order(f"T-COBRA-{method}-{state}")
        order.data["payment"] = {"method": method, **payment}
        order.status = status
        order.save(update_fields=["data", "status"])
        if state != waitlist.FERMATA:
            _materialize(order)
            waitlist.open_window(SKU, qty_available=Decimal("5"))
            order.refresh_from_db()
        if state == waitlist.CONFIRMED:
            waitlist._write_state(order, state=state)
        if state == waitlist.RELEASED:
            waitlist._write_state(order, deadline=(timezone.now() - timedelta(minutes=1)).isoformat())
            assert waitlist.sweep_expired() == 1
            order.refresh_from_db()
        return order

    @staticmethod
    def _page(order: Order):
        from shopman.storefront.presentation.order_tracking import build_order_tracking

        page = build_order_tracking(order)
        assert page.waitlist_state == waitlist.state_for(order)
        return page

    def test_waiting_for_the_batch(self, method):
        page = self._page(self._order(method, state=waitlist.FERMATA))

        assert (page.promise.state, page.promise.tone) == ("store_checking", "info")
        assert page.promise.message == "Sua reserva está na fila de espera da fornada prevista para amanhã."
        assert page.promise.payment_method == method
        assert not page.promise.actions

    @pytest.mark.parametrize("error", ["", "gateway_down"])
    def test_the_call_to_confirm_is_the_main_sentence(self, method, error):
        payment = {"error": error} if error else {}
        page = self._page(self._order(method, state=waitlist.CONFIRMING, **payment))

        assert page.promise.state == "waitlist_confirming"
        assert page.promise.title == "Chegou a sua vez!"
        assert page.promise.deadline_at == page.waitlist_deadline
        assert page.promise.payment_method == method
        assert not page.promise.actions

    def test_the_slot_that_passed_is_not_charged(self, method):
        page = self._page(self._order(method, state=waitlist.RELEASED))

        assert page.promise.state == "store_checking"
        assert not page.promise.actions

    def test_after_confirming_the_charge_that_was_not_born_can_be_tried_again(self, method):
        """Confirmada a vaga, a cobrança tem de existir: aí, sim, a falha é falha, e se refaz."""
        page = self._page(self._order(method, state=waitlist.CONFIRMED, error="gateway_down"))

        assert page.promise.state == "payment_retry"
        assert "retry_payment" in [action.ref for action in page.promise.actions]

    def test_after_confirming_the_charge_shows_how_to_pay(self, method):
        born = {"copy_paste": "000201"} if method == "pix" else {"checkout_url": "https://pay.example/x"}
        page = self._page(self._order(method, state=waitlist.CONFIRMED, intent_ref="PI-1", **born))

        assert page.promise.state == {"pix": "payment_pix_ready", "card": "payment_card_ready"}[method]

    def test_accepted_with_a_failed_charge_still_waits_for_the_batch(self, method):
        from shopman.storefront.presentation.order_tracking import build_order_tracking

        # Com o pedido aceito, a cobrança em aberto cala o cartão da fila (``_waitlist_info``).
        page = build_order_tracking(
            self._order(method, state=waitlist.FERMATA, status="accepted", error="gateway_down")
        )

        assert page.promise.state == "received"
        assert "fila de espera" in page.promise.message
        assert not page.promise.actions


class TestConfirmEndpoint:
    def _url(self, ref: str) -> str:
        return f"/api/v1/orders/{ref}/waitlist-confirm/"

    def test_confirming_an_open_window_locks_the_slot(self, client):
        order = _fermata_order("T-4")
        _materialize(order)
        waitlist.open_window(SKU, qty_available=Decimal("5"))
        # A sessão do cliente que fez o pedido: o acesso é o de verdade, sem trocar a regra.
        session = client.session
        session[ORDER_ACCESS_SESSION_KEY] = ["T-4"]
        session.save()

        resp = client.post(self._url("T-4"))

        assert resp.status_code == 200, resp.content[:300]
        order.refresh_from_db()
        assert waitlist.state_for(order) == waitlist.CONFIRMED

    def test_confirming_without_a_window_is_refused_not_pretended(self, client):
        _fermata_order("T-5")

        resp = client.post(self._url("T-5"))

        assert resp.status_code in (404, 409), (
            "sem janela aberta a confirmação não pode fingir que deu certo"
        )


class TestTheBoardTellsWaitingApartFromStuck:
    def test_the_card_carries_the_queue_badge(self):
        from shopman.backstage.projections.order_queue import build_order_card

        card = build_order_card(_fermata_order("T-6"))

        assert card.waitlist_state == waitlist.FERMATA
        assert card.waitlist_label == "Na fila de espera"

    def test_the_open_window_shows_the_customers_clock_to_the_operator(self):
        from shopman.backstage.projections.order_queue import build_order_card

        order = _fermata_order("T-7")
        _materialize(order)
        waitlist.open_window(SKU, qty_available=Decimal("5"))
        order.refresh_from_db()

        card = build_order_card(order)

        assert card.waitlist_state == waitlist.CONFIRMING
        assert card.waitlist_label == "Aguardando o cliente confirmar"

    def test_an_ordinary_order_carries_no_badge(self):
        from shopman.backstage.projections.order_queue import build_order_card

        order = Order.objects.create(ref="T-8", channel_ref="web", status="new", total_q=100)

        card = build_order_card(order)

        assert card.waitlist_state == ""
        assert card.waitlist_label == ""


def test_the_confirmation_window_is_swept_by_the_maintenance_worker():
    """A varredura tem que estar NO ciclo — comando fora do worker não roda."""
    from shopman.shop.management.commands.maintenance_worker import MAINTENANCE_COMMANDS

    assert "sweep_waitlist_windows" in MAINTENANCE_COMMANDS


def test_release_notifications_are_active_channel_templates():
    """Fila avisa por canal ATIVO: aviso que só aparece se o cliente abrir a tela
    não é aviso — o prazo corre de qualquer jeito."""
    from shopman.shop.services.notification import _ACTIVE_NOTIFICATION_TEMPLATES

    assert "waitlist_available" in _ACTIVE_NOTIFICATION_TEMPLATES
    assert "waitlist_released" in _ACTIVE_NOTIFICATION_TEMPLATES
