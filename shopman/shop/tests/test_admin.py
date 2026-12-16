"""Tests for shopman.admin — admin registration, extensions, and dashboard."""

from __future__ import annotations

import json
from datetime import date, time
from decimal import Decimal

import pytest
from django import forms
from django.contrib import admin
from django.contrib.auth.models import User
from django.test import Client, RequestFactory
from django.urls import NoReverseMatch, reverse

from shopman.backstage.models import DayClosing, KDSInstance, OperatorAlert
from shopman.shop.models import (
    RuleConfig,
    Shop,
)

# ── Helpers ──────────────────────────────────────────────────────────


@pytest.fixture
def admin_user(db):
    return User.objects.create_superuser("admin", "admin@test.com", "pass")


@pytest.fixture
def rf():
    return RequestFactory()


@pytest.fixture
def shop(db):
    return Shop.objects.create(
        name="Test Shop",
        brand_name="Test",
        short_name="TS",
        primary_color="#C5A55A",
        default_ddd="43",
    )


def _shop_form_data(shop):
    """Build POST data for ShopForm as a QueryDict (mirrors real admin POST).

    ArrayWidget fields (social_links) bind via ``getlist`` → precisam de QueryDict
    com multi-valor, não de um dict simples.
    """
    from django.http import QueryDict

    from shopman.shop.admin.shop import ShopForm

    initial_form = ShopForm(instance=shop)
    data = {}
    list_fields = {"social_links"}  # ArrayWidget → lista de valores
    json_object_fields = {"tracking_copy", "integrations"}

    for name, field in initial_form.fields.items():
        if name == "logo":
            data[name] = ""
            continue
        value = initial_form.initial.get(name)
        if value is None:
            value = field.initial
        if value is None and hasattr(shop, name):
            value = getattr(shop, name)
        if name in list_fields:
            data[name] = list(value or [])
            continue
        if name in json_object_fields:
            data[name] = json.dumps(value or {})
            continue
        if isinstance(field, forms.MultipleChoiceField):
            data[name] = list(value or [])
        elif isinstance(value, time):
            data[name] = value.strftime("%H:%M")
        elif isinstance(value, date):
            data[name] = value.isoformat()
        elif isinstance(value, (dict, list)):
            data[name] = json.dumps(value)
        elif value is None:
            data[name] = ""
        else:
            data[name] = value

    query = QueryDict(mutable=True)
    for name, value in data.items():
        if isinstance(value, list):
            query.setlist(name, value)
        else:
            query[name] = value
    return query


# ── Registration tests ──────────────────────────────────────────────


class TestAdminRegistration:
    """All shopman models are registered in the admin."""

    def test_shop_registered(self, db):
        assert Shop in admin.site._registry

    def test_operator_alert_registered(self, db):
        assert OperatorAlert in admin.site._registry

    def test_kds_instance_registered(self, db):
        assert KDSInstance in admin.site._registry

    def test_day_closing_registered(self, db):
        assert DayClosing in admin.site._registry

    def test_rule_config_registered(self, db):
        assert RuleConfig in admin.site._registry


# ── Shop singleton behavior ─────────────────────────────────────────


class TestShopAdminStorefrontPreview:
    """A loja desacoplada abre fora do Admin sem depender de iframe."""

    def test_readonly_fields_include_storefront_preview(self, db):
        from shopman.shop.models import ShopAppearance

        appearance_admin = admin.site._registry[ShopAppearance]
        assert "storefront_preview" in (appearance_admin.readonly_fields or ())

    def test_change_page_opens_public_storefront_without_iframe(self, db, admin_user, shop, settings):
        settings.SHOPMAN_STOREFRONT_BASE_URL = "https://loja.example.com"
        client = Client()
        client.force_login(admin_user)
        url = reverse("admin:shop_shopappearance_change", args=[shop.pk])
        resp = client.get(url)
        assert resp.status_code == 200
        body = resp.content.decode()
        assert 'href="https://loja.example.com/"' in body
        assert "Abrir loja em nova aba" in body
        assert 'target="_blank"' in body
        assert 'rel="noopener noreferrer"' in body
        assert '<iframe' not in body
        assert 'x-bind:src' not in body
        assert 'Página inicial embutida' not in body
        assert 'Atualizar prévia' not in body

    @pytest.mark.parametrize("station_type,expected", [
        ("prep", "https://kds.example.com/cafe"),
        ("picking", "https://kds.example.com/cafe"),
        ("expedition", "https://gestor.example.com/?columns=expedition"),
    ])
    def test_station_operation_matches_the_runtime_destination(self, db, settings, station_type, expected):
        settings.SHOPMAN_KDS_BASE_URL = "https://kds.example.com/"
        settings.SHOPMAN_ORDERS_BASE_URL = "https://gestor.example.com/"
        station = KDSInstance(ref="cafe", type=station_type)
        html = admin.site._registry[KDSInstance].open_display(station)
        assert f'href="{expected}"' in html

    def test_exit_has_no_dead_kds_link_when_orders_is_not_connected(self, db, settings):
        settings.SHOPMAN_KDS_BASE_URL = "https://kds.example.com"
        settings.SHOPMAN_ORDERS_BASE_URL = ""
        station = KDSInstance(ref="saida", type="expedition")
        assert 'href=' not in admin.site._registry[KDSInstance].open_display(station)


class TestShopAdminOpeningHours:
    def test_change_page_uses_structured_opening_hour_fields(self, db, admin_user, shop):
        client = Client()
        client.force_login(admin_user)
        url = reverse("admin:shop_shopoperation_change", args=[shop.pk])
        resp = client.get(url)
        assert resp.status_code == 200
        assert b'name="opening_hours_wednesday_status"' in resp.content
        assert b'name="opening_hours_wednesday_open"' in resp.content
        assert b'name="opening_hours_wednesday_close"' in resp.content
        assert b'name="opening_hours"' not in resp.content

    @pytest.mark.parametrize(("name", "shown"), [("Test Shop", "Test Shop"), ("", "Test")])
    def test_saving_operation_page_names_the_shop_in_success_message(self, db, admin_user, shop, name, shown):
        """Beta 05/11: salvar o horário dizia 'alterado com sucesso' com o nome vazio ("“”").

        A mensagem do Admin é ``str(obj)``; com o nome fantasia em branco ela saía
        vazia, e a loja tem outros nomes (marca, nome curto) para dizer de quem é.
        """
        from django.contrib.messages import get_messages

        Shop.objects.filter(pk=shop.pk).update(name=name)
        shop.refresh_from_db()
        client = Client()
        client.force_login(admin_user)
        url = reverse("admin:shop_shopoperation_change", args=[shop.pk])
        form = client.get(url).context["adminform"].form
        data = {k: v for k, v in _shop_form_data(shop).lists() if k in form.fields}
        data = {k: (v if len(v) > 1 else v[0]) for k, v in data.items()}
        data["_save"] = "Salvar"
        data["history_change_reason"] = "Ajuste do horário de funcionamento."

        resp = client.post(url, data)

        assert resp.status_code == 302, resp.context["adminform"].form.errors if resp.context else resp
        texts = [str(m) for m in get_messages(resp.wsgi_request)]
        assert texts, "sem mensagem de sucesso"
        assert "“”" not in texts[0]
        assert f">{shown}<" in texts[0]
        shop.refresh_from_db()
        assert shop.name == name

    def test_form_saves_opening_hours_from_day_fields(self, shop):
        from shopman.shop.admin.shop import ShopForm

        shop.opening_hours = {
            "wednesday": {"open": "09:00", "close": "23:00"},
        }
        shop.save(update_fields=["opening_hours"])

        data = _shop_form_data(shop)

        for day in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday"):
            data[f"opening_hours_{day}_status"] = "open"
            data[f"opening_hours_{day}_open"] = "09:00"
            data[f"opening_hours_{day}_close"] = "18:00"
        data["opening_hours_sunday_status"] = "closed"
        data["opening_hours_sunday_open"] = ""
        data["opening_hours_sunday_close"] = ""

        form = ShopForm(data=data, instance=shop)
        assert form.is_valid(), form.errors
        saved = form.save()

        assert saved.opening_hours["wednesday"] == {"open": "09:00", "close": "18:00"}
        assert saved.opening_hours["saturday"] == {"open": "09:00", "close": "18:00"}
        assert saved.opening_hours["sunday"] is None  # dia fechado entra na grade declarada


class TestShopAdminDefaults:
    def test_structured_defaults_fields_live_on_focused_pages(self, db, admin_user, shop):
        client = Client()
        client.force_login(admin_user)
        # Cada domínio na sua própria página (proxy), não num scroll único.
        pages = {
            "shop_shopmenu_change": b'name="defaults_dynamic_collections"',
            "shop_shopordering_change": b'name="defaults_pickup_slot_1_ref"',
            "shop_shopoperation_change": "Próximos feriados para confirmar".encode(),
        }
        for url_name, field in pages.items():
            resp = client.get(reverse(f"admin:{url_name}", args=[shop.pk]))
            assert resp.status_code == 200, url_name
            assert field in resp.content, url_name
            assert b'name="defaults"' not in resp.content, url_name
        # A página base (Loja & contato) não carrega os defaults.
        base = client.get(reverse("admin:shop_shop_change", args=[shop.pk]))
        assert b'name="defaults_pickup_slot_1_ref"' not in base.content


class TestShopAdminCalendar:
    def test_operation_page_uses_canonical_dialog_actions(self, db, admin_user, shop):
        from shopman.shop.models import ShopOperation

        client = Client()
        client.force_login(admin_user)
        response = client.get(reverse("admin:shop_shopoperation_change", args=[shop.pk]))

        assert response.status_code == 200
        assert b"calendar-decision" in response.content
        assert b"calendar-remove" in response.content
        assert "Próximos feriados para confirmar".encode() in response.content
        model_admin = admin.site._registry[ShopOperation]
        assert model_admin.actions_detail == (
            "record_calendar_decision",
            "remove_calendar_decision",
        )

    def test_decision_form_accepts_range_only_for_closure(self, rf):
        from shopman.shop.admin.shop import CalendarDecisionForm

        request = rf.post("/")
        valid = CalendarDecisionForm(
            request,
            data={
                "_form_submitted": "1",
                "starts_on": "2026-12-26",
                "ends_on": "2027-01-05",
                "label": "Férias coletivas",
                "decision": "closed",
                "opens_at": "",
                "closes_at": "",
            },
        )
        assert valid.is_valid(), valid.errors

        invalid = CalendarDecisionForm(
            request,
            data={
                "_form_submitted": "1",
                "starts_on": "2026-12-26",
                "ends_on": "2027-01-05",
                "label": "Férias coletivas",
                "decision": "special",
                "opens_at": "09:00",
                "closes_at": "13:00",
            },
        )
        assert not invalid.is_valid()
        assert "ends_on" in invalid.errors

    def test_open_decision_requires_a_weekly_window(self, rf, shop):
        from shopman.shop.admin.shop import CalendarDecisionForm

        shop.opening_hours = {"monday": {"open": "09:00", "close": "18:00"}}
        shop.save(update_fields=["opening_hours"])
        request = rf.post("/")
        form = CalendarDecisionForm(
            request,
            shop.pk,
            data={
                "_form_submitted": "1",
                "starts_on": "2026-10-04",  # domingo
                "ends_on": "",
                "label": "Abertura excepcional",
                "decision": "open",
                "opens_at": "",
                "closes_at": "",
            },
        )

        assert not form.is_valid()
        assert "decision" in form.errors

    def test_record_action_upserts_special_hours(self, rf, admin_user, shop, monkeypatch):
        from shopman.shop.admin.shop import CalendarDecisionForm
        from shopman.shop.models import ShopOperation

        shop.defaults = {
            "closed_dates": [{"date": "2026-12-25", "label": "Natal", "closed": True}],
            "keep": {"yes": True},
        }
        shop.save(update_fields=["defaults"])
        request = rf.post(
            "/",
            data={
                "_form_submitted": "1",
                "starts_on": "2026-12-25",
                "ends_on": "",
                "label": "Natal",
                "decision": "special",
                "opens_at": "09:00",
                "closes_at": "13:00",
            },
        )
        request.user = admin_user
        form = CalendarDecisionForm(request, shop.pk, data=request.POST)
        assert form.is_valid(), form.errors
        model_admin = admin.site._registry[ShopOperation]
        monkeypatch.setattr(model_admin, "message_user", lambda *args, **kwargs: None)

        response = model_admin.record_calendar_decision(request, object_id=str(shop.pk))

        assert response.status_code == 302
        shop.refresh_from_db()
        assert shop.defaults["keep"] == {"yes": True}
        assert shop.defaults["closed_dates"] == [
            {
                "date": "2026-12-25",
                "label": "Natal",
                "closed": False,
                "open": "09:00",
                "close": "13:00",
            }
        ]

    def _record_decision(self, rf, admin_user, shop, monkeypatch, **fields):
        from shopman.shop.admin.shop import CalendarDecisionForm
        from shopman.shop.models import ShopOperation

        data = {
            "_form_submitted": "1",
            "ends_on": "",
            "label": "Feriado",
            "decision": "closed",
            "opens_at": "",
            "closes_at": "",
            **fields,
        }
        request = rf.post("/", data=data)
        request.user = admin_user
        form = CalendarDecisionForm(request, shop.pk, data=request.POST)
        assert form.is_valid(), form.errors
        model_admin = admin.site._registry[ShopOperation]
        sent = []
        monkeypatch.setattr(
            model_admin,
            "message_user",
            lambda _request, message, level=None, **kwargs: sent.append((level, str(message))),
        )
        response = model_admin.record_calendar_decision(request, object_id=str(shop.pk))
        assert response.status_code == 302
        return sent

    def test_closing_a_day_with_open_orders_warns_and_alerts(self, rf, admin_user, shop, monkeypatch):
        from django.contrib import messages
        from shopman.orderman.models import Order

        Order.objects.create(
            ref="ENC-PAGA", channel_ref="web", status="accepted", total_q=5000,
            data={"delivery_date": "2026-12-24", "payment": {"status": "captured"}},
        )
        Order.objects.create(
            ref="ENC-NOVA", channel_ref="web", status="new", total_q=3000,
            data={"delivery_date": "2026-12-26"},
        )
        Order.objects.create(
            ref="ENC-CANC", channel_ref="web", status="cancelled", total_q=3000,
            data={"delivery_date": "2026-12-24"},
        )
        Order.objects.create(
            ref="ENC-FORA", channel_ref="web", status="accepted", total_q=3000,
            data={"delivery_date": "2026-12-27"},
        )

        sent = self._record_decision(
            rf, admin_user, shop, monkeypatch,
            starts_on="2026-12-24", ends_on="2026-12-26", label="Natal",
        )

        warnings = [text for level, text in sent if level == messages.WARNING]
        assert len(warnings) == 1
        assert "2 pedidos em aberto" in warnings[0]
        assert "ENC-NOVA" in warnings[0] and "ENC-PAGA" in warnings[0]
        assert "ENC-CANC" not in warnings[0] and "ENC-FORA" not in warnings[0]
        assert "—" not in warnings[0]
        alerts = OperatorAlert.objects.filter(type="order_on_closed_day").order_by("order_ref")
        assert [a.order_ref for a in alerts] == ["ENC-NOVA", "ENC-PAGA"]
        assert all(a.audience == "orders" for a in alerts)
        assert "24/12/2026" in alerts.get(order_ref="ENC-PAGA").message
        assert "Dedupe" not in alerts[0].message
        assert Order.objects.get(ref="ENC-PAGA").status == "accepted"
        assert Order.objects.get(ref="ENC-PAGA").data["delivery_date"] == "2026-12-24"

        # Registrar de novo a mesma decisão não duplica o aviso.
        self._record_decision(
            rf, admin_user, shop, monkeypatch,
            starts_on="2026-12-24", ends_on="2026-12-26", label="Natal",
        )
        assert OperatorAlert.objects.filter(type="order_on_closed_day").count() == 2

    def test_opening_a_day_with_orders_does_not_warn(self, rf, admin_user, shop, monkeypatch):
        from django.contrib import messages
        from shopman.orderman.models import Order

        Order.objects.create(
            ref="ENC-ABERTO", channel_ref="web", status="accepted", total_q=5000,
            data={"delivery_date": "2026-12-25"},
        )

        sent = self._record_decision(
            rf, admin_user, shop, monkeypatch,
            starts_on="2026-12-25", decision="special", label="Natal aberto",
            opens_at="09:00", closes_at="13:00",
        )

        assert [level for level, _ in sent] == [messages.SUCCESS]
        assert not OperatorAlert.objects.filter(type="order_on_closed_day").exists()

    def test_form_saves_defaults_from_structured_fields(self, shop):
        from shopman.shop.admin.shop import ShopForm

        shop.defaults = {
            "surface_policy": {"keep": True},
            "menu": {"dynamic_collections": ["featured"]},
            "notifications": {"backend": "console", "customer_phone": "direct"},
            "pickup_slots": [
                {"ref": "slot-legacy", "label": "Legado", "starts_at": "07:00"},
                {"ref": "slot-extra-1", "label": "Extra 1", "starts_at": "19:00"},
                {"ref": "slot-extra-2", "label": "Extra 2", "starts_at": "20:00"},
                {"ref": "slot-extra-3", "label": "Extra 3", "starts_at": "21:00"},
                {"ref": "slot-extra-4", "label": "Extra 4", "starts_at": "22:00"},
                {"ref": "slot-preserved", "label": "Preservado", "starts_at": "23:00"},
            ],
            "pickup_slot_config": {"rounding_minutes": 15, "history_days": 10, "other": "kept"},
            "closed_dates": [
                {"date": "2026-12-25", "label": "Natal antigo"},
                {"from": "2026-01-02", "to": "2026-01-05", "label": "Férias"},
            ],
            "production": {
                "suggestion": {
                    "seasons": {"hot": [12, 1], "mild": [4], "cold": [7]},
                    "high_demand_multiplier": "1.20",
                    "safety_stock_percent": "0.20",
                },
            },
        }
        shop.save(update_fields=["defaults"])

        data = _shop_form_data(shop)
        data.setlist("defaults_dynamic_collections", ["featured", "fresh_from_oven", "new_arrivals"])
        data["defaults_notifications_backend"] = "manychat"
        data["defaults_max_preorder_days"] = "21"
        data["defaults_pickup_rounding_minutes"] = "30"
        data["defaults_pickup_history_days"] = "45"
        data["defaults_pickup_slot_1_ref"] = "slot-09"
        data["defaults_pickup_slot_1_label"] = "A partir das 9h"
        data["defaults_pickup_slot_1_starts_at"] = "09:00"
        data["defaults_pickup_slot_2_ref"] = "slot-12"
        data["defaults_pickup_slot_2_label"] = "A partir das 12h"
        data["defaults_pickup_slot_2_starts_at"] = "12:00"
        data["defaults_closed_date_1_date"] = "2026-12-25"
        data["defaults_closed_date_1_label"] = "Natal"
        data.setlist("defaults_season_hot_months", ["10", "11", "12", "1", "2", "3"])
        data.setlist("defaults_season_mild_months", ["4", "5", "9"])
        data.setlist("defaults_season_cold_months", ["6", "7", "8"])
        data["defaults_high_demand_multiplier"] = "1.30"
        data["defaults_safety_stock_percent"] = "0.15"

        form = ShopForm(data=data, instance=shop)
        assert form.is_valid(), form.errors
        saved = form.save()

        assert saved.defaults["surface_policy"] == {"keep": True}
        assert saved.defaults["menu"]["dynamic_collections"] == [
            "featured",
            "fresh_from_oven",
            "new_arrivals",
        ]
        assert saved.defaults["notifications"] == {"backend": "manychat", "customer_phone": "direct"}
        assert saved.defaults["max_preorder_days"] == 21
        assert saved.defaults["pickup_slots"][:2] == [
            {"ref": "slot-09", "label": "A partir das 9h", "starts_at": "09:00"},
            {"ref": "slot-12", "label": "A partir das 12h", "starts_at": "12:00"},
        ]
        assert saved.defaults["pickup_slots"][-1] == {
            "ref": "slot-preserved",
            "label": "Preservado",
            "starts_at": "23:00",
        }
        assert saved.defaults["pickup_slot_config"] == {
            "rounding_minutes": 30,
            "history_days": 45,
            "other": "kept",
        }
        assert saved.defaults["closed_dates"] == [
            {"date": "2026-12-25", "label": "Natal"},
            {"from": "2026-01-02", "to": "2026-01-05", "label": "Férias"},
        ]
        production_suggestion = saved.defaults["production"]["suggestion"]
        assert production_suggestion["seasons"] == {
            "hot": [1, 2, 3, 10, 11, 12],  # multiselect persiste ordenado
            "mild": [4, 5, 9],
            "cold": [6, 7, 8],
        }
        assert production_suggestion["high_demand_multiplier"] == "1.30"
        assert production_suggestion["safety_stock_percent"] == "0.15"


class TestShopAdminGoogleMerchant:
    """A conta do envio ao Google entra pelo Admin, num diálogo, sem JSON cru."""

    _DATA = {
        "_form_submitted": "1",
        "account_id": "5881119366",
        "data_source_id": "10786369877",
        "content_language": "pt",
        "feed_label": "br",
    }

    def test_integrations_page_shows_action_and_current_values(self, db, admin_user, shop):
        from shopman.shop.models import ShopIntegrations

        shop.defaults = {"google_merchant": {"account_id": "5881119366", "data_source_id": "999"}}
        shop.save(update_fields=["defaults"])
        client = Client()
        client.force_login(admin_user)
        response = client.get(reverse("admin:shop_shopintegrations_change", args=[shop.pk]))

        assert response.status_code == 200
        assert b"google-merchant" in response.content
        assert b"5881119366" in response.content
        assert b"google-merchant-register" in response.content
        assert admin.site._registry[ShopIntegrations].actions_detail == (
            "set_google_merchant",
            "register_google_merchant",
        )

    def test_form_requires_numeric_ids(self, rf, shop):
        from shopman.shop.admin.shop import GoogleMerchantForm

        form = GoogleMerchantForm(
            rf.post("/"), shop.pk, data={**self._DATA, "account_id": "58-811", "data_source_id": ""},
        )
        assert not form.is_valid()
        assert set(form.errors) == {"account_id", "data_source_id"}

    def test_form_opens_with_saved_values(self, rf, shop):
        from shopman.shop.admin.shop import GoogleMerchantForm

        shop.defaults = {"google_merchant": {"account_id": "123", "data_source_id": "456"}}
        shop.save(update_fields=["defaults"])
        form = GoogleMerchantForm(rf.get("/"), shop.pk)
        assert form.fields["account_id"].initial == "123"
        assert form.fields["data_source_id"].initial == "456"
        assert form.fields["content_language"].initial == "pt"
        assert form.fields["feed_label"].initial == "BR"

    def test_store_code_is_saved_and_blank_removes_it(self, rf, admin_user, shop, monkeypatch):
        from shopman.shop.models import ShopIntegrations

        model_admin = admin.site._registry[ShopIntegrations]
        monkeypatch.setattr(model_admin, "message_user", lambda *args, **kwargs: None)
        for code, expected in (("18102236950405822206", "18102236950405822206"), ("", None)):
            request = rf.post("/", data={**self._DATA, "store_code": code})
            request.user = admin_user
            model_admin.set_google_merchant(request, object_id=str(shop.pk))
            shop.refresh_from_db()
            assert shop.defaults["google_merchant"].get("store_code") == expected

    def test_action_merges_into_defaults(self, rf, admin_user, shop, monkeypatch):
        from shopman.shop.adapters.catalog_projection_google import _get_config
        from shopman.shop.models import ShopIntegrations

        shop.defaults = {"google_merchant": {"extra": "fica"}, "keep": {"yes": True}}
        shop.save(update_fields=["defaults"])
        request = rf.post("/", data=self._DATA)
        request.user = admin_user
        model_admin = admin.site._registry[ShopIntegrations]
        monkeypatch.setattr(model_admin, "message_user", lambda *args, **kwargs: None)

        response = model_admin.set_google_merchant(request, object_id=str(shop.pk))

        assert response.status_code == 302
        shop.refresh_from_db()
        assert shop.defaults["keep"] == {"yes": True}
        assert shop.defaults["google_merchant"] == {
            "extra": "fica",
            "account_id": "5881119366",
            "data_source_id": "10786369877",
            "content_language": "pt",
            "feed_label": "BR",
        }
        # É exatamente o que o envio ao Google lê.
        config = _get_config()
        assert config["account_id"] == "5881119366"
        assert config["data_source_id"] == "10786369877"


class TestAddressMapConfirmationAdminToggle:
    FIELD = "defaults_storefront_address_map_confirmation_enabled"

    def test_toggle_is_canonical_unfold_control_on_ordering_page(self, db, admin_user, shop):
        from unfold.widgets import UnfoldBooleanSwitchWidget

        from shopman.shop.admin.shop import _ORDERING_FIELDSETS, _section_form

        form = _section_form(_ORDERING_FIELDSETS)(instance=shop)
        assert isinstance(form.fields[self.FIELD].widget, UnfoldBooleanSwitchWidget)
        assert form.fields[self.FIELD].initial is False

        client = Client()
        client.force_login(admin_user)
        response = client.get(reverse("admin:shop_shopordering_change", args=[shop.pk]))

        assert response.status_code == 200
        assert f'name="{self.FIELD}"'.encode() in response.content
        assert "canário".encode() in response.content

    def test_toggle_round_trip_preserves_other_storefront_defaults(self, shop):
        from shopman.shop.admin.shop import ShopForm

        shop.defaults = {
            "surface_policy": {"keep": True},
            "storefront": {"existing": "preserved"},
        }
        shop.save(update_fields=["defaults"])

        enabled_data = _shop_form_data(shop)
        enabled_data[self.FIELD] = "on"
        enabled_form = ShopForm(data=enabled_data, instance=shop)
        assert enabled_form.is_valid(), enabled_form.errors
        saved = enabled_form.save()

        assert saved.defaults["surface_policy"] == {"keep": True}
        assert saved.defaults["storefront"] == {
            "existing": "preserved",
            "address_map_confirmation_enabled": True,
        }

        disabled_data = _shop_form_data(saved)
        disabled_data.pop(self.FIELD, None)
        disabled_form = ShopForm(data=disabled_data, instance=saved)
        assert disabled_form.is_valid(), disabled_form.errors
        disabled = disabled_form.save()

        assert disabled.defaults["storefront"] == {"existing": "preserved"}
        assert ShopForm(instance=disabled).fields[self.FIELD].initial is False


class TestHideUnavailableAdminToggle:
    FIELD = "defaults_storefront_hide_unavailable_by_default"

    def test_toggle_is_canonical_unfold_switch_on_menu_page(self, db, admin_user, shop):
        from unfold.widgets import UnfoldBooleanSwitchWidget

        from shopman.shop.admin.shop import _MENU_FIELDSETS, _section_form

        form = _section_form(_MENU_FIELDSETS)(instance=shop)
        assert isinstance(form.fields[self.FIELD].widget, UnfoldBooleanSwitchWidget)
        assert form.fields[self.FIELD].initial is False

        client = Client()
        client.force_login(admin_user)
        response = client.get(reverse("admin:shop_shopmenu_change", args=[shop.pk]))

        assert response.status_code == 200
        assert f'name="{self.FIELD}"'.encode() in response.content

    def test_toggle_round_trip_preserves_other_storefront_defaults(self, shop):
        from shopman.shop.admin.shop import ShopForm

        shop.defaults = {"storefront": {"existing": "preserved"}}
        shop.save(update_fields=["defaults"])

        enabled_data = _shop_form_data(shop)
        enabled_data[self.FIELD] = "on"
        enabled_form = ShopForm(data=enabled_data, instance=shop)
        assert enabled_form.is_valid(), enabled_form.errors
        saved = enabled_form.save()
        assert saved.defaults["storefront"] == {
            "existing": "preserved",
            "hide_unavailable_by_default": True,
        }
        assert ShopForm(instance=saved).fields[self.FIELD].initial is True

        disabled_data = _shop_form_data(saved)
        disabled_data.pop(self.FIELD, None)
        disabled_form = ShopForm(data=disabled_data, instance=saved)
        assert disabled_form.is_valid(), disabled_form.errors
        disabled = disabled_form.save()
        assert disabled.defaults["storefront"] == {"existing": "preserved"}


class TestAddressLocationDivergenceAdminConfig:
    MODE = "defaults_storefront_address_location_divergence_mode"

    def test_controls_use_canonical_unfold_widgets_and_start_off(self, shop):
        from unfold.widgets import UnfoldAdminIntegerFieldWidget, UnfoldAdminSelectWidget

        from shopman.shop.admin.shop import ShopForm

        form = ShopForm(instance=shop)
        assert isinstance(form.fields[self.MODE].widget, UnfoldAdminSelectWidget)
        assert isinstance(
            form.fields["defaults_storefront_address_location_divergence_threshold_m"].widget,
            UnfoldAdminIntegerFieldWidget,
        )
        assert form.fields[self.MODE].initial == "off"

    def test_visible_round_trip_preserves_other_storefront_defaults(self, shop):
        from shopman.shop.admin.shop import ShopForm

        shop.defaults = {
            "surface_policy": {"keep": True},
            "storefront": {
                "existing": "preserved",
                "address_map_confirmation_enabled": True,
            },
        }
        shop.save(update_fields=["defaults"])

        enabled_data = _shop_form_data(shop)
        enabled_data[self.MODE] = "visible"
        enabled_form = ShopForm(data=enabled_data, instance=shop)
        assert enabled_form.is_valid(), enabled_form.errors
        saved = enabled_form.save()

        assert saved.defaults["surface_policy"] == {"keep": True}
        assert saved.defaults["storefront"]["existing"] == "preserved"
        assert saved.defaults["storefront"]["address_location_divergence"] == {
            "mode": "visible",
            "threshold_m": 500,
            "max_accuracy_m": 250,
            "maximum_age_ms": 30_000,
            "policy_version": "v1",
        }

        disabled_data = _shop_form_data(saved)
        disabled_data[self.MODE] = "off"
        disabled_form = ShopForm(data=disabled_data, instance=saved)
        assert disabled_form.is_valid(), disabled_form.errors
        disabled = disabled_form.save()

        assert "address_location_divergence" not in disabled.defaults["storefront"]
        assert disabled.defaults["storefront"]["existing"] == "preserved"


class TestShopProductionAdmin:
    def test_change_page_exposes_every_structured_block(self, admin_user, shop):
        client = Client()
        client.force_login(admin_user)

        response = client.get(reverse("admin:shop_shopproduction_change", args=[shop.pk]))

        assert response.status_code == 200
        for field_name in (
            "defaults_season_hot_months",
            "defaults_high_demand_multiplier",
            "defaults_safety_stock_percent",
            "defaults_production_low_yield_threshold",
            "defaults_production_default_max_started_minutes",
            "defaults_production_late_check_cadence_minutes",
            "defaults_sales_silence_minutes",
            "defaults_production_notifications_enabled",
            "defaults_production_notification_severities",
            "defaults_production_panel_delay_tolerance_minutes",
            "defaults_production_panel_confirmed_ttl_minutes",
            "defaults_production_order_match",
        ):
            assert f'name="{field_name}"'.encode() in response.content
        assert b'name="defaults"' not in response.content

    def test_initial_shows_only_stored_overrides(self, shop):
        from shopman.shop.admin.shop import _PRODUCTION_FIELDSETS, _section_form

        shop.defaults = {
            "production": {
                "alerts": {"low_yield_threshold": "0.72"},
                "notifications": {"enabled": False},
                "panel": {"confirmed_ttl_minutes": 55},
                "order_match": "manual",
            }
        }
        shop.save(update_fields=["defaults"])

        form = _section_form(_PRODUCTION_FIELDSETS)(instance=shop)

        assert form.fields["defaults_production_low_yield_threshold"].initial == "0.72"
        assert form.fields["defaults_production_default_max_started_minutes"].initial is None
        assert form.fields["defaults_production_notifications_enabled"].initial == "disabled"
        assert form.fields["defaults_production_panel_confirmed_ttl_minutes"].initial == 55
        assert form.fields["defaults_production_order_match"].initial == "manual"
        assert "herda 240" in form.fields["defaults_production_default_max_started_minutes"].help_text.lower()

    def test_form_saves_every_block_and_preserves_other_domains(self, shop):
        from shopman.shop.admin.shop import _PRODUCTION_FIELDSETS, _section_form

        shop.defaults = {
            "another_domain": {"keep": True},
            "production": {"alerts": {"low_yield_threshold": "0.60"}},
        }
        shop.save(update_fields=["defaults"])
        form_class = _section_form(_PRODUCTION_FIELDSETS)
        form = form_class(
            data={
                "defaults_season_hot_months": ["1", "2"],
                "defaults_season_mild_months": ["3", "4"],
                "defaults_season_cold_months": ["6", "7"],
                "defaults_high_demand_multiplier": "1.25",
                "defaults_safety_stock_percent": "0.10",
                "defaults_production_low_yield_threshold": "0.75",
                "defaults_production_default_max_started_minutes": "180",
                "defaults_production_late_check_cadence_minutes": "0",
                "defaults_sales_silence_minutes": "90",
                "defaults_production_notifications_enabled": "enabled",
                "defaults_production_notification_severities": ["warning", "critical"],
                "defaults_production_panel_delay_tolerance_minutes": "20",
                "defaults_production_panel_confirmed_ttl_minutes": "45",
                "defaults_production_order_match": "earliest_target",
            },
            instance=shop,
        )

        assert form.is_valid(), form.errors
        saved = form.save()
        production = saved.defaults["production"]
        assert saved.defaults["another_domain"] == {"keep": True}
        assert production["suggestion"] == {
            "seasons": {"hot": [1, 2], "mild": [3, 4], "cold": [6, 7]},
            "high_demand_multiplier": "1.25",
            "safety_stock_percent": "0.10",
        }
        assert production["alerts"] == {
            "low_yield_threshold": "0.75",
            "default_max_started_minutes": 180,
            "late_check_cadence_minutes": 0,
        }
        assert production["episodes"] == {"sales_silence_minutes": 90}
        assert production["notifications"] == {
            "enabled": True,
            "severities": ["warning", "critical"],
        }
        assert production["panel"] == {
            "delay_tolerance_minutes": 20,
            "confirmed_ttl_minutes": 45,
        }
        assert production["order_match"] == "earliest_target"

    def test_blank_fields_remove_the_overrides(self, shop):
        from shopman.shop.admin.shop import _PRODUCTION_FIELDSETS, _section_form
        from shopman.shop.production_config import ProductionConfig

        shop.defaults = {
            "production": {
                "alerts": {"low_yield_threshold": "0.50"},
                "notifications": {"enabled": True, "severities": ["critical"]},
                "order_match": "manual",
            }
        }
        shop.save(update_fields=["defaults"])
        form = _section_form(_PRODUCTION_FIELDSETS)(data={}, instance=shop)

        assert form.is_valid(), form.errors
        assert "production" not in form.save().defaults
        resolved = ProductionConfig.from_dict({})
        resolved.validate()
        assert resolved.alerts.low_yield_threshold == "0.80"
        assert resolved.notifications.enabled is False
        assert resolved.order_match == "first_planned"

    def test_unknown_key_already_stored_is_refused_by_name(self, shop):
        """Chave que o bloco não declara não passa calada pelo form: o gestor lê o nome."""
        from shopman.shop.admin.shop import _PRODUCTION_FIELDSETS, _section_form

        shop.defaults = {"production": {"alerts": {"low_yeld_threshold": "0.70"}}}
        shop.save(update_fields=["defaults"])
        form = _section_form(_PRODUCTION_FIELDSETS)(data={}, instance=shop)

        assert not form.is_valid()
        assert "low_yeld_threshold" in str(form.non_field_errors())

    def test_cross_block_validation_rejects_overlapping_seasons(self, shop):
        from shopman.shop.admin.shop import _PRODUCTION_FIELDSETS, _section_form

        form = _section_form(_PRODUCTION_FIELDSETS)(
            data={
                "defaults_season_hot_months": ["1", "2"],
                "defaults_season_mild_months": ["2", "3"],
            },
            instance=shop,
        )

        assert not form.is_valid()
        assert "mesmo mês" in str(form.non_field_errors())


class TestShopAdminLoyaltyDefaults:
    """WP-1 — fidelidade editável como campos estruturados no ShopForm."""

    def test_change_page_uses_structured_loyalty_fields(self, db, admin_user, shop):
        client = Client()
        client.force_login(admin_user)
        resp = client.get(reverse("admin:shop_shoployalty_change", args=[shop.pk]))
        assert resp.status_code == 200
        assert b'name="defaults_loyalty_points_per_real"' in resp.content
        assert b'name="defaults_loyalty_stamps_target"' in resp.content
        assert b'name="defaults_loyalty_tier_silver_threshold"' in resp.content
        assert b'name="defaults_loyalty_tier_platinum_threshold"' in resp.content

    def test_initial_reflects_existing_loyalty_block(self, shop):
        from shopman.shop.admin.shop import ShopForm

        shop.defaults = {
            "loyalty": {
                "points_per_real": 3,
                "stamps_target": 8,
                "tiers": [
                    {"name": "bronze", "threshold": 0},
                    {"name": "silver", "threshold": 250},
                ],
            }
        }
        shop.save(update_fields=["defaults"])

        form = ShopForm(instance=shop)
        assert form.fields["defaults_loyalty_points_per_real"].initial == 3
        assert form.fields["defaults_loyalty_stamps_target"].initial == 8
        assert form.fields["defaults_loyalty_tier_silver_threshold"].initial == 250
        # Tier ausente no bloco fica vazio.
        assert form.fields["defaults_loyalty_tier_gold_threshold"].initial is None

    def test_form_saves_loyalty_from_structured_fields(self, shop):
        from shopman.shop.admin.shop import ShopForm

        data = _shop_form_data(shop)
        data["defaults_loyalty_points_per_real"] = "2"
        data["defaults_loyalty_stamps_target"] = "12"
        data["defaults_loyalty_tier_silver_threshold"] = "400"
        data["defaults_loyalty_tier_gold_threshold"] = "1800"
        data["defaults_loyalty_tier_platinum_threshold"] = "4000"

        form = ShopForm(data=data, instance=shop)
        assert form.is_valid(), form.errors
        saved = form.save()

        assert saved.defaults["loyalty"] == {
            "points_per_real": 2,
            "stamps_target": 12,
            "tiers": [
                {"name": "bronze", "threshold": 0},
                {"name": "silver", "threshold": 400},
                {"name": "gold", "threshold": 1800},
                {"name": "platinum", "threshold": 4000},
            ],
        }

    def test_non_ascending_tiers_rejected(self, shop):
        from shopman.shop.admin.shop import ShopForm

        data = _shop_form_data(shop)
        data["defaults_loyalty_tier_silver_threshold"] = "2000"
        data["defaults_loyalty_tier_gold_threshold"] = "1000"  # menor que prata → erro
        data["defaults_loyalty_tier_platinum_threshold"] = "5000"

        form = ShopForm(data=data, instance=shop)
        assert not form.is_valid()
        assert "defaults_loyalty_tier_gold_threshold" in form.errors


class TestShopAdminPreorderKitchen:
    """``Shop.defaults["preorder_kitchen"]`` editável na página de Pedidos, sem JSON."""

    def test_change_page_shows_preorder_kitchen_fields(self, db, admin_user, shop):
        client = Client()
        client.force_login(admin_user)
        resp = client.get(reverse("admin:shop_shopordering_change", args=[shop.pk]))
        assert resp.status_code == 200
        assert b'name="defaults_preorder_kitchen_lead_minutes"' in resp.content
        assert b'name="defaults_preorder_kitchen_default_prep_minutes"' in resp.content
        assert b'name="defaults_preorder_kitchen_prep_minutes_by_sku"' in resp.content
        assert "Encomenda na Cozinha" in resp.content.decode()

    def test_initial_shows_effective_policy(self, shop):
        from shopman.shop.admin.shop import ShopForm

        shop.defaults = {"preorder_kitchen": {"lead_minutes": 10, "prep_minutes_by_sku": {"BOLO": 90, "BAGUETE": 20}}}
        shop.save(update_fields=["defaults"])

        form = ShopForm(instance=shop)
        assert form.fields["defaults_preorder_kitchen_lead_minutes"].initial == 10
        # Chave ausente mostra o padrão declarado da política.
        assert form.fields["defaults_preorder_kitchen_default_prep_minutes"].initial == 30
        assert form.fields["defaults_preorder_kitchen_prep_minutes_by_sku"].initial == "BAGUETE: 20; BOLO: 90"

    def test_form_saves_policy_into_shop_defaults(self, shop):
        from shopman.offerman.models import Product

        from shopman.shop.admin.shop import ShopForm

        Product.objects.create(sku="BAGUETE", name="Baguete", unit="un", base_price_q=1000)
        Product.objects.create(sku="BOLO", name="Bolo", unit="un", base_price_q=5000)
        shop.defaults = {"preorder_kitchen": {"future_key": "kept"}}
        shop.save(update_fields=["defaults"])
        data = _shop_form_data(shop)
        data["defaults_preorder_kitchen_lead_minutes"] = "20"
        data["defaults_preorder_kitchen_default_prep_minutes"] = "40"
        data["defaults_preorder_kitchen_prep_minutes_by_sku"] = "BAGUETE: 25; BOLO: 90"

        form = ShopForm(data=data, instance=shop)
        assert form.is_valid(), form.errors
        saved = form.save()

        assert saved.defaults["preorder_kitchen"] == {
            "future_key": "kept",
            "lead_minutes": 20,
            "default_prep_minutes": 40,
            "prep_minutes_by_sku": {"BAGUETE": 25, "BOLO": 90},
        }

    def test_blank_fields_save_declared_defaults(self, shop):
        from shopman.shop.admin.shop import ShopForm

        data = _shop_form_data(shop)
        data["defaults_preorder_kitchen_lead_minutes"] = ""
        data["defaults_preorder_kitchen_default_prep_minutes"] = ""
        data["defaults_preorder_kitchen_prep_minutes_by_sku"] = ""

        form = ShopForm(data=data, instance=shop)
        assert form.is_valid(), form.errors
        saved = form.save()

        assert saved.defaults["preorder_kitchen"] == {
            "lead_minutes": 15,
            "default_prep_minutes": 30,
            "prep_minutes_by_sku": {},
        }

    def test_invalid_values_are_refused_with_message(self, shop):
        from shopman.shop.admin.shop import ShopForm

        data = _shop_form_data(shop)
        data["defaults_preorder_kitchen_lead_minutes"] = "-5"
        data["defaults_preorder_kitchen_default_prep_minutes"] = "9999"
        data["defaults_preorder_kitchen_prep_minutes_by_sku"] = "NAO-EXISTE: 20; BAGUETE vinte"

        form = ShopForm(data=data, instance=shop)
        assert not form.is_valid()
        assert "defaults_preorder_kitchen_lead_minutes" in form.errors
        assert "defaults_preorder_kitchen_default_prep_minutes" in form.errors
        errors = " ".join(form.errors["defaults_preorder_kitchen_prep_minutes_by_sku"])
        assert "BAGUETE vinte" in errors
        assert "SKU desconhecido: NAO-EXISTE" in errors
        shop.refresh_from_db()
        assert "preorder_kitchen" not in (shop.defaults or {})

    def test_saving_moves_the_kitchen_arrival_time(self, shop):
        """Combinada às 17h: 16h15 com o padrão; 15h30 depois de 80 min de preparo e 10 de antecedência."""
        from datetime import datetime, timedelta

        from django.core.cache import cache
        from django.utils import timezone
        from shopman.offerman.models import Product
        from shopman.orderman.models import Order, OrderItem

        from shopman.shop.admin.shop import ShopForm
        from shopman.shop.lifecycle import preorder_activation_at

        day = timezone.localdate() + timedelta(days=3)
        Product.objects.create(sku="BOLO", name="Bolo", unit="un", base_price_q=5000)
        order = Order.objects.create(
            ref="ENC-ADMIN", channel_ref="balcao", session_key="sk-enc-admin", status=Order.Status.ACCEPTED,
            total_q=5000, data={"delivery_date": day.isoformat(), "is_preorder": True, "delivery_time_slot": "17:00-17:30"},
        )
        OrderItem.objects.create(order=order, line_id="L0", sku="BOLO", qty=1, unit_price_q=5000, line_total_q=5000)

        def at(hour, minute):
            return timezone.make_aware(datetime.combine(day, time(hour, minute)))

        cache.clear()
        assert preorder_activation_at(order)[0] == at(16, 15)

        data = _shop_form_data(shop)
        data["defaults_preorder_kitchen_lead_minutes"] = "10"
        data["defaults_preorder_kitchen_prep_minutes_by_sku"] = "BOLO: 80"
        form = ShopForm(data=data, instance=shop)
        assert form.is_valid(), form.errors
        form.save()
        cache.clear()

        assert preorder_activation_at(order)[0] == at(15, 30)


class TestShopAdminNoShow:
    """``Shop.defaults["no_show"]`` editável na página de Pedidos, sem JSON."""

    def test_change_page_shows_no_show_fields(self, db, admin_user, shop):
        client = Client()
        client.force_login(admin_user)
        resp = client.get(reverse("admin:shop_shopordering_change", args=[shop.pk]))
        assert resp.status_code == 200
        assert b'name="defaults_no_show_tolerance_minutes"' in resp.content
        assert b'name="defaults_no_show_cutoff_minutes_before_close"' in resp.content
        assert b'name="defaults_no_show_paid_waits_cutoff"' in resp.content
        assert "Pedido não retirado" in resp.content.decode()

    def test_initial_shows_effective_policy(self, shop):
        from shopman.shop.admin.shop import ShopForm

        shop.defaults = {"no_show": {"tolerance_minutes": 30, "paid_waits_cutoff": False}}
        shop.save(update_fields=["defaults"])

        form = ShopForm(instance=shop)
        assert form.fields["defaults_no_show_tolerance_minutes"].initial == 30
        # Chave ausente mostra o padrão declarado da política.
        assert form.fields["defaults_no_show_cutoff_minutes_before_close"].initial == 0
        assert form.fields["defaults_no_show_paid_waits_cutoff"].initial is False

    def test_initial_without_the_block_shows_the_house_rule(self, shop):
        from shopman.shop.admin.shop import ShopForm

        form = ShopForm(instance=shop)
        assert form.fields["defaults_no_show_tolerance_minutes"].initial == 60
        assert form.fields["defaults_no_show_cutoff_minutes_before_close"].initial == 0
        assert form.fields["defaults_no_show_paid_waits_cutoff"].initial is True

    def test_form_saves_policy_into_shop_defaults(self, shop):
        from shopman.shop.admin.shop import ShopForm

        shop.defaults = {"no_show": {"future_key": "kept"}}
        shop.save(update_fields=["defaults"])
        data = _shop_form_data(shop)
        data["defaults_no_show_tolerance_minutes"] = "45"
        data["defaults_no_show_cutoff_minutes_before_close"] = "30"
        data.pop("defaults_no_show_paid_waits_cutoff", None)  # chave desligada não vai no POST

        form = ShopForm(data=data, instance=shop)
        assert form.is_valid(), form.errors
        saved = form.save()

        assert saved.defaults["no_show"] == {
            "future_key": "kept",
            "tolerance_minutes": 45,
            "cutoff_minutes_before_close": 30,
            "paid_waits_cutoff": False,
        }

    def test_blank_fields_save_declared_defaults(self, shop):
        from shopman.shop.admin.shop import ShopForm

        data = _shop_form_data(shop)
        data["defaults_no_show_tolerance_minutes"] = ""
        data["defaults_no_show_cutoff_minutes_before_close"] = ""

        form = ShopForm(data=data, instance=shop)
        assert form.is_valid(), form.errors
        saved = form.save()

        assert saved.defaults["no_show"] == {
            "tolerance_minutes": 60,
            "cutoff_minutes_before_close": 0,
            "paid_waits_cutoff": True,
        }

    def test_invalid_values_are_refused(self, shop):
        from shopman.shop.admin.shop import ShopForm

        data = _shop_form_data(shop)
        data["defaults_no_show_tolerance_minutes"] = "-5"
        data["defaults_no_show_cutoff_minutes_before_close"] = "99999"

        form = ShopForm(data=data, instance=shop)
        assert not form.is_valid()
        assert "defaults_no_show_tolerance_minutes" in form.errors
        assert "defaults_no_show_cutoff_minutes_before_close" in form.errors
        shop.refresh_from_db()
        assert "no_show" not in (shop.defaults or {})

    def test_saving_moves_the_time_the_gesture_releases(self, shop):
        from shopman.shop.admin.shop import ShopForm
        from shopman.shop.policies.no_show_policy import resolve_no_show_policy

        assert resolve_no_show_policy().tolerance_minutes == 60

        data = _shop_form_data(shop)
        data["defaults_no_show_tolerance_minutes"] = "20"
        form = ShopForm(data=data, instance=shop)
        assert form.is_valid(), form.errors
        form.save()

        assert resolve_no_show_policy().tolerance_minutes == 20


class TestShopAdminPurchaseDefaults:
    """Política de reposição de Compras editável como campos estruturados no ShopForm."""

    def test_change_page_uses_structured_purchase_fields(self, db, admin_user, shop):
        client = Client()
        client.force_login(admin_user)
        resp = client.get(reverse("admin:shop_shoppurchase_change", args=[shop.pk]))
        assert resp.status_code == 200
        assert b'name="defaults_purchase_consumption_window_days"' in resp.content
        assert b'name="defaults_purchase_review_period_days"' in resp.content
        assert b'name="defaults_purchase_safety_days"' in resp.content
        assert b'name="defaults_purchase_min_lead_time_days"' in resp.content
        assert b'name="defaults_purchase_lead_time_history_days"' in resp.content
        assert b'name="defaults_purchase_lead_time_max_days"' in resp.content
        assert b'name="defaults_purchase_resale_markup_pct"' in resp.content
        assert b'name="defaults_purchase_resale_markup_by_collection"' in resp.content
        assert b'name="defaults_purchase_receive_position_resale"' in resp.content
        assert b'name="defaults_purchase_receive_position_material"' in resp.content

    def test_initial_reflects_existing_purchase_block(self, shop):
        from shopman.shop.admin.shop import ShopForm

        shop.defaults = {"purchase": {"review_period_days": 5, "safety_days": 0}}
        shop.save(update_fields=["defaults"])

        form = ShopForm(instance=shop)
        assert form.fields["defaults_purchase_review_period_days"].initial == 5
        assert form.fields["defaults_purchase_safety_days"].initial == 0
        # Chave ausente no bloco mostra o default efetivo (dataclass).
        assert form.fields["defaults_purchase_consumption_window_days"].initial == 14
        assert form.fields["defaults_purchase_lead_time_history_days"].initial == 120

    def test_form_saves_purchase_from_structured_fields(self, shop):
        from shopman.shop.admin.shop import ShopForm

        data = _shop_form_data(shop)
        data["defaults_purchase_consumption_window_days"] = "21"
        data["defaults_purchase_review_period_days"] = "7"
        data["defaults_purchase_safety_days"] = "0"
        data["defaults_purchase_min_lead_time_days"] = "2"
        data["defaults_purchase_lead_time_history_days"] = "90"
        data["defaults_purchase_lead_time_max_days"] = "30"

        form = ShopForm(data=data, instance=shop)
        assert form.is_valid(), form.errors
        saved = form.save()

        assert saved.defaults["purchase"] == {
            "consumption_window_days": 21,
            "review_period_days": 7,
            "safety_days": 0,
            "min_lead_time_days": 2,
            "lead_time_history_days": 90,
            "lead_time_max_days": 30,
            # Markup da revenda mora no mesmo bloco; em branco = padrão (50%).
            "resale_markup_pct": 50,
            "resale_markup_by_collection": {},
        }

    def test_form_saves_resale_markup_by_category(self, shop):
        from shopman.offerman.models import Collection

        from shopman.shop.admin.shop import ShopForm

        Collection.objects.create(ref="mercearia", name="Mercearia")
        Collection.objects.create(ref="frios", name="Frios")
        data = _shop_form_data(shop)
        data["defaults_purchase_resale_markup_pct"] = "60"
        data["defaults_purchase_resale_markup_by_collection"] = "mercearia: 70; frios: 100"

        form = ShopForm(data=data, instance=shop)
        assert form.is_valid(), form.errors
        saved = form.save()

        assert saved.defaults["purchase"]["resale_markup_pct"] == 60
        assert saved.defaults["purchase"]["resale_markup_by_collection"] == {"mercearia": 70, "frios": 100}
        again = ShopForm(instance=saved)
        assert again.fields["defaults_purchase_resale_markup_by_collection"].initial == "frios: 100; mercearia: 70"

    def test_form_saves_receive_positions_by_role(self, shop):
        from shopman.stockman.models import Position, PositionKind

        from shopman.shop.admin.shop import ShopForm

        Position.objects.create(ref="prateleira", name="Prateleira", kind=PositionKind.PHYSICAL, is_saleable=True)
        Position.objects.create(ref="deposito", name="Depósito", kind=PositionKind.PHYSICAL, is_saleable=False)
        data = _shop_form_data(shop)
        data["defaults_purchase_receive_position_resale"] = "prateleira"
        data["defaults_purchase_receive_position_material"] = ""

        form = ShopForm(data=data, instance=shop)
        assert form.is_valid(), form.errors
        saved = form.save()

        assert saved.defaults["purchase"]["receive_position_resale"] == "prateleira"
        assert "receive_position_material" not in saved.defaults["purchase"]
        # O insumo só oferece posição que não vende.
        choices = dict(ShopForm(instance=saved).fields["defaults_purchase_receive_position_material"].choices)
        assert "deposito" in choices and "prateleira" not in choices

    def test_resale_markup_with_unknown_category_or_bad_value_is_refused(self, shop):
        from shopman.shop.admin.shop import ShopForm

        data = _shop_form_data(shop)
        data["defaults_purchase_resale_markup_by_collection"] = "nao-existe: 50; mercearia sessenta"

        form = ShopForm(data=data, instance=shop)
        assert not form.is_valid()
        errors = " ".join(form.errors["defaults_purchase_resale_markup_by_collection"])
        assert "mercearia sessenta" in errors
        assert "nao-existe" in errors

    def test_lead_time_ceiling_below_floor_rejected(self, shop):
        from shopman.shop.admin.shop import ShopForm

        data = _shop_form_data(shop)
        data["defaults_purchase_min_lead_time_days"] = "10"
        data["defaults_purchase_lead_time_max_days"] = "5"  # teto abaixo do piso → erro

        form = ShopForm(data=data, instance=shop)
        assert not form.is_valid()
        assert "defaults_purchase_lead_time_max_days" in form.errors

    def test_projection_reads_saved_policy(self, shop):
        from shopman.backstage.projections.purchase import _purchase_policy
        from shopman.shop.admin.shop import ShopForm

        data = _shop_form_data(shop)
        data["defaults_purchase_review_period_days"] = "6"
        form = ShopForm(data=data, instance=shop)
        assert form.is_valid(), form.errors
        form.save()

        assert _purchase_policy()["review_period_days"] == 6


class TestGuestmanLoyaltyAdminUnfold:
    """WP-4 — admins guestman config-adjacentes ficam em Unfold (guarda)."""

    def test_loyalty_and_group_admins_are_unfold(self, db):
        from shopman.guestman.contrib.loyalty.models import LoyaltyAccount
        from shopman.guestman.models import PriceTier
        from unfold.admin import ModelAdmin as UnfoldModelAdmin

        for model in (LoyaltyAccount, PriceTier):
            registered = admin.site._registry.get(model)
            assert registered is not None, f"{model.__name__} não registrado"
            assert isinstance(registered, UnfoldModelAdmin), (
                f"{model.__name__} não está em Unfold: {type(registered).__module__}"
            )

    def test_loyalty_transaction_history_stays_unfold_inside_the_account(self, db):
        """A tela avulsa de transações saiu na curadoria (WP-ADM-R1): o extrato de
        pontos vive sob a conta. A guarda contra degradação para admin vanilla
        acompanha o dado — o inline também precisa ser Unfold."""
        from shopman.guestman.contrib.loyalty.models import LoyaltyAccount
        from unfold.admin import TabularInline as UnfoldTabularInline

        account_admin = admin.site._registry[LoyaltyAccount]
        transaction_inlines = [
            inline for inline in account_admin.inlines if inline.model.__name__ == "LoyaltyTransaction"
        ]

        assert transaction_inlines, "o extrato de pontos sumiu da conta de fidelidade"
        assert issubclass(transaction_inlines[0], UnfoldTabularInline)


class TestShopIntegrationsForm:
    """WP-D1 — seleção de adapters tipada (dropdowns) em Shop.integrations."""

    def test_saves_nested_adapter_selection(self, shop):
        from shopman.shop.admin.shop import _INTEGRATIONS_FIELDSETS, _section_form

        Form = _section_form(_INTEGRATIONS_FIELDSETS)
        form = Form(
            data={
                "integrations_payment_pix": "shopman.shop.adapters.payment_efi",
                "integrations_payment_card": "shopman.shop.adapters.payment_stripe",
                "integrations_notification_default": "shopman.shop.adapters.notification_manychat",
                "integrations_fiscal": "",
            },
            instance=shop,
        )
        assert form.is_valid(), form.errors
        saved = form.save()
        saved.refresh_from_db()
        assert saved.integrations["payment"]["pix"] == "shopman.shop.adapters.payment_efi"
        assert saved.integrations["payment"]["card"] == "shopman.shop.adapters.payment_stripe"
        assert saved.integrations["notification"]["default"] == ("shopman.shop.adapters.notification_manychat")
        assert "fiscal" not in saved.integrations

    def test_initial_reflects_stored_integrations(self, shop):
        from shopman.shop.admin.shop import _INTEGRATIONS_FIELDSETS, _section_form

        shop.integrations = {"payment": {"pix": "shopman.shop.adapters.payment_efi"}}
        shop.save(update_fields=["integrations"])
        Form = _section_form(_INTEGRATIONS_FIELDSETS)
        form = Form(instance=shop)
        assert form.fields["integrations_payment_pix"].initial == ("shopman.shop.adapters.payment_efi")

    def test_other_domains_preserved_on_save(self, shop):
        from shopman.shop.admin.shop import _INTEGRATIONS_FIELDSETS, _section_form

        shop.defaults = {"pos": {"discount_approval_threshold_q": 500}}
        shop.save(update_fields=["defaults"])
        Form = _section_form(_INTEGRATIONS_FIELDSETS)
        form = Form(
            data={
                "integrations_payment_pix": "shopman.shop.adapters.payment_mock",
                "integrations_payment_card": "",
                "integrations_notification_default": "",
                "integrations_fiscal": "",
            },
            instance=shop,
        )
        assert form.is_valid(), form.errors
        saved = form.save()
        saved.refresh_from_db()
        assert saved.defaults["pos"]["discount_approval_threshold_q"] == 500
        assert saved.integrations["payment"]["pix"] == "shopman.shop.adapters.payment_mock"


class TestMarketingWhatsappMinimumAudiencePolicy:
    """Decisão do dono (17/09): o mínimo de elegíveis da campanha de WhatsApp é do Admin.

    Mora em ``Shop.defaults["marketing"]["whatsapp_minimum_audience"]``, editado na
    página "Integrações". Padrão 1; aceito a partir de 1; a aprovação lê daqui.
    """

    FIELD = "defaults_marketing_whatsapp_minimum_audience"

    @staticmethod
    def _integrations_data(**overrides):
        data = {
            "integrations_payment_pix": "",
            "integrations_payment_card": "",
            "integrations_notification_default": "",
            "integrations_fiscal": "",
            "defaults_marketing_whatsapp_minimum_audience": "",
            "history_change_reason": "Ajuste da política de marketing.",
        }
        data.update(overrides)
        return data

    @staticmethod
    def _form(shop, data=None):
        from shopman.shop.admin.shop import _INTEGRATIONS_FIELDSETS, _section_form

        Form = _section_form(_INTEGRATIONS_FIELDSETS)
        return Form(data=data, instance=shop) if data is not None else Form(instance=shop)

    def test_field_lives_on_the_integrations_page_with_the_reason(self, shop):
        field = self._form(shop).fields[self.FIELD]

        assert field.required is False
        assert field.min_value == 1
        assert "mire uma pessoa só" in field.help_text
        assert "canário" in field.help_text
        assert "Começa em 1 de propósito" in field.help_text

    def test_saves_the_configured_minimum_and_the_approval_reads_it(self, shop):
        from shopman.shop.marketing_policy import resolve_marketing_policy

        shop.defaults = {"pos": {"discount_approval_threshold_q": 500}}
        shop.save(update_fields=["defaults"])
        form = self._form(shop, self._integrations_data(**{self.FIELD: "3"}))

        assert form.is_valid(), form.errors
        saved = form.save()
        saved.refresh_from_db()

        assert saved.defaults["marketing"] == {"whatsapp_minimum_audience": 3}
        assert saved.defaults["pos"] == {"discount_approval_threshold_q": 500}
        assert resolve_marketing_policy().whatsapp_minimum_audience == 3
        assert self._form(saved).fields[self.FIELD].initial == 3

    def test_blank_removes_the_key_and_the_default_is_one(self, shop):
        from shopman.shop.marketing_policy import resolve_marketing_policy

        shop.defaults = {"marketing": {"whatsapp_minimum_audience": 5}}
        shop.save(update_fields=["defaults"])
        form = self._form(shop, self._integrations_data())

        assert form.is_valid(), form.errors
        saved = form.save()
        saved.refresh_from_db()

        assert "marketing" not in saved.defaults
        assert resolve_marketing_policy().whatsapp_minimum_audience == 1

    @pytest.mark.parametrize(
        ("raw", "message"),
        [
            ("0", "O mínimo aceito é 1 pessoa"),
            ("-4", "O mínimo aceito é 1 pessoa"),
            ("dez", "Informe um número inteiro de pessoas"),
            ("2.5", "Informe um número inteiro de pessoas"),
        ],
    )
    def test_invalid_values_are_refused_in_portuguese(self, shop, raw, message):
        form = self._form(shop, self._integrations_data(**{self.FIELD: raw}))

        assert not form.is_valid()
        assert any(message in error for error in form.errors[self.FIELD])

    def test_admin_change_is_recorded_with_who_and_when(self, db, admin_user, shop):
        from django.contrib.admin.models import LogEntry

        client = Client()
        client.force_login(admin_user)
        url = reverse("admin:shop_shopintegrations_change", args=[shop.pk])

        page = client.get(url)
        assert page.status_code == 200
        assert f'name="{self.FIELD}"'.encode() in page.content
        assert b'placeholder="1"' in page.content

        response = client.post(url, self._integrations_data(**{self.FIELD: "4"}))

        assert response.status_code == 302, getattr(response, "context_data", None)
        shop.refresh_from_db()
        assert shop.defaults["marketing"]["whatsapp_minimum_audience"] == 4
        entry = LogEntry.objects.get(object_id=str(shop.pk), content_type__model="shopintegrations")
        assert entry.user_id == admin_user.pk
        assert entry.action_time is not None
        assert "Mínimo de pessoas elegíveis numa campanha de WhatsApp" in entry.get_change_message()

        refused = client.post(url, self._integrations_data(**{self.FIELD: "0"}))
        assert refused.status_code == 200
        assert "O mínimo aceito é 1 pessoa".encode() in refused.content
        shop.refresh_from_db()
        assert shop.defaults["marketing"]["whatsapp_minimum_audience"] == 4


class TestMarketingCeremonyThresholdPolicy:
    """Decisão do dono (17/09): "2% da base de clientes. Ou threshold para gasto, o que
    chegar primeiro. ponto. Tudo ajustável via admin, claro."

    Os cinco ajustes moram em ``Shop.defaults["marketing"]`` e são editados na página
    "Integrações", com a base viva e a conta ao lado. Ver ADR-032.
    """

    FIELDS = (
        "defaults_marketing_ceremony_audience_percent",
        "defaults_marketing_ceremony_spend_limit_q",
        "defaults_marketing_direct_message_cost_q",
        "defaults_marketing_ceremony_recipient_floor",
        "defaults_marketing_ceremony_dual_control_multiple",
    )

    @staticmethod
    def _integrations_data(**overrides):
        data = {
            "integrations_payment_pix": "",
            "integrations_payment_card": "",
            "integrations_notification_default": "",
            "integrations_fiscal": "",
            "defaults_marketing_whatsapp_minimum_audience": "",
            "defaults_marketing_ceremony_audience_percent": "",
            "defaults_marketing_ceremony_spend_limit_q": "",
            "defaults_marketing_direct_message_cost_q": "",
            "defaults_marketing_ceremony_recipient_floor": "",
            "defaults_marketing_ceremony_dual_control_multiple": "",
        }
        data.update(overrides)
        return data

    @staticmethod
    def _form(shop, data=None):
        from shopman.shop.admin.shop import _INTEGRATIONS_FIELDSETS, _section_form

        Form = _section_form(_INTEGRATIONS_FIELDSETS)
        return Form(data=data, instance=shop) if data is not None else Form(instance=shop)

    def test_every_knob_lives_on_the_integrations_page(self, shop):
        fields = self._form(shop).fields

        for name in self.FIELDS:
            assert name in fields, name
            assert fields[name].required is False
        # O que é palpite diz que é palpite na própria tela — é assim que o gestor sabe
        # o que precisa conferir com o contrato dele.
        assert "⚠️ Palpite" in fields["defaults_marketing_direct_message_cost_q"].help_text
        assert "⚠️ Palpite" in fields["defaults_marketing_ceremony_spend_limit_q"].help_text
        assert "⚠️ Palpite" in fields["defaults_marketing_ceremony_recipient_floor"].help_text

    def test_saving_stores_the_five_knobs_and_the_policy_reads_them(self, shop):
        from shopman.shop.marketing_policy import resolve_marketing_policy

        form = self._form(shop, self._integrations_data(
            defaults_marketing_ceremony_audience_percent="5",
            defaults_marketing_ceremony_spend_limit_q="120.50",
            defaults_marketing_direct_message_cost_q="0.09",
            defaults_marketing_ceremony_recipient_floor="15",
            defaults_marketing_ceremony_dual_control_multiple="4",
        ))

        assert form.is_valid(), form.errors
        saved = form.save()
        saved.refresh_from_db()

        assert saved.defaults["marketing"] == {
            "ceremony_audience_percent": "5",
            "ceremony_spend_limit_q": 12_050,
            "direct_message_cost_q": 9,
            "ceremony_recipient_floor": 15,
            "ceremony_dual_control_multiple": 4,
        }
        policy = resolve_marketing_policy()
        assert policy.ceremony_audience_percent == Decimal("5")
        assert policy.ceremony_spend_limit_q == 12_050
        threshold = policy.ceremony_threshold(2_000)
        assert (threshold.typed, threshold.dual_control) == (100, 400)

    def test_blank_removes_the_keys_and_the_defaults_come_back(self, shop):
        from shopman.shop.marketing_policy import (
            DEFAULT_CEREMONY_AUDIENCE_PERCENT,
            resolve_marketing_policy,
        )

        shop.defaults = {"marketing": {"ceremony_audience_percent": "9"}}
        shop.save(update_fields=["defaults"])
        form = self._form(shop, self._integrations_data())

        assert form.is_valid(), form.errors
        saved = form.save()
        saved.refresh_from_db()

        assert "marketing" not in saved.defaults
        assert resolve_marketing_policy().ceremony_audience_percent == DEFAULT_CEREMONY_AUDIENCE_PERCENT

    def test_the_page_shows_the_live_base_next_to_the_knobs(self, db, admin_user, shop):
        """O número vivo ao lado do ajuste: "2%" não quer dizer nada sem a base."""
        from shopman.guestman.models import Customer

        Customer.objects.create(ref="CLI-ADMIN-1", first_name="Ana", phone="+5543999990101")
        Customer.objects.create(ref="CLI-ADMIN-2", first_name="Bia", phone="+5543999990102")
        Customer.objects.create(
            ref="CLI-ADMIN-3", first_name="Cida", phone="+5543999990103", is_active=False
        )
        client = Client()
        client.force_login(admin_user)

        page = client.get(reverse("admin:shop_shopintegrations_change", args=[shop.pk]))

        assert page.status_code == 200
        body = page.content.decode()
        assert "Cerimônia do disparo" in body
        # Duas pessoas: a terceira foi esquecida e sai da base.
        assert "2 pessoas no cadastro ativo" in body
        # E a conta inteira, para conferir de olho em vez de de fé.
        assert "a partir de 10 pessoas" in body
        assert "o piso (a base ainda é pequena para a fatia)" in body
        assert "não cria cadastro" in body


class TestMarketingPolicyResolution:
    def test_absent_block_or_key_is_one(self):
        from shopman.shop.marketing_policy import MarketingPolicy

        assert MarketingPolicy.from_defaults(None).whatsapp_minimum_audience == 1
        assert MarketingPolicy.from_defaults({}).whatsapp_minimum_audience == 1
        assert MarketingPolicy.from_defaults({"marketing": {}}).whatsapp_minimum_audience == 1

    def test_configured_integer_wins(self):
        from shopman.shop.marketing_policy import MarketingPolicy

        policy = MarketingPolicy.from_defaults({"marketing": {"whatsapp_minimum_audience": 7}})

        assert policy.whatsapp_minimum_audience == 7

    @pytest.mark.parametrize("raw", [0, -3, "5", 2.5, True])
    def test_value_outside_the_admin_contract_falls_back_loudly(self, raw, caplog):
        import logging

        from shopman.shop.marketing_policy import MarketingPolicy

        policy_logger = logging.getLogger("shopman.shop.marketing_policy")
        policy_logger.addHandler(caplog.handler)
        try:
            with caplog.at_level(logging.WARNING, logger="shopman.shop.marketing_policy"):
                policy = MarketingPolicy.from_defaults({"marketing": {"whatsapp_minimum_audience": raw}})
        finally:
            policy_logger.removeHandler(caplog.handler)

        assert policy.whatsapp_minimum_audience == 1
        assert any("whatsapp_minimum_audience_invalid" in r.getMessage() for r in caplog.records)


class TestOperatorCapacityLimits:
    """Pedido do dono (17/09): avisar quando os apps passarem de X% da capacidade.

    Os limites moram em ``Shop.defaults["operator_capacity"]``, editados na página
    "Integrações" (seção própria). Padrão 75/90/5; crítico acima da atenção.
    """

    ATTENTION = "defaults_operator_capacity_attention_percent"
    CRITICAL = "defaults_operator_capacity_critical_percent"
    SUSTAIN = "defaults_operator_capacity_sustain_minutes"

    @classmethod
    def _data(cls, **overrides):
        data = TestMarketingWhatsappMinimumAudiencePolicy._integrations_data()
        data.update({cls.ATTENTION: "", cls.CRITICAL: "", cls.SUSTAIN: ""})
        data.update(overrides)
        return data

    @staticmethod
    def _form(shop, data=None):
        return TestMarketingWhatsappMinimumAudiencePolicy._form(shop, data)

    def test_fields_live_in_their_own_section_of_the_integrations_page(self, shop):
        from shopman.shop.admin.shop import _INTEGRATIONS_FIELDSETS

        titles = [title for title, _ in _INTEGRATIONS_FIELDSETS]
        assert "Capacidade dos apps de operação" in titles
        fields = self._form(shop).fields
        assert fields[self.ATTENTION].required is False
        assert (fields[self.ATTENTION].min_value, fields[self.ATTENTION].max_value) == (1, 100)
        assert (fields[self.SUSTAIN].min_value, fields[self.SUSTAIN].max_value) == (1, 60)
        assert "não vira alarme" in fields[self.SUSTAIN].help_text

    def test_saves_the_limits_and_the_monitor_reads_them(self, shop):
        from django.core.cache import cache

        from shopman.shop.operator_capacity_policy import resolve_operator_capacity_policy

        shop.defaults = {"pos": {"discount_approval_threshold_q": 500}}
        shop.save(update_fields=["defaults"])
        form = self._form(shop, self._data(**{self.ATTENTION: "70", self.CRITICAL: "85", self.SUSTAIN: "3"}))

        assert form.is_valid(), form.errors
        saved = form.save()
        saved.refresh_from_db()
        cache.clear()

        assert saved.defaults["operator_capacity"] == {
            "attention_percent": 70,
            "critical_percent": 85,
            "sustain_minutes": 3,
        }
        assert saved.defaults["pos"] == {"discount_approval_threshold_q": 500}
        assert resolve_operator_capacity_policy().as_payload() == {
            "attention_percent": 70,
            "critical_percent": 85,
            "sustain_minutes": 3,
        }
        assert self._form(saved).fields[self.CRITICAL].initial == 85

    def test_blank_removes_the_block_and_the_defaults_apply(self, shop):
        from django.core.cache import cache

        from shopman.shop.operator_capacity_policy import resolve_operator_capacity_policy

        shop.defaults = {"operator_capacity": {"critical_percent": 95}}
        shop.save(update_fields=["defaults"])
        form = self._form(shop, self._data())

        assert form.is_valid(), form.errors
        saved = form.save()
        saved.refresh_from_db()
        cache.clear()

        assert "operator_capacity" not in saved.defaults
        assert resolve_operator_capacity_policy().as_payload() == {
            "attention_percent": 75,
            "critical_percent": 90,
            "sustain_minutes": 5,
        }

    @pytest.mark.parametrize(
        ("overrides", "field", "message"),
        [
            ({"defaults_operator_capacity_critical_percent": "70"}, "CRITICAL", "precisa ser maior que a atenção (75%)"),
            (
                {"defaults_operator_capacity_attention_percent": "90", "defaults_operator_capacity_critical_percent": "90"},
                "CRITICAL",
                "precisa ser maior que a atenção (90%)",
            ),
            ({"defaults_operator_capacity_attention_percent": "0"}, "ATTENTION", "O menor percentual aceito é 1%"),
            ({"defaults_operator_capacity_critical_percent": "120"}, "CRITICAL", "O maior percentual aceito é 100%"),
            ({"defaults_operator_capacity_sustain_minutes": "90"}, "SUSTAIN", "O máximo é 60 minutos"),
            ({"defaults_operator_capacity_sustain_minutes": "dois"}, "SUSTAIN", "Informe um número inteiro de minutos"),
        ],
    )
    def test_invalid_values_are_refused_in_portuguese(self, shop, overrides, field, message):
        form = self._form(shop, self._data(**overrides))

        assert not form.is_valid()
        assert any(message in error for error in form.errors[getattr(self, field)])

    def test_admin_change_is_recorded_with_who_and_when(self, db, admin_user, shop):
        from django.contrib.admin.models import LogEntry

        client = Client()
        client.force_login(admin_user)
        url = reverse("admin:shop_shopintegrations_change", args=[shop.pk])

        page = client.get(url)
        assert page.status_code == 200
        assert f'name="{self.CRITICAL}"'.encode() in page.content
        assert b'placeholder="90"' in page.content
        assert "Capacidade dos apps de operação".encode() in page.content

        response = client.post(url, self._data(**{self.CRITICAL: "88"}))

        assert response.status_code == 302, getattr(response, "context_data", None)
        shop.refresh_from_db()
        assert shop.defaults["operator_capacity"] == {"critical_percent": 88}
        entry = LogEntry.objects.get(object_id=str(shop.pk), content_type__model="shopintegrations")
        assert entry.user_id == admin_user.pk
        assert "Crítico a partir de (% da capacidade)" in entry.get_change_message()


class TestOperatorCapacityAlertTypeIsRegistered:
    def test_the_admin_column_shows_a_sentence_not_the_slug(self, db):
        alert = OperatorAlert.objects.create(
            type="operator_capacity_critical",
            severity="critical",
            message="Apps do chão de loja: acima de 90% da capacidade há 5 min.",
        )
        assert alert.get_type_display() == "Apps de operação no limite da capacidade"
        assert alert.audience == "operations"


class TestPosDiscountThresholdPolicy:
    """WP-5 — limiar de aprovação de desconto do PDV vira política da loja."""

    def test_form_saves_threshold_to_pos_defaults(self, shop):
        from shopman.shop.admin.shop import ShopForm

        data = _shop_form_data(shop)
        data["defaults_pos_discount_approval_threshold_q"] = "5.00"
        form = ShopForm(data=data, instance=shop)
        assert form.is_valid(), form.errors
        saved = form.save()
        assert saved.defaults["pos"]["discount_approval_threshold_q"] == 500

    def test_blank_inherits_deploy_default(self, shop):
        from shopman.shop.admin.shop import ShopForm

        shop.defaults = {"pos": {"discount_approval_threshold_q": 500}}
        shop.save(update_fields=["defaults"])
        data = _shop_form_data(shop)
        data["defaults_pos_discount_approval_threshold_q"] = ""
        form = ShopForm(data=data, instance=shop)
        assert form.is_valid(), form.errors
        saved = form.save()
        assert "pos" not in saved.defaults

    def test_resolver_prefers_shop_then_setting(self, shop, settings):
        from django.core.cache import cache

        from shopman.backstage.projections.pos import _discount_approval_threshold_q
        from shopman.shop.models import Shop

        settings.SHOPMAN_POS_DISCOUNT_APPROVAL_THRESHOLD_Q = 1000
        # Sem bloco pos → herda deploy default.
        Shop.objects.update(defaults={})
        cache.clear()
        assert _discount_approval_threshold_q() == 1000

        shop.defaults = {"pos": {"discount_approval_threshold_q": 0}}
        shop.save()
        cache.clear()
        # 0 é valor explícito (todo desconto exige aprovação), não "ausente".
        assert _discount_approval_threshold_q() == 0


class TestPosLateFiscalEmissionPolicy:
    """Até quando a emissão avulsa de NFC-e vale — política da loja, no Admin."""

    def test_form_saves_days_to_pos_defaults(self, shop):
        from shopman.shop.admin.shop import ShopForm
        from shopman.shop.services import fiscal

        data = _shop_form_data(shop)
        data["defaults_pos_late_fiscal_emission_days"] = "2"
        form = ShopForm(data=data, instance=shop)
        assert form.is_valid(), form.errors
        saved = form.save()
        assert saved.defaults["pos"]["late_fiscal_emission_days"] == 2
        assert fiscal.late_emission_days() == 2

    def test_blank_means_same_day(self, shop):
        from shopman.shop.admin.shop import ShopForm
        from shopman.shop.services import fiscal

        shop.defaults = {"pos": {"late_fiscal_emission_days": 3}}
        shop.save(update_fields=["defaults"])
        data = _shop_form_data(shop)
        data["defaults_pos_late_fiscal_emission_days"] = ""
        form = ShopForm(data=data, instance=shop)
        assert form.is_valid(), form.errors
        saved = form.save()
        assert "pos" not in saved.defaults
        assert fiscal.late_emission_days() == 0

    def test_negative_is_refused(self, shop):
        from shopman.shop.admin.shop import ShopForm

        data = _shop_form_data(shop)
        data["defaults_pos_late_fiscal_emission_days"] = "-1"
        assert not ShopForm(data=data, instance=shop).is_valid()

    def test_field_lives_on_the_pos_page(self):
        from shopman.shop.admin.shop import _POS_FIELDSETS

        fields = [f for _, opts in _POS_FIELDSETS for f in opts["fields"]]
        assert "defaults_pos_late_fiscal_emission_days" in fields


class TestRunningLowDefault:
    """Quando o item está acabando (DEV-2026-077): o padrão da loja, no Admin."""

    def test_form_saves_the_percent(self, shop):
        from shopman.shop.admin.shop import ShopForm
        from shopman.shop.services import running_low

        data = _shop_form_data(shop)
        data["defaults_running_low_percent"] = "30"
        form = ShopForm(data=data, instance=shop)
        assert form.is_valid(), form.errors
        saved = form.save()
        assert saved.defaults["running_low"] == {"percent": 30}
        from django.core.cache import cache

        cache.clear()
        assert running_low.shop_default_percent() == 30

    def test_blank_falls_back_to_twenty(self, shop):
        from shopman.shop.admin.shop import ShopForm
        from shopman.shop.services import running_low

        shop.defaults = {"running_low": {"percent": 50}}
        shop.save(update_fields=["defaults"])
        data = _shop_form_data(shop)
        assert str(data["defaults_running_low_percent"]) == "50"
        data["defaults_running_low_percent"] = ""
        form = ShopForm(data=data, instance=shop)
        assert form.is_valid(), form.errors
        saved = form.save()
        assert "running_low" not in saved.defaults
        from django.core.cache import cache

        cache.clear()
        assert running_low.shop_default_percent() == 20

    def test_out_of_range_is_refused(self, shop):
        from shopman.shop.admin.shop import ShopForm

        for raw in ("101", "-1"):
            data = _shop_form_data(shop)
            data["defaults_running_low_percent"] = raw
            assert not ShopForm(data=data, instance=shop).is_valid()

    def test_field_lives_on_the_pos_page(self):
        from shopman.shop.admin.shop import _POS_FIELDSETS

        fields = [f for _, opts in _POS_FIELDSETS for f in opts["fields"]]
        assert "defaults_running_low_percent" in fields


class TestCashTolerancePolicy:
    """Tolerância do caixa (decisão do dono, 04/10/2026): % do dinheiro do dia, piso e teto."""

    def test_form_saves_tolerance_to_pos_defaults(self, shop):
        from shopman.backstage.services import cash_tolerance
        from shopman.shop.admin.shop import ShopForm

        data = _shop_form_data(shop)
        data["defaults_pos_cash_tolerance_percent"] = "1"
        data["defaults_pos_cash_tolerance_min"] = "3.00"
        data["defaults_pos_cash_tolerance_max"] = "15"
        form = ShopForm(data=data, instance=shop)
        assert form.is_valid(), form.errors
        saved = form.save()
        assert saved.defaults["pos"]["cash_tolerance"] == {"percent": "1", "min_q": 300, "max_q": 1500}
        assert cash_tolerance.shop_policy().tolerance_q(100_000) == 1000

    def test_blank_means_owner_default(self, shop):
        from shopman.backstage.services import cash_tolerance
        from shopman.shop.admin.shop import ShopForm

        shop.defaults = {"pos": {"cash_tolerance": {"percent": "2"}}}
        shop.save(update_fields=["defaults"])
        data = _shop_form_data(shop)
        for key in ("percent", "min", "max"):
            data[f"defaults_pos_cash_tolerance_{key}"] = ""
        form = ShopForm(data=data, instance=shop)
        assert form.is_valid(), form.errors
        saved = form.save()
        assert "cash_tolerance" not in (saved.defaults.get("pos") or {})
        assert cash_tolerance.shop_policy() == cash_tolerance.TolerancePolicy()


class TestCashDifferenceAudience:
    """Quem vê a diferença do caixa (dono, 30/11/2026): só o dono por padrão, configurável."""

    def test_default_is_owner_only(self, shop):
        from shopman.backstage.permissions import cash_difference_audience
        from shopman.shop.admin.shop import ShopForm

        form = ShopForm(instance=shop)
        assert form.fields["defaults_pos_cash_difference_audience"].initial == "owner"
        assert cash_difference_audience() == "owner"

    def test_form_opens_to_closers_and_back(self, shop):
        from shopman.backstage.permissions import cash_difference_audience
        from shopman.shop.admin.shop import ShopForm

        data = _shop_form_data(shop)
        data["defaults_pos_cash_difference_audience"] = "owner_and_closers"
        form = ShopForm(data=data, instance=shop)
        assert form.is_valid(), form.errors
        saved = form.save()
        assert saved.defaults["pos"]["cash_difference_audience"] == "owner_and_closers"
        assert cash_difference_audience() == "owner_and_closers"

        data = _shop_form_data(saved)
        data["defaults_pos_cash_difference_audience"] = "owner"
        form = ShopForm(data=data, instance=saved)
        assert form.is_valid(), form.errors
        saved = form.save()
        assert "cash_difference_audience" not in (saved.defaults.get("pos") or {})
        assert cash_difference_audience() == "owner"

    def test_field_lives_on_the_pos_page(self):
        from shopman.shop.admin.shop import _POS_FIELDSETS

        fields = [f for _, opts in _POS_FIELDSETS for f in opts["fields"]]
        assert "defaults_pos_cash_difference_audience" in fields

    def test_fields_live_on_the_pos_page(self):
        from django.contrib.admin.utils import flatten_fieldsets

        from shopman.shop.admin.shop import _POS_FIELDSETS

        fields = flatten_fieldsets(_POS_FIELDSETS)
        for name in ("percent", "min", "max"):
            assert f"defaults_pos_cash_tolerance_{name}" in fields


class TestStockAlertCooldownPolicy:
    """WP-5b — cooldown de alerta de estoque vira política da loja."""

    def test_form_saves_cooldown_to_stock_alerts(self, shop):
        from shopman.shop.admin.shop import ShopForm

        data = _shop_form_data(shop)
        data["defaults_stock_alert_cooldown_minutes"] = "120"
        form = ShopForm(data=data, instance=shop)
        assert form.is_valid(), form.errors
        saved = form.save()
        assert saved.defaults["stock_alerts"]["cooldown_minutes"] == 120

    def test_blank_inherits_deploy_default(self, shop):
        from shopman.shop.admin.shop import ShopForm

        shop.defaults = {"stock_alerts": {"cooldown_minutes": 30}}
        shop.save(update_fields=["defaults"])
        data = _shop_form_data(shop)
        data["defaults_stock_alert_cooldown_minutes"] = ""
        form = ShopForm(data=data, instance=shop)
        assert form.is_valid(), form.errors
        saved = form.save()
        assert "stock_alerts" not in saved.defaults

    def test_resolver_reads_shop_then_setting(self, shop, settings):
        from django.core.cache import cache
        from shopman.stockman.contrib.alerts.conf import get_alert_cooldown_minutes

        from shopman.shop.models import Shop

        settings.STOCKMAN_ALERT_COOLDOWN_MINUTES = 90
        # Sem bloco → herda deploy default.
        Shop.objects.update(defaults={})
        cache.clear()
        assert get_alert_cooldown_minutes() == 90

        shop.defaults = {"stock_alerts": {"cooldown_minutes": 15}}
        shop.save()
        cache.clear()
        assert get_alert_cooldown_minutes() == 15


class TestRuleConfigTypedParams:
    """WP-3 — params de regras conhecidas editados como campos tipados."""

    @pytest.fixture
    def happy_hour_rule(self, db):
        return RuleConfig.objects.create(
            ref="happy_hour",
            rule_path="shopman.shop.rules.pricing.HappyHourRule",
            label="Hora da Xepa",
            params={"discount_percent": 25, "start": "17:30", "end": "18:00"},
            priority=65,
        )

    def test_form_exposes_typed_fields_for_known_rule(self, happy_hour_rule):
        from shopman.shop.admin.rules import RuleConfigForm

        form = RuleConfigForm(instance=happy_hour_rule)
        assert "params" not in form.fields
        assert form.fields["param_discount_percent"].initial == 25
        assert form.fields["param_start"].initial == "17:30"
        assert form.fields["param_end"].initial == "18:00"

    def test_form_saves_typed_fields_back_to_params(self, happy_hour_rule):
        from shopman.shop.admin.rules import RuleConfigForm

        data = {
            "ref": "happy_hour",
            "rule_path": "shopman.shop.rules.pricing.HappyHourRule",
            "label": "Hora da Xepa",
            "enabled": "on",
            "priority": "65",
            "param_discount_percent": "30",
            "param_start": "17:00",
            "param_end": "19:00",
        }
        form = RuleConfigForm(data=data, instance=happy_hour_rule)
        assert form.is_valid(), form.errors
        saved = form.save()
        assert saved.params == {"discount_percent": 30, "start": "17:00", "end": "19:00"}

    def test_form_preserves_extra_param_keys(self, db):
        from shopman.shop.admin.rules import RuleConfigForm

        rule = RuleConfig.objects.create(
            ref="happy_hour",
            rule_path="shopman.shop.rules.pricing.HappyHourRule",
            label="Hora da Xepa",
            params={"discount_percent": 25, "start": "17:30", "end": "18:00", "legacy_flag": "x"},
            priority=65,
        )
        data = {
            "ref": "happy_hour",
            "rule_path": "shopman.shop.rules.pricing.HappyHourRule",
            "label": "Hora da Xepa",
            "enabled": "on",
            "priority": "65",
            "param_discount_percent": "30",
            "param_start": "17:30",
            "param_end": "18:00",
        }
        form = RuleConfigForm(data=data, instance=rule)
        assert form.is_valid(), form.errors
        saved = form.save()
        assert saved.params == {
            "discount_percent": 30,
            "start": "17:30",
            "end": "18:00",
            "legacy_flag": "x",
        }

    def test_happy_hour_rejects_inverted_window(self, happy_hour_rule):
        from shopman.shop.admin.rules import RuleConfigForm

        data = {
            "ref": "happy_hour",
            "rule_path": "shopman.shop.rules.pricing.HappyHourRule",
            "label": "Hora da Xepa",
            "enabled": "on",
            "priority": "65",
            "param_discount_percent": "25",
            "param_start": "19:00",
            "param_end": "17:00",
        }
        form = RuleConfigForm(data=data, instance=happy_hour_rule)
        assert not form.is_valid()
        assert "param_end" in form.errors

    def test_unknown_rule_keeps_raw_json_params(self, db):
        from shopman.shop.admin.rules import RuleConfigForm

        rule = RuleConfig.objects.create(
            ref="business_hours",
            rule_path="shopman.shop.rules.validation.BusinessHoursRule",
            label="Horário de Funcionamento",
            params={},
            priority=10,
        )
        form = RuleConfigForm(instance=rule)
        assert "params" in form.fields
        assert "param_discount_percent" not in form.fields


class TestSocialLinksArrayWidget:
    """WP-8 — social_links editado como lista (ArrayWidget), persiste lista."""

    def test_roundtrip_saves_list(self, shop):
        from shopman.shop.admin.shop import ShopForm

        data = _shop_form_data(shop)
        data.setlist(
            "social_links",
            [
                "https://instagram.com/nelson",
                "https://wa.me/5543999998888",
            ],
        )
        form = ShopForm(data=data, instance=shop)
        assert form.is_valid(), form.errors
        saved = form.save()
        assert saved.social_links == [
            "https://instagram.com/nelson",
            "https://wa.me/5543999998888",
        ]

    def test_empty_saves_empty_list(self, shop):
        from shopman.shop.admin.shop import ShopForm

        data = _shop_form_data(shop)
        data.setlist("social_links", [])
        form = ShopForm(data=data, instance=shop)
        assert form.is_valid(), form.errors
        saved = form.save()
        assert saved.social_links == []


class TestProxyPagesIsolation:
    """WP-7 — salvar uma página focada NÃO apaga os outros domínios."""

    def test_saving_loyalty_page_preserves_pos_and_rules(self, shop):
        from shopman.shop.admin.shop import _LOYALTY_FIELDSETS, _section_form

        shop.defaults = {
            "loyalty": {"points_per_real": 1, "stamps_target": 10, "tiers": [{"name": "bronze", "threshold": 0}]},
            "pos": {"discount_approval_threshold_q": 500},
            "rules": {"minimum_order_q": 1500},
        }
        shop.save(update_fields=["defaults"])

        LoyaltyForm = _section_form(_LOYALTY_FIELDSETS)
        bound = LoyaltyForm(instance=shop)
        # só os campos de fidelidade existem nesta página
        assert "defaults_pos_discount_approval_threshold_q" not in bound.fields
        data = {name: ("" if field.initial is None else field.initial) for name, field in bound.fields.items()}
        data["defaults_loyalty_points_per_real"] = "3"

        form = LoyaltyForm(data=data, instance=shop)
        assert form.is_valid(), form.errors
        saved = form.save()

        assert saved.defaults["loyalty"]["points_per_real"] == 3
        # Outros domínios intactos.
        assert saved.defaults["pos"]["discount_approval_threshold_q"] == 500
        assert saved.defaults["rules"]["minimum_order_q"] == 1500

    def test_proxy_pages_registered(self, db):
        from shopman.shop.models import (
            ShopAppearance,
            ShopIntegrations,
            ShopLoyalty,
            ShopMenu,
            ShopOperation,
            ShopOrdering,
            ShopPos,
            ShopProduction,
            ShopPurchase,
            ShopSearch,
        )

        for model in (
            ShopAppearance,
            ShopOperation,
            ShopMenu,
            ShopOrdering,
            ShopLoyalty,
            ShopPurchase,
            ShopPos,
            ShopProduction,
            ShopIntegrations,
            ShopSearch,
        ):
            assert model in admin.site._registry


class TestShopAdminSingleton:
    def test_has_add_permission_when_empty(self, db, rf, admin_user):
        shop_admin = admin.site._registry[Shop]
        request = rf.get("/admin/shopman/shop/")
        request.user = admin_user
        assert shop_admin.has_add_permission(request) is True

    def test_has_add_permission_when_exists(self, shop, rf, admin_user):
        shop_admin = admin.site._registry[Shop]
        request = rf.get("/admin/shopman/shop/")
        request.user = admin_user
        assert shop_admin.has_add_permission(request) is False

    def test_has_delete_permission_always_false(self, shop, rf, admin_user):
        shop_admin = admin.site._registry[Shop]
        request = rf.get("/admin/shopman/shop/")
        request.user = admin_user
        assert shop_admin.has_delete_permission(request) is False
        assert shop_admin.has_delete_permission(request, obj=shop) is False


# ── DayClosing readonly behavior ────────────────────────────────────


class TestDayClosingAdmin:
    def test_no_change_permission(self, db, rf, admin_user):
        closing_admin = admin.site._registry[DayClosing]
        request = rf.get("/admin/shopman/dayclosing/")
        request.user = admin_user
        assert closing_admin.has_change_permission(request) is False

    def test_no_delete_permission(self, db, rf, admin_user):
        closing_admin = admin.site._registry[DayClosing]
        request = rf.get("/admin/shopman/dayclosing/")
        request.user = admin_user
        assert closing_admin.has_delete_permission(request) is False


# ── OperatorAlert admin ─────────────────────────────────────────────


class TestOperatorAlertAdmin:
    def test_list_display_fields(self, db):
        alert_admin = admin.site._registry[OperatorAlert]
        assert "type" in alert_admin.list_display
        # Severity/acknowledged are surfaced as badges (não a coluna crua duplicada).
        assert "severity_badge" in alert_admin.list_display
        assert "acknowledged_badge" in alert_admin.list_display

    def test_no_acknowledge_actions(self, db):
        # Ack operacional vive no Gestor (AlertsBell); o Admin é trilha readonly.
        alert_admin = admin.site._registry[OperatorAlert]
        assert not (alert_admin.actions or [])
        assert not (alert_admin.actions_row or [])


# ── Order admin extensions ──────────────────────────────────────────


class TestOrderAdminExtensions:
    def test_order_has_fulfillment_inline(self, db):
        from shopman.orderman.admin import FulfillmentOrderInline
        from shopman.orderman.models import Order

        if Order not in admin.site._registry:
            pytest.skip("Order not registered in admin")

        order_admin_cls = type(admin.site._registry[Order])
        assert FulfillmentOrderInline in (order_admin_cls.inlines or [])

    def test_order_has_payment_info(self, db):
        from shopman.orderman.models import Order

        if Order not in admin.site._registry:
            pytest.skip("Order not registered in admin")

        order_admin_cls = type(admin.site._registry[Order])
        assert "payment_info" in (order_admin_cls.readonly_fields or ())


class TestProductAdminExtension:
    def test_product_has_allows_next_day_sale(self, db):
        from shopman.offerman.models import Product

        if Product not in admin.site._registry:
            pytest.skip("Product not registered in admin")

        product_admin_cls = type(admin.site._registry[Product])
        fieldsets = product_admin_cls.fieldsets or []
        for title, opts in fieldsets:
            if title == "Configuração":
                assert "allows_next_day_sale" in opts["fields"]
                return
        pytest.skip("Configuração fieldset not found")


class TestBatchAdminExtension:
    def test_batch_has_supplier_filter(self, db):
        from shopman.stockman.contrib.admin_unfold.admin import SupplierFilter
        from shopman.stockman.models import Batch

        if Batch not in admin.site._registry:
            pytest.skip("Batch not registered in admin")

        batch_admin_cls = type(admin.site._registry[Batch])
        assert SupplierFilter in (batch_admin_cls.list_filter or [])

    def test_batch_has_expiry_filter(self, db):
        from shopman.stockman.contrib.admin_unfold.admin import ExpiryStatusFilter
        from shopman.stockman.models import Batch

        if Batch not in admin.site._registry:
            pytest.skip("Batch not registered in admin")

        batch_admin_cls = type(admin.site._registry[Batch])
        assert ExpiryStatusFilter in (batch_admin_cls.list_filter or [])


# ── Dashboard callback ──────────────────────────────────────────────


class TestDashboardCallback:
    """O dashboard fala com um usuário: os cards seguem a permissão de cada tela.

    Aqui o request é do superusuário (vê tudo); quem alcança o quê é assunto de
    ``shopman/backstage/tests/test_admin_dashboard_permissions.py``.
    """

    @staticmethod
    def _request(username="root-admin-dashboard"):
        from django.contrib.auth import get_user_model

        request = RequestFactory().get("/admin/")
        request.user = get_user_model().objects.create_superuser(username, password="x")
        return request

    def test_returns_config_audit_and_alerts_context(self, db):
        from shopman.backstage.admin.dashboard import dashboard_callback

        context = {}
        result = dashboard_callback(self._request(), context)

        assert "config_links" in result
        assert "audit_links" in result
        assert "omotenashi_health" in result
        assert "kpi_stock_alerts" in result
        assert "kpi_operator_alerts" in result
        assert "table_estoque_baixo" in result
        assert "operator_alerts" in result

    def test_no_live_operation_widgets(self, db):
        """Operação ao vivo (pedidos, produção) mora nos apps Nuxt, não aqui."""
        from shopman.backstage.admin.dashboard import dashboard_callback

        result = dashboard_callback(self._request("root-no-live"), {})

        for gone in (
            "order_summary",
            "revenue",
            "production",
            "chart_pedidos_status",
            "chart_vendas_7dias",
            "table_pedidos_pendentes",
            "recent_orders",
            "table_recentes",
            "table_producao",
            "table_sugestao_producao",
        ):
            assert gone not in result

    def test_config_links_resolve(self, db):
        from shopman.backstage.admin.dashboard import dashboard_callback

        result = dashboard_callback(self._request("root-links"), {})

        for link in result["config_links"] + result["audit_links"]:
            assert link["url"].startswith("/admin/")


class TestProductionBackstageRoutes:
    def test_operator_console_legacy_routes_do_not_exist(self, db):
        for route_name in (
            "backstage:production",
            "backstage:production_dashboard",
            "backstage:production_reports",
            "backstage:production_action",
            "backstage:production_void",
            "backstage:bulk_create_work_orders",
            "backstage:production_work_order_commitments",
        ):
            with pytest.raises(NoReverseMatch):
                reverse(route_name)

    def test_admin_console_production_routes_removed(self, db):
        # WP-ADM-7d: o console Admin de produção saiu; a superfície canônica é
        # o Produção (surfaces/production-nuxt) sobre api/v1/backstage/production/*.
        for route_name in (
            "admin_console_production",
            "admin_console_production_planning",
            "admin_console_production_dashboard",
            "admin_console_production_reports",
            "admin_console_production_weighing",
            "admin_console_production_work_order_commitments",
            "admin_console_production_bulk_create",
        ):
            with pytest.raises(NoReverseMatch):
                reverse(route_name)

    def test_canonical_production_routes_are_headless_api(self, db):
        assert reverse("api-backstage-production-reports") == "/api/v1/backstage/production/reports/"
        assert reverse("api-backstage-production-management") == "/api/v1/backstage/production/management/"
        assert reverse("api-backstage-production-blind-map") == "/api/v1/backstage/production/weighing/blind-map/"
