"""Operational observability tests."""
from __future__ import annotations

import json
import logging

import pytest

from shopman.backstage.models import OperatorAlert
from shopman.shop.logging import JsonLogFormatter
from shopman.shop.services import observability


def test_json_log_formatter_includes_extra_fields() -> None:
    formatter = JsonLogFormatter()
    record = logging.LogRecord(
        name="shopman.operational",
        level=logging.INFO,
        pathname=__file__,
        lineno=12,
        msg="payment.reconciled",
        args=(),
        exc_info=None,
    )
    record.event = "payment.reconciled"
    record.order_ref = "ORD-OBS-1"
    record.amount_q = 1200

    payload = json.loads(formatter.format(record))

    assert payload["level"] == "INFO"
    assert payload["logger"] == "shopman.operational"
    assert payload["message"] == "payment.reconciled"
    assert payload["event"] == "payment.reconciled"
    assert payload["order_ref"] == "ORD-OBS-1"
    assert payload["amount_q"] == 1200
    assert "timestamp" in payload


@pytest.mark.django_db
def test_record_webhook_failure_creates_debounced_operator_alert() -> None:
    first = observability.record_webhook_failure(
        provider="stripe",
        reason="processing_failed",
        status_code=500,
        external_ref="evt_obs_1",
    )
    second = observability.record_webhook_failure(
        provider="stripe",
        reason="processing_failed",
        status_code=500,
        external_ref="evt_obs_1",
    )

    assert first is not None
    assert second is None
    alert = OperatorAlert.objects.get(type="webhook_failed")
    assert alert.severity == "error"
    assert "Webhook stripe falhou" in alert.technical_detail
    assert "pagamentos com cartão da Stripe" in alert.message
    assert OperatorAlert.objects.filter(type="webhook_failed").count() == 1


@pytest.mark.django_db
def test_record_integration_failure_creates_debounced_operator_alert() -> None:
    first = observability.record_integration_failure(
        provider="google_geocoding",
        operation="forward_geocode",
        detail="status=REQUEST_DENIED",
    )
    second = observability.record_integration_failure(
        provider="google_geocoding",
        operation="forward_geocode",
        detail="status=REQUEST_DENIED",
    )

    assert first is not None
    assert second is None
    alert = OperatorAlert.objects.get(type="integration_failed")
    assert alert.severity == "error"
    assert "Google Geocoding" in alert.message
    assert "REQUEST_DENIED" in alert.message
    assert OperatorAlert.objects.filter(type="integration_failed").count() == 1


@pytest.mark.django_db
def test_integration_failed_type_is_registered_for_operator() -> None:
    """O tipo precisa de rótulo humano nos choices — slug cru no crachá do Admin
    seria ilegível (mesmo contrato do coupon_over_redeemed)."""
    alert = observability.record_integration_failure(
        provider="google_geocoding",
        operation="reverse_geocode",
        detail="status=UNKNOWN_ERROR",
    )

    assert alert is not None
    label = alert.get_type_display()
    assert label and label != "integration_failed"


@pytest.mark.django_db
def test_record_integration_failure_notifies_order_managers() -> None:
    """Alerta NOVO avisa quem gerencia pedidos pelo canal pessoal — o precedente
    é o _notify_badge_reissue do sign_in_audit."""
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Permission

    from shopman.shop.models import NotificationCategory, UserNotification

    User = get_user_model()
    gestor = User.objects.create_user("gina", password="x", is_staff=True, is_active=True)
    gestor.user_permissions.add(
        Permission.objects.get(content_type__app_label="shop", codename="manage_orders")
    )
    balconista = User.objects.create_user("bia", password="x", is_staff=True, is_active=True)

    first = observability.record_integration_failure(
        provider="google_geocoding",
        operation="antifraud_delivery_check",
        detail="status=REQUEST_DENIED",
        severity="critical",
    )
    # Debounced: NÃO duplica a notificação pessoal.
    second = observability.record_integration_failure(
        provider="google_geocoding",
        operation="antifraud_delivery_check",
        detail="status=REQUEST_DENIED",
        severity="critical",
    )

    assert first is not None
    assert second is None
    aviso = UserNotification.objects.get(user=gestor)
    assert aviso.category == NotificationCategory.SYSTEM
    assert "Google Geocoding" in aviso.title
    assert "antifraud_delivery_check" in aviso.message
    assert not UserNotification.objects.filter(user=balconista).exists()


@pytest.mark.django_db
def test_record_integration_failure_never_raises_when_notification_breaks(monkeypatch) -> None:
    """Observabilidade não derruba a request do cliente — nem quando a camada de
    notificação quebra inteira."""
    import shopman.shop.services.campaign as campaign

    def _boom(notification):
        raise RuntimeError("push quebrou")

    monkeypatch.setattr(campaign, "push_user_notification", _boom)

    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Permission

    User = get_user_model()
    gestor = User.objects.create_user("gina", password="x", is_staff=True, is_active=True)
    gestor.user_permissions.add(
        Permission.objects.get(content_type__app_label="shop", codename="manage_orders")
    )

    alert = observability.record_integration_failure(
        provider="google_geocoding",
        operation="forward_geocode",
        detail="status=OVER_QUERY_LIMIT",
    )

    assert alert is not None  # o alerta operacional sobrevive à quebra do push


@pytest.mark.django_db
def test_record_payment_reconciliation_failure_creates_critical_alert() -> None:
    alert = observability.record_payment_reconciliation_failure(
        gateway="stripe",
        intent_ref="PAY-OBS-1",
        order_ref="ORD-OBS-1",
        code="reconciliation_refund_mismatch",
        context={"local_refunded_q": 5000, "gateway_refunded_q": 3000},
    )

    assert alert is not None
    alert.refresh_from_db()
    assert alert.type == "payment_reconciliation_failed"
    assert alert.severity == "critical"
    assert alert.order_ref == "ORD-OBS-1"
    assert "PAY-OBS-1" in alert.message


@pytest.mark.django_db
def test_webhook_rejection_bell_reaches_managers_and_closes_with_the_provider() -> None:
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Permission

    from shopman.shop.models import UserNotification
    from shopman.shop.services import webhook_rejection_alerts

    manager = get_user_model().objects.create_user("gerente-obs", password="x", is_staff=True)
    manager.user_permissions.add(Permission.objects.get(content_type__app_label="shop", codename="manage_orders"))

    created = webhook_rejection_alerts.notify(
        "acme", alert=SimpleNamespace(pk=7), since=datetime(2026, 12, 2, 17, 10, tzinfo=UTC)
    )

    assert created == 1
    bell = UserNotification.objects.get(user=manager, source_ref="webhook:acme")
    assert bell.title == "Acme: o sistema parou de receber"
    assert "Não há o que fazer no balcão." in bell.message
    assert webhook_rejection_alerts.resolve("acme", outcome_code="webhook_back") == 1
    bell.refresh_from_db()
    assert bell.lifecycle == "resolved"


class _StaleReadCache:
    """O cache de verdade, mas a leitura de UMA chave devolve o que outra resposta leu antes."""

    def __init__(self, real, key, value):
        self._real, self._key, self._value = real, key, value

    def get(self, key, *args, **kwargs):
        return self._value if key == self._key else self._real.get(key, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._real, name)


@pytest.mark.django_db
def test_concurrent_rejections_do_not_lose_count_to_a_stale_series_read(monkeypatch) -> None:
    """Duas respostas simultâneas leem a mesma série velha: a conta é do cache, atômica (achado do revisor, #4364)."""
    from django.core.cache import cache

    cache.clear()
    for _ in range(3):
        observability.observe_webhook_response("efi", 401)
    stale = cache.get("webhook_rejections:efi")
    observability.observe_webhook_response("efi", 401)
    monkeypatch.setattr(observability, "cache", _StaleReadCache(cache, "webhook_rejections:efi", stale))

    observability.observe_webhook_response("efi", 401)

    assert OperatorAlert.objects.filter(type="webhook_failed", message__contains="5 recusas seguidas").count() == 1
    cache.clear()


@pytest.mark.django_db
def test_concurrent_first_rejections_do_not_overwrite_each_others_count(monkeypatch) -> None:
    """Duas primeiras recusas simultâneas leem a série ausente: a segunda não zera a conta da primeira (#4364)."""
    from django.core.cache import cache

    cache.clear()
    key = "webhook_rejections:race-first"
    observability.observe_webhook_response("race-first", 401)
    with monkeypatch.context() as stale_read:
        stale_read.setattr(observability, "cache", _StaleReadCache(cache, key, None))
        observability.observe_webhook_response("race-first", 401)

    for _ in range(3):
        observability.observe_webhook_response("race-first", 401)

    assert OperatorAlert.objects.filter(type="webhook_failed", message__contains="Webhook race-first falhou").count() == 1
    cache.clear()


@pytest.mark.django_db
def test_concurrent_stale_read_does_not_hide_the_open_alert_from_the_next_rejection(monkeypatch) -> None:
    """A resposta que leu a série sem aviso não apaga o aviso que outra criou: fechado no Admin, a próxima recusa reabre (#4364)."""
    from django.core.cache import cache

    from shopman.backstage.services.alerts import resolve_alerts_matching

    cache.clear()
    key = "webhook_rejections:race-pk"
    for _ in range(4):
        observability.observe_webhook_response("race-pk", 401)
    stale = cache.get(key)
    observability.observe_webhook_response("race-pk", 401)
    with monkeypatch.context() as stale_read:
        stale_read.setattr(observability, "cache", _StaleReadCache(cache, key, stale))
        observability.observe_webhook_response("race-pk", 401)

    resolve_alerts_matching("webhook_failed", message_contains="Dedupe: race-pk:recusa_em_serie", actor="gerente")
    observability.observe_webhook_response("race-pk", 401)

    assert OperatorAlert.objects.filter(type="webhook_failed", resolved_at__isnull=True).count() == 1
    cache.clear()


@pytest.mark.django_db
def test_long_series_keeps_its_first_rejection_and_open_alert_past_the_cache_timeout(monkeypatch) -> None:
    """Uma recusa a cada 10 min por mais de 61 min: as marcas da série não expiram no meio dela (#4364)."""
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace

    from django.core.cache import cache
    from django.core.cache.backends import base as cache_base
    from django.core.cache.backends import locmem
    from django.utils import timezone

    start = datetime(2026, 12, 2, 17, 10, tzinfo=UTC)
    clock = {"now": start}
    monkeypatch.setattr(timezone, "now", lambda: clock["now"])
    # Só o relógio do cache em memória anda com o teste; o resto do processo segue o relógio real.
    shim = SimpleNamespace(time=lambda: clock["now"].timestamp())
    monkeypatch.setattr(locmem, "time", shim)
    monkeypatch.setattr(cache_base, "time", shim)
    cache.clear()

    for _ in range(9):
        observability.observe_webhook_response("long-run", 401)
        clock["now"] += timedelta(minutes=10)

    assert cache.get("webhook_rejections:long-run:first") == start
    assert cache.get("webhook_rejections:long-run:pk") is not None
    assert OperatorAlert.objects.filter(type="webhook_failed", message__contains="desde 02/12 às 14h10").count() == 1
    cache.clear()
