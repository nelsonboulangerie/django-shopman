import re
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from django.test import override_settings
from django.urls import reverse
from shopman.orderman.exceptions import DirectiveTerminalError
from shopman.orderman.models import Directive
from shopman.utils.formatting import format_local

from shopman.shop.services import critical_alerts, observability

pytestmark = pytest.mark.django_db


@pytest.fixture
def paging(settings, monkeypatch):
    settings.SHOPMAN_ALERT_EMAIL = "owner@example.com"
    monkeypatch.setattr("shopman.orderman.dispatch._on_commit_callback", lambda *args: None)
    monkeypatch.setattr("shopman.shop.adapters.notification_email.is_available", lambda *args: True)


def test_critical_alert_pages_each_order_without_raw_sensitive_detail(paging):
    for ref in ["ORDER-1", "ORDER-2"]:
        observability.create_operator_alert(type="fiscal_emit_failed", severity="critical",
                                           message="private provider content", order_ref=ref, dedupe_key=ref)
    tasks = Directive.objects.filter(payload__event="operator_critical").order_by("pk")
    assert [t.payload["context"]["order_ref"] for t in tasks] == ["ORDER-1", "ORDER-2"]
    for task in tasks:
        assert task.payload["recipient"] == "owner@example.com"
        assert "private provider content" not in str(task.payload)
        assert task.payload["backends"] == ["email"]


def test_critical_alert_same_order_pages_once_within_window(paging):
    for key in ["first-failure", "second-failure"]:
        alert = observability.create_operator_alert(type="fiscal_emit_failed", severity="critical",
                                                    message=f"failure {key}", order_ref="ORDER-1",
                                                    dedupe_key=key)
        assert alert is not None
    assert Directive.objects.filter(payload__event="operator_critical").count() == 1


def test_critical_alert_without_order_pages_once_per_type(paging):
    for message in ["backend down A", "backend down B"]:
        observability.create_operator_alert(type="ifood_store_sync_failed", severity="critical",
                                           message=message)
    assert Directive.objects.filter(payload__event="operator_critical").count() == 1


def test_noncritical_alert_does_not_page(paging):
    observability.create_operator_alert(type="test", severity="warning", message="test")
    assert not Directive.objects.filter(payload__event="operator_critical").exists()


def test_accepted_email_replay_does_not_resend(paging, monkeypatch):
    observability.create_operator_alert(type="test", severity="critical", message="test")
    task = Directive.objects.get(payload__event="operator_critical")
    send = Mock(return_value=SimpleNamespace(success=True, outcome_unknown=False))
    monkeypatch.setattr(critical_alerts, "notify", send)
    critical_alerts.deliver(task)
    critical_alerts.deliver(task)
    assert send.call_count == 1


def test_lost_email_response_prevents_automatic_second_send(paging, monkeypatch):
    observability.create_operator_alert(type="test", severity="critical", message="test")
    task = Directive.objects.get(payload__event="operator_critical")
    send = Mock(return_value=SimpleNamespace(success=False, outcome_unknown=True))
    monkeypatch.setattr(critical_alerts, "notify", send)
    for _ in range(2):
        with pytest.raises(DirectiveTerminalError):
            critical_alerts.deliver(task)
    assert send.call_count == 1


# ── O que parou, desde quando e onde resolver (DEV-2026-234, #4316) ──────────

LEAK = "private provider content"
NO_LINK_STEP = "Abra o Admin e procure este alerta em Alertas operacionais."


@pytest.fixture
def places(paging, settings):
    settings.SHOPMAN_ADMIN_HOST = "admin.test"
    settings.SHOPMAN_SURFACE_URLS = {"gestor": "https://gestor.test"}


def _page(alert_type, **kwargs):
    alert = observability.create_operator_alert(type=alert_type, severity="critical", message=LEAK, **kwargs)
    task = Directive.objects.get(payload__event="operator_critical", payload__alert_id=alert.pk)
    return alert, task.payload["context"]


def _rendered(ctx):
    from shopman.shop.adapters._notification_templates import render_message, render_template
    from shopman.shop.adapters.notification_email import BODY_TEMPLATES, SUBJECT_TEMPLATES

    return (
        render_template(SUBJECT_TEMPLATES["operator_critical"], ctx),
        render_message("operator_critical", ctx, BODY_TEMPLATES),
    )


def _admin_alert_url(alert):
    return "https://admin.test" + reverse("admin:backstage_operatoralert_change", args=[alert.pk])


def test_system_alert_email_says_what_since_and_points_to_admin(places):
    alert, ctx = _page("webhook_failed")
    assert ctx["what"] == "Webhook falhou"
    assert ctx["since"] == format_local(alert.created_at, "%d/%m às {clock}")
    assert re.fullmatch(r"\d{2}/\d{2} às \d{1,2}h(\d{2})?", ctx["since"])
    assert ctx["place"] == "Admin"
    assert ctx["step"] == f"Ver o alerta: {_admin_alert_url(alert)}"
    assert ctx["order_line"] == ""


def test_order_alert_email_points_to_the_order_in_gestor(places):
    _, ctx = _page("fiscal_emit_failed", order_ref="ORDER-1")
    assert ctx["place"] == "Gestor"
    assert ctx["step"] == "Abrir o pedido: https://gestor.test/ORDER-1"
    assert ctx["order_line"] == "\nPedido: ORDER-1."


def test_system_alert_with_order_still_points_to_admin(places):
    alert, ctx = _page("integration_failed", order_ref="ORDER-1")
    assert ctx["place"] == "Admin"
    assert ctx["step"] == f"Ver o alerta: {_admin_alert_url(alert)}"
    assert "gestor.test" not in ctx["step"]


def test_batch_alert_email_points_to_production(places, settings):
    settings.SHOPMAN_SURFACE_URLS = {"production": "https://prod.test"}
    _, ctx = _page("production_late", order_ref="LOT-1")
    assert ctx["place"] == "Produção"
    assert ctx["step"] == "Ver o lote: https://prod.test/?q=LOT-1"


def test_external_home_names_its_host(places):
    _, ctx = _page("ifood_store_module_pending")
    assert ctx["place"] == "portal.ifood.com.br"
    assert ctx["step"] == "Abrir o Portal: https://portal.ifood.com.br/"


def test_admin_home_of_its_own_wins_over_the_alert_page(places):
    _, ctx = _page("concierge_no_model")
    assert ctx["place"] == "Admin"
    assert ctx["step"] == "Abrir conexões de IA: https://admin.test" + reverse("admin:shop_aiconnection_changelist")


def test_path_filter_read_from_the_message_is_kept(places):
    from shopman.shop.services.fiscal import gtin_rejected_alert_dedupe_key

    _, ctx = _page(
        "fiscal_gtin_rejected", order_ref="ORDER-1", dedupe_key=gtin_rejected_alert_dedupe_key("ORDER-1", "SKU-1")
    )
    assert ctx["place"] == "Gestor"
    assert ctx["step"] == "Conferir o GTIN no Catálogo: https://gestor.test/catalog?sku=SKU-1&tab=social"


@pytest.mark.parametrize(
    ("alert_type", "kwargs"),
    [("webhook_failed", {}), ("fiscal_emit_failed", {"order_ref": "ORDER-1"})],
)
def test_email_text_is_only_system_vocabulary(places, alert_type, kwargs):
    _, ctx = _page(alert_type, **kwargs)
    subject, body = _rendered(ctx)
    assert ctx["what"] in subject
    for piece in (ctx["what"], ctx["since"], ctx["step"]):
        assert piece in body
    assert body.count(ctx["step"]) == 1
    for banned in (LEAK, "{", "—", alert_type):
        assert banned not in subject + body
    assert ("Pedido" in body) is bool(kwargs)


def test_type_without_a_name_never_shows_its_code(paging, settings):
    settings.SHOPMAN_ADMIN_HOST = "admin.example"
    _, ctx = _page("test")
    assert ctx["what"] == "Alerta sem nome"
    assert re.search(r"\btest\b", "".join(_rendered(ctx))) is None


def test_no_configured_address_still_says_where(paging, settings):
    settings.SHOPMAN_ADMIN_HOST = ""
    settings.SHOPMAN_OPERATOR_API_HOST = ""
    settings.SHOPMAN_SURFACE_URLS = {}
    settings.DEBUG = False
    _, ctx = _page("fiscal_emit_failed", order_ref="ORDER-1")
    assert ctx["place"] == "Admin"
    assert ctx["step"] == NO_LINK_STEP


def test_home_lookup_failure_still_pages(places, monkeypatch):
    def boom(alert):
        raise RuntimeError("mapa fora do ar")

    monkeypatch.setattr("shopman.shop.adapters.alert.email_home", boom, raising=False)
    _, ctx = _page("webhook_failed")
    assert ctx["place"] == "Admin"
    assert ctx["step"] == NO_LINK_STEP


@override_settings(MAILERS={"default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}})
def test_text_edited_in_admin_does_not_replace_the_system_text(places):
    from django.core import mail

    from shopman.shop.adapters import notification_email
    from shopman.shop.adapters._notification_templates import db_template
    from shopman.shop.models import NotificationTemplate

    _, ctx = _page("webhook_failed")
    NotificationTemplate.objects.create(
        event="operator_critical",
        subject="Alerta crítico operacional: {alert_type}",
        body="O alerta {alert_type} exige atenção no Gestor.",
    )
    mail.outbox = []
    notification_email.send("owner@example.com", "operator_critical", ctx)
    sent = mail.outbox[0]
    assert sent.subject.endswith("Alerta crítico: Webhook falhou")
    for piece in (ctx["what"], ctx["since"], ctx["step"]):
        assert piece in sent.body
    assert sent.body.count(ctx["step"]) == 1
    for banned in ("webhook_failed", "exige atenção", "{"):
        assert banned not in sent.subject + sent.body

    NotificationTemplate.objects.create(event="stock_alert", subject="Estoque {product_label}", body="Repor {sku}")
    assert db_template("stock_alert") == ("Estoque {product_label}", "Repor {sku}")


def _older_text(task):
    # O contexto que o enqueue gravava antes da DEV-2026-234: só o tipo e o pedido.
    old = {key: task.payload["context"][key] for key in ("alert_type", "order_ref")}
    task.payload = {**task.payload, "context": old}
    task.save(update_fields=["payload"])
    return task


def _sending(monkeypatch):
    send = Mock(return_value=SimpleNamespace(success=True, outcome_unknown=False))
    monkeypatch.setattr(critical_alerts, "notify", send)
    return send


def test_queued_email_from_an_older_text_is_completed_from_the_alert(places, monkeypatch):
    alert, _ = _page("webhook_failed")
    task = _older_text(Directive.objects.get(payload__event="operator_critical", payload__alert_id=alert.pk))
    send = _sending(monkeypatch)
    critical_alerts.deliver(task)
    sent = send.call_args.kwargs["context"]
    assert sent["what"] == "Webhook falhou"
    assert sent["since"] == format_local(alert.created_at, "%d/%m às {clock}")
    assert sent["place"] == "Admin"
    assert sent["step"] == f"Ver o alerta: {_admin_alert_url(alert)}"
    assert "{" not in "".join(_rendered(sent))
    task.refresh_from_db()
    assert task.payload["context"] == {"alert_type": "webhook_failed", "order_ref": ""}


@pytest.mark.parametrize("older", [True, False], ids=["texto_antigo", "texto_de_hoje"])
def test_queued_email_of_a_deleted_alert_is_skipped(places, monkeypatch, older):
    alert, _ = _page("fiscal_emit_failed", order_ref="ORDER-1")
    task = Directive.objects.get(payload__event="operator_critical", payload__alert_id=alert.pk)
    if older:
        task = _older_text(task)
    alert.delete()
    send = _sending(monkeypatch)
    critical_alerts.deliver(task)
    task.refresh_from_db()
    assert task.payload["critical_delivery"] == "skipped"
    assert task.payload["critical_skip_reason"] == "alert_deleted"
    critical_alerts.deliver(task)
    assert send.call_count == 0


def test_queued_email_without_alert_id_is_skipped(places, monkeypatch):
    alert, _ = _page("webhook_failed")
    task = Directive.objects.get(payload__event="operator_critical", payload__alert_id=alert.pk)
    task.payload = {key: value for key, value in task.payload.items() if key != "alert_id"}
    task.save(update_fields=["payload"])
    send = _sending(monkeypatch)
    critical_alerts.deliver(task)
    task.refresh_from_db()
    assert send.call_count == 0
    assert task.payload["critical_delivery"] == "skipped"
    assert task.payload["critical_skip_reason"] == "no_alert_id"


def test_queued_email_with_empty_keys_is_completed_from_the_alert(places, monkeypatch):
    alert, ctx = _page("webhook_failed")
    task = Directive.objects.get(payload__event="operator_critical", payload__alert_id=alert.pk)
    task.payload = {**task.payload, "context": {**ctx, "what": "", "since": "", "place": "", "step": ""}}
    task.save(update_fields=["payload"])
    send = _sending(monkeypatch)
    critical_alerts.deliver(task)
    sent = send.call_args.kwargs["context"]
    assert sent["what"] == "Webhook falhou"
    assert sent["step"] == f"Ver o alerta: {_admin_alert_url(alert)}"


def test_complete_context_is_sent_as_recorded(places, monkeypatch):
    alert, ctx = _page("fiscal_emit_failed", order_ref="ORDER-1")

    def boom(alert):
        raise AssertionError("o contexto completo não monta o lugar de novo")

    monkeypatch.setattr("shopman.shop.adapters.alert.email_home", boom)
    task = Directive.objects.get(payload__event="operator_critical", payload__alert_id=alert.pk)
    send = _sending(monkeypatch)
    critical_alerts.deliver(task)
    assert send.call_args.kwargs["context"] == ctx


def test_alert_get_without_pk_is_none(places):
    from shopman.shop.adapters import alert as alert_adapter

    alert, _ = _page("webhook_failed")
    assert alert_adapter.get(None) is None
    assert alert_adapter.get("") is None
    assert alert_adapter.get(alert.pk) == alert


# ── As bordas que a auditoria da ficha deixou (#4385) ────────────────────────


def test_queued_email_with_only_the_step_empty_is_completed(places, monkeypatch):
    alert, ctx = _page("webhook_failed")
    task = Directive.objects.get(payload__event="operator_critical", payload__alert_id=alert.pk)
    task.payload = {**task.payload, "context": {**ctx, "step": ""}}
    task.save(update_fields=["payload"])
    send = _sending(monkeypatch)
    critical_alerts.deliver(task)
    assert send.call_args.kwargs["context"]["step"] == f"Ver o alerta: {_admin_alert_url(alert)}"


def test_queued_email_without_order_line_is_completed(places, monkeypatch):
    alert, ctx = _page("fiscal_emit_failed", order_ref="ORDER-1")
    task = Directive.objects.get(payload__event="operator_critical", payload__alert_id=alert.pk)
    task.payload = {**task.payload, "context": {k: v for k, v in ctx.items() if k != "order_line"}}
    task.save(update_fields=["payload"])
    send = _sending(monkeypatch)
    critical_alerts.deliver(task)
    sent = send.call_args.kwargs["context"]
    assert sent["order_line"] == "\nPedido: ORDER-1."
    assert "{" not in "".join(_rendered(sent))


@pytest.mark.parametrize("empty", [None, ""])
def test_queued_email_with_empty_alert_id_is_skipped_as_no_alert_id(places, monkeypatch, empty):
    alert, _ = _page("webhook_failed")
    task = Directive.objects.get(payload__event="operator_critical", payload__alert_id=alert.pk)
    task.payload = {**task.payload, "alert_id": empty}
    task.save(update_fields=["payload"])
    send = _sending(monkeypatch)
    critical_alerts.deliver(task)
    task.refresh_from_db()
    assert send.call_count == 0
    assert task.payload["critical_skip_reason"] == "no_alert_id"
