import re
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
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


def test_text_edited_in_admin_cannot_omit_the_step(places):
    from shopman.shop.models import NotificationTemplate

    _, ctx = _page("webhook_failed")
    NotificationTemplate.objects.create(
        event="operator_critical",
        subject="Alerta crítico operacional: {alert_type}",
        body="O alerta {alert_type} exige atenção no Gestor.",
    )
    _, body = _rendered(ctx)
    assert body.endswith("Onde resolver: Admin.\n" + ctx["step"])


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
