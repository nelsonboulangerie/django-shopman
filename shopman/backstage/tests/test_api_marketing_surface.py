"""Contrato da superfície Campanha (surfaces/marketing-nuxt).

O que este arquivo protege, em ordem de importância:

1. **Os gates.** Capabilities separam leitura, edição, decisão, publicação,
   teste e configuração. Staff comum não publica.
2. **Anúncio que já saiu não se reescreve.** Editar o corpo depois de publicado
   seria mentira retroativa sobre o que o cliente leu.
3. **As chaves que o Nuxt lê.** Se a projection mudar de forma, o app quebra em
   silêncio; aqui quebra em vermelho.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils import timezone
from shopman.offerman.models import Product
from shopman.orderman.models import Directive

from shopman.shop.models import (
    Announcement,
    AnnouncementStatus,
    AnnouncementTemplate,
    AudienceSnapshot,
    Campaign,
    Coupon,
    MarketingAuditEvent,
    MarketingCommandReceipt,
    MarketingContentArtifact,
    MarketingOutbox,
    Promotion,
)

pytestmark = pytest.mark.django_db

User = get_user_model()

BOARD_URL = "/api/v1/backstage/marketing/"
RULES_URL = "/api/v1/backstage/marketing/rules/"
TEMPLATES_URL = "/api/v1/backstage/marketing/templates/"
OPTIONS_URL = "/api/v1/backstage/marketing/options/"
OFFERS_URL = "/api/v1/backstage/marketing/offers/"


def offer_url(ref: str) -> str:
    return f"{OFFERS_URL}{ref}/"


HISTORY_URL = "/api/v1/backstage/marketing/history/"
PREVIEW_URL = "/api/v1/backstage/marketing/preview/"


# Conteúdo público só aprova com link absoluto (MKT-20): a loja tem endereço de site.
@pytest.fixture(autouse=True)
def _loja_com_endereco(settings):
    settings.SHOPMAN_STOREFRONT_BASE_URL = "https://loja.example.com"


@pytest.fixture
def gestor():
    user = User.objects.create_user(username="marketing", password="x", is_staff=True)
    user.user_permissions.add(
        *Permission.objects.filter(
            codename__in={
                "view_marketing",
                "edit_marketing_campaigns",
                "edit_marketing_templates",
                "preview_marketing_audience",
                "approve_marketing_announcements",
                "publish_marketing_announcements",
                "fire_marketing_campaigns",
                "send_marketing_test",
                "configure_marketing_platforms",
            }
        )
    )
    return user


@pytest.fixture
def template():
    return AnnouncementTemplate.objects.create(name="Fornada", body="{{product_name}} disponível a partir das 10h!")


@pytest.fixture
def rule(template):
    return Campaign.objects.create(
        name="Fornada de pães",
        trigger="production_finished",
        template=template,
        platforms=["instagram", "google_business"],
        audience_rules={"favorites": True},
    )


def _post(rule, template, *, status=AnnouncementStatus.PENDING_REVIEW, **kwargs) -> Announcement:
    defaults = {
        "content": {
            "body": "Croissant disponível a partir das 10h",
            "hashtags": ["padaria"],
            "image_url": "/media/croissant.jpg",
            "link": "https://loja.example.com/produto/cro",
        },
        "platforms": ["instagram", "google_business"],
        "audience": {"favorites": 12, "alerts": 3, "total": 15},
        "trigger_context": {"sku": "CRO-001"},
    }
    return Announcement.objects.create(rule=rule, template=template, status=status, **{**defaults, **kwargs})


def _confirmed_post(client, url: str, payload: dict, *, key: str):
    """Exercise the operator contract without inventing confirmation facts client-side."""

    response = client.post(
        url,
        data=payload,
        content_type="application/json",
        HTTP_IDEMPOTENCY_KEY=key,
    )
    if response.status_code != 428:
        return response
    confirmation = response.json()["confirmation"]
    if confirmation["step_up"] != "none":
        method = confirmation["step_up"]
        credential = "x" if method == "password" else "000000"
        stepped = client.post(
            "/api/v1/backstage/marketing/security/step-up/",
            data={"method": method, "credential": credential},
            content_type="application/json",
        )
        assert stepped.status_code == 200
    return client.post(
        url,
        data={
            **payload,
            "confirmation_token": confirmation["token"],
            "typed_confirmation": confirmation["typed_phrase"],
        },
        content_type="application/json",
        HTTP_IDEMPOTENCY_KEY=key,
    )


# ── Gate ─────────────────────────────────────────────────────────────


class TestGate:
    def test_anonymous_is_rejected(self, client):
        assert client.get(BOARD_URL).status_code == 401

    def test_anonymous_cannot_manage_offers(self, client):
        assert client.get(OFFERS_URL).status_code == 401
        assert client.post(OFFERS_URL, data={}, content_type="application/json").status_code == 401
        assert client.patch(offer_url("oferta"), data={}, content_type="application/json").status_code == 401

    def test_staff_without_permission_is_rejected(self, client):
        User.objects.create_user(username="caixa", password="x", is_staff=True)
        client.login(username="caixa", password="x")
        assert client.get(BOARD_URL).status_code == 403
        assert client.get(OFFERS_URL).status_code == 403
        assert client.post(OFFERS_URL, data={}, content_type="application/json").status_code == 403
        assert client.patch(offer_url("oferta"), data={}, content_type="application/json").status_code == 403

    def test_manager_with_permission_gets_the_board(self, client, gestor):
        client.force_login(gestor)
        assert client.get(BOARD_URL).status_code == 200

    def test_staff_without_permission_cannot_approve(self, client, rule, template):
        announcement = _post(rule, template)
        User.objects.create_user(username="caixa", password="x", is_staff=True)
        client.login(username="caixa", password="x")
        response = _confirmed_post(
            client,
            f"/api/v1/backstage/marketing/announcements/{announcement.pk}/approve/",
            {"base_version": 1, "publish_mode": "now"},
            key="legacy-contract-replaced-0001",
        )
        assert response.status_code == 403
        announcement.refresh_from_db()
        assert announcement.status == AnnouncementStatus.PENDING_REVIEW


# ── Painel ───────────────────────────────────────────────────────────


class TestBoard:
    def test_pending_post_carries_the_keys_the_surface_reads(self, client, gestor, rule, template):
        suggested = timezone.localtime(timezone.now() + timedelta(hours=2))
        _post(rule, template, publish_at=suggested)
        client.force_login(gestor)

        board = client.get(BOARD_URL).json()["board"]

        assert board["stats"]["pending_count"] == 1
        assert board["shop_timezone"] == "America/Sao_Paulo"
        card = board["pending"][0]
        assert card["body"] == "Croissant disponível a partir das 10h"
        assert card["audience_total"] == 15
        assert card["rule_name"] == "Fornada de pães"
        assert card["platform_content"] == {}
        assert card["sku"] == "CRO-001"
        assert datetime.fromisoformat(card["scheduled_for"]) == suggested
        assert [r["platform"] for r in card["platform_results"]] == [
            "instagram",
            "google_business",
        ]

    def test_expiry_never_reads_zero_while_the_card_is_still_actionable(
        self,
        client,
        gestor,
        rule,
        template,
    ):
        _post(rule, template, expires_at=timezone.now() + timedelta(seconds=30))
        client.force_login(gestor)

        card = client.get(BOARD_URL).json()["board"]["pending"][0]

        assert card["expires_in_minutes"] == 1

    def test_expired_pending_post_leaves_the_board(self, client, gestor, rule, template):
        """Anúncio vencido não pede decisão: propaganda velha destrói confiança."""
        _post(rule, template, expires_at=timezone.now() - timezone.timedelta(minutes=1))
        client.force_login(gestor)

        board = client.get(BOARD_URL).json()["board"]
        assert board["pending"] == []
        assert board["stats"]["pending_count"] == 0

    def test_history_lists_what_went_out(self, client, gestor, rule, template):
        _post(rule, template, status=AnnouncementStatus.PUBLISHED, published_at=timezone.now())
        _post(rule, template)  # pendente não é histórico
        client.force_login(gestor)

        announcements = client.get(HISTORY_URL).json()["announcements"]
        assert len(announcements) == 1
        assert announcements[0]["status"] == AnnouncementStatus.PUBLISHED

    def test_result_states_remain_reachable_for_inline_recovery(self, client, gestor, rule, template):
        visible = (
            AnnouncementStatus.APPROVED,
            AnnouncementStatus.SETTLED,
            AnnouncementStatus.CANCELLED,
            AnnouncementStatus.EXPIRED,
        )
        posts = [_post(rule, template, status=state) for state in visible]
        _post(rule, template)  # pending review belongs only to the decision queue
        client.force_login(gestor)

        history = client.get(HISTORY_URL)
        board = client.get(BOARD_URL)

        assert history.status_code == board.status_code == 200
        expected = {post.pk for post in posts}
        assert {item["pk"] for item in history.json()["announcements"]} == expected
        assert {item["pk"] for item in board.json()["board"]["recent"]} == expected


# ── Decisão sobre o announcement ─────────────────────────────────────────────


class TestPostDecision:
    def test_approve_dispatches_the_post(self, client, gestor, rule, template):
        announcement = _post(rule, template)
        client.force_login(gestor)

        response = _confirmed_post(
            client,
            f"/api/v1/backstage/marketing/announcements/{announcement.pk}/approve/",
            {"base_version": 1, "publish_mode": "now"},
            key="approve-dispatch-contract-0001",
        )

        assert response.status_code == 200
        announcement.refresh_from_db()
        assert announcement.status in (
            AnnouncementStatus.APPROVED,
            AnnouncementStatus.PUBLISHING,
            AnnouncementStatus.PUBLISHED,
        )
        assert announcement.approved_by_id == gestor.pk

    def test_approval_points_an_unsafe_image_back_to_the_exact_field(self, client, gestor, rule, template):
        announcement = _post(rule, template)
        client.force_login(gestor)

        response = _confirmed_post(
            client,
            f"/api/v1/backstage/marketing/announcements/{announcement.pk}/approve/",
            {
                "base_version": 1,
                "publish_mode": "now",
                "image_url": "https://169.254.169.254/latest/meta-data",
            },
            key="approve-private-media-contract",
        )

        assert response.status_code == 422
        assert response.json()["code"] == "marketing_media_private_host"
        assert "content.image_url" in response.json()["field_errors"]
        assert MarketingContentArtifact.objects.count() == 0
        assert MarketingOutbox.objects.count() == 0
        announcement.refresh_from_db()
        assert announcement.status == AnnouncementStatus.PENDING_REVIEW

    def test_v2_approval_returns_one_receipt_and_only_durable_outbox(self, client, gestor, rule, template):
        announcement = _post(rule, template)
        client.force_login(gestor)
        url = f"/api/v1/backstage/marketing/announcements/{announcement.pk}/approve/"
        payload = {
            "base_version": 1,
            "publish_mode": "now",
            "body": "Croissant revisado",
            "hashtags": ["feitohoje"],
            "platforms": ["instagram", "google_business"],
        }

        first = _confirmed_post(
            client,
            url,
            payload,
            key="idem-api-approval-000001",
        )
        replay = client.post(
            url,
            data=payload,
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="idem-api-approval-000001",
        )

        assert first.status_code == replay.status_code == 200
        assert first.json()["receipt"] == replay.json()["receipt"]
        assert first.json()["replayed"] is False
        assert replay.json()["replayed"] is True
        assert first.json()["announcement"]["version"] == 2
        assert MarketingCommandReceipt.objects.count() == 1
        assert MarketingContentArtifact.objects.count() == 1
        assert AudienceSnapshot.objects.count() == 1
        assert MarketingAuditEvent.objects.count() == 1
        assert MarketingOutbox.objects.count() == 2
        assert Directive.objects.count() == 0

    def test_v2_approval_never_downgrades_when_idempotency_header_is_missing(self, client, gestor, rule, template):
        announcement = _post(rule, template)
        client.force_login(gestor)

        response = client.post(
            f"/api/v1/backstage/marketing/announcements/{announcement.pk}/approve/",
            data={"base_version": 1, "publish_mode": "now"},
            content_type="application/json",
        )

        assert response.status_code == 422
        assert response.json()["code"] == "invalid_idempotency_key"
        announcement.refresh_from_db()
        assert announcement.status == AnnouncementStatus.PENDING_REVIEW
        assert Directive.objects.count() == 0

    def test_v2_now_overrides_the_announcement_suggested_schedule(self, client, gestor, rule, template):
        suggested = timezone.now() + timedelta(hours=3)
        announcement = _post(rule, template, publish_at=suggested)
        client.force_login(gestor)

        response = _confirmed_post(
            client,
            f"/api/v1/backstage/marketing/announcements/{announcement.pk}/approve/",
            {"base_version": 1, "publish_mode": "now"},
            key="idem-api-now-beats-schedule",
        )

        assert response.status_code == 200
        assert response.json()["scheduled"] is False
        assert response.json()["receipt"]["outcome"]["publish_mode"] == "now"
        assert response.json()["receipt"]["outcome"]["audience_count"] == 0
        assert response.json()["receipt"]["outcome"]["platforms"] == [
            "instagram",
            "google_business",
        ]
        announcement.refresh_from_db()
        assert announcement.status == AnnouncementStatus.PUBLISHING
        assert announcement.publish_at is None
        assert suggested not in set(MarketingOutbox.objects.values_list("available_at", flat=True))

    def test_v2_now_with_a_timestamp_is_rejected_instead_of_guessing(self, client, gestor, rule, template):
        announcement = _post(rule, template)
        client.force_login(gestor)

        response = client.post(
            f"/api/v1/backstage/marketing/announcements/{announcement.pk}/approve/",
            data={
                "base_version": 1,
                "publish_mode": "now",
                "publish_at": (timezone.now() + timedelta(hours=3)).isoformat(),
            },
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="idem-api-now-no-timestamp",
        )

        assert response.status_code == 422
        assert response.json()["code"] == "publish_now_has_schedule"
        announcement.refresh_from_db()
        assert announcement.status == AnnouncementStatus.PENDING_REVIEW
        assert MarketingOutbox.objects.count() == 0

    def test_v2_same_key_with_changed_content_returns_conflict_not_second_approval(
        self, client, gestor, rule, template
    ):
        announcement = _post(rule, template)
        client.force_login(gestor)
        url = f"/api/v1/backstage/marketing/announcements/{announcement.pk}/approve/"
        base = {"base_version": 1, "publish_mode": "now", "body": "Primeiro"}

        assert (
            _confirmed_post(
                client,
                url,
                base,
                key="idem-api-approval-000002",
            ).status_code
            == 200
        )
        conflict = client.post(
            url,
            data={**base, "body": "Segundo"},
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="idem-api-approval-000002",
        )

        assert conflict.status_code == 409
        assert conflict.json()["code"] == "idempotency_conflict"
        assert MarketingCommandReceipt.objects.count() == 1

    def test_v2_replays_its_version_conflict_even_if_server_content_changes_again(self, client, gestor, rule, template):
        from shopman.shop.services import campaign as campaign_service

        announcement = _post(rule, template)
        campaign_service.update_content(announcement.pk, body="Versão dois", base_version=1)
        client.force_login(gestor)
        url = f"/api/v1/backstage/marketing/announcements/{announcement.pk}/approve/"
        payload = {"base_version": 1, "publish_mode": "now", "body": "Minha revisão"}

        first = client.post(
            url,
            data=payload,
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="idem-api-approval-000003",
        )
        campaign_service.update_content(announcement.pk, body="Versão três", base_version=2)
        replay = client.post(
            url,
            data=payload,
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="idem-api-approval-000003",
        )

        assert first.status_code == replay.status_code == 409
        assert first.json()["code"] == replay.json()["code"] == "version_conflict"
        assert first.json()["receipt_ref"] == replay.json()["receipt_ref"]
        assert first.json()["current_version"] == replay.json()["current_version"] == 2
        assert MarketingCommandReceipt.objects.count() == 1

    def test_v2_reject_has_version_receipt_and_session_actor(self, client, gestor, rule, template):
        announcement = _post(rule, template)
        client.force_login(gestor)

        response = client.post(
            f"/api/v1/backstage/marketing/announcements/{announcement.pk}/reject/",
            data={"base_version": 1, "reason": "Imagem incorreta"},
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="idem-api-reject-0000001",
        )

        assert response.status_code == 200
        assert response.json()["receipt"]["kind"] == "reject"
        assert response.json()["announcement"]["version"] == 2
        receipt = MarketingCommandReceipt.objects.get()
        assert receipt.actor_id == gestor.pk
        assert receipt.actor_ref == f"user:{gestor.pk}"

    def test_v2_cancel_tombstones_scheduled_outbox(self, client, gestor, rule, template):
        announcement = _post(rule, template)
        client.force_login(gestor)
        base_url = f"/api/v1/backstage/marketing/announcements/{announcement.pk}"
        when = timezone.now() + timedelta(hours=2)
        approved = _confirmed_post(
            client,
            f"{base_url}/approve/",
            {
                "base_version": 1,
                "publish_mode": "scheduled",
                "publish_at": when.isoformat(),
            },
            key="idem-api-schedule-00001",
        )
        cancelled = _confirmed_post(
            client,
            f"{base_url}/cancel/",
            {"base_version": 2, "reason": "Oferta interrompida"},
            key="idem-api-cancel-0000001",
        )

        assert approved.status_code == cancelled.status_code == 200
        assert cancelled.json()["announcement"]["status"] == "cancelled"
        assert cancelled.json()["receipt"]["outcome"]["outbox_cancelled"] == 2
        assert (
            MarketingOutbox.objects.filter(
                state=MarketingOutbox.State.CANCELLED,
                cancelled_by_command__kind="cancel",
            ).count()
            == 2
        )

    def test_v2_reschedule_moves_pending_outbox_and_returns_absolute_time(self, client, gestor, rule, template):
        announcement = _post(rule, template)
        client.force_login(gestor)
        base_url = f"/api/v1/backstage/marketing/announcements/{announcement.pk}"
        first_at = timezone.now() + timedelta(hours=2)
        next_at = first_at + timedelta(hours=4)
        _confirmed_post(
            client,
            f"{base_url}/approve/",
            {
                "base_version": 1,
                "publish_mode": "scheduled",
                "publish_at": first_at.isoformat(),
            },
            key="idem-api-schedule-00002",
        )

        response = _confirmed_post(
            client,
            f"{base_url}/reschedule/",
            {"base_version": 2, "publish_at": next_at.isoformat()},
            key="idem-api-reschedule-0001",
        )

        assert response.status_code == 200
        assert response.json()["receipt"]["kind"] == "reschedule"
        assert response.json()["receipt"]["outcome"]["publish_at"] == next_at.isoformat()
        assert set(MarketingOutbox.objects.values_list("available_at", flat=True)) == {next_at}

    def test_rejecting_keeps_it_off_the_air_and_records_who(self, client, gestor, rule, template):
        announcement = _post(rule, template)
        client.force_login(gestor)

        response = client.post(
            f"/api/v1/backstage/marketing/announcements/{announcement.pk}/reject/",
            data={"base_version": 1, "reason": "Foto ruim"},
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="reject-photo-reason-0001",
        )

        assert response.status_code == 200
        announcement.refresh_from_db()
        assert announcement.status == AnnouncementStatus.REJECTED
        # ⚠️ Recusa anônima num balcão com quatro pessoas no turno não é auditável.
        assert announcement.rejected_by_id == gestor.pk
        assert announcement.rejected_reason == "Foto ruim"

    def test_rejecting_without_a_reason_is_blocked(self, client, gestor, rule, template):
        announcement = _post(rule, template)
        client.force_login(gestor)

        response = client.post(
            f"/api/v1/backstage/marketing/announcements/{announcement.pk}/reject/",
            data={"base_version": 1},
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="reject-reason-required-0001",
        )
        assert response.status_code == 422
        assert response.json()["code"] == "reason_required"
        announcement.refresh_from_db()
        assert announcement.status == AnnouncementStatus.PENDING_REVIEW
        assert announcement.rejected_reason == ""

    def test_the_projection_tells_the_screen_who_rejected_and_why(self, client, gestor, rule, template):
        """Registrar o motivo sem mostrá-lo em lugar nenhum não serviria para nada."""
        announcement = _post(rule, template)
        client.force_login(gestor)

        response = client.post(
            f"/api/v1/backstage/marketing/announcements/{announcement.pk}/reject/",
            data={"base_version": 1, "reason": "Produto acabou"},
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="reject-projection-reason-001",
        )

        body = response.json()["announcement"]
        assert body["status"] == "rejected"
        assert body["status_label"] == "recusado"
        assert body["rejected_reason"] == "Produto acabou"
        assert body["rejected_by"] != ""

    def test_edit_before_approving(self, client, gestor, rule, template):
        announcement = _post(rule, template)
        client.force_login(gestor)

        response = client.patch(
            f"/api/v1/backstage/marketing/announcements/{announcement.pk}/",
            data={"body": "Fornada quentinha agora", "hashtags": ["#paes", "artesanal"]},
            content_type="application/json",
        )

        assert response.status_code == 200
        announcement.refresh_from_db()
        assert announcement.content["body"] == "Fornada quentinha agora"
        # O "#" é do texto, não do dado: guardar a tag limpa evita "##paes".
        assert announcement.content["hashtags"] == ["paes", "artesanal"]

    def test_edit_with_unknown_variable_returns_a_field_addressed_error(self, client, gestor, rule, template):
        announcement = _post(rule, template)
        client.force_login(gestor)

        response = client.patch(
            f"/api/v1/backstage/marketing/announcements/{announcement.pk}/",
            data={"body": "Olá {{nome_errado}}", "base_version": 1},
            content_type="application/json",
        )

        assert response.status_code == 422
        assert response.json()["code"] == "unknown_template_variable"
        assert response.json()["field_errors"] == {"body": ["Variável não reconhecida: nome_errado."]}
        announcement.refresh_from_db()
        assert announcement.version == 1
        assert announcement.content["body"] == "Croissant disponível a partir das 10h"

    def test_edit_returns_next_version_and_stale_edit_preserves_current_draft(self, client, gestor, rule, template):
        announcement = _post(rule, template)
        client.force_login(gestor)
        url = f"/api/v1/backstage/marketing/announcements/{announcement.pk}/"

        first = client.patch(
            url,
            data={"body": "Primeira revisão", "base_version": 1},
            content_type="application/json",
        )
        stale = client.patch(
            url,
            data={"body": "Revisão que chegou tarde", "base_version": 1},
            content_type="application/json",
        )

        assert first.status_code == 200
        assert first.json()["announcement"]["version"] == 2
        assert stale.status_code == 409
        assert stale.json()["code"] == "version_conflict"
        assert stale.json()["current_version"] == 2
        announcement.refresh_from_db()
        assert announcement.content["body"] == "Primeira revisão"

    def test_boolean_is_not_accepted_as_a_resource_version(self, client, gestor, rule, template):
        announcement = _post(rule, template)
        client.force_login(gestor)

        response = client.patch(
            f"/api/v1/backstage/marketing/announcements/{announcement.pk}/",
            data={"body": "Texto", "base_version": True},
            content_type="application/json",
        )

        assert response.status_code == 422
        assert response.json()["field"] == "base_version"
        announcement.refresh_from_db()
        assert announcement.version == 1

    def test_published_post_cannot_be_rewritten(self, client, gestor, rule, template):
        announcement = _post(rule, template, status=AnnouncementStatus.PUBLISHED)
        client.force_login(gestor)

        response = client.patch(
            f"/api/v1/backstage/marketing/announcements/{announcement.pk}/",
            data={"body": "outra coisa"},
            content_type="application/json",
        )

        assert response.status_code == 400
        announcement.refresh_from_db()
        assert announcement.content["body"] == "Croissant disponível a partir das 10h"

    def test_empty_body_is_refused(self, client, gestor, rule, template):
        announcement = _post(rule, template)
        client.force_login(gestor)

        response = client.patch(
            f"/api/v1/backstage/marketing/announcements/{announcement.pk}/",
            data={"body": "   "},
            content_type="application/json",
        )

        assert response.status_code == 400
        assert response.json()["field"] == "body"


# ── Regras ───────────────────────────────────────────────────────────


class TestRules:
    def test_list_actions_use_the_same_campaign_version_as_the_projection(self, client, gestor, rule):
        rule.version = 7
        rule.save(update_fields=["version"])
        client.force_login(gestor)

        response = client.get(RULES_URL)

        assert response.status_code == 200
        body = response.json()
        projected = next(item for item in body["rules"] if item["pk"] == rule.pk)
        fire = next(
            action
            for action in body["actions"]
            if action["kind"] == "fire_campaign" and action["resource_ref"] == f"campaign:{rule.pk}"
        )
        assert projected["version"] == 7
        assert fire["ref"] == f"campaign:{rule.pk}:fire_campaign:v7"

    def test_create_rule(self, client, gestor, template):
        client.force_login(gestor)

        response = client.post(
            RULES_URL,
            data={
                "name": "Estoque baixo → Google",
                "trigger": "low_stock",
                "template_id": template.pk,
                "platforms": ["google_business"],
                "expires_after_minutes": 240,
            },
            content_type="application/json",
        )

        assert response.status_code == 201
        rule = Campaign.objects.get(name="Estoque baixo → Google")
        assert rule.trigger == "low_stock"
        assert rule.expires_after_minutes == 240

    def test_unknown_trigger_is_refused(self, client, gestor, template):
        client.force_login(gestor)

        response = client.post(
            RULES_URL,
            data={
                "name": "X",
                "trigger": "fornada_magica",
                "template_id": template.pk,
                "platforms": ["instagram"],
            },
            content_type="application/json",
        )

        assert response.status_code == 400
        assert response.json()["field"] == "trigger"

    def test_unknown_platform_is_refused(self, client, gestor, template):
        client.force_login(gestor)

        response = client.post(
            RULES_URL,
            data={
                "name": "X",
                "trigger": "low_stock",
                "template_id": template.pk,
                "platforms": ["tiktok"],
            },
            content_type="application/json",
        )

        assert response.status_code == 400
        assert response.json()["field"] == "platforms"

    def test_rule_without_platform_is_refused(self, client, gestor, template):
        """Regra sem destino dispara no vazio — melhor recusar na criação."""
        client.force_login(gestor)

        response = client.post(
            RULES_URL,
            data={"name": "X", "trigger": "low_stock", "template_id": template.pk, "platforms": []},
            content_type="application/json",
        )

        assert response.status_code == 400
        assert response.json()["field"] == "platforms"

    def test_a_scheduled_rule_without_a_firing_schedule_is_refused(self, client, gestor, template):
        """⚠️ A regra vive no `clean()` do model, mas quem salva aqui é a API.

        Django só chama `clean()` em formulário — o Admin chamava, esta API não. Sem a
        ponte, o app do gestor criava a campanha agendada que nunca dispara.
        """
        client.force_login(gestor)

        response = client.post(
            RULES_URL,
            data={
                "name": "Relâmpago torta",
                "trigger": "schedule",
                "template_id": template.pk,
                "platforms": ["whatsapp"],
                "schedule": {"type": "immediate"},
            },
            content_type="application/json",
        )

        assert response.status_code == 400
        assert response.json()["field"] == "schedule"
        assert not Campaign.objects.filter(name="Relâmpago torta").exists()

    def test_a_scheduled_rule_with_a_real_occasion_is_created(self, client, gestor, template):
        client.force_login(gestor)

        response = client.post(
            RULES_URL,
            data={
                "name": "Relâmpago das 17h30",
                "trigger": "schedule",
                "template_id": template.pk,
                "platforms": ["whatsapp"],
                "schedule": {"type": "recurring", "windows": [["17:30", "18:30"]]},
            },
            content_type="application/json",
        )

        assert response.status_code == 201
        body = response.json()["rule"]
        assert body["fires_on_its_own"] is True
        assert body["exhausted"] is False
        assert body["updated_at"]
        assert "17h30" in body["schedule_label"], body["schedule_label"]

    def test_patching_into_the_impossible_pairing_is_refused(self, client, gestor, rule):
        """Editar também precisa do guarda — senão a regra entra pela porta de trás."""
        client.force_login(gestor)

        response = client.patch(
            f"{RULES_URL}{rule.pk}/",
            data={"trigger": "schedule"},
            content_type="application/json",
        )

        assert response.status_code == 400
        assert response.json()["field"] == "schedule"
        rule.refresh_from_db()
        assert rule.trigger != "schedule"

    def test_toggle_rule_off(self, client, gestor, rule):
        client.force_login(gestor)

        response = client.patch(
            f"{RULES_URL}{rule.pk}/",
            data={"is_active": False},
            content_type="application/json",
        )

        assert response.status_code == 200
        rule.refresh_from_db()
        assert rule.is_active is False

    def test_rule_projection_exposes_the_complete_public_schema_but_no_members(self, client, gestor, rule):
        rule.audience_rules = {
            "favorites": True,
            "bought_skus": ["PAO-01"],
            "bought_collections": ["cafe-da-manha"],
            "preferred_hour_window_hours": 2,
            "customer_refs": ["customer:secret"],
            "legacy_private_selector": {"ref": "secret"},
        }
        rule.save(update_fields=["audience_rules"])
        client.force_login(gestor)

        response = client.get(f"{RULES_URL}{rule.pk}/")

        assert response.status_code == 200
        audience = response.json()["rule"]["audience_rules"]
        assert audience == {
            "bought_collections": ["cafe-da-manha"],
            "bought_skus": ["PAO-01"],
            "favorites": True,
            "preferred_hour_window_hours": 2,
        }
        assert "customer:secret" not in json.dumps(response.json())

    def test_patch_replaces_public_schema_without_erasing_private_or_legacy_state(self, client, gestor, rule):
        rule.audience_rules = {
            "favorites": True,
            "price_tiers": ["varejo"],
            "customer_refs": ["customer:secret"],
            "legacy_private_selector": {"ref": "secret"},
        }
        rule.save(update_fields=["audience_rules"])
        client.force_login(gestor)

        response = client.patch(
            f"{RULES_URL}{rule.pk}/",
            data={"audience_rules": {"tags": ["sem-gluten"]}},
            content_type="application/json",
        )

        assert response.status_code == 200
        rule.refresh_from_db()
        assert rule.audience_rules == {
            "customer_refs": ["customer:secret"],
            "legacy_private_selector": {"ref": "secret"},
            "tags": ["sem-gluten"],
        }
        assert response.json()["rule"]["audience_rules"] == {"tags": ["sem-gluten"]}
        assert "customer:secret" not in json.dumps(response.json())

    def test_unknown_or_private_audience_field_is_rejected_without_hidden_write(self, client, gestor, rule):
        original = dict(rule.audience_rules)
        client.force_login(gestor)

        response = client.patch(
            f"{RULES_URL}{rule.pk}/",
            data={"audience_rules": {"customer_refs": ["customer:injected"]}},
            content_type="application/json",
        )

        assert response.status_code == 400
        assert response.json()["field"] == "audience_rules"
        assert response.json()["fields"] == ["customer_refs"]
        rule.refresh_from_db()
        assert rule.audience_rules == original

    def test_unknown_top_level_field_is_rejected_without_hidden_write(self, client, gestor, rule):
        client.force_login(gestor)

        response = client.patch(
            f"{RULES_URL}{rule.pk}/",
            data={"name": "Nome alterado", "silent_flag": True},
            content_type="application/json",
        )

        assert response.status_code == 400
        assert response.json()["field"] == "payload"
        assert response.json()["fields"] == ["silent_flag"]
        rule.refresh_from_db()
        assert rule.name == "Fornada de pães"

    def test_edit_uses_updated_at_as_cas_and_returns_the_current_rule_on_conflict(self, client, gestor, rule):
        client.force_login(gestor)
        loaded = client.get(f"{RULES_URL}{rule.pk}/").json()["rule"]
        rule.name = "Alterada em outra sessão"
        rule.save()

        response = client.patch(
            f"{RULES_URL}{rule.pk}/",
            data={"name": "Minha edição", "base_updated_at": loaded["updated_at"]},
            content_type="application/json",
        )

        assert response.status_code == 409
        assert response.json()["code"] == "version_conflict"
        assert response.json()["current"]["name"] == "Alterada em outra sessão"
        rule.refresh_from_db()
        assert rule.name == "Alterada em outra sessão"

    def test_edit_with_current_read_version_succeeds(self, client, gestor, rule):
        client.force_login(gestor)
        loaded = client.get(f"{RULES_URL}{rule.pk}/").json()["rule"]

        response = client.patch(
            f"{RULES_URL}{rule.pk}/",
            data={"name": "Minha edição", "base_updated_at": loaded["updated_at"]},
            content_type="application/json",
        )

        assert response.status_code == 200
        assert response.json()["rule"]["name"] == "Minha edição"
        assert response.json()["rule"]["updated_at"] != loaded["updated_at"]


# ── Modelos de announcement ──────────────────────────────────────────────────


class TestTemplates:
    def test_dependency_projection_has_constant_query_cost(self, rule, django_assert_num_queries):
        """A ajuda prévia à exclusão não pode virar N+1 ao crescer o catálogo."""
        spare = AnnouncementTemplate.objects.create(name="Livre", body="x")
        from shopman.backstage.projections import marketing as marketing_projection

        with django_assert_num_queries(2):
            projected = marketing_projection.build_templates()

        dependencies = {item.pk: item.used_by_campaigns for item in projected}
        assert dependencies[rule.template_id] == (rule.name,)
        assert dependencies[spare.pk] == ()

    def test_create_template(self, client, gestor):
        client.force_login(gestor)

        response = client.post(
            TEMPLATES_URL,
            data={"name": "Simples", "body": "{{product_name}} por {{price}}"},
            content_type="application/json",
        )

        assert response.status_code == 201
        assert AnnouncementTemplate.objects.filter(name="Simples").exists()

    def test_template_in_use_cannot_be_deleted(self, client, gestor, rule, template):
        """PROTECT no model: apagar deixaria a regra disparando no vazio."""
        client.force_login(gestor)

        listed = client.get(TEMPLATES_URL).json()["templates"]
        projected = next(item for item in listed if item["pk"] == template.pk)
        assert projected["used_by_campaigns"] == [rule.name]

        response = client.delete(f"{TEMPLATES_URL}{template.pk}/")

        assert response.status_code == 400
        assert AnnouncementTemplate.objects.filter(pk=template.pk).exists()

    def test_unused_template_can_be_deleted(self, client, gestor):
        template = AnnouncementTemplate.objects.create(name="Órfão", body="x")
        client.force_login(gestor)

        listed = client.get(TEMPLATES_URL).json()["templates"]
        projected = next(item for item in listed if item["pk"] == template.pk)
        assert projected["used_by_campaigns"] == []

        assert client.delete(f"{TEMPLATES_URL}{template.pk}/").status_code == 200
        assert not AnnouncementTemplate.objects.filter(pk=template.pk).exists()

    def test_concurrent_template_edit_returns_current_content_without_overwrite(self, client, gestor, template):
        client.force_login(gestor)
        loaded = client.get(f"{TEMPLATES_URL}{template.pk}/").json()["template"]
        template.body = "Texto de outra sessão"
        template.save()

        response = client.patch(
            f"{TEMPLATES_URL}{template.pk}/",
            data={"body": "Meu texto", "base_updated_at": loaded["updated_at"]},
            content_type="application/json",
        )

        assert response.status_code == 409
        assert response.json()["code"] == "version_conflict"
        assert response.json()["current"]["body"] == "Texto de outra sessão"
        template.refresh_from_db()
        assert template.body == "Texto de outra sessão"


# ── Ofertas e cupons ─────────────────────────────────────────────────


class TestMarketingOffers:
    def payload(self, **overrides):
        now = timezone.now()
        return {
            "kind": "offer",
            "name": "Semana do pão",
            "type": "percent",
            "value": 15,
            "valid_from": now.isoformat(),
            "valid_until": (now + timedelta(days=7)).isoformat(),
            "skus": [],
            "collections": [],
            "channels": [],
            "fulfillment_types": [],
            "customer_segments": [],
            "min_order_q": 0,
            "birthday_only": False,
            "is_active": True,
            **overrides,
        }

    def test_creates_and_lists_an_automatic_offer(self, client, gestor):
        client.force_login(gestor)

        response = client.post(
            OFFERS_URL,
            data=self.payload(),
            content_type="application/json",
        )

        assert response.status_code == 201
        created = response.json()["offer"]
        assert created["name"] == "Semana do pão"
        assert created["ref"] == "semana-do-pao"
        assert created["coupons"] == []
        promotion = Promotion.objects.get(ref="semana-do-pao")
        assert promotion.value == 15
        assert client.get(OFFERS_URL).json()["offers"][0]["ref"] == promotion.ref

    def test_coupon_gets_a_dedicated_promotion_and_usage_limit(self, client, gestor):
        automatic = Promotion.objects.create(
            ref="automatic",
            name="Oferta automática",
            type=Promotion.PERCENT,
            value=5,
            valid_from=timezone.now(),
            valid_until=timezone.now() + timedelta(days=3),
        )
        client.force_login(gestor)

        response = client.post(
            OFFERS_URL,
            data=self.payload(
                kind="coupon",
                name="Primeira compra",
                coupon_code="primeira-10",
                max_uses=30,
            ),
            content_type="application/json",
        )

        assert response.status_code == 201
        coupon = Coupon.objects.select_related("promotion").get(code="PRIMEIRA-10")
        assert coupon.max_uses == 30
        assert coupon.promotion_id != automatic.pk
        assert response.json()["offer"]["coupons"][0]["code"] == "PRIMEIRA-10"

    def test_updates_an_existing_offer_without_changing_its_ref(self, client, gestor):
        client.force_login(gestor)
        created = client.post(OFFERS_URL, data=self.payload(), content_type="application/json").json()["offer"]

        response = client.patch(
            offer_url(created["ref"]),
            data=self.payload(name="Semana prorrogada", value=20, is_active=False),
            content_type="application/json",
        )

        assert response.status_code == 200
        assert response.json()["offer"]["ref"] == created["ref"]
        promotion = Promotion.objects.get(ref=created["ref"])
        assert promotion.name == "Semana prorrogada"
        assert promotion.value == 20
        assert promotion.is_active is False

    def test_updates_coupon_without_resetting_usage(self, client, gestor):
        client.force_login(gestor)
        created = client.post(
            OFFERS_URL,
            data=self.payload(kind="coupon", coupon_code="OUTUBRO", max_uses=30),
            content_type="application/json",
        ).json()["offer"]
        coupon = Coupon.objects.get(code="OUTUBRO")
        coupon.uses_count = 7
        coupon.save(update_fields=("uses_count",))

        response = client.patch(
            offer_url(created["ref"]),
            data=self.payload(kind="coupon", coupon_code="OUTUBRO", max_uses=50),
            content_type="application/json",
        )

        assert response.status_code == 200
        coupon.refresh_from_db()
        assert coupon.max_uses == 50
        assert coupon.uses_count == 7

    def test_rejects_invalid_period_without_writing(self, client, gestor):
        now = timezone.now()
        client.force_login(gestor)

        response = client.post(
            OFFERS_URL,
            data=self.payload(
                valid_from=(now + timedelta(days=1)).isoformat(),
                valid_until=now.isoformat(),
            ),
            content_type="application/json",
        )

        assert response.status_code == 422
        assert response.json()["field_errors"]["valid_until"]
        assert not Promotion.objects.exists()

    def test_rejects_unknown_fields_without_writing(self, client, gestor):
        client.force_login(gestor)

        response = client.post(
            OFFERS_URL,
            data=self.payload(unexpected="não entra"),
            content_type="application/json",
        )

        assert response.status_code == 422
        assert response.json()["field_errors"]["payload"]
        assert not Promotion.objects.exists()

    @pytest.mark.parametrize(
        ("override", "field"),
        [
            ({"type": "percent", "value": 101}, "value"),
            ({"type": "fixed", "value": 0}, "value"),
            ({"valid_from": "não é data"}, "valid_from"),
            ({"skus": ["NAO-EXISTE"]}, "skus"),
            ({"collections": ["nao-existe"]}, "collections"),
            ({"channels": ["nao-existe"]}, "channels"),
            ({"fulfillment_types": ["drone"]}, "fulfillment_types"),
            ({"customer_segments": ["inventado"]}, "customer_segments"),
            ({"skus": "SKU-EM-STRING"}, "skus"),
            ({"birthday_only": "talvez"}, "birthday_only"),
        ],
    )
    def test_rejects_invalid_business_fields_without_writing(self, client, gestor, override, field):
        client.force_login(gestor)

        response = client.post(
            OFFERS_URL,
            data=self.payload(**override),
            content_type="application/json",
        )

        assert response.status_code == 422
        assert response.json()["field_errors"][field]
        assert not Promotion.objects.exists()

    def test_rejects_duplicate_coupon_code_without_orphan_promotion(self, client, gestor):
        existing = Promotion.objects.create(
            ref="existing",
            name="Existente",
            type=Promotion.PERCENT,
            value=5,
            valid_from=timezone.now(),
            valid_until=timezone.now() + timedelta(days=3),
        )
        Coupon.objects.create(code="PRIMEIRA-10", promotion=existing)
        client.force_login(gestor)

        response = client.post(
            OFFERS_URL,
            data=self.payload(kind="coupon", coupon_code="primeira-10"),
            content_type="application/json",
        )

        assert response.status_code == 422
        assert response.json()["field_errors"]["coupon_code"]
        assert Promotion.objects.count() == 1

    def test_coupon_failure_rolls_back_its_dedicated_promotion(self, client, gestor, monkeypatch):
        def reject_coupon(_coupon):
            raise DjangoValidationError({"code": ["Falha comprovada após a promoção."]})

        monkeypatch.setattr(Coupon, "full_clean", reject_coupon)
        client.force_login(gestor)

        response = client.post(
            OFFERS_URL,
            data=self.payload(kind="coupon", coupon_code="ATOMICO"),
            content_type="application/json",
        )

        assert response.status_code == 422
        assert not Promotion.objects.exists()
        assert not Coupon.objects.exists()

    def test_created_rules_preserve_the_canonical_pricing_split(self, client, gestor):
        from shopman.shop.adapters.pricing import PromotionPricingBackend
        from shopman.shop.services import promotions as promotion_service

        Product.objects.create(
            sku="CRO-API",
            name="Croissant API",
            base_price_q=1000,
            is_published=True,
            is_sellable=True,
        )
        client.force_login(gestor)

        automatic = client.post(
            OFFERS_URL,
            data=self.payload(name="Automática", skus=["CRO-API"]),
            content_type="application/json",
        )
        coupon = client.post(
            OFFERS_URL,
            data=self.payload(
                kind="coupon",
                name="Somente com código",
                coupon_code="SO-COM-CODIGO",
                skus=["CRO-API"],
            ),
            content_type="application/json",
        )

        assert automatic.status_code == 201
        assert coupon.status_code == 201
        active = promotion_service.get_active_promotions(timezone.now())
        assert [promotion.name for promotion in active] == ["Automática"]
        priced = PromotionPricingBackend().get_price(
            sku="CRO-API",
            qty=Decimal("1"),
            listing=None,
            list_unit_price_q=1000,
            list_line_total_q=1000,
        )
        assert priced.final_line_total_q == 850
        assert priced.adjustments[0].label == "Automática"
        coupon_promotion = promotion_service.get_coupon_promotion("SO-COM-CODIGO", timezone.now())
        assert coupon_promotion is not None
        assert coupon_promotion.name == "Somente com código"
        assert promotion_service.get_coupon_promotion("", timezone.now()) is None


# ── Opções do formulário ─────────────────────────────────────────────


class TestOptions:
    def test_options_feed_the_rule_form(self, client, gestor, template):
        from shopman.offerman.models import Product

        Product.objects.create(sku="MDL", name="Madeleine", base_price_q=700)
        client.force_login(gestor)

        options = client.get(OPTIONS_URL).json()["options"]

        assert {t["value"] for t in options["triggers"]} >= {"production_finished", "low_stock"}
        assert {p["value"] for p in options["platforms"]} >= {"instagram", "google_business"}
        capabilities = {item["platform"]: item for item in options["delivery_capabilities"]}
        assert capabilities["whatsapp"]["delivery_kind"] == "direct_message"
        assert capabilities["instagram"]["delivery_kind"] == "publication"
        assert capabilities["instagram"]["default_format"] == "story"
        assert [item["ref"] for item in capabilities["instagram"]["formats"]] == ["story", "feed"]
        assert capabilities["instagram"]["formats"][0]["media_required"] is True
        assert options["provider_capability_schema_version"] == 2
        provider_capabilities = {item["platform"]: item for item in options["provider_capabilities"]}
        assert provider_capabilities["instagram"]["connector_state"] == "active"
        instagram_formats = {item["ref"]: item for item in provider_capabilities["instagram"]["formats"]}
        assert instagram_formats["carousel"]["implementation_state"] == "planned"
        assert instagram_formats["carousel"]["media"]["max_items"] == 10
        assert provider_capabilities["tiktok"]["connector_state"] == "dormant"
        tiktok_formats = {item["ref"]: item for item in provider_capabilities["tiktok"]["formats"]}
        assert tiktok_formats["video_draft"]["delivery_kind"] == "creator_handoff"
        whatsapp_formats = {item["ref"]: item for item in provider_capabilities["whatsapp"]["formats"]}
        assert whatsapp_formats["template"]["operational_format_refs"] == ["message"]
        assert template.pk in {t["pk"] for t in options["templates"]}
        projected_template = next(t for t in options["templates"] if t["pk"] == template.pk)
        assert projected_template["requires_product"] is True
        assert "product_name" in options["variables"]
        assert {p["value"]: p["label"] for p in options["products"]}["MDL"] == ("Madeleine (MDL)")
        assert options["shop_timezone"] == "America/Sao_Paulo"

    def test_template_options_preserve_platform_variants_for_faithful_preview(self, client, gestor, template):
        template.platform_variants = {
            "whatsapp": {"body": "WhatsApp {{product_name}}"},
        }
        template.save(update_fields=["platform_variants"])
        client.force_login(gestor)

        options = client.get(OPTIONS_URL).json()["options"]
        projected = next(item for item in options["templates"] if item["pk"] == template.pk)

        assert projected["platform_variants"] == template.platform_variants
        assert projected["updated_at"]

    def test_preview_batch_returns_exact_artifact_for_each_platform(self, client, gestor, monkeypatch):
        from shopman.offerman.models import Product

        from shopman.shop.models import NotificationTemplate
        from shopman.shop.services.manychat_flows import FlowCatalog

        Product.objects.create(
            sku="CRO-PREVIEW",
            name="Croissant da prévia",
            base_price_q=850,
            is_published=True,
            is_sellable=True,
            image_url="/media/croissant.jpg",
        )
        NotificationTemplate.objects.create(
            event="announcement_published",
            subject="x",
            body="y",
            whatsapp_flow_ns="content_preview_api_flow",
            version=5,
        )
        checked_at = timezone.now()
        monkeypatch.setattr(
            "shopman.shop.services.manychat_flows.flow_catalog",
            lambda **kwargs: FlowCatalog(
                flows=(("content_preview_api_flow", "Campanha API"),),
                state="fresh",
                checked_at=checked_at,
                facts_as_of=checked_at,
                fresh_until=checked_at + timedelta(minutes=5),
                catalog_hash="b" * 64,
            ),
        )
        client.force_login(gestor)

        response = client.post(
            PREVIEW_URL,
            data={
                "body": "Base {{product_name}}",
                "platforms": ["instagram", "whatsapp"],
                "platform_content": {
                    "instagram": {
                        "body": "Instagram {{price}}",
                        "image_url": "/media/croissant.jpg",
                    },
                    "whatsapp": {"body": "WhatsApp {{product_name}}"},
                },
            },
            content_type="application/json",
        )

        assert response.status_code == 200
        payload = response.json()
        assert payload["sample"] is True
        assert payload["previews"]["instagram"]["artifact"]["body"] == "Instagram R$ 8,50"
        assert payload["previews"]["whatsapp"]["artifact"]["body"] == ("WhatsApp Croissant da prévia")
        assert payload["previews"]["whatsapp"]["flow"] == {
            "configured": True,
            "name": "Campanha API",
            "version": 5,
            "catalog_as_of": checked_at.isoformat(),
        }

    def test_form_preview_without_whatsapp_flow_keeps_the_other_platforms(self, client, gestor):
        """ge:MKT-08 no formulário de campanha: o WhatsApp sem fluxo não derruba o Google."""
        from shopman.offerman.models import Product

        Product.objects.create(
            sku="CRO-SEM-FLUXO",
            name="Croissant sem fluxo",
            base_price_q=850,
            is_published=True,
            is_sellable=True,
        )
        client.force_login(gestor)

        response = client.post(
            PREVIEW_URL,
            data={"body": "Saiu {{product_name}}", "platforms": ["google_business", "whatsapp"]},
            content_type="application/json",
        )

        assert response.status_code == 200, response.content
        payload = response.json()
        assert set(payload["previews"]) == {"google_business"}
        assert payload["platform_problems"]["whatsapp"]["code"] == "whatsapp_flow_not_selected"

        alone = client.post(
            PREVIEW_URL,
            data={"body": "Saiu {{product_name}}", "platforms": ["whatsapp"]},
            content_type="application/json",
        )
        assert alone.status_code == 422
        assert alone.json()["code"] == "whatsapp_flow_not_selected"

    def test_whatsapp_preview_outage_is_retryable_not_an_empty_flow_list(self, client, gestor, monkeypatch):
        from shopman.shop.models import NotificationTemplate
        from shopman.shop.services.manychat_flows import FlowCatalog

        NotificationTemplate.objects.create(
            event="announcement_published",
            subject="x",
            body="y",
            whatsapp_flow_ns="content_last_known",
        )
        checked_at = timezone.now()
        monkeypatch.setattr(
            "shopman.shop.services.manychat_flows.flow_catalog",
            lambda **kwargs: FlowCatalog(
                flows=(("content_last_known", "Último nome conhecido"),),
                state="stale",
                checked_at=checked_at,
                facts_as_of=checked_at - timedelta(minutes=10),
                fresh_until=checked_at - timedelta(minutes=5),
                catalog_hash="c" * 64,
                reason_code="manychat_catalog_unreachable",
            ),
        )
        client.force_login(gestor)

        response = client.post(
            PREVIEW_URL,
            data={"body": "Fornada pronta", "platforms": ["whatsapp"]},
            content_type="application/json",
        )

        assert response.status_code == 503
        assert response["Retry-After"] == "30"
        assert response.json()["code"] == "whatsapp_flow_verification_unavailable"
        assert response.json()["retryable"] is True


class TestAnnouncementReviewPreview:
    """A prévia da revisão é o conteúdo GRAVADO do anúncio, não o produto de exemplo.

    Medido em 25/09/2026 (anúncio 31, disparo manual só no Google, modelo sem ``[Link]``):
    o conteúdo gravado não tinha link e a aprovação publicou sem link, mas a prévia
    mostrava o link e o nome de um produto de exemplo da loja.
    """

    @pytest.fixture(autouse=True)
    def sample_product(self):
        from shopman.offerman.models import Product

        # O produto que a prévia do formulário escolheria como exemplo.
        return Product.objects.create(
            sku="AGUA-EXEMPLO",
            name="Água de exemplo",
            base_price_q=500,
            is_published=True,
            is_sellable=True,
            image_url="/media/agua.jpg",
        )

    def test_announcement_without_product_previews_without_link(self, client, gestor, rule, template):
        announcement = _post(
            rule,
            template,
            content={"body": "Ensaio do Google", "hashtags": [], "link": "", "image_url": ""},
            platforms=["google_business"],
            trigger_context={},
        )
        client.force_login(gestor)

        response = client.post(
            PREVIEW_URL,
            data={
                "announcement": announcement.pk,
                "body": "Ensaio do Google revisado",
                "hashtags": [],
                "platforms": ["google_business"],
            },
            content_type="application/json",
        )

        assert response.status_code == 200, response.content
        payload = response.json()
        assert payload["sample"] is False
        assert payload["sku"] == ""
        assert payload["product_name"] == ""
        artifact = payload["previews"]["google_business"]["artifact"]
        assert artifact["body"] == "Ensaio do Google revisado"
        assert artifact["link"] == ""
        assert "AGUA-EXEMPLO" not in json.dumps(payload)

    def test_whatsapp_without_flow_does_not_take_down_the_other_previews(self, client, gestor, rule, template):
        """ge:MKT-08: a prévia é por plataforma; o WhatsApp sem fluxo sai com o motivo."""
        announcement = _post(
            rule,
            template,
            content={"body": "Ensaio", "hashtags": [], "link": "", "image_url": ""},
            platforms=["google_business", "whatsapp"],
            trigger_context={},
        )
        client.force_login(gestor)

        response = client.post(
            PREVIEW_URL,
            data={
                "announcement": announcement.pk,
                "body": "Ensaio revisado",
                "hashtags": [],
                "platforms": ["google_business", "whatsapp"],
            },
            content_type="application/json",
        )

        assert response.status_code == 200, response.content
        payload = response.json()
        assert set(payload["previews"]) == {"google_business"}
        assert payload["platform_problems"]["whatsapp"]["code"] == "whatsapp_flow_not_selected"

        alone = client.post(
            PREVIEW_URL,
            data={"announcement": announcement.pk, "platforms": ["whatsapp"]},
            content_type="application/json",
        )
        assert alone.status_code == 422
        error = alone.json()
        flat = json.dumps(error, ensure_ascii=False)
        # A instrução aparece uma vez só (detail), não duas.
        assert flat.count("Ajustes › Plataformas") == 1

    def test_preview_matches_what_approval_seals(self, client, gestor, rule, template):
        announcement = _post(rule, template, platforms=["instagram"])
        client.force_login(gestor)

        preview = client.post(
            PREVIEW_URL,
            data={
                "announcement": announcement.pk,
                "body": "Texto revisado",
                "hashtags": ["paes"],
                "platforms": ["instagram"],
            },
            content_type="application/json",
        ).json()["previews"]["instagram"]

        response = _confirmed_post(
            client,
            f"/api/v1/backstage/marketing/announcements/{announcement.pk}/approve/",
            {
                "base_version": announcement.version,
                "publish_mode": "now",
                "body": "Texto revisado",
                "hashtags": ["paes"],
                "platforms": ["instagram"],
            },
            key="review-preview-equals-approval",
        )
        assert response.status_code == 200, response.content
        sealed = MarketingContentArtifact.objects.get(announcement=announcement).payload["resolved_artifacts"][
            "instagram"
        ]
        for key in ("body", "link", "hashtags", "image_url"):
            assert preview["artifact"][key] == sealed[key], key
        assert sealed["link"] == "https://loja.example.com/produto/cro"

    def test_relative_link_shows_in_preview_and_approval_refuses(self, client, gestor, rule, template, settings):
        """MKT-20 (beta 05/11): conteúdo público nunca sai com "/produto/KUP".

        Sem o endereço do site da loja, o rascunho nasce com caminho relativo. A prévia
        da revisão continua abrindo e diz o motivo; a aprovação recusa e nada é selado.
        """
        settings.SHOPMAN_STOREFRONT_BASE_URL = ""
        announcement = _post(
            rule,
            template,
            content={
                "body": "Croissant disponível a partir das 10h: /produto/cro",
                "hashtags": [],
                "image_url": "/media/croissant.jpg",
                "link": "/produto/cro",
            },
            platforms=["instagram"],
        )
        client.force_login(gestor)

        preview = client.post(
            PREVIEW_URL,
            data={"announcement": announcement.pk, "platforms": ["instagram"]},
            content_type="application/json",
        )
        assert preview.status_code == 200, preview.content
        blockers = preview.json()["publish_blockers"]
        assert [b["code"] for b in blockers] == ["marketing_link_store_address_missing"]
        assert "endereço do site da loja" in blockers[0]["detail"]
        assert "suporte técnico" in blockers[0]["field_detail"]
        assert "—" not in json.dumps(blockers, ensure_ascii=False)

        response = _confirmed_post(
            client,
            f"/api/v1/backstage/marketing/announcements/{announcement.pk}/approve/",
            {"base_version": announcement.version, "publish_mode": "now", "platforms": ["instagram"]},
            key="relative-link-refused",
        )
        assert response.status_code == 422, response.content
        assert "marketing_link_store_address_missing" in json.dumps(response.json())
        assert not MarketingContentArtifact.objects.filter(announcement=announcement).exists()

    def test_absolute_link_has_no_publish_blocker(self, client, gestor, rule, template):
        announcement = _post(rule, template, platforms=["instagram"])
        client.force_login(gestor)

        preview = client.post(
            PREVIEW_URL,
            data={"announcement": announcement.pk, "platforms": ["instagram"]},
            content_type="application/json",
        )

        assert preview.status_code == 200, preview.content
        assert preview.json()["publish_blockers"] == []

    def test_unknown_announcement_is_404(self, client, gestor):
        client.force_login(gestor)

        response = client.post(
            PREVIEW_URL,
            data={"announcement": 999999, "body": "x", "platforms": ["instagram"]},
            content_type="application/json",
        )

        assert response.status_code == 404


class TestScheduledPublishing:
    """ "Agendar" no card: a decisão é agora, a publicação é na hora marcada."""

    def test_future_publish_at_schedules_instead_of_dispatching(self, client, gestor, rule, template):
        announcement = _post(rule, template)
        client.force_login(gestor)
        when = timezone.localtime(timezone.now() + timedelta(hours=3))

        response = _confirmed_post(
            client,
            f"/api/v1/backstage/marketing/announcements/{announcement.pk}/approve/",
            {
                "base_version": 1,
                "publish_mode": "scheduled",
                "publish_at": when.isoformat(),
                "publish_timezone": "America/Sao_Paulo",
            },
            key="scheduled-publish-contract-0001",
        )

        assert response.status_code == 200
        assert response.json()["scheduled"] is True
        assert response.json()["receipt"]["outcome"]["publish_at"] == when.isoformat()
        assert response.json()["receipt"]["outcome"]["publish_timezone"] == ("America/Sao_Paulo")
        assert list(MarketingOutbox.objects.values_list("available_at", flat=True)) == [when] * 2
        announcement.refresh_from_db()
        assert announcement.status == AnnouncementStatus.APPROVED
        assert announcement.publish_at is not None

    def test_named_timezone_rejects_a_naive_instant(self, client, gestor, rule, template):
        announcement = _post(rule, template)
        client.force_login(gestor)

        response = client.post(
            f"/api/v1/backstage/marketing/announcements/{announcement.pk}/approve/",
            data={
                "base_version": 1,
                "publish_mode": "scheduled",
                "publish_at": "2026-09-10T10:00:00",
                "publish_timezone": "America/Sao_Paulo",
            },
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="naive-schedule-contract-0001",
        )

        assert response.status_code == 422
        assert response.json()["code"] == "scheduled_publish_at_naive"
        assert MarketingCommandReceipt.objects.count() == 0

    def test_named_timezone_rejects_a_forged_offset(self, client, gestor, rule, template):
        announcement = _post(rule, template)
        client.force_login(gestor)

        response = client.post(
            f"/api/v1/backstage/marketing/announcements/{announcement.pk}/approve/",
            data={
                "base_version": 1,
                "publish_mode": "scheduled",
                "publish_at": "2026-09-10T10:00:00-02:00",
                "publish_timezone": "America/Sao_Paulo",
            },
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="offset-schedule-contract-001",
        )

        assert response.status_code == 422
        assert response.json()["code"] == "timezone_offset_mismatch"
        assert MarketingCommandReceipt.objects.count() == 0

    def test_schedule_at_expiry_is_rejected_without_delivery_rows(
        self,
        client,
        gestor,
        rule,
        template,
    ):
        expires_at = timezone.localtime(timezone.now() + timedelta(hours=3))
        announcement = _post(rule, template, expires_at=expires_at)
        client.force_login(gestor)

        response = _confirmed_post(
            client,
            f"/api/v1/backstage/marketing/announcements/{announcement.pk}/approve/",
            {
                "base_version": 1,
                "publish_mode": "scheduled",
                "publish_at": expires_at.isoformat(),
                "publish_timezone": "America/Sao_Paulo",
            },
            key="expiry-schedule-contract-0001",
        )

        assert response.status_code == 422
        assert response.json()["code"] == "scheduled_after_expiry"
        assert MarketingContentArtifact.objects.count() == 0
        assert MarketingOutbox.objects.count() == 0

    def test_approve_applies_the_card_edits_in_the_same_request(self, client, gestor, rule, template):
        announcement = _post(rule, template)
        client.force_login(gestor)

        response = _confirmed_post(
            client,
            f"/api/v1/backstage/marketing/announcements/{announcement.pk}/approve/",
            {
                "base_version": 1,
                "publish_mode": "now",
                "body": "Texto revisado pelo gestor",
                "platforms": ["instagram"],
            },
            key="approval-with-edits-contract-01",
        )

        assert response.status_code == 200
        announcement.refresh_from_db()
        assert announcement.content["body"] == "Texto revisado pelo gestor"
        assert announcement.platforms == ["instagram"]

    def test_garbage_date_is_refused_before_anything_is_published(self, client, gestor, rule, template):
        announcement = _post(rule, template)
        client.force_login(gestor)

        response = client.post(
            f"/api/v1/backstage/marketing/announcements/{announcement.pk}/approve/",
            data={
                "base_version": 1,
                "publish_mode": "scheduled",
                "publish_at": "amanhã cedo",
            },
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="invalid-schedule-contract-0001",
        )

        assert response.status_code == 422
        assert response.json()["code"] == "invalid_publish_at"
        announcement.refresh_from_db()
        assert announcement.status == AnnouncementStatus.PENDING_REVIEW

    def test_empty_body_is_refused(self, client, gestor, rule, template):
        announcement = _post(rule, template)
        client.force_login(gestor)

        response = client.post(
            f"/api/v1/backstage/marketing/announcements/{announcement.pk}/approve/",
            data={"base_version": 1, "publish_mode": "now", "body": "   "},
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="empty-body-contract-000001",
        )

        assert response.status_code == 422
        assert response.json()["code"] == "invalid_approval_content"


class TestPlatformResultDetail:
    """O painel precisa do PORQUÊ, e o handler não grava numa chave só."""

    def _results(self, client, gestor, rule, template, results):
        announcement = _post(rule, template, status=AnnouncementStatus.PUBLISHED, platform_results=results)
        client.force_login(gestor)
        response = client.get(HISTORY_URL)
        assert response.status_code == 200
        found = next(p for p in response.json()["announcements"] if p["pk"] == announcement.pk)
        return {r["platform"]: r for r in found["platform_results"]}

    def test_failure_reason_reaches_the_screen(self, client, gestor, rule, template):
        # O handler grava ``error`` na falha — ler só ``detail`` deixaria um
        # "falhou" mudo no histórico.
        results = self._results(
            client,
            gestor,
            rule,
            template,
            {"instagram": {"status": "failed", "error": "token expirado"}},
        )
        assert results["instagram"]["detail"] == "token expirado"

    def test_manual_pending_explains_itself(self, client, gestor, rule, template):
        results = self._results(
            client,
            gestor,
            rule,
            template,
            {"instagram": {"status": "pending_manual", "reason": "sem adapter configurado"}},
        )
        assert results["instagram"]["status"] == "pending_manual"
        assert results["instagram"]["detail"] == "sem adapter configurado"

    def test_whatsapp_reports_how_many_actually_went_out(self, client, gestor, rule, template):
        announcement = _post(
            rule,
            template,
            status=AnnouncementStatus.PUBLISHED,
            platforms=["whatsapp"],
            platform_results={"whatsapp": {"status": "sent", "sent": 38, "failed": 2}},
        )
        client.force_login(gestor)
        found = next(p for p in client.get(HISTORY_URL).json()["announcements"] if p["pk"] == announcement.pk)
        assert found["platform_results"][0]["detail"] == "38 enviados, 2 falharam"

    def test_a_clean_whatsapp_wave_does_not_invent_a_failure_count(self, client, gestor, rule, template):
        announcement = _post(
            rule,
            template,
            status=AnnouncementStatus.PUBLISHED,
            platforms=["whatsapp"],
            platform_results={"whatsapp": {"status": "sent", "sent": 40, "failed": 0}},
        )
        client.force_login(gestor)
        found = next(p for p in client.get(HISTORY_URL).json()["announcements"] if p["pk"] == announcement.pk)
        assert found["platform_results"][0]["detail"] == "40 enviados"

    def test_targeted_platform_with_no_answer_yet_stays_visible(self, client, gestor, rule, template):
        # Silêncio no painel esconderia justamente o caso que precisa de ação.
        results = self._results(client, gestor, rule, template, {})
        assert results["instagram"]["status"] == "queued"


# ── Disparo manual (F8) ──────────────────────────────────────────────
#
# Até aqui um anúncio só nascia de evento operacional, então "quero avisar meus clientes
# hoje" não tinha caminho nenhum. Esta é a Action que dá produtor real ao
# `Trigger.MANUAL`.


def _fire_url(rule) -> str:
    return f"{RULES_URL}{rule.pk}/fire/"


class TestManualFire:
    def test_fire_quota_counts_one_idempotent_intent_not_confirmation_round_trips(
        self, client, gestor, rule, template, monkeypatch
    ):
        from django.core.cache import cache

        from shopman.backstage.api.throttles import (
            MarketingFireShopThrottle,
            MarketingFireUserThrottle,
        )

        monkeypatch.setattr(MarketingFireUserThrottle, "rate", "1/hour", raising=False)
        monkeypatch.setattr(MarketingFireShopThrottle, "rate", "100/day", raising=False)
        cache.clear()
        template.body = "Novidades frescas hoje!"
        template.save(update_fields=["body"])
        client.force_login(gestor)

        response = _confirmed_post(
            client,
            _fire_url(rule),
            {"base_version": rule.version},
            key="fire-one-logical-operation-0001",
        )

        assert response.status_code == 200
        limited = client.post(
            _fire_url(rule),
            data={"base_version": rule.version + 1},
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="fire-second-logical-operation-0001",
        )
        assert limited.status_code == 429
        assert int(limited.headers["Retry-After"]) > 0

    def test_body_bypass_is_rejected_before_any_announcement_or_effect(self, client, gestor, rule):
        client.force_login(gestor)
        resp = client.post(
            _fire_url(rule),
            data={
                "base_version": rule.version,
                "body": "Fornada extra hoje, a partir das 16h.",
            },
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="fire-body-bypass-0001",
        )

        assert resp.status_code == 422
        assert resp.json()["code"] == "unknown_command_fields"
        assert resp.json()["field_errors"]["payload"] == ["body"]
        assert Announcement.objects.filter(rule=rule).count() == 0
        assert MarketingCommandReceipt.objects.count() == 0

    def test_fire_resolves_the_event_audience_with_the_chosen_product(self, client, gestor, rule, template):
        """A campanha "quem favoritou" contava 1 e o disparo respondia "ninguém elegível".

        O disparo resolvia o público SEM o SKU; ``favorites`` nem rodava. Contagem,
        aprovação e disparo têm de olhar para a mesma lista.
        """
        from shopman.guestman import ConsentService
        from shopman.guestman.models import Customer
        from shopman.offerman.models import Product

        from shopman.storefront.models import CustomerFavorite

        Product.objects.create(sku="BE", name="Baguete Gergelim", base_price_q=1200)
        customer = Customer.objects.create(
            ref="CLI-FAV-FIRE",
            first_name="Pablo",
            phone="+5543999998811",
            birthday=date(1990, 1, 1),
        )
        ConsentService.grant_consent(customer.ref, "whatsapp", source="test")
        CustomerFavorite.objects.create(customer_ref=customer.ref, sku="BE")
        rule.platforms = ["whatsapp"]
        rule.requires_approval = False
        rule.save(update_fields=["platforms", "requires_approval"])
        client.force_login(gestor)
        payload = {"base_version": rule.version, "sku": "BE"}

        counted = client.post(
            COUNT_URL,
            {"audience_rules": rule.audience_rules, "sku": "BE"},
            content_type="application/json",
        ).json()
        assert counted["total"] == 1

        response = _confirmed_post(client, _fire_url(rule), payload, key="fire-fav-sku-0001")

        assert response.status_code == 200, response.json()
        assert response.json()["receipt"]["outcome"]["audience_count"] == 1
        announcement = Announcement.objects.get(rule=rule)
        assert announcement.audience["favorites_count"] == 1
        assert announcement.audience["total"] == 1

    def test_confirmed_fire_creates_review_snapshot_receipt_and_audit_without_delivery(
        self, client, gestor, rule, template
    ):
        from shopman.guestman import ConsentService
        from shopman.guestman.models import Customer, PriceTier

        template.body = "Novidades frescas hoje!"
        template.save(update_fields=["body"])
        tier = PriceTier.objects.create(ref="fire-local", name="Disparo local")
        customer = Customer.objects.create(
            ref="CLI-FIRE-1",
            first_name="Ana",
            phone="+5543999998801",
            price_tiers=tier,
            birthday=date(1990, 1, 1),
        )
        ConsentService.grant_consent(customer.ref, "whatsapp", source="test")
        rule.audience_rules = {"price_tiers": [tier.ref]}
        rule.requires_approval = False
        rule.save(update_fields=["audience_rules", "requires_approval"])
        client.force_login(gestor)
        payload = {"base_version": rule.version}
        key = "fire-safe-command-0001"

        challenge = client.post(
            _fire_url(rule),
            data=payload,
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY=key,
        )

        assert challenge.status_code == 428
        confirmation = challenge.json()["confirmation"]
        assert confirmation["resource_ref"] == f"campaign:{rule.pk}"
        assert confirmation["base_version"] == rule.version
        assert confirmation["audience_count"] == 1
        # Disparar não publica e não envia: o desafio existe para congelar versão,
        # permissão e público — não para cobrar do gestor uma senha por um rascunho.
        # O portão da consequência é a aprovação, e ele continua inteiro.
        assert confirmation["mode"] == "none"
        assert confirmation["step_up"] == "none"
        assert confirmation["typed_phrase"] == ""
        assert Announcement.objects.filter(rule=rule).count() == 0
        assert MarketingCommandReceipt.objects.count() == 0

        response = _confirmed_post(client, _fire_url(rule), payload, key=key)

        assert response.status_code == 200
        result = response.json()
        assert result["replayed"] is False
        assert result["receipt"]["kind"] == "fire"
        assert result["receipt"]["state"] == "completed"
        assert result["receipt"]["base_version"] == 1
        assert result["receipt"]["resulting_version"] == 2
        assert result["receipt"]["outcome"]["audience_count"] == 1
        announcement = Announcement.objects.get(rule=rule)
        assert announcement.status == AnnouncementStatus.PENDING_REVIEW
        assert announcement.approved_by_id is None
        assert (
            AudienceSnapshot.objects.filter(
                announcement=announcement,
                version=announcement.version,
            ).count()
            == 1
        )
        receipt = MarketingCommandReceipt.objects.get(ref=result["receipt"]["ref"])
        event = MarketingAuditEvent.objects.get(command=receipt)
        assert event.event_type == MarketingAuditEvent.EventType.CAMPAIGN_FIRED
        assert event.snapshot_id is not None
        assert event.facts["requires_review"] is True
        rule.refresh_from_db()
        assert rule.version == 2
        assert MarketingOutbox.objects.count() == 0
        assert Directive.objects.count() == 0

        replay = client.post(
            _fire_url(rule),
            data=payload,
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY=key,
        )
        assert replay.status_code == 200
        assert replay.json()["replayed"] is True
        assert replay.json()["receipt"]["ref"] == result["receipt"]["ref"]
        assert Announcement.objects.filter(rule=rule).count() == 1

        reused_for_another_audience = client.post(
            _fire_url(rule),
            data={"base_version": 1, "audience_rules": {"tags": ["outra-intencao"]}},
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY=key,
        )
        assert reused_for_another_audience.status_code == 409
        assert reused_for_another_audience.json()["code"] == "idempotency_conflict"
        assert Announcement.objects.filter(rule=rule).count() == 1

        conflict = client.post(
            _fire_url(rule),
            data={"base_version": 1},
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="fire-stale-version-0001",
        )
        assert conflict.status_code == 409
        assert conflict.json()["code"] == "version_conflict"
        assert conflict.json()["current_version"] == 2
        assert conflict.json()["receipt_ref"]
        assert Announcement.objects.filter(rule=rule).count() == 1

    def test_product_is_chosen_before_confirmation_and_sealed_in_the_result(self, client, gestor, rule, monkeypatch):
        from shopman.guestman import ConsentService
        from shopman.guestman.models import Customer, PriceTier
        from shopman.offerman.models import Product

        product = Product.objects.create(
            sku="MDL",
            name="Madeleine",
            base_price_q=700,
        )
        tier = PriceTier.objects.create(ref="madeleine-local", name="Madeleine local")
        customer = Customer.objects.create(
            ref="CLI-MDL-1",
            first_name="Bia",
            phone="+5543999998802",
            price_tiers=tier,
        )
        ConsentService.grant_consent(customer.ref, "whatsapp", source="test")
        rule.audience_rules = {"price_tiers": [tier.ref]}
        rule.save(update_fields=["audience_rules"])
        client.force_login(gestor)

        missing = client.post(
            _fire_url(rule),
            data={"base_version": rule.version},
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="fire-product-missing-0001",
        )

        assert missing.status_code == 422
        assert missing.json()["code"] == "marketing_product_required"
        assert missing.json()["field_errors"]["sku"] == ["Escolha um produto para a prévia."]
        assert MarketingCommandReceipt.objects.count() == 0

        from shopman.shop.services import campaign as campaign_service

        real_resolve_content = campaign_service.resolve_content
        resolved = []

        def counted_resolve_content(*args, **kwargs):
            content = real_resolve_content(*args, **kwargs)
            resolved.append(content)
            return content

        monkeypatch.setattr(campaign_service, "resolve_content", counted_resolve_content)
        payload = {"base_version": rule.version, "sku": product.sku}
        response = _confirmed_post(
            client,
            _fire_url(rule),
            payload,
            key="fire-product-selected-0001",
        )

        assert response.status_code == 200
        # Uma leitura no desafio e uma na confirmação. O conteúdo autorizado é
        # entregue à criação sem uma terceira resolução sujeita a TOCTOU.
        assert len(resolved) == 2
        result = response.json()
        assert result["receipt"]["outcome"]["sku"] == product.sku
        announcement = Announcement.objects.get(rule=rule)
        assert announcement.trigger_context["sku"] == product.sku
        assert announcement.content["body"] == "Madeleine disponível a partir das 10h!"
        receipt = MarketingCommandReceipt.objects.get(ref=result["receipt"]["ref"])
        assert MarketingAuditEvent.objects.get(command=receipt).facts["sku"] == product.sku

    def test_zero_and_degraded_audience_fail_closed(self, client, gestor, rule, monkeypatch):
        from shopman.shop.services.audience import AudienceResult

        rule.platforms = ["whatsapp"]
        rule.audience_rules = {"price_tiers": ["nobody"]}
        rule.save(update_fields=["platforms", "audience_rules"])
        client.force_login(gestor)

        zero = client.post(
            _fire_url(rule),
            data={"base_version": rule.version},
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="fire-zero-audience-0001",
        )
        assert zero.status_code == 422
        assert zero.json()["code"] == "no_eligible_audience"
        assert zero.json()["receipt_ref"]
        assert Announcement.objects.filter(rule=rule).count() == 0

        zero_replay = client.post(
            _fire_url(rule),
            data={"base_version": rule.version},
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="fire-zero-audience-0001",
        )
        assert zero_replay.status_code == 422
        assert zero_replay.json()["receipt_ref"] == zero.json()["receipt_ref"]

        monkeypatch.setattr(
            "shopman.shop.services.marketing_fire.audience_service.resolve",
            lambda *args, **kwargs: AudienceResult(degraded_sources=("consent",)),
        )
        degraded = client.post(
            _fire_url(rule),
            data={"base_version": rule.version},
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="fire-degraded-audience-0001",
        )
        assert degraded.status_code == 503
        assert degraded.json()["code"] == "audience_degraded"
        assert degraded.json()["retryable"] is True
        assert degraded.json()["receipt_ref"]
        assert Announcement.objects.filter(rule=rule).count() == 0

    def test_public_only_campaign_creates_review_with_no_contact_audience(self, client, gestor, rule, template):
        template.body = "Um pequeno respiro bonito no seu dia."
        template.save(update_fields=["body"])
        rule.platforms = ["instagram"]
        # Mesmo uma regra salva de contatos não define o destino de um Story público.
        rule.audience_rules = {"price_tiers": ["nobody"]}
        rule.save(update_fields=["platforms", "audience_rules"])
        client.force_login(gestor)

        response = _confirmed_post(
            client,
            _fire_url(rule),
            {"base_version": rule.version},
            key="fire-public-without-contact-audience-0001",
        )

        assert response.status_code == 200
        result = response.json()
        assert result["receipt"]["outcome"]["audience_count"] == 0
        announcement = Announcement.objects.get(rule=rule)
        assert announcement.status == AnnouncementStatus.PENDING_REVIEW
        assert announcement.platforms == ["instagram"]
        assert "audience_rules" not in announcement.trigger_context
        snapshot = AudienceSnapshot.objects.get(
            announcement=announcement,
            version=announcement.version,
        )
        assert snapshot.summary["eligible_count"] == 0
        assert snapshot.members.count() == 0
        assert MarketingOutbox.objects.count() == 0

    def test_inactive_and_private_audience_are_rejected_safely(self, client, gestor, rule):
        client.force_login(gestor)
        private = client.post(
            _fire_url(rule),
            data={
                "base_version": rule.version,
                "audience_rules": {"customer_refs": ["CLI-SEGREDO"]},
            },
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="fire-private-audience-0001",
        )
        assert private.status_code == 422
        assert private.json()["code"] == "invalid_audience_rules"
        assert MarketingCommandReceipt.objects.count() == 0

        rule.is_active = False
        rule.save(update_fields=["is_active"])
        inactive = client.post(
            _fire_url(rule),
            data={"base_version": rule.version},
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="fire-inactive-campaign-0001",
        )
        assert inactive.status_code == 422
        assert inactive.json()["code"] == "campaign_inactive"
        assert inactive.json()["receipt_ref"]
        assert Announcement.objects.count() == 0

    def test_firing_requires_the_permission(self, client, rule):
        outsider = User.objects.create_user(username="curioso", password="x", is_staff=True)
        client.force_login(outsider)
        resp = client.post(_fire_url(rule), data={}, content_type="application/json")
        assert resp.status_code == 403


# ── Escolher o template do WhatsApp DAQUI, não no Admin ──────────────
#
# "Admin = só config" limita o Admin; não exila configuração do app de operador. Escolher
# o template com que o anúncio sai é inseparável de operar o anúncio.

WA_TEMPLATE_URL = "/api/v1/backstage/marketing/whatsapp-template/"

FAKE_FLOWS = (
    ("content20240614222050_512341", "Fresh batch announcement"),
    ("content20210201131015_377918", "Product available alert"),
)


@pytest.fixture
def flows(monkeypatch):
    from shopman.shop.services import manychat_flows

    now = timezone.now()
    catalog = manychat_flows.FlowCatalog(
        flows=FAKE_FLOWS,
        state="fresh",
        checked_at=now,
        facts_as_of=now,
        fresh_until=now + timedelta(minutes=5),
        catalog_hash="a" * 64,
    )
    monkeypatch.setattr(manychat_flows, "flow_catalog", lambda **kw: catalog)


@pytest.fixture
def no_flows(monkeypatch):
    """A plataforma não respondeu — diferente de uma lista vazia conhecida."""
    from shopman.shop.services import manychat_flows

    now = timezone.now()
    catalog = manychat_flows.FlowCatalog(
        flows=(),
        state="unavailable",
        checked_at=now,
        facts_as_of=None,
        fresh_until=None,
        catalog_hash="",
        reason_code="manychat_catalog_unreachable",
    )
    monkeypatch.setattr(manychat_flows, "flow_catalog", lambda **kw: catalog)


@pytest.fixture
def empty_flows(monkeypatch):
    from shopman.shop.services import manychat_flows

    now = timezone.now()
    catalog = manychat_flows.FlowCatalog(
        flows=(),
        state="fresh",
        checked_at=now,
        facts_as_of=now,
        fresh_until=now + timedelta(minutes=5),
        catalog_hash="b" * 64,
    )
    monkeypatch.setattr(manychat_flows, "flow_catalog", lambda **kw: catalog)


class TestWhatsAppTemplateFromTheSurface:
    def test_it_lists_the_approved_templates(self, client, gestor, flows):
        client.force_login(gestor)
        body = client.get(WA_TEMPLATE_URL).json()

        assert body["can_list"] is True
        assert {t["ns"] for t in body["available"]} == {ns for ns, _ in FAKE_FLOWS}
        assert body["current"] == ""
        assert body["configured"] is False
        assert body["version"] == 1
        assert body["catalog_state"] == "fresh"
        assert body["command_available"] is True

    def test_config_write_requires_version_idempotency_and_confirmation(self, client, gestor, flows):
        from shopman.shop.models import NotificationTemplate

        client.force_login(gestor)
        resp = client.post(
            WA_TEMPLATE_URL,
            data={"flow_ns": FAKE_FLOWS[0][0], "base_version": 1},
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="configure-flow-command-0001",
        )

        assert resp.status_code == 428
        assert resp.json()["code"] == "confirmation_required"
        assert resp.json()["confirmation"]["step_up"] == "totp"
        assert not NotificationTemplate.objects.filter(event="announcement_published").exists()

    def test_confirmed_command_returns_durable_receipt_and_new_version(self, client, gestor, flows, monkeypatch):
        from shopman.shop.models import (
            MarketingPlatformAuditEvent,
            NotificationTemplate,
        )

        monkeypatch.setattr(
            "shopman.backstage.api.marketing._command_authorizer",
            lambda *args, **kwargs: lambda context, receipt: None,
        )
        client.force_login(gestor)
        response = client.post(
            WA_TEMPLATE_URL,
            data={"flow_ns": FAKE_FLOWS[0][0], "base_version": 1},
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="configure-flow-confirmed-0001",
        )

        assert response.status_code == 200
        body = response.json()
        assert body["receipt"]["state"] == "completed"
        assert body["receipt"]["resulting_version"] == 2
        assert body["receipt"]["resource_ref"] == "platform:whatsapp"
        assert NotificationTemplate.objects.get(event="announcement_published").version == 2
        assert MarketingPlatformAuditEvent.objects.count() == 1

        replay = client.post(
            WA_TEMPLATE_URL,
            data={"flow_ns": FAKE_FLOWS[0][0], "base_version": 1},
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="configure-flow-confirmed-0001",
        )
        assert replay.status_code == 200
        assert replay.json()["replayed"] is True
        assert MarketingPlatformAuditEvent.objects.count() == 1

    def test_clearing_cannot_bypass_the_command_protocol(self, client, gestor, flows):
        from shopman.shop.models import NotificationTemplate

        client.force_login(gestor)
        resp = client.post(WA_TEMPLATE_URL, data={"flow_ns": ""}, content_type="application/json")

        assert resp.status_code == 422
        assert resp.json()["code"] == "invalid_base_version"
        assert not NotificationTemplate.objects.filter(event="announcement_published").exists()

    def test_a_template_that_no_longer_exists_is_refused(self, client, gestor, flows):
        client.force_login(gestor)
        resp = client.post(
            WA_TEMPLATE_URL,
            data={
                "flow_ns": "content20200101000000_000000",
                "base_version": 1,
            },
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="configure-missing-flow-0001",
        )

        assert resp.status_code == 422
        assert resp.json()["code"] == "flow_not_active"

    def test_platform_outage_cannot_turn_into_an_unverified_write(self, client, gestor, no_flows):
        client.force_login(gestor)
        resp = client.post(
            WA_TEMPLATE_URL,
            data={
                "flow_ns": "content20991231235959_999999",
                "base_version": 1,
            },
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="configure-during-outage-0001",
        )

        assert resp.status_code == 503
        assert resp.json()["code"] == "platform_catalog_unavailable"
        assert resp["Retry-After"] == "30"

    def test_the_surface_distinguishes_cannot_list_from_empty(self, client, gestor, no_flows):
        client.force_login(gestor)
        body = client.get(WA_TEMPLATE_URL).json()

        assert body["can_list"] is False, "a tela precisa saber que não foi possível perguntar"
        assert body["catalog_state"] == "unavailable"
        assert body["command_available"] is False

    def test_successful_empty_catalog_is_not_reported_as_outage(self, client, gestor, empty_flows):
        client.force_login(gestor)

        body = client.get(WA_TEMPLATE_URL).json()

        assert body["can_list"] is True
        assert body["available"] == []
        assert body["catalog_state"] == "fresh"
        assert body["command_available"] is True

    def test_it_requires_the_campaign_permission(self, client, flows):
        outsider = User.objects.create_user(username="curioso2", password="x", is_staff=True)
        client.force_login(outsider)
        assert client.get(WA_TEMPLATE_URL).status_code == 403


class _SandboxAdapter:
    def __init__(self, *, accepted=True, available=True, error=None):
        self.accepted = accepted
        self.available = available
        self.error = error
        self.calls = []

    def is_available(self, _recipient):
        return self.available

    def send(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.accepted


@pytest.fixture
def test_lane(settings, monkeypatch):
    recipient = "4605528796186498"
    settings.SHOPMAN_MARKETING_TEST_TARGETS = {
        "owner-sandbox": {
            "label": "Dispositivo verificado",
            "recipient": recipient,
            "backend": "manychat",
            "sandbox": True,
            "ownership_verified": True,
        },
    }
    adapter = _SandboxAdapter()
    monkeypatch.setattr("shopman.shop.notifications._adapters", {"manychat": adapter})
    return adapter, recipient


class TestWhatsAppTestSend:
    """Teste isolado: ref verificada, receipt, max-1, quota e zero PII."""

    URL = "/api/v1/backstage/marketing/whatsapp-template/test/"
    KEY = "test-send-0123456789"

    def _post(self, client, payload, *, key=None):
        return client.post(
            self.URL,
            data=payload,
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY=key or self.KEY,
        )

    @pytest.fixture(autouse=True)
    def _balde_limpo(self):
        """O balde do rate-limit é do PROCESSO, não do teste.

        Sem isto, os cinco primeiros testes da classe consomem a cota do gestor e os
        seguintes recebem 429 — falha que parece do código e é do vizinho.
        """
        from django.core.cache import cache

        cache.clear()
        yield
        cache.clear()

    def test_staff_without_permission_cannot_send(self, client):
        User.objects.create_user(username="caixa2", password="x", is_staff=True)
        client.login(username="caixa2", password="x")
        assert client.post(self.URL).status_code == 403

    def test_a_verified_target_is_required(self, client, gestor):
        client.force_login(gestor)
        response = self._post(client, {})
        assert response.status_code == 422

    def test_free_recipient_and_audience_payload_are_rejected_before_adapter(self, client, gestor, test_lane):
        adapter, _recipient = test_lane
        client.force_login(gestor)
        response = self._post(
            client,
            {
                "target_ref": "owner-sandbox",
                "recipient": "4605528796186498,4605528796186499",
                "audience_rules": {"favorites": True},
            },
        )

        assert response.status_code == 422
        assert response.json()["code"] == "test_payload_not_isolated"
        assert adapter.calls == []

    def test_missing_idempotency_key_is_rejected(self, client, gestor, test_lane):
        client.force_login(gestor)
        response = client.post(
            self.URL,
            data={"target_ref": "owner-sandbox"},
            content_type="application/json",
        )
        assert response.status_code == 422

    def test_it_sends_once_and_returns_safe_receipt(self, client, gestor, test_lane):
        from shopman.offerman.models import Product

        from shopman.shop.models import MarketingTestReceipt

        adapter, recipient = test_lane
        Product.objects.create(
            sku="BAGUETE-TEST",
            name="Baguete",
            base_price_q=1600,
            is_published=True,
            is_sellable=True,
        )
        client.force_login(gestor)
        response = self._post(
            client,
            {
                "target_ref": "owner-sandbox",
                "sku": "BAGUETE-TEST",
            },
        )

        assert response.status_code == 200
        body = response.json()
        assert body["ok"] is True
        assert body["state"] == "accepted_unconfirmed"
        assert body["sandbox"] is True
        assert body["max_targets"] == 1
        assert body["target_ref"] == "owner-sandbox"
        assert body["event"] == "announcement_published"
        assert body["fields"]["customer_name"] == "Cliente teste"
        assert body["fields"]["product_name"] == "Baguete"
        assert body["fields"]["product_sku"] == "BAGUETE-TEST"
        assert len(adapter.calls) == 1
        assert adapter.calls[0]["recipient"] == recipient
        assert adapter.calls[0]["template"] == "announcement_published"
        assert recipient not in json.dumps(body)
        receipt = MarketingTestReceipt.objects.get(ref=body["receipt_ref"])
        assert receipt.sandbox is True
        assert receipt.max_targets == 1
        assert receipt.retention_until >= timezone.now() + timedelta(days=179)
        stored_fields = {field.name for field in receipt._meta.fields}
        assert "recipient" not in stored_fields
        assert "body" not in stored_fields
        assert "idempotency_key" not in stored_fields

    def test_transactional_test_sends_the_selected_configured_flow_event(self, client, gestor, test_lane):
        from shopman.shop.models import NotificationTemplate

        adapter, recipient = test_lane
        NotificationTemplate.objects.update_or_create(
            event="order_rescheduled",
            defaults={
                "subject": "Nova data",
                "body": "Pedido {order_ref_short}",
                "whatsapp_flow_ns": "content_order_rescheduled",
                "is_active": True,
            },
        )
        client.force_login(gestor)

        response = self._post(
            client,
            {
                "target_ref": "owner-sandbox",
                "event": "order_rescheduled",
            },
            key="test-send-transactional-0001",
        )

        assert response.status_code == 200
        body = response.json()
        assert body["event"] == "order_rescheduled"
        assert body["fields"]["order_ref_short"] == "A47"
        assert body["fields"]["order_ref"] == "TESTE-20260926-A47"
        assert body["fields"]["customer_name"] == "Cliente teste"
        assert body["fields"]["status_note"]
        assert len(adapter.calls) == 1
        assert adapter.calls[0]["recipient"] == recipient
        assert adapter.calls[0]["template"] == "order_rescheduled"

    def test_transactional_test_never_falls_back_to_free_text(self, client, gestor, test_lane, settings):
        from shopman.shop.models import NotificationTemplate

        adapter, _recipient = test_lane
        # Sem flow em LUGAR NENHUM: nem no registro, nem no mapa do settings. O
        # `order_rescheduled` tem flow de verdade no MANYCHAT_FLOW_MAP desde 29/09;
        # o que este teste prova é a recusa quando não há template aprovado.
        settings.SHOPMAN_MANYCHAT = {**settings.SHOPMAN_MANYCHAT, "flow_map": {}}
        NotificationTemplate.objects.update_or_create(
            event="order_rescheduled",
            defaults={
                "subject": "Nova data",
                "body": "Pedido {order_ref_short}",
                "whatsapp_flow_ns": "",
                "is_active": True,
            },
        )
        client.force_login(gestor)

        response = self._post(
            client,
            {
                "target_ref": "owner-sandbox",
                "event": "order_rescheduled",
            },
            key="test-send-transactional-0002",
        )

        assert response.status_code == 422
        assert response.json()["code"] == "invalid_test_send"
        assert "modelo aprovado" in response.json()["detail"]
        assert adapter.calls == []

    @pytest.mark.parametrize("event", ("announcement_published", "order_rescheduled"))
    def test_binding_change_after_receipt_is_denied_before_provider_effect(
        self, client, gestor, test_lane, monkeypatch, event
    ):
        from shopman.shop.models import MarketingTestReceipt, NotificationTemplate
        from shopman.shop.services import campaign

        adapter, _recipient = test_lane
        template, _created = NotificationTemplate.objects.update_or_create(
            event=event,
            defaults={
                "subject": "Nova data",
                "body": "Pedido {order_ref_short}",
                "whatsapp_flow_ns": "content_flow_a",
                "is_active": True,
                "version": 7,
            },
        )
        reserve = campaign._reserve_test_receipt

        def reserve_then_change(**kwargs):
            result = reserve(**kwargs)
            NotificationTemplate.objects.filter(pk=template.pk).update(
                whatsapp_flow_ns="content_flow_b",
                version=8,
            )
            return result

        monkeypatch.setattr(campaign, "_reserve_test_receipt", reserve_then_change)
        client.force_login(gestor)

        response = self._post(
            client,
            {
                "target_ref": "owner-sandbox",
                "event": event,
            },
            key=f"test-send-binding-race-{event}",
        )

        assert response.status_code == 409
        assert response.json()["code"] == "template_binding_changed"
        receipt = MarketingTestReceipt.objects.get(ref=response.json()["receipt_ref"])
        assert receipt.state == MarketingTestReceipt.State.DENIED
        assert receipt.failure_code == "template_binding_changed"
        assert adapter.calls == []

    def test_target_options_expose_safe_refs_never_recipient(self, client, gestor, test_lane, monkeypatch):
        _adapter, recipient = test_lane
        monkeypatch.setattr("shopman.shop.services.manychat_flows.list_flows", lambda: [])
        client.force_login(gestor)

        response = client.get("/api/v1/backstage/marketing/whatsapp-template/")

        assert response.json()["test_targets"] == [
            {
                "ref": "owner-sandbox",
                "label": "Dispositivo verificado",
                "backend": "manychat",
            }
        ]
        assert recipient not in response.content.decode()

    def test_same_key_same_payload_replays_receipt_without_second_effect(self, client, gestor, test_lane):
        adapter, _recipient = test_lane
        client.force_login(gestor)
        payload = {"target_ref": "owner-sandbox"}

        first = self._post(client, payload).json()
        second = self._post(client, payload).json()

        assert first["receipt_ref"] == second["receipt_ref"]
        assert second["replayed"] is True
        assert len(adapter.calls) == 1

    def test_same_key_different_payload_is_conflict(self, client, gestor, test_lane):
        client.force_login(gestor)
        assert self._post(client, {"target_ref": "owner-sandbox", "body": "A"}).status_code == 200

        response = self._post(client, {"target_ref": "owner-sandbox", "body": "B"})

        assert response.status_code == 409
        assert response.json()["code"] == "idempotency_conflict"

    def test_provider_exception_is_unknown_and_redacted(self, client, gestor, test_lane, monkeypatch):
        adapter, recipient = test_lane
        adapter.error = RuntimeError(f"vendor exploded for {recipient}")
        emitted = []
        monkeypatch.setattr(
            "shopman.shop.services.campaign.logger.warning",
            lambda message, *args: emitted.append(message % args),
        )
        client.force_login(gestor)

        response = self._post(client, {"target_ref": "owner-sandbox"})
        serialized = json.dumps(response.json()) + " ".join(emitted)

        assert response.status_code == 200
        assert response.json()["state"] == "unknown"
        assert response.json()["detail"] == "provider_outcome_unknown"
        assert recipient not in serialized
        assert "vendor exploded" not in serialized

    def test_unavailable_sandbox_is_503_with_a_safe_receipt(self, client, gestor, test_lane):
        from shopman.shop.models import MarketingTestReceipt

        adapter, _recipient = test_lane
        adapter.available = False
        client.force_login(gestor)

        response = self._post(client, {"target_ref": "owner-sandbox"})

        assert response.status_code == 503
        assert response.json()["code"] == "sandbox_unavailable"
        receipt = MarketingTestReceipt.objects.get(ref=response.json()["receipt_ref"])
        assert receipt.state == MarketingTestReceipt.State.FAILED_FINAL

    def test_busy_contact_is_503_denied_and_never_reads_as_accepted(self, client, gestor, test_lane):
        """O adiamento do ManyChat é um dict — e `bool(dict)` é True.

        Contar o dict pela verdade dele gravava "aceito" para um teste que não
        escreveu nada no contato. Ocupado é "espere a janela", não recusa do provedor.
        """
        from shopman.shop.models import MarketingTestReceipt

        adapter, recipient = test_lane
        adapter.accepted = {
            "success": False,
            "error": "subscriber_busy",
            "retry_after_seconds": 120,
        }
        client.force_login(gestor)

        response = self._post(client, {"target_ref": "owner-sandbox"})

        assert response.status_code == 503
        assert response.json()["code"] == "sandbox_unavailable"
        assert "Nenhuma mensagem saiu" in response.json()["detail"]
        assert recipient not in response.content.decode()
        receipt = MarketingTestReceipt.objects.get(ref=response.json()["receipt_ref"])
        assert receipt.state == MarketingTestReceipt.State.DENIED
        assert receipt.failure_code == "subscriber_busy"
        assert len(adapter.calls) == 1

    def test_sixth_test_in_an_hour_is_throttled_with_retry_after(self, client, gestor, test_lane):
        adapter, _recipient = test_lane
        client.force_login(gestor)
        for index in range(5):
            response = self._post(
                client,
                {"target_ref": "owner-sandbox"},
                key=f"test-send-throttle-{index:04d}",
            )
            assert response.status_code == 200

        response = self._post(
            client,
            {"target_ref": "owner-sandbox"},
            key="test-send-throttle-9999",
        )

        assert response.status_code == 429
        assert int(response.headers["Retry-After"]) > 0
        assert len(adapter.calls) == 5

    def test_twenty_first_test_in_rolling_day_is_shop_throttled(self, client, gestor, test_lane, monkeypatch):
        adapter, _recipient = test_lane
        monkeypatch.setattr("shopman.shop.services.campaign._TEST_USER_HOURLY_LIMIT", 100)
        client.force_login(gestor)
        for index in range(20):
            assert (
                self._post(
                    client,
                    {"target_ref": "owner-sandbox"},
                    key=f"test-send-daily-{index:04d}",
                ).status_code
                == 200
            )

        response = self._post(
            client,
            {"target_ref": "owner-sandbox"},
            key="test-send-daily-9999",
        )

        assert response.status_code == 429
        assert int(response.headers["Retry-After"]) > 3600
        assert len(adapter.calls) == 20

    def test_test_path_never_calls_audience_resolver(self, client, gestor, test_lane, monkeypatch):
        monkeypatch.setattr(
            "shopman.shop.services.audience.resolve",
            lambda *_args, **_kwargs: pytest.fail("test-send alcançou audience resolver"),
        )
        client.force_login(gestor)

        assert self._post(client, {"target_ref": "owner-sandbox"}).status_code == 200


# ── Quantas pessoas isto alcança ─────────────────────────────────────


COUNT_URL = "/api/v1/backstage/marketing/audience/count/"


class TestAudienceCount:
    """⚠️ A tela deixava escolher público às cegas: o tamanho só aparecia depois do envio.

    E sem contagem, a diferença entre somar e cruzar as regras era invisível — "leais +
    atacado" alargava para 5 quando o gestor queria os 2 que são as duas coisas.
    """

    def _audience(self):
        """Três pessoas: uma fiel-e-atacado, uma só fiel, uma só atacado."""
        from shopman.guestman import ConsentService
        from shopman.guestman.contrib.insights.models import CustomerInsight
        from shopman.guestman.models import Customer, PriceTier

        atacado = PriceTier.objects.create(ref="atacado", name="Atacado")
        rows = [
            ("CLI-BOTH", "+5543999993001", atacado, "loyal_customer"),
            ("CLI-LOYAL", "+5543999993002", None, "loyal_customer"),
            ("CLI-WHOLE", "+5543999993003", atacado, "at_risk"),
        ]
        for ref, phone, tier, segment in rows:
            customer = Customer.objects.create(
                ref=ref,
                first_name="Ana",
                phone=phone,
                price_tiers=tier,
                birthday=date(1990, 1, 1),
            )
            CustomerInsight.objects.create(customer=customer, rfm_segment=segment)
            ConsentService.grant_consent(ref, "whatsapp", source="test")

    def test_the_gate_holds(self, client, django_user_model):
        """Público é informação de cliente: quem não gerencia campanha não conta ninguém."""
        django_user_model.objects.create_user(username="caixa", password="x", is_staff=True)
        client.login(username="caixa", password="x")
        assert client.post(COUNT_URL, {}, content_type="application/json").status_code == 403

    def test_adding_rules_widens_the_reach(self, client, gestor):
        self._audience()
        client.force_login(gestor)

        response = client.post(
            COUNT_URL,
            {"audience_rules": {"price_tiers": ["atacado"], "rfm_segments": ["loyal_customer"]}},
            content_type="application/json",
        )

        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 3
        assert data["match"] == "any"
        assert data["match_label"] == "Somando as regras"

    def test_crossing_rules_narrows_it(self, client, gestor):
        """ "fiéis QUE são atacado" — o recorte que a união não sabe fazer."""
        self._audience()
        client.force_login(gestor)

        response = client.post(
            COUNT_URL,
            {
                "audience_rules": {
                    "price_tiers": ["atacado"],
                    "rfm_segments": ["loyal_customer"],
                    "match": "all",
                }
            },
            content_type="application/json",
        )

        data = response.json()
        assert data["total"] == 1
        assert data["match_label"] == "Cruzando as regras"

    def test_the_parts_explain_the_total(self, client, gestor):
        """ ""Grupo 2, comportamento 2, total 1": a leitura junta ensina o recorte."""
        self._audience()
        client.force_login(gestor)

        data = client.post(
            COUNT_URL,
            {
                "audience_rules": {
                    "price_tiers": ["atacado"],
                    "rfm_segments": ["loyal_customer"],
                    "match": "all",
                }
            },
            content_type="application/json",
        ).json()

        parts = {part["label"]: part["count"] for part in data["parts"]}
        assert parts == {"Grupo": 2, "Comportamento de compra": 2}
        assert data["total"] == 1

    def test_nothing_chosen_is_not_the_same_as_nobody_found(self, client, gestor):
        """A tela precisa dizer coisas diferentes nos dois casos."""
        client.force_login(gestor)

        empty = client.post(COUNT_URL, {}, content_type="application/json").json()
        assert empty["empty_selection"] is True
        assert empty["total"] == 0
        assert empty["parts"] == []

        chosen = client.post(
            COUNT_URL,
            {"audience_rules": {"birthday_today": True}},
            content_type="application/json",
        ).json()
        assert chosen["empty_selection"] is False
        assert chosen["total"] == 0

    def test_the_count_says_who_the_rule_found_and_why_they_cannot_receive(self, client, gestor):
        """O caso da Baguete Gergelim (16/09): 1 favoritou, "0 pessoas recebem".

        O gestor favoritou o produto pelo celular, abriu o Marketing e leu "ninguém se
        encaixa". A regra tinha achado 1 pessoa; o envio a barrou por falta de data de
        nascimento (sem prova de 18+ não há marketing direto) e a outra, por falta de
        consentimento. A resposta precisa carregar os dois lados: quem a regra achou
        (``parts``) e por que não recebe (``excluded_by_reason``) — é o contrato que a
        tela lê para o zero dizer qual zero é.
        """
        from shopman.guestman import ConsentService
        from shopman.guestman.models import Customer

        from shopman.storefront.models import CustomerFavorite

        Customer.objects.create(ref="CLI-SEM-DATA", first_name="Pablo", phone="+5543999993101")
        Customer.objects.create(
            ref="CLI-SEM-CONSENT",
            first_name="Ana",
            phone="+5543999993102",
            birthday=date(1990, 1, 1),
        )
        Customer.objects.create(
            ref="CLI-OK",
            first_name="Bia",
            phone="+5543999993103",
            birthday=date(1990, 1, 1),
        )
        ConsentService.grant_consent("CLI-OK", "whatsapp", source="test")
        for ref in ("CLI-SEM-DATA", "CLI-SEM-CONSENT", "CLI-OK"):
            CustomerFavorite.objects.create(customer_ref=ref, sku="BE")
        client.force_login(gestor)

        data = client.post(
            COUNT_URL,
            {"audience_rules": {"favorites": True}, "sku": "BE"},
            content_type="application/json",
        ).json()

        assert data["total"] == 1
        assert data["parts"] == [{"label": "Favoritaram o produto", "count": 3}]
        assert data["excluded_by_reason"] == {"age_not_declared": 1, "missing_consent": 1}
        assert data["can_approve"] is True
        assert data["blocked_reason"] == ""

    def test_favorites_without_a_product_do_not_run_and_the_zero_says_nothing_was_found(self, client, gestor):
        """Sem SKU a regra ``favorites`` nem roda: não é "achou e barrou", é "não perguntou"."""
        from shopman.guestman.models import Customer

        from shopman.storefront.models import CustomerFavorite

        Customer.objects.create(ref="CLI-FAV", first_name="Pablo", phone="+5543999993104")
        CustomerFavorite.objects.create(customer_ref="CLI-FAV", sku="BE")
        client.force_login(gestor)

        data = client.post(
            COUNT_URL,
            {"audience_rules": {"favorites": True}},
            content_type="application/json",
        ).json()

        assert data["total"] == 0
        assert data["parts"] == []
        assert data["empty_selection"] is True
        assert data["excluded_by_reason"] == {}

    def test_the_count_refuses_the_private_selector_like_fire_and_crud_do(self, client, gestor):
        """``customer_refs`` é seletor privado: disparo e cadastro recusam, a contagem aceitava.

        Aceitar virava oráculo por pessoa — quem só pode contar descobria, por ref, se o
        cliente está ativo, tem telefone, é maior de idade e consentiu.
        """
        client.force_login(gestor)

        response = client.post(
            COUNT_URL,
            {"audience_rules": {"customer_refs": ["CLI-SEGREDO"]}},
            content_type="application/json",
        )

        assert response.status_code == 422
        assert response.json()["code"] == "invalid_audience_rules"
        assert response.json()["field_errors"]["audience_rules"] == ["customer_refs"]

    def test_a_delivered_alert_remains_an_active_marketing_opt_in(self, client, gestor):
        """Uma entrega aceita não consome a assinatura persistente do cliente."""
        from shopman.storefront.models import StockAlertDelivery, StockAlertOccurrence
        from shopman.storefront.services import stock_alerts

        client.force_login(gestor)
        subscriptions = [
            stock_alerts.subscribe("BF", phone="+5543999993010", adult_declared=True),
            stock_alerts.subscribe("BF", phone="+5543999993011", adult_declared=True),
        ]
        occurrence = StockAlertOccurrence.objects.create(
            sku="BF",
            event_type="production_ready",
            semantic_key="production_ready:BF:test-batch",
            source_ref="test-batch",
            status=StockAlertOccurrence.Status.ELIGIBLE,
        )
        StockAlertDelivery.objects.bulk_create(
            [
                StockAlertDelivery(
                    subscription=subscription,
                    occurrence=occurrence,
                    status=StockAlertDelivery.Status.ACCEPTED,
                )
                for subscription in subscriptions
            ]
        )

        data = client.post(
            COUNT_URL,
            {"audience_rules": {"alerts": True}, "sku": "BF"},
            content_type="application/json",
        ).json()

        assert data["total"] == 2
        assert data["alerts_pending"] == 2
        assert data["alerts_notified"] == 2

    def test_a_queue_nobody_ever_joined_is_a_different_zero(self, client, gestor):
        client.force_login(gestor)

        data = client.post(
            COUNT_URL,
            {"audience_rules": {"alerts": True}, "sku": "SEM-FILA"},
            content_type="application/json",
        ).json()

        assert data["alerts_pending"] == 0
        assert data["alerts_notified"] == 0

    def test_the_alert_queue_is_silent_when_the_rule_did_not_run(self, client, gestor):
        """Sem SKU a regra ``alerts`` não resolve nada — e ``-1`` diz isso."""
        client.force_login(gestor)

        data = client.post(
            COUNT_URL,
            {"audience_rules": {"alerts": True}},
            content_type="application/json",
        ).json()

        assert data["alerts_pending"] == -1
        assert data["alerts_notified"] == -1

    def test_it_never_returns_a_recipient(self, client, gestor):
        """Só números. A lista de destinatários não sai da resolução — nem para contar."""
        self._audience()
        client.force_login(gestor)

        raw = client.post(
            COUNT_URL,
            {"audience_rules": {"price_tiers": ["atacado"]}},
            content_type="application/json",
        ).content.decode()

        assert "5543999993001" not in raw
        assert "CLI-BOTH" not in raw

    def test_source_outage_is_explicit_and_blocks_approval(self, client, gestor):
        from unittest.mock import patch

        client.force_login(gestor)
        with patch(
            "shopman.shop.adapters.audience_sources.favorite_customer_refs",
            side_effect=RuntimeError("unavailable"),
        ):
            data = client.post(
                COUNT_URL,
                {"sku": "SKU-OUTAGE", "audience_rules": {"favorites": True}},
                content_type="application/json",
            ).json()

        assert data["total"] == 0
        assert data["degraded_sources"] == ["favorites"]
        assert data["can_approve"] is False
        assert data["blocked_reason"]

    def test_a_broken_payload_counts_nobody_instead_of_exploding(self, client, gestor):
        client.force_login(gestor)
        response = client.post(
            COUNT_URL,
            {"audience_rules": "atacado"},
            content_type="application/json",
        )
        assert response.status_code == 200
        assert response.json()["total"] == 0


# ── Post do Google Meu Negócio ──────────────────────────────────────


def _approve_google(client, announcement, *, key, **edits):
    return _confirmed_post(
        client,
        f"/api/v1/backstage/marketing/announcements/{announcement.pk}/approve/",
        {
            "base_version": announcement.version,
            "publish_mode": "now",
            "platforms": ["google_business"],
            **edits,
        },
        key=key,
    )


def _sealed_google(announcement) -> dict:
    artifact = MarketingContentArtifact.objects.get(announcement=announcement)
    return artifact.payload["resolved_artifacts"]["google_business"]["provider_fields"]


class TestGoogleBusinessPost:
    """O post do Google escolhido na revisão chega selado, e as travas voltam no campo.

    O card manda ``google_business`` (tipo e botão) junto da aprovação — um request só,
    como o resto das edições. A prévia confere as mesmas travas antes.
    """

    def test_review_button_choice_is_sealed(self, client, gestor, rule, template):
        announcement = _post(rule, template, platforms=["google_business"])
        client.force_login(gestor)

        response = _approve_google(
            client,
            announcement,
            key="gbp-button-call-0001",
            google_business={"publication_format": "standard", "call_to_action": "call"},
        )

        assert response.status_code == 200, response.content
        assert _sealed_google(announcement) == {
            "call_to_action": "call",
            "publication_format": "standard",
        }

    def test_approval_without_choice_seals_no_button(self, client, gestor, rule, template):
        announcement = _post(rule, template, platforms=["google_business"])
        client.force_login(gestor)

        response = _approve_google(client, announcement, key="gbp-no-button-0001")

        assert response.status_code == 200, response.content
        assert _sealed_google(announcement) == {"publication_format": "standard"}

    def test_event_from_the_review_is_sealed(self, client, gestor, rule, template):
        announcement = _post(rule, template, platforms=["google_business"])
        client.force_login(gestor)

        response = _approve_google(
            client,
            announcement,
            key="gbp-event-review-0001",
            google_business={
                "publication_format": "event",
                "call_to_action": "learn_more",
                "event_title": "Semana do Pão",
                "event_start": "2099-10-05T08:00",
                "event_end": "2099-10-11T19:00",
            },
        )

        assert response.status_code == 200, response.content
        sealed = _sealed_google(announcement)
        assert sealed["publication_format"] == "event"
        assert sealed["event_title"] == "Semana do Pão"
        assert sealed["call_to_action"] == "learn_more"

    def test_link_button_without_link_comes_back_on_the_field(self, client, gestor, rule, template):
        announcement = _post(
            rule,
            template,
            platforms=["google_business"],
            content={"body": "Um lugar onde o tempo é bem-vindo", "hashtags": [], "link": "", "image_url": ""},
        )
        client.force_login(gestor)

        response = _approve_google(
            client,
            announcement,
            key="gbp-link-button-0001",
            google_business={"publication_format": "standard", "call_to_action": "learn_more"},
        )

        assert response.status_code == 422
        body = response.json()
        assert body["code"] == "google_call_to_action_link_required"
        assert "platform_content.google_business.call_to_action" in body["field_errors"]
        assert MarketingContentArtifact.objects.count() == 0
        announcement.refresh_from_db()
        assert announcement.status == AnnouncementStatus.PENDING_REVIEW

    def test_phone_in_text_is_refused_before_approval(self, client, gestor, rule, template):
        announcement = _post(rule, template, platforms=["google_business"])
        client.force_login(gestor)

        response = _approve_google(
            client,
            announcement,
            key="gbp-phone-in-text-0001",
            body="Encomende pelo (43) 3322-1100",
        )

        assert response.status_code == 422
        assert response.json()["code"] == "google_summary_has_phone"
        assert "content.body" in response.json()["field_errors"]

    def test_offer_without_campaign_promotion_is_refused(self, client, gestor, rule, template):
        announcement = _post(rule, template, platforms=["google_business"])
        client.force_login(gestor)

        response = _approve_google(
            client,
            announcement,
            key="gbp-offer-no-promo-0001",
            google_business={"publication_format": "offer"},
        )

        assert response.status_code == 422
        assert response.json()["code"] == "google_offer_promotion_required"

    def test_review_cannot_write_the_sealed_offer_fields(self, client, gestor, rule, template):
        announcement = _post(rule, template, platforms=["google_business"])
        client.force_login(gestor)

        response = _approve_google(
            client,
            announcement,
            key="gbp-offer-title-0001",
            google_business={"publication_format": "offer", "offer_title": "Inventada"},
        )

        assert response.status_code == 422
        assert "google_business.offer_title" in response.json()["field_errors"]

    def test_preview_shows_the_google_refusal_before_approving(self, client, gestor):
        client.force_login(gestor)

        response = client.post(
            PREVIEW_URL,
            data={
                "body": "Ligue 43 99988-7766",
                "platforms": ["google_business"],
                "platform_content": {"google_business": {"publication_format": "standard", "call_to_action": "call"}},
            },
            content_type="application/json",
        )

        assert response.status_code == 422
        assert response.json()["code"] == "google_summary_has_phone"

    def test_review_preview_shows_the_button_chosen_in_the_card(self, client, gestor, rule, template):
        announcement = _post(rule, template, platforms=["google_business"])
        client.force_login(gestor)

        response = client.post(
            PREVIEW_URL,
            data={
                "announcement": announcement.pk,
                "body": "Croissant disponível a partir das 10h",
                "platforms": ["google_business"],
                "google_business": {
                    "publication_format": "standard",
                    "call_to_action": "call",
                },
            },
            content_type="application/json",
        )

        assert response.status_code == 200, response.content
        fields = response.json()["previews"]["google_business"]["artifact"]["provider_fields"]
        assert fields == {"call_to_action": "call", "publication_format": "standard"}

    def test_review_preview_refuses_what_the_approval_would_refuse(self, client, gestor, rule, template):
        announcement = _post(rule, template, platforms=["google_business"])
        client.force_login(gestor)

        response = client.post(
            PREVIEW_URL,
            data={
                "announcement": announcement.pk,
                "body": "Encomendas: (43) 3322-1100",
                "platforms": ["google_business"],
            },
            content_type="application/json",
        )

        assert response.status_code == 422
        assert response.json()["code"] == "google_summary_has_phone"
