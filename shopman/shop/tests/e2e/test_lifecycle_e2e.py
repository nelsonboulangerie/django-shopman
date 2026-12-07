"""
WP-H2-4 — E2E lifecycle tests: session → commit → flow → handlers → directives.

9 scenarios covering the full orchestration stack with a real DB (no ORM mocks).
External services (payment gateway, notifications, stock holds) are patched at
the service boundary so tests are deterministic without network access.

Scenarios:
  E2E-1  checkout local, pagamento balcão, confirmação imediata
  E2E-2  checkout web, PIX feliz (webhook chega) → on_paid → preparing
  E2E-3  checkout web, PIX — cancelamento antes do webhook
  E2E-4  checkout web, PIX — webhook chega DEPOIS do cancelamento
  E2E-5  checkout marketplace, disponibilidade insuficiente em on_commit
  E2E-6  commit duplicado com mesma idempotency_key (idempotência)
  E2E-7  dois commits concorrentes na mesma sessão (race condition)
  E2E-8  notificação falhando — directive entra em retry
  E2E-9  hold parcial — um componente de bundle indisponível (stock.hold falha)
"""

from __future__ import annotations

import threading
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import TestCase, TransactionTestCase
from shopman.orderman.ids import generate_idempotency_key, generate_session_key
from shopman.orderman.models import Directive, Order, Session
from shopman.orderman.services import CommitService
from shopman.orderman.tests.commit_support import seal_for

from shopman.shop.models import Channel
from shopman.shop.tests._payment import with_payment

# ── Service patch targets ─────────────────────────────────────────────

_PATCHES = [
    "shopman.shop.services.notification.send",
    "shopman.shop.services.stock.hold",
    "shopman.shop.services.stock.fulfill",
    "shopman.shop.services.stock.release",
    "shopman.shop.services.stock.revert",
    "shopman.shop.services.payment.initiate",
    "shopman.shop.services.payment.refund",
    "shopman.shop.services.payment.capture",
    "shopman.shop.services.customer.ensure",
    "shopman.shop.services.loyalty.redeem",
    "shopman.shop.services.loyalty.earn",
    "shopman.shop.services.fiscal.emit",
    "shopman.shop.services.fiscal.cancel",
    "shopman.shop.services.kds.dispatch",
    "shopman.shop.services.kds.cancel_tickets",
    "shopman.shop.services.availability.decide",
    "shopman.shop.services.fulfillment.create",
]


_DEFAULT_RETURN: dict[str, object] = {
    "shopman.shop.services.availability.decide": {
        "approved": True,
        "sku": "PAO-FRANCES",
        "requested_qty": Decimal("2"),
        "available_qty": None,
        "orderable_ceiling": None,
        "is_tracked": False,
        "reason_code": None,
        "is_paused": False,
        "is_planned": False,
        "target_date": None,
        "failed_sku": None,
        "source": "stock.promise_decision",
    },
}


def _start_patches(extra=None):
    """Start all standard service patches. Returns list of started patchers."""
    mocks = {}
    patchers = []
    targets = _PATCHES + (extra or [])
    for target in targets:
        ret = _DEFAULT_RETURN.get(target, None)
        p = patch(target, return_value=ret)
        try:
            m = p.start()
            patchers.append(p)
            mocks[target.rsplit(".", 1)[-1]] = m
        except AttributeError:
            pass
    return patchers, mocks


def _stop_patches(patchers):
    for p in patchers:
        try:
            p.stop()
        except RuntimeError:
            pass


_LOCAL_CONFIG = {
    "confirmation": {"mode": "immediate"},
    "payment": {"method": "cash", "timing": "external"},
    "stock": {"check_on_commit": True},
}

_REMOTE_CONFIG = {
    "confirmation": {"mode": "auto_confirm", "timeout_minutes": 5, "stale_new_alert_minutes": 10},
    "payment": {"method": "pix", "timing": "post_commit", "timeout_minutes": 10},
}

_MARKETPLACE_CONFIG = {
    "confirmation": {"mode": "manual"},
    "payment": {"method": "external", "timing": "external"},
    "stock": {"check_on_commit": True},
}


def _make_channel(ref="test", config=None, **kwargs):
    channel = Channel.objects.create(
        ref=ref,
        name=ref.title(),
        config=config or {},
        **kwargs,
    )
    return channel


def _make_session(channel, key=None):
    key = key or generate_session_key()
    return Session.objects.create(
        session_key=key,
        channel_ref=channel.ref,
        state="open",
        items=[{"sku": "PAO-FRANCES", "qty": 2, "unit_price_q": 80, "line_id": "L1"}],
        data=with_payment(channel),
    )


def _commit(session, channel):
    return CommitService.commit(
        session_key=session.session_key,
        channel_ref=channel.ref,
        idempotency_key=generate_idempotency_key(),
        seal=seal_for(session.session_key, channel.ref),
        channel_config={},
    )


# ─────────────────────────────────────────────────────────────────────
# E2E-1: local checkout, balcão payment, immediate confirmation
# ─────────────────────────────────────────────────────────────────────

class TestE2E1LocalCheckout(TransactionTestCase):
    """Local channel: commit → auto-confirm → stock.fulfill."""

    def setUp(self):
        self.channel = _make_channel(ref="pdv", config=_LOCAL_CONFIG)
        self.patchers, self.mocks = _start_patches()

    def tearDown(self):
        _stop_patches(self.patchers)

    def test_local_checkout_immediate_confirmation(self):
        session = _make_session(self.channel)
        result = _commit(session, self.channel)

        order = Order.objects.get(ref=result.order_ref)

        # on_commit → auto_confirm → on_accepted → stock.fulfill
        self.assertEqual(order.status, Order.Status.ACCEPTED)
        # stock.fulfill called once in on_accepted
        self.mocks["fulfill"].assert_called_once()
        # O marcador durável tem que sobreviver à confirmação immediate: o
        # transition_status ressincroniza a instância do banco e o sealed check
        # não pode rejeitar o save do _mark_phase_complete (o sweeper depende
        # do marcador para não re-despachar este pedido).
        self.assertEqual((order.data or {}).get("lifecycle", {}).get("on_commit"), "done")


# ─────────────────────────────────────────────────────────────────────
# E2E-2: web PIX happy path — webhook → on_paid → paid
# ─────────────────────────────────────────────────────────────────────

class TestE2E2WebPixHappyPath(TransactionTestCase):
    """Remote channel: commit → operator confirms availability → payment → preparing."""

    def setUp(self):
        self.channel = _make_channel(ref="web", config=_REMOTE_CONFIG)
        self.patchers, self.mocks = _start_patches()

    def tearDown(self):
        _stop_patches(self.patchers)

    def test_web_pix_happy_path(self):
        from shopman.shop.lifecycle import dispatch

        session = _make_session(self.channel)
        result = _commit(session, self.channel)
        order = Order.objects.get(ref=result.order_ref)

        # Commit keeps the order awaiting the establishment's availability
        # confirmation. Payment must not be generated before that decision.
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.NEW)
        self.mocks["initiate"].assert_not_called()
        self.mocks["send"].assert_any_call(order, "order_received")
        self.assertTrue(
            Directive.objects.filter(topic="confirmation.timeout", payload__order_ref=order.ref).exists()
        )
        # on_commit completo grava o marcador durável — o sweeper NÃO re-despacha
        # este pedido (ele está só aguardando confirmação, não órfão).
        self.assertEqual((order.data or {}).get("lifecycle", {}).get("on_commit"), "done")

        # Operator confirms availability; only then the PIX payment is started
        # and the customer receives the active payment request.
        from shopman.shop.services.operator_orders import confirm_order

        confirm_order(order, actor="operator")
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.ACCEPTED)
        self.mocks["initiate"].assert_called_once_with(order)
        self.mocks["send"].assert_any_call(order, "payment_requested")
        self.mocks["dispatch"].assert_not_called()

        # The gateway boundary is patched, so persist the intent metadata that
        # payment.initiate would have written in the real flow.
        order.data["payment"] = {"method": "pix", "intent_ref": "PAY-E2E2"}
        order.save(update_fields=["data", "updated_at"])

        # Simulate PIX webhook after the customer pays. Physical work starts
        # only now, after both availability and payment are true.
        self.mocks["dispatch"].return_value = [MagicMock()]
        dispatch(order, "on_paid")
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PREPARING)
        self.assertIsNotNone(order.preparing_at)
        self.mocks["fulfill"].assert_called_once_with(order)


# ─────────────────────────────────────────────────────────────────────
# E2E-3: web PIX — cancellation before webhook
# ─────────────────────────────────────────────────────────────────────

class TestE2E3WebPixCancelledBeforeWebhook(TransactionTestCase):
    """Operator cancels order before PIX webhook arrives."""

    def setUp(self):
        self.channel = _make_channel(ref="web-cancel", config=_REMOTE_CONFIG)
        self.patchers, self.mocks = _start_patches()

    def tearDown(self):
        _stop_patches(self.patchers)

    def test_cancel_before_pix_webhook(self):
        session = _make_session(self.channel)
        result = _commit(session, self.channel)
        order = Order.objects.get(ref=result.order_ref)

        # Remote orders can be cancelled while still awaiting payment/acceptance.
        order.refresh_from_db()
        order.transition_status(Order.Status.CANCELLED, actor="operator")
        order.refresh_from_db()

        self.assertEqual(order.status, Order.Status.CANCELLED)
        # on_cancelled → stock.release + payment.refund
        self.mocks["release"].assert_called()
        self.mocks["refund"].assert_called()


# ─────────────────────────────────────────────────────────────────────
# E2E-4: web PIX — webhook arrives AFTER cancellation
# ─────────────────────────────────────────────────────────────────────

class TestE2E4WebPixWebhookAfterCancellation(TestCase):
    """PIX webhook arrives after operator already cancelled the order.

    dispatch on_paid checks for CANCELLED status and refunds instead of
    fulfilling. This test confirms that protection holds.
    """

    def setUp(self):
        self.channel = _make_channel(ref="web-late", config=_REMOTE_CONFIG)
        self.patchers, self.mocks = _start_patches()

    def tearDown(self):
        _stop_patches(self.patchers)

    def test_on_paid_with_cancelled_order_does_not_fulfill(self):
        from shopman.shop.lifecycle import dispatch

        session = _make_session(self.channel)
        result = _commit(session, self.channel)
        order = Order.objects.get(ref=result.order_ref)

        # Operator cancels while payment/acceptance is still pending.
        order.transition_status(Order.Status.CANCELLED, actor="operator")
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CANCELLED)

        # Reset mock call counters
        self.mocks["fulfill"].reset_mock()
        self.mocks["refund"].reset_mock()

        # PIX webhook arrives late — simulate on_paid called with cancelled order
        dispatch(order, "on_paid")

        # fulfill must NOT be called — refund must be called
        self.mocks["fulfill"].assert_not_called()
        self.mocks["refund"].assert_called_once()
        # Order remains CANCELLED
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CANCELLED)


# ─────────────────────────────────────────────────────────────────────
# E2E-5: marketplace — insufficient availability → auto-cancel
# ─────────────────────────────────────────────────────────────────────

class TestE2E5MarketplaceInsufficientStock(TransactionTestCase):
    """Marketplace on_commit rejects order when availability.check fails."""

    def setUp(self):
        # Marketplace genérico: o pedido daqui nasce de uma sessão, sem referência
        # externa. O iFood real pede o cancelamento lá, e tem teste próprio em
        # ``test_recusa_automatica_indisponivel.py``.
        self.channel = _make_channel(ref="marketplace", config=_MARKETPLACE_CONFIG)
        self.patchers, self.mocks = _start_patches()

    def tearDown(self):
        _stop_patches(self.patchers)

    def test_marketplace_rejects_when_unavailable(self):
        # availability.decide returns failure
        self.mocks["decide"].return_value = {
            "approved": False,
            "sku": "PAO-FRANCES",
            "requested_qty": Decimal("1"),
            "available_qty": Decimal("0"),
            "reason_code": "out_of_stock",
            "is_paused": False,
            "is_planned": False,
            "target_date": None,
            "failed_sku": None,
            "source": "stock.promise_decision",
        }

        session = _make_session(self.channel)
        result = _commit(session, self.channel)
        order = Order.objects.get(ref=result.order_ref)

        # on_commit cancels when availability fails (check_on_commit=True)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CANCELLED)
        # stock.hold must NOT be called — order was rejected before hold
        self.mocks["hold"].assert_not_called()


# ─────────────────────────────────────────────────────────────────────
# E2E-6: duplicate commit with same idempotency_key
# ─────────────────────────────────────────────────────────────────────

class TestE2E6DuplicateCommit(TestCase):
    """Duplicate commit with same idempotency_key returns cached result."""

    def setUp(self):
        self.channel = _make_channel(ref="idem-test", config=_LOCAL_CONFIG)
        self.patchers, self.mocks = _start_patches()

    def tearDown(self):
        _stop_patches(self.patchers)

    def test_duplicate_commit_idempotent(self):
        session_key = generate_session_key()
        Session.objects.create(
            session_key=session_key,
            channel_ref=self.channel.ref,
            state="open",
            items=[{"sku": "PAO-FRANCES", "qty": 1, "unit_price_q": 80, "line_id": "L1"}],
            data=with_payment(self.channel),
        )
        idem_key = generate_idempotency_key()

        result1 = CommitService.commit(
            session_key=session_key,
            channel_ref=self.channel.ref,
            idempotency_key=idem_key,
            seal=seal_for(session_key, self.channel.ref),
            channel_config={},
        )
        result2 = CommitService.commit(
            session_key=session_key,
            channel_ref=self.channel.ref,
            idempotency_key=idem_key,
            seal=seal_for(session_key, self.channel.ref),
            channel_config={},
        )

        # Same order_ref returned
        self.assertEqual(result1.order_ref, result2.order_ref)
        # Only one Order created
        self.assertEqual(Order.objects.count(), 1)


# ─────────────────────────────────────────────────────────────────────
# E2E-7: concurrent commits on same session (race condition)
# ─────────────────────────────────────────────────────────────────────

class TestE2E7ConcurrentCommits(TransactionTestCase):
    """Two concurrent commits on the same session do not create duplicate Orders.

    Uses TransactionTestCase because select_for_update requires actual
    transaction boundaries between threads.
    """

    def setUp(self):
        self.channel = _make_channel(ref="race-test", config=_LOCAL_CONFIG)
        self.patchers, self.mocks = _start_patches()

    def tearDown(self):
        _stop_patches(self.patchers)

    def test_concurrent_commits_create_single_order(self):
        session_key = generate_session_key()
        Session.objects.create(
            session_key=session_key,
            channel_ref=self.channel.ref,
            state="open",
            items=[{"sku": "PAO-FRANCES", "qty": 1, "unit_price_q": 80, "line_id": "L1"}],
            data=with_payment(self.channel),
        )

        results = []
        errors = []

        def do_commit(idem_key):
            try:
                r = CommitService.commit(
                    session_key=session_key,
                    channel_ref=self.channel.ref,
                    idempotency_key=idem_key,
                    seal=seal_for(session_key, self.channel.ref),
                    channel_config={},
                )
                results.append(r)
            except Exception as exc:
                errors.append(exc)

        t1 = threading.Thread(target=do_commit, args=(generate_idempotency_key(),))
        t2 = threading.Thread(target=do_commit, args=(generate_idempotency_key(),))
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        # Both threads must have completed
        total = len(results) + len(errors)
        self.assertEqual(total, 2)

        # The critical invariant: NO duplicate Order created.
        # SQLite may serialize both commits (one wins, one fails with lock error),
        # or may fail both in contention. Either way, at most 1 Order must exist.
        order_count = Order.objects.count()
        self.assertLessEqual(order_count, 1, "Concurrent commits must not create duplicate Orders")


# ─────────────────────────────────────────────────────────────────────
# E2E-8: notification failure — directive enters retry
# ─────────────────────────────────────────────────────────────────────

class TestE2E8NotificationFailureDirectiveRetry(TestCase):
    """When a directive handler raises DirectiveTransientError, worker retries."""

    def setUp(self):
        self.channel = _make_channel(ref="notif-test", config=_LOCAL_CONFIG)
        self.patchers, self.mocks = _start_patches()

    def tearDown(self):
        _stop_patches(self.patchers)

    def test_directive_transient_error_stays_queued(self):
        from shopman.orderman.exceptions import DirectiveTransientError
        from shopman.orderman.management.commands.process_directives import Command

        # Create a directive
        directive = Directive.objects.create(
            topic="notification.order_accepted",
            payload={"order_ref": "ORD-TEST-001"},
        )

        # Handler raises transient error
        mock_handler = MagicMock()
        mock_handler.handle.side_effect = DirectiveTransientError("network timeout")

        with patch("shopman.orderman.registry.get_directive_handler", return_value=mock_handler):
            cmd = Command()
            cmd.stdout = MagicMock()
            cmd.stderr = MagicMock()
            cmd.style = MagicMock()
            cmd.style.ERROR = lambda x: x
            cmd.style.WARNING = lambda x: x
            cmd.style.SUCCESS = lambda x: x
            cmd.handle(topics=["notification.order_accepted"], limit=10, watch=False, interval=2.0, max_attempts=5, reap_timeout=0)

        directive.refresh_from_db()
        # Transient error: stays queued (not failed), error_code set
        self.assertEqual(directive.status, "queued")
        self.assertEqual(directive.error_code, "transient")
        self.assertGreater(directive.attempts, 0)


class TestE2E8TerminalErrorDirectiveFails(TestCase):
    """When a directive handler raises DirectiveTerminalError, it is marked failed immediately."""

    def setUp(self):
        self.channel = _make_channel(ref="terminal-test", config=_LOCAL_CONFIG)
        self.patchers, self.mocks = _start_patches()

    def tearDown(self):
        _stop_patches(self.patchers)

    def test_directive_terminal_error_marks_failed(self):
        from shopman.orderman.exceptions import DirectiveTerminalError
        from shopman.orderman.management.commands.process_directives import Command

        directive = Directive.objects.create(
            topic="notification.order_accepted",
            payload={"order_ref": "ORD-TEST-002"},
        )

        mock_handler = MagicMock()
        mock_handler.handle.side_effect = DirectiveTerminalError("invalid payload")

        with patch("shopman.orderman.registry.get_directive_handler", return_value=mock_handler):
            cmd = Command()
            cmd.stdout = MagicMock()
            cmd.stderr = MagicMock()
            cmd.style = MagicMock()
            cmd.style.ERROR = lambda x: x
            cmd.style.WARNING = lambda x: x
            cmd.style.SUCCESS = lambda x: x
            cmd.handle(topics=["notification.order_accepted"], limit=10, watch=False, interval=2.0, max_attempts=5, reap_timeout=0)

        directive.refresh_from_db()
        # Terminal error: immediately failed, no retry
        self.assertEqual(directive.status, "failed")
        self.assertEqual(directive.error_code, "terminal")


# ─────────────────────────────────────────────────────────────────────
# E2E-9: stock.hold failure during commit
# ─────────────────────────────────────────────────────────────────────

class TestE2E9StockHoldFailure(TransactionTestCase):
    """Falha do stock.hold no gate de commit desfaz a transação inteira.

    Canal remoto (payment não-external): ``lifecycle.secure_stock`` roda o
    ``stock.hold`` DENTRO da transação do CommitService. Se a reserva falha,
    o pedido nunca nasce — nenhuma linha órfã para o operador limpar, nenhum
    pagamento iniciado. A exceção continua propagando ao caller para
    log/retry.
    """

    def setUp(self):
        self.channel = _make_channel(ref="stock-fail", config=_REMOTE_CONFIG)
        self.patchers, self.mocks = _start_patches()

    def tearDown(self):
        _stop_patches(self.patchers)

    def test_stock_hold_failure_rolls_back_commit(self):
        # Override stock.hold to raise
        self.mocks["hold"].side_effect = RuntimeError("stock hold failed: partial bundle")

        session = _make_session(self.channel)

        # secure_stock roda síncrono dentro da transação do commit, então a
        # RuntimeError propaga E desfaz o pedido junto (rollback atômico).
        with self.assertRaises(RuntimeError):
            _commit(session, self.channel)

        # A transação inteira desfez — pedido não existe.
        self.assertEqual(Order.objects.count(), 0)


# ─────────────────────────────────────────────────────────────────────
# E2E-10: WhatsApp channel — manual confirmation + manychat notification backend
# ─────────────────────────────────────────────────────────────────────


_WHATSAPP_CONFIG = {
    "confirmation": {"mode": "auto_confirm", "timeout_minutes": 5, "stale_new_alert_minutes": 10},
    "payment": {"method": ["pix"], "timing": "post_commit", "timeout_minutes": 10},
    "notifications": {"backend": "manychat"},
    "stock": {"check_on_commit": False},
}


class TestE2E10WhatsappChannel(TransactionTestCase):
    """WhatsApp (ManyChat) channel: commit → payment intent → manual queue.

    Cobre o gap da audit: nenhum E2E exercita channel_ref="whatsapp" com
    handle_type="manychat". Valida que:
      1. A notificação "order_received" dispara no on_commit (R2).
      2. O pagamento não é iniciado antes da confirmação operacional.
      3. O timeout de confirmação do estabelecimento é agendado.
      4. O handle_type/handle_ref chegam no Order corretamente pro ManyChat.
    """

    def setUp(self):
        self.channel = _make_channel(ref="whatsapp", config=_WHATSAPP_CONFIG)
        self.patchers, self.mocks = _start_patches()

    def tearDown(self):
        _stop_patches(self.patchers)

    def test_whatsapp_commit_emits_order_received_and_waits_for_operator(self):
        session = Session.objects.create(
            session_key=generate_session_key(),
            channel_ref=self.channel.ref,
            state="open",
            items=[{"sku": "PAO-FRANCES", "qty": 2, "unit_price_q": 80, "line_id": "L1"}],
            handle_type="manychat",
            handle_ref="mc_subscriber_12345",
            data=with_payment(self.channel),
        )
        result = CommitService.commit(
            session_key=session.session_key,
            channel_ref=self.channel.ref,
            idempotency_key=generate_idempotency_key(),
            seal=seal_for(session.session_key, self.channel.ref),
            channel_config={},
        )
        order = Order.objects.get(ref=result.order_ref)

        # Order foi criado no canal WhatsApp com handle=manychat
        self.assertEqual(order.channel_ref, "whatsapp")
        self.assertEqual(order.handle_type, "manychat")
        self.assertEqual(order.handle_ref, "mc_subscriber_12345")
        # Status fica em NEW porque WhatsApp remoto aguarda pagamento + operador.
        self.assertEqual(order.status, Order.Status.NEW)
        self.mocks["initiate"].assert_not_called()

        # Notificação "order_received" disparou no _on_commit (R2 do audit)
        send_calls = [c.args for c in self.mocks["send"].call_args_list]
        self.assertIn(
            (order, "order_received"),
            send_calls,
            f"Expected order_received call; got {send_calls}",
        )

        # No caminho real há uma janela de decisão do estabelecimento.
        directive = Directive.objects.filter(
            topic="confirmation.timeout",
            payload__order_ref=order.ref,
        ).first()
        self.assertIsNotNone(directive)
