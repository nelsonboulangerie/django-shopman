from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.test import override_settings
from django.utils import timezone
from shopman.guestman.contrib.consent import ConsentService
from shopman.guestman.models import Customer
from shopman.offerman.models import Product
from shopman.orderman.models import Directive, Order, Session
from shopman.stockman import HoldStatus
from shopman.stockman.models import Hold
from shopman.utils.formatting import format_clock

from shopman.shop.handlers._stock_receivers import CartArrivalNoticeHandler, on_holds_materialized
from shopman.shop.notifications import NotificationResult


def _deliver_notices() -> None:
    """O worker: o receptor só enfileira, quem fala com o cliente é a tarefa."""
    for directive in Directive.objects.filter(topic="stock.cart_arrival_notice", status="queued"):
        CartArrivalNoticeHandler().handle(message=directive, ctx={})


@pytest.mark.django_db
@override_settings(SHOPMAN_STOREFRONT_BASE_URL="https://shop.example")
def test_holds_materialized_notifies_customer_with_deadline_and_cart_url():
    customer = Customer.objects.create(
        ref="CUS-STOCK-ARRIVED",
        first_name="Ana",
        phone="5543999990011",
    )
    # O aviso só sai por canal com consentimento: sem ele não há backend, e
    # ``notify(backend=None)`` fora de DEBUG grita (fallbacks perigosos, item 14).
    ConsentService.grant_consent(customer.ref, "whatsapp", source="test")
    product = Product.objects.create(
        sku="FERMATA-001",
        name="Croissant de fermentação longa",
        base_price_q=1200,
        is_published=True,
        is_sellable=True,
    )
    session = Session.objects.create(
        session_key="sess-stock-arrived",
        channel_ref="web",
        data={"customer_id": str(customer.uuid)},
    )
    deadline = timezone.now() + timedelta(minutes=45)
    hold = Hold.objects.create(
        sku=product.sku,
        quantity=Decimal("1"),
        target_date=date.today(),
        status=HoldStatus.PENDING,
        expires_at=deadline,
        metadata={"reference": session.session_key, "planned": True},
    )

    with (
        patch("shopman.shop.notifications.notify", return_value=NotificationResult(success=True)) as notify,
        patch("shopman.orderman.services.commit.CommitService.commit") as commit,
    ):
        on_holds_materialized(
            sender=None,
            hold_ids=[hold.hold_id],
            sku=product.sku,
            target_date=date.today(),
        )
        _deliver_notices()

    notify.assert_called_once()
    commit.assert_not_called()
    assert not Order.objects.filter(session_key=session.session_key).exists()
    kwargs = notify.call_args.kwargs
    assert kwargs["event"] == "stock_arrived"
    assert kwargs["recipient"] == customer.phone
    assert kwargs["backend"] == "manychat"
    assert kwargs["context"]["sku"] == product.sku
    assert kwargs["context"]["product_name"] == product.name
    assert kwargs["context"]["deadline_at"] == deadline.isoformat()
    assert kwargs["context"]["cart_url"] == "https://shop.example/sacola"
    assert kwargs["context"]["session_key"] == session.session_key


@pytest.mark.django_db
def test_holds_materialized_without_customer_is_silent():
    session = Session.objects.create(
        session_key="sess-no-customer",
        channel_ref="web",
        data={},
    )
    hold = Hold.objects.create(
        sku="FERMATA-ANON",
        quantity=Decimal("1"),
        target_date=date.today(),
        status=HoldStatus.PENDING,
        expires_at=timezone.now() + timedelta(minutes=30),
        metadata={"reference": session.session_key, "planned": True},
    )

    with patch("shopman.shop.notifications.notify", return_value=NotificationResult(success=True)) as notify:
        on_holds_materialized(
            sender=None,
            hold_ids=[hold.hold_id],
            sku=hold.sku,
            target_date=date.today(),
        )
        _deliver_notices()

    notify.assert_not_called()


@pytest.mark.django_db
@override_settings(SHOPMAN_STOREFRONT_BASE_URL="https://shop.example")
def test_holds_materialized_honours_enabled_email_channel():
    customer = Customer.objects.create(
        ref="CUS-STOCK-EMAIL",
        first_name="Bia",
        phone="5543999990022",
        email="bia@example.test",
    )
    product = Product.objects.create(
        sku="FERMATA-EMAIL",
        name="Brioche reservado",
        base_price_q=1500,
        is_published=True,
        is_sellable=True,
    )
    session = Session.objects.create(
        session_key="sess-stock-email",
        channel_ref="web",
        data={"customer_ref": customer.ref},
    )
    hold = Hold.objects.create(
        sku=product.sku,
        quantity=Decimal("1"),
        target_date=date.today(),
        status=HoldStatus.PENDING,
        expires_at=timezone.now() + timedelta(minutes=30),
        metadata={"reference": session.session_key, "planned": True},
    )

    with patch(
        "shopman.shop.projections.customer_context.enabled_notification_channels",
        return_value=frozenset({"email"}),
    ), patch("shopman.shop.notifications.notify", return_value=NotificationResult(success=True)) as notify:
        on_holds_materialized(
            sender=None,
            hold_ids=[hold.hold_id],
            sku=product.sku,
            target_date=date.today(),
        )
        _deliver_notices()

    notify.assert_called_once()
    kwargs = notify.call_args.kwargs
    assert kwargs["backend"] == "email"
    assert kwargs["recipient"] == customer.email


@pytest.mark.django_db
@override_settings(SHOPMAN_STOREFRONT_BASE_URL="https://shop.example")
def test_stock_arrived_renders_a_real_message_in_every_channel():
    """WP-D: prova o CORPO renderizado, não só o dispatch (o mock de notify
    escondia que nenhum canal tinha template de stock_arrived — o WhatsApp
    real mandava o fallback genérico "Notificação: stock_arrived")."""
    from shopman.shop.adapters._notification_templates import render_message
    from shopman.shop.adapters.notification_email import (
        BODY_TEMPLATES,
        SUBJECT_TEMPLATES,
    )
    from shopman.shop.adapters.notification_manychat import (
        MESSAGE_TEMPLATES as MANYCHAT_TEMPLATES,
    )
    from shopman.shop.adapters.notification_sms import (
        MESSAGE_TEMPLATES as SMS_TEMPLATES,
    )

    customer = Customer.objects.create(
        ref="CUS-RENDER", first_name="Ana", phone="5543999990033",
    )
    ConsentService.grant_consent(customer.ref, "whatsapp", source="test")
    product = Product.objects.create(
        sku="RENDER-001",
        name="Croissant de fermentação longa",
        base_price_q=1200,
        is_published=True,
        is_sellable=True,
    )
    session = Session.objects.create(
        session_key="sess-render",
        channel_ref="web",
        data={"customer_id": str(customer.uuid)},
    )
    deadline = timezone.now() + timedelta(minutes=45)
    hold = Hold.objects.create(
        sku=product.sku,
        quantity=Decimal("1"),
        target_date=date.today(),
        status=HoldStatus.PENDING,
        expires_at=deadline,
        metadata={"reference": session.session_key, "planned": True},
    )

    with patch("shopman.shop.notifications.notify", return_value=NotificationResult(success=True)) as notify:
        on_holds_materialized(
            sender=None, hold_ids=[hold.hold_id], sku=product.sku, target_date=date.today(),
        )
        _deliver_notices()
    context = notify.call_args.kwargs["context"]

    local_deadline = format_clock(deadline)
    for templates in (MANYCHAT_TEMPLATES, SMS_TEMPLATES, BODY_TEMPLATES):
        body = render_message("stock_arrived", context, templates)
        assert product.name in body
        assert f"Confirme até as {local_deadline}" in body
        assert "https://shop.example/sacola" in body
        assert "{" not in body, f"placeholder sem valor no corpo: {body}"
        assert "Notificação:" not in body

    subject = SUBJECT_TEMPLATES["stock_arrived"].format(**context)
    assert product.name in subject


@pytest.mark.django_db
def test_stock_arrived_template_also_renders_for_stock_alert_subscribers():
    """O "Me avise" (sem reserva/prazo) compartilha o template: os placeholders
    reserve_note/deadline_note chegam vazios e o CTA aponta para o produto."""
    from shopman.shop.adapters._notification_templates import render_message
    from shopman.shop.adapters.notification_manychat import MESSAGE_TEMPLATES

    context = {
        "sku": "PAO-001",
        "product_name": "Pão rústico",
        "product_url": "https://shop.example/produto/PAO-001",
        "reserve_note": "",
        "deadline_note": "",
        "cta": "Garanta o seu:",
        "action_url": "https://shop.example/produto/PAO-001",
    }

    body = render_message("stock_arrived", context, MESSAGE_TEMPLATES)

    assert body == (
        "Oi! Você pediu pra avisar quando *Pão rústico* estivesse disponível e agora está! 💛✨\n"
        "Garanta o seu: https://shop.example/produto/PAO-001"
    )


@pytest.mark.django_db
def test_custom_stock_template_cannot_omit_persistent_alert_management_link():
    from shopman.shop.adapters._notification_templates import render_message
    from shopman.shop.adapters.notification_manychat import MESSAGE_TEMPLATES
    from shopman.shop.models import NotificationTemplate

    NotificationTemplate.objects.create(
        event="stock_arrived",
        subject="Produto disponível",
        body="{product_name} chegou.",
        is_active=True,
    )
    management_url = "https://shop.example/gerenciar-aviso#opaque-capability"

    body = render_message(
        "stock_arrived",
        {
            "product_name": "Pão rústico",
            "management_url": management_url,
            "management_note": f"Gerenciar este aviso: {management_url}",
        },
        MESSAGE_TEMPLATES,
    )

    assert body == f"Pão rústico chegou.\nGerenciar este aviso: {management_url}"
