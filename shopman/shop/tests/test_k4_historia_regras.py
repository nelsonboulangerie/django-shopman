"""K4: as regras configuráveis fora do Core guardam história e o Admin pede o porquê.

O defeito medido no `main` (#3912): dez regras mudam sem `HistoricalRecords` e o
Admin não pede `history_change_reason`. O aceite roda a lista inteira, a borda do
Admin e o `reset_usage` que zerava o contador por `update()`.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.contrib import admin
from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.auth.models import User
from django.test import Client, RequestFactory
from django.urls import reverse
from django.utils import timezone

from shopman.backstage.models import BIAlertRule
from shopman.shop.models import (
    AIConnection,
    Channel,
    ConversationalCommitment,
    Coupon,
    CourierRate,
    DeliveryDistanceBand,
    DeliveryZone,
    Promotion,
    Shop,
)
from shopman.shop.services import channel_switch
from shopman.shop.services.promotions import issue_concierge_coupon, withdraw_coupon

pytestmark = pytest.mark.django_db

REASON_FIELD = "history_change_reason"

#: As regras `K4-historia` que moram fora de `packages/`. As cinco do Core
#: (`guestman.PriceTier`, `guestman.PriceTierAdvantage`, `offerman.Listing`,
#: `buyman.SupplierMaterialCost`, `stockman.StockAlert`) ficam fora deste aceite.
RULES = (
    Shop,
    Channel,
    Promotion,
    Coupon,
    DeliveryZone,
    DeliveryDistanceBand,
    CourierRate,
    AIConnection,
    ConversationalCommitment,
    BIAlertRule,
)

#: `ConversationalCommitment` não tem Admin: quem o escreve é o livro do motor.
RULES_WITH_ADMIN = tuple(model for model in RULES if model is not ConversationalCommitment)


@pytest.fixture
def admin_user(db):
    return User.objects.create_superuser("chefe", "chefe@test.com", "senha")


@pytest.fixture
def admin_client(admin_user):
    client = Client()
    client.force_login(admin_user)
    return client


@pytest.fixture
def shop(db):
    # Sem `Shop`, o `OnboardingMiddleware` desvia todo o Admin para o cadastro.
    return Shop.objects.create(name="Padaria do teste")


def _coupon() -> Coupon:
    now = timezone.now()
    promotion = Promotion.objects.create(
        ref="k4-historico",
        name="Histórico K4",
        type=Promotion.PERCENT,
        value=10,
        valid_from=now - timedelta(days=1),
        valid_until=now + timedelta(days=1),
    )
    return Coupon.objects.create(code="K4", promotion=promotion, max_uses=5, uses_count=3)


def _coupon_form_data(coupon: Coupon) -> dict:
    return {
        "code": coupon.code,
        "promotion": coupon.promotion_id,
        "max_uses": coupon.max_uses,
        "is_active": "on",
    }


@pytest.mark.parametrize("model", RULES, ids=lambda model: model._meta.label)
def test_every_rule_outside_the_core_keeps_history(model):
    assert hasattr(model, "history") and hasattr(model.history, "model"), (
        f"{model._meta.label} ainda não guarda história (K4-historia)"
    )
    assert model.history.model._meta.get_field("history_change_reason")


def test_the_commitment_json_series_keeps_its_own_name():
    assert any(field.name == "history_entries" for field in ConversationalCommitment._meta.get_fields()), (
        "o histórico do livro precisa de nome próprio para o `history` ser o do simple_history"
    )


@pytest.mark.parametrize("model", RULES_WITH_ADMIN, ids=lambda model: model._meta.label)
def test_the_admin_asks_the_reason_before_saving(model):
    request = RequestFactory().get("/")
    request.user = User(is_superuser=True, is_staff=True)
    form_class = admin.site._registry[model].get_form(request, obj=None)
    form = form_class()
    assert REASON_FIELD in form.fields, f"o Admin de {model._meta.label} não pede o motivo"
    assert form.fields[REASON_FIELD].required is True


def test_the_admin_refuses_a_change_without_reason(admin_client, shop):
    coupon = _coupon()
    assert hasattr(coupon, "history"), "o cupom ainda não guarda história"
    before = coupon.history.count()
    url = reverse("admin:shop_coupon_change", args=[coupon.pk])

    response = admin_client.post(url, _coupon_form_data(coupon))

    assert response.status_code == 200, "sem motivo o Admin não pode salvar"
    assert coupon.history.count() == before
    assert "Este campo é obrigatório." in response.content.decode()


def test_the_admin_saves_the_reason_with_the_user(admin_client, admin_user, shop):
    coupon = _coupon()
    assert hasattr(coupon, "history"), "o cupom ainda não guarda história"
    url = reverse("admin:shop_coupon_change", args=[coupon.pk])

    response = admin_client.post(
        url,
        {**_coupon_form_data(coupon), REASON_FIELD: "Corrigi o teto de usos."},
    )

    assert response.status_code == 302
    latest = coupon.history.latest()
    assert latest.history_change_reason == "Corrigi o teto de usos."
    assert latest.history_user_id == admin_user.pk


def test_reset_usage_leaves_a_log_entry(admin_client, shop):
    coupon = _coupon()

    response = admin_client.post(
        reverse("admin:shop_coupon_changelist"),
        {"action": "reset_usage", "_selected_action": [coupon.pk]},
        follow=True,
    )

    assert response.status_code == 200
    coupon.refresh_from_db()
    assert coupon.uses_count == 0, "o contador precisa zerar"
    entry = LogEntry.objects.filter(object_id=str(coupon.pk), action_flag=CHANGE).first()
    assert entry is not None, "zerar o contador precisa deixar LogEntry"
    assert entry.change_message == "Contador de usos zerado."
    assert coupon.history.latest().history_change_reason == "Contador de usos zerado no Admin."


def test_the_bi_evaluation_does_not_write_history(shop):
    from shopman.backstage.bi.alerts import evaluate_all

    rule = BIAlertRule.objects.create(
        ref="k4-historico",
        label="Histórico K4",
        metric=BIAlertRule.Metric.IMPORT_SILENCE,
        cooldown_minutes=60,
        source="yooga",
        expected_every_days=1,
    )
    assert hasattr(rule, "history") and hasattr(rule.history, "model")
    before = rule.history.count()

    evaluate_all()

    assert rule.history.count() == before, "a leitura do ciclo não é mudança da régua"


def test_the_reason_is_visible_in_the_admin_history(admin_client, shop):
    coupon = _coupon()
    admin_client.post(
        reverse("admin:shop_coupon_change", args=[coupon.pk]),
        {**_coupon_form_data(coupon), REASON_FIELD: "Corrigi o teto de usos."},
    )

    response = admin_client.get(reverse("admin:shop_coupon_history", args=[coupon.pk]))

    assert response.status_code == 200
    assert "Corrigi o teto de usos." in response.content.decode()


def test_the_concierge_coupon_records_the_gesture(shop):
    Channel.objects.create(ref="whatsapp", name="WhatsApp")
    code = issue_concierge_coupon(
        value_q=500,
        min_order_q=1000,
        channel_ref="whatsapp",
        conversation_id=42,
        valid_for=timedelta(hours=1),
    )
    coupon = Coupon.objects.select_related("promotion").get(code=code)

    assert hasattr(coupon, "history") and hasattr(coupon.history, "latest")
    assert coupon.history.latest().history_change_reason
    assert coupon.promotion.history.latest().history_change_reason


def test_withdrawing_the_concierge_coupon_records_the_change(shop):
    coupon = _coupon()
    assert hasattr(coupon, "history")
    before = coupon.history.count()

    withdraw_coupon(coupon.code)

    coupon.refresh_from_db()
    assert coupon.is_active is False
    assert coupon.history.count() == before + 1
    assert coupon.history.latest().history_change_reason


def test_the_channel_switch_keeps_the_reason(shop):
    channel = Channel.objects.create(ref="web", name="Loja online")

    channel_switch.request_switch("web", False, period="30m", reason="Loja cheia", actor=None)

    channel.refresh_from_db()
    assert hasattr(channel, "history") and hasattr(channel.history, "latest")
    assert channel.history.latest().history_change_reason == "Loja cheia"


def test_the_commitment_book_explains_each_change(shop):
    row = ConversationalCommitment.objects.create(
        tenant="teste", environment="teste", commitment_id="c1", commitment={},
    )
    assert hasattr(row, "history") and hasattr(row.history, "all")
    assert all(item.history_change_reason for item in row.history.all())

    row.is_open = False
    row.save(update_fields=["is_open"])

    assert row.history.latest().history_change_reason


def test_the_inline_coupon_deletion_fits_the_history_reason(shop):
    from types import SimpleNamespace

    assert hasattr(Coupon, "history"), "o cupom ainda não guarda história"
    coupon = _coupon()
    coupon_pk = coupon.pk
    form = SimpleNamespace(cleaned_data={REASON_FIELD: "x" * 100})
    formset = SimpleNamespace(
        deleted_objects=[coupon],
        save=lambda commit=False: [],
        save_m2m=lambda: None,
    )

    admin.site._registry[Promotion].save_formset(None, form, formset, True)

    assert hasattr(Coupon, "history")
    deleted = Coupon.history.model.objects.get(id=coupon_pk, history_type="-")
    field = Coupon.history.model._meta.get_field("history_change_reason")
    assert len(deleted.history_change_reason) <= field.max_length
