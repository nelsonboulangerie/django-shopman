"""E2E da campanha: fornada real → announcement → notificação → aprovação → directive.

Os testes unitários mockam o work order; aqui a fornada é de verdade (Recipe →
WorkOrder → finish do Craftsman), então o caminho signal → handler → service
passa inteiro. É o teste que quebra se alguém desligar o wiring.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from shopman.craftsman.models import Recipe, WorkOrder
from shopman.offerman.models import Product
from shopman.orderman.models import Directive
from shopman.stockman.models import Position

from shopman.backstage.services import production
from shopman.shop.directives import ANNOUNCEMENT_PUBLISH
from shopman.shop.models import (
    Announcement,
    AnnouncementStatus,
    AnnouncementTemplate,
    Campaign,
    UserNotification,
)
from shopman.shop.services import campaign

pytestmark = pytest.mark.django_db

SKU = "croissant-e2e"


# Conteúdo público só sai com link absoluto (MKT-20): a loja tem endereço de site.
@pytest.fixture(autouse=True)
def _loja_com_endereco(settings):
    settings.SHOPMAN_STOREFRONT_BASE_URL = "https://loja.example.com"


@pytest.fixture
def product():
    return Product.objects.create(
        sku=SKU,
        name="Croissant",
        base_price_q=850,
        is_sellable=True,
        metadata={"social": {"hashtags": ["croissant", "fresquinho"]}},
    )


@pytest.fixture
def vitrine(db):
    return Position.objects.create(
        ref="vitrine-campaign",
        name="Vitrine campanha",
        is_saleable=True,
    )


@pytest.fixture
def recipe(product, vitrine):
    return Recipe.objects.create(ref="croissant-e2e-v1", name="Croissant", output_sku=SKU, batch_size=Decimal("20"))


@pytest.fixture
def rule():
    template = AnnouncementTemplate.objects.create(
        name="Fornada pronta",
        body="{{product_name}} disponível a partir das 10h! {{hashtags}} Peça: {{link}}",
    )
    return Campaign.objects.create(
        name="Fornada excelente → redes",
        trigger="production_finished",
        template=template,
        platforms=["instagram"],
        trigger_filter={"quality_min": "excellent"},
    )


@pytest.fixture
def gestor():
    user = get_user_model().objects.create_user(
        username="gestor-e2e", password="x", is_staff=True
    )
    user.user_permissions.add(*Permission.objects.filter(codename__in={
        "view_marketing",
        "approve_marketing_announcements",
        "publish_marketing_announcements",
    }))
    return user


def _bake(recipe, *, quality: str) -> WorkOrder:
    _, wo_ref, _, _ = production.apply_planned(
        recipe_id=recipe.pk,
        quantity="20",
        target_date_value=date.today().isoformat(),
        actor="production:op",
        idempotency_key=f"campaign-plan-{quality}",
    )
    work_order = WorkOrder.objects.get(ref=wo_ref)
    production.apply_start(
        work_order_id=work_order.pk,
        quantity="20",
        actor="production:op",
        expected_rev=work_order.rev,
        idempotency_key=f"campaign-start-{quality}",
    )
    work_order.refresh_from_db()
    production.apply_finish(
        work_order_id=work_order.pk,
        quantity="20",
        actor="production:op",
        quality=quality,
        expected_rev=work_order.rev,
        idempotency_key=f"campaign-finish-{quality}",
    )
    work_order.refresh_from_db()
    return work_order


def test_excellent_bake_reaches_the_manager_as_an_approvable_post(
    django_capture_on_commit_callbacks, recipe, rule, gestor
):
    with django_capture_on_commit_callbacks(execute=True):
        work_order = _bake(recipe, quality="excellent")

    announcement = Announcement.objects.get()
    assert announcement.status == AnnouncementStatus.PENDING_REVIEW
    assert announcement.body == (
        "Croissant disponível a partir das 10h! #croissant #fresquinho Peça: " + announcement.content["link"]
    )
    assert announcement.trigger_context["work_order_ref"] == work_order.ref

    notification = UserNotification.objects.get(user=gestor)
    assert notification.is_actionable
    assert notification.action_data["announcement_id"] == announcement.pk


def test_a_regular_bake_never_becomes_a_post(django_capture_on_commit_callbacks, recipe, rule, gestor):
    """A régua de qualidade é do gestor: fornada comum não vira propaganda."""
    with django_capture_on_commit_callbacks(execute=True):
        _bake(recipe, quality="standard")

    assert Announcement.objects.count() == 0
    assert UserNotification.objects.count() == 0


def test_approval_turns_the_post_into_a_platform_directive(django_capture_on_commit_callbacks, recipe, rule, gestor):
    with django_capture_on_commit_callbacks(execute=True):
        _bake(recipe, quality="excellent")

    announcement = Announcement.objects.get()
    campaign.approve(announcement.pk, gestor)

    directive = Directive.objects.get(topic=ANNOUNCEMENT_PUBLISH)
    assert directive.payload == {"announcement_id": announcement.pk, "platform": "instagram"}
    assert directive.dedupe_key == f"announcement:{announcement.pk}:instagram"


def test_the_bake_survives_a_broken_campaign(django_capture_on_commit_callbacks, recipe, rule, gestor, monkeypatch):
    """Marketing quebrado não pode impedir o operador de fechar a fornada."""
    monkeypatch.setattr(campaign, "evaluate", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("boom")))
    with django_capture_on_commit_callbacks(execute=True):
        work_order = _bake(recipe, quality="excellent")

    assert work_order.status == WorkOrder.Status.FINISHED
    assert Announcement.objects.count() == 0


def test_no_active_rule_means_no_post(django_capture_on_commit_callbacks, recipe, gestor):
    with django_capture_on_commit_callbacks(execute=True):
        _bake(recipe, quality="excellent")

    assert Announcement.objects.count() == 0
