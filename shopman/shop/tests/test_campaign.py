"""CampaignService — filtros, conteúdo, aprovação, despacho e notificação.

O contrato central: um evento operacional vira announcement revisável, a revisão vira
Directives por plataforma, e nada disso pode derrubar a operação que disparou.
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from shopman.offerman.models import Product
from shopman.orderman.models import Directive

from shopman.shop.directives import ANNOUNCEMENT_NOTIFY, ANNOUNCEMENT_PUBLISH
from shopman.shop.models import (
    Announcement,
    AnnouncementStatus,
    AnnouncementTemplate,
    Campaign,
    UserNotification,
)
from shopman.shop.services import campaign
from shopman.shop.services.marketing_contracts import MarketingContractError

pytestmark = pytest.mark.django_db

SKU = "croissant-trad"
User = get_user_model()


@pytest.fixture
def product(settings):
    settings.SHOPMAN_STOREFRONT_BASE_URL = "https://shop.example"
    settings.SHOPMAN_MARKETING_MEDIA_HOSTS = ("shop.example",)
    return Product.objects.create(
        sku=SKU,
        name="Croissant Tradicional",
        base_price_q=850,
        is_sellable=True,
        image_url="/media/croissant.jpg",
    )


@pytest.fixture
def template():
    return AnnouncementTemplate.objects.create(
        name="Fornada pronta",
        body="{{product_name}} disponível a partir das 10h! {{hashtags}} Garanta o seu: {{link}}",
    )


@pytest.fixture
def rule(template):
    return Campaign.objects.create(
        name="Fornada → redes",
        trigger="production_finished",
        template=template,
        platforms=["instagram", "google_business"],
    )


def _context(**overrides) -> dict:
    return {"sku": SKU, "quality": "standard", "quantity": "40", **overrides}


# ── evaluate ─────────────────────────────────────────────────────────


class TestEvaluate:
    def test_matching_rule_creates_a_pending_post(self, product, rule):
        announcements = campaign.evaluate("production_finished", _context())
        assert len(announcements) == 1
        assert announcements[0].status == AnnouncementStatus.PENDING_REVIEW

    def test_inactive_rule_is_ignored(self, product, rule):
        rule.is_active = False
        rule.save()
        assert campaign.evaluate("production_finished", _context()) == []

    def test_other_trigger_is_ignored(self, product, rule):
        assert campaign.evaluate("low_stock", _context()) == []

    def test_no_rules_is_a_normal_answer(self, product):
        assert campaign.evaluate("production_finished", _context()) == []

    def test_auto_post_rule_skips_review(self, product, rule):
        rule.requires_approval = False
        rule.save()
        announcement = campaign.evaluate("production_finished", _context())[0]
        assert announcement.status == AnnouncementStatus.PUBLISHING
        assert Directive.objects.filter(topic=ANNOUNCEMENT_PUBLISH).count() == 2

    def test_a_broken_rule_does_not_silence_the_others(self, product, template, rule):
        Campaign.objects.create(
            name="Segunda regra", trigger="production_finished",
            template=template, platforms=["instagram"],
        )
        with patch.object(
            campaign, "resolve_content", side_effect=[RuntimeError("boom"), {"body": "ok"}]
        ):
            announcements = campaign.evaluate("production_finished", _context())
        assert len(announcements) == 1

    def test_trigger_context_is_snapshotted(self, product, rule):
        announcement = campaign.evaluate("production_finished", _context(work_order_ref="WO-1"))[0]
        assert announcement.trigger_context["work_order_ref"] == "WO-1"

    def test_degraded_audience_source_never_becomes_an_automatic_zero(self, product, rule):
        rule.audience_rules = {"favorites": True}
        rule.requires_approval = False
        rule.save(update_fields=["audience_rules", "requires_approval"])

        with patch(
            "shopman.shop.adapters.audience_sources.favorite_customer_refs",
            side_effect=RuntimeError("source unavailable"),
        ):
            assert campaign.evaluate("production_finished", _context()) == []

        assert Announcement.objects.count() == 0
        assert Directive.objects.filter(topic=ANNOUNCEMENT_PUBLISH).count() == 0


# ── trigger_filter ───────────────────────────────────────────────────


class TestTriggerFilter:
    def test_quality_below_minimum_blocks_the_post(self, product, rule):
        rule.trigger_filter = {"quality_min": "excellent"}
        rule.save()
        assert campaign.evaluate("production_finished", _context(quality="standard")) == []

    def test_quality_at_minimum_passes(self, product, rule):
        rule.trigger_filter = {"quality_min": "standard"}
        rule.save()
        assert len(campaign.evaluate("production_finished", _context(quality="standard"))) == 1

    def test_quality_above_minimum_passes(self, product, rule):
        rule.trigger_filter = {"quality_min": "standard"}
        rule.save()
        assert len(campaign.evaluate("production_finished", _context(quality="excellent"))) == 1

    def test_missing_quality_is_treated_as_bom(self, product, rule):
        """O operador pode finalizar sem escolher; o default não pode travar tudo."""
        rule.trigger_filter = {"quality_min": "standard"}
        rule.save()
        context = _context()
        context.pop("quality")
        assert len(campaign.evaluate("production_finished", context)) == 1

    def test_collection_filter_matches(self, product, rule):
        rule.trigger_filter = {"collections": ["paes"]}
        rule.save()
        assert len(campaign.evaluate("production_finished", _context(collections=["paes"]))) == 1

    def test_collection_filter_excludes(self, product, rule):
        rule.trigger_filter = {"collections": ["paes"]}
        rule.save()
        assert campaign.evaluate("production_finished", _context(collections=["doces"])) == []

    def test_max_remaining_gate(self, product, template):
        Campaign.objects.create(
            name="Últimas unidades", trigger="low_stock", template=template,
            platforms=["whatsapp"], trigger_filter={"max_remaining": 3},
        )
        assert campaign.evaluate("low_stock", _context(available_qty=5)) == []
        assert len(campaign.evaluate("low_stock", _context(available_qty=2))) == 1

    def test_empty_filter_always_matches(self, product, rule):
        assert len(campaign.evaluate("production_finished", _context())) == 1


# ── Conteúdo ─────────────────────────────────────────────────────────


class TestContent:
    def test_variables_are_substituted(self, product, rule):
        announcement = campaign.evaluate("production_finished", _context())[0]
        assert announcement.body.startswith("Croissant Tradicional disponível a partir das 10h!")

    def test_unknown_variable_is_field_addressed(self):
        with pytest.raises(MarketingContractError) as caught:
            campaign.render("Olá {{inexistente}}!", {}, field="body")

        assert caught.value.code == "unknown_template_variable"
        assert caught.value.field_errors == {
            "body": ("Variável não reconhecida: inexistente.",)
        }

    def test_malformed_variable_is_rejected(self):
        with pytest.raises(MarketingContractError) as caught:
            campaign.render("Olá {{product_name!", {"product_name": "Pão"})

        assert caught.value.code == "malformed_template_variable"
        assert "body" in caught.value.field_errors

    def test_render_never_leaks_raw_placeholders(self, product, rule):
        announcement = campaign.evaluate("production_finished", _context())[0]
        assert "{{" not in announcement.body

    def test_price_is_formatted_in_reais(self, product):
        variables = campaign.resolve_variables({"sku": SKU})
        assert variables["price"] == "R$ 8,50"

    def test_hashtags_get_the_hash_prefix(self, product):
        product.metadata = {"social": {"hashtags": ["croissant", "fresquinho"]}}
        product.save()
        variables = campaign.resolve_variables({"sku": SKU})
        assert variables["hashtags"] == "#croissant #fresquinho"

    def test_missing_product_degrades_to_the_sku(self):
        variables = campaign.resolve_variables({"sku": "fantasma"})
        assert variables["product_name"] == "fantasma"

    def test_quality_reaches_the_template(self, product, template, rule):
        template.body = "{{product_name}} — grau {{quality}}"
        template.save()
        announcement = campaign.evaluate("production_finished", _context(quality="excellent"))[0]
        assert announcement.body == "Croissant Tradicional — grau ótimo"


# ── Aprovação ────────────────────────────────────────────────────────


class TestApprove:
    @pytest.fixture
    def gestor(self):
        return User.objects.create_user(username="gestor", password="x", is_staff=True)

    def test_approval_stamps_who_and_when(self, product, rule, gestor):
        announcement = campaign.evaluate("production_finished", _context())[0]
        approved = campaign.approve(announcement.pk, gestor)
        assert approved.approved_by == gestor
        assert approved.approved_at is not None

    def test_approval_dispatches_one_directive_per_platform(self, product, rule, gestor):
        announcement = campaign.evaluate("production_finished", _context())[0]
        campaign.approve(announcement.pk, gestor)
        assert Directive.objects.filter(topic=ANNOUNCEMENT_PUBLISH).count() == 2

    def test_double_click_does_not_double_post(self, product, rule, gestor):
        announcement = campaign.evaluate("production_finished", _context())[0]
        campaign.approve(announcement.pk, gestor)
        campaign.approve(announcement.pk, gestor)
        assert Directive.objects.filter(topic=ANNOUNCEMENT_PUBLISH).count() == 2

    def test_unknown_post_raises(self, gestor):
        with pytest.raises(campaign.CampaignError):
            campaign.approve(9999, gestor)

    def test_expired_post_cannot_be_approved(self, product, rule, gestor):
        """Frescor vencido não vira propaganda: o momento passou."""
        announcement = campaign.evaluate("production_finished", _context())[0]
        announcement.expires_at = timezone.now() - timedelta(minutes=1)
        announcement.save()
        with pytest.raises(campaign.CampaignError):
            campaign.approve(announcement.pk, gestor)

    def test_rejecting_closes_the_post_without_publishing(self, product, rule, gestor):
        announcement = campaign.evaluate("production_finished", _context())[0]

        rejected = campaign.reject(announcement.pk, gestor, reason="Foto ruim")

        assert rejected.status == AnnouncementStatus.REJECTED
        assert rejected.rejected_by == gestor
        assert rejected.rejected_reason == "Foto ruim"
        assert rejected.rejected_at is not None
        assert Directive.objects.filter(topic=ANNOUNCEMENT_PUBLISH).count() == 0

    def test_rejection_is_not_expiration(self, product, rule, gestor):
        """⚠️ O ponto todo da fase: dois fatos diferentes param de colapsar em um.

        Vencimento é o relógio ganhando de todo mundo; recusa é decisão de alguém. Só a
        segunda diz algo sobre o modelo de campanha, e enquanto as duas eram `expired`
        essa pergunta não tinha como ser respondida.
        """
        announcement = campaign.evaluate("production_finished", _context())[0]

        assert campaign.reject(announcement.pk, gestor).status != AnnouncementStatus.EXPIRED

    def test_the_reason_is_optional(self, product, rule, gestor):
        """Campo obrigatório aqui só produziria "não" digitado com pressa."""
        announcement = campaign.evaluate("production_finished", _context())[0]

        rejected = campaign.reject(announcement.pk, gestor)

        assert rejected.status == AnnouncementStatus.REJECTED
        assert rejected.rejected_reason == ""

    def test_a_rejected_post_cannot_be_approved_afterwards(self, product, rule, gestor):
        """⚠️ Buraco que a recusa como estado abriu, e que só ela pode fechar.

        Antes, recusar marcava `expired` e a guarda de expiração barrava a segunda
        aprovação por acidente. Com estado próprio e prazo ainda aberto, sem esta guarda
        um anúncio recusado voltaria ao ar.
        """
        announcement = campaign.evaluate("production_finished", _context())[0]
        campaign.reject(announcement.pk, gestor, reason="Texto errado")

        with pytest.raises(campaign.CampaignError):
            campaign.approve(announcement.pk, gestor)

        assert Directive.objects.filter(topic=ANNOUNCEMENT_PUBLISH).count() == 0

    def test_a_post_already_on_its_way_cannot_be_rejected(self, product, rule, gestor):
        """Recusar o que o cliente já leu seria desfazer o que não se desfaz.

        Vale para `publishing` também: as Directives já estão na fila, e um botão que
        promete parar o que sai de qualquer jeito é pior que botão nenhum.
        """
        announcement = campaign.evaluate("production_finished", _context())[0]
        campaign.approve(announcement.pk, gestor)

        with pytest.raises(campaign.CampaignError):
            campaign.reject(announcement.pk, gestor)

    def test_a_scheduled_post_can_still_be_rejected(self, product, rule, gestor):
        """Aprovado com hora marcada ainda está na mão do gestor: ele pode mudar de ideia."""
        announcement = campaign.evaluate("production_finished", _context())[0]
        campaign.approve(
            announcement.pk, gestor, publish_at=timezone.now() + timedelta(hours=3)
        )

        rejected = campaign.reject(announcement.pk, gestor, reason="Mudei de ideia")

        assert rejected.status == AnnouncementStatus.REJECTED
        # E a vassoura de agendados não o encontra mais.
        assert campaign.dispatch_due(now=timezone.now() + timedelta(hours=4)) == 0

    def test_the_expiry_sweep_leaves_rejections_alone(self, product, rule, gestor):
        """⚠️ Se a vassoura pegasse recusados, apagaria o autor e o motivo depois."""
        announcement = campaign.evaluate("production_finished", _context())[0]
        campaign.reject(announcement.pk, gestor, reason="Produto acabou")
        Announcement.objects.filter(pk=announcement.pk).update(
            expires_at=timezone.now() - timedelta(minutes=5)
        )

        campaign.expire_stale_announcements()

        announcement.refresh_from_db()
        assert announcement.status == AnnouncementStatus.REJECTED
        assert announcement.rejected_reason == "Produto acabou"

    def test_a_very_long_reason_is_cut_instead_of_exploding(self, product, rule, gestor):
        """O campo tem 200; um paste de 500 não pode virar erro 500 na cara do gestor."""
        announcement = campaign.evaluate("production_finished", _context())[0]

        rejected = campaign.reject(announcement.pk, gestor, reason="x" * 500)

        assert len(rejected.rejected_reason) == 200


# ── Expiração ────────────────────────────────────────────────────────


class TestExpiry:
    def test_rule_sets_the_deadline(self, product, rule):
        rule.expires_after_minutes = 30
        rule.save()
        announcement = campaign.evaluate("production_finished", _context())[0]
        assert announcement.expires_at is not None

    def test_zero_means_no_deadline(self, product, rule):
        assert campaign.evaluate("production_finished", _context())[0].expires_at is None

    def test_sweep_expires_overdue_pending_posts(self, product, rule):
        rule.expires_after_minutes = 30
        rule.save()
        announcement = campaign.evaluate("production_finished", _context())[0]
        Announcement.objects.filter(pk=announcement.pk).update(
            expires_at=timezone.now() - timedelta(minutes=1)
        )
        assert campaign.expire_stale_announcements() == 1
        announcement.refresh_from_db()
        assert announcement.status == AnnouncementStatus.EXPIRED

    def test_sweep_leaves_fresh_posts_alone(self, product, rule):
        rule.expires_after_minutes = 30
        rule.save()
        campaign.evaluate("production_finished", _context())
        assert campaign.expire_stale_announcements() == 0


# ── Despacho ─────────────────────────────────────────────────────────


class TestDispatch:
    def test_whatsapp_becomes_a_notify_directive(self, product, template):
        rule = Campaign.objects.create(
            name="Audiência", trigger="production_finished", template=template,
            platforms=["whatsapp"], requires_approval=False,
        )
        campaign.evaluate("production_finished", _context())
        assert Directive.objects.filter(topic=ANNOUNCEMENT_NOTIFY).count() == 1
        assert rule.pk  # regra usada

    def test_vip_first_splits_into_two_waves(self, product, template):
        Campaign.objects.create(
            name="VIP primeiro", trigger="production_finished", template=template,
            platforms=["whatsapp"], requires_approval=False,
            audience_rules={"favorites": True, "vip_first_minutes": 15},
        )
        campaign.evaluate("production_finished", _context())
        waves = sorted(
            d.payload["wave"] for d in Directive.objects.filter(topic=ANNOUNCEMENT_NOTIFY)
        )
        assert waves == ["general", "vip"]

    def test_the_general_wave_is_delayed(self, product, template):
        Campaign.objects.create(
            name="VIP primeiro", trigger="production_finished", template=template,
            platforms=["whatsapp"], requires_approval=False,
            audience_rules={"vip_first_minutes": 15},
        )
        campaign.evaluate("production_finished", _context())
        general = Directive.objects.get(topic=ANNOUNCEMENT_NOTIFY, payload__wave="general")
        vip = Directive.objects.get(topic=ANNOUNCEMENT_NOTIFY, payload__wave="vip")
        assert general.available_at > vip.available_at

    def test_dedupe_key_is_per_platform(self, product, rule):
        announcement = campaign.evaluate("production_finished", _context())[0]
        campaign.dispatch(announcement)
        keys = set(Directive.objects.values_list("dedupe_key", flat=True))
        assert keys == {f"announcement:{announcement.pk}:instagram", f"announcement:{announcement.pk}:google_business"}

    def test_unknown_platform_is_logged_not_dispatched(self, product, template):
        Campaign.objects.create(
            name="Plataforma torta", trigger="production_finished", template=template,
            platforms=["orkut"], requires_approval=False,
        )
        campaign.evaluate("production_finished", _context())
        assert Directive.objects.count() == 0


# ── Notificação do gestor ────────────────────────────────────────────


class TestNotifyReviewers:
    def test_user_with_permission_is_notified(self, product, rule):
        from django.contrib.auth.models import Permission

        gestor = User.objects.create_user(username="gestor", password="x")
        gestor.user_permissions.add(
            Permission.objects.get(codename="approve_marketing_announcements")
        )
        announcement = campaign.evaluate("production_finished", _context())[0]

        notification = UserNotification.objects.get(user=gestor)
        assert notification.is_actionable
        assert notification.action_data["announcement_id"] == announcement.pk

    def test_user_without_permission_is_not_notified(self, product, rule):
        User.objects.create_user(username="cozinha", password="x")
        campaign.evaluate("production_finished", _context())
        assert UserNotification.objects.count() == 0

    def test_explicit_notify_users_wins(self, product, rule):
        from django.contrib.auth.models import Permission

        chosen = User.objects.create_user(username="escolhido", password="x")
        chosen.user_permissions.add(
            Permission.objects.get(codename="approve_marketing_announcements")
        )
        User.objects.create_superuser(username="root", password="x")
        rule.notify_users = [chosen.pk]
        rule.save()

        campaign.evaluate("production_finished", _context())
        assert list(UserNotification.objects.values_list("user", flat=True)) == [chosen.pk]

    def test_explicit_user_without_capability_does_not_receive_dead_action(self, product, rule):
        chosen = User.objects.create_user(username="sem-capacidade", password="x")
        rule.notify_users = [chosen.pk]
        rule.save()

        campaign.evaluate("production_finished", _context())

        assert UserNotification.objects.count() == 0

    def test_auto_post_rule_notifies_nobody(self, product, rule):
        User.objects.create_superuser(username="root", password="x")
        rule.requires_approval = False
        rule.save()
        campaign.evaluate("production_finished", _context())
        assert UserNotification.objects.count() == 0

    def test_audience_size_reaches_the_message(self, product, rule):
        User.objects.create_superuser(username="root", password="x")
        with patch.object(
            campaign.audience_service, "resolve"
        ) as resolve:
            resolve.return_value.summary.return_value = {"total": 43}
            resolve.return_value.degraded_sources = ()
            campaign.evaluate("production_finished", _context())
        assert "43 cliente(s)" in UserNotification.objects.get().message


# ── Agendamento e edição ─────────────────────────────────────────────


class TestScheduledApproval:
    """Aprovar com hora marcada: o gestor decide agora, o announcement sai depois."""

    def test_future_publish_at_holds_the_dispatch(self, product, rule):
        announcement = campaign.evaluate("production_finished", _context())[0]
        approved = campaign.approve(
            announcement.pk, _user(), publish_at=timezone.now() + timedelta(hours=2)
        )
        assert approved.status == AnnouncementStatus.APPROVED
        assert approved.publish_at is not None
        assert Directive.objects.filter(topic=ANNOUNCEMENT_PUBLISH).count() == 0

    def test_past_publish_at_goes_out_now(self, product, rule):
        announcement = campaign.evaluate("production_finished", _context())[0]
        approved = campaign.approve(
            announcement.pk, _user(), publish_at=timezone.now() - timedelta(minutes=1)
        )
        assert approved.publish_at is None
        assert Directive.objects.filter(topic=ANNOUNCEMENT_PUBLISH).count() == 2

    def test_sweep_dispatches_when_the_hour_arrives(self, product, rule):
        announcement = campaign.evaluate("production_finished", _context())[0]
        campaign.approve(announcement.pk, _user(), publish_at=timezone.now() + timedelta(hours=2))

        assert campaign.dispatch_due() == 0  # ainda não é hora
        Announcement.objects.filter(pk=announcement.pk).update(
            publish_at=timezone.now() - timedelta(minutes=1)
        )
        assert campaign.dispatch_due() == 1

        announcement.refresh_from_db()
        assert announcement.publish_at is None  # não despacha duas vezes
        assert campaign.dispatch_due() == 0
        assert Directive.objects.filter(topic=ANNOUNCEMENT_PUBLISH).count() == 2

    def test_rescheduling_a_post_that_has_not_gone_out_is_allowed(self, product, rule):
        announcement = campaign.evaluate("production_finished", _context())[0]
        campaign.approve(announcement.pk, _user(), publish_at=timezone.now() + timedelta(hours=2))
        later = timezone.now() + timedelta(hours=5)
        assert campaign.approve(announcement.pk, _user(), publish_at=later).publish_at == later

    def test_already_dispatched_post_is_not_redispatched(self, product, rule):
        announcement = campaign.evaluate("production_finished", _context())[0]
        campaign.approve(announcement.pk, _user())
        before = Directive.objects.filter(topic=ANNOUNCEMENT_PUBLISH).count()
        campaign.approve(announcement.pk, _user())
        assert Directive.objects.filter(topic=ANNOUNCEMENT_PUBLISH).count() == before


class TestContentEditing:
    def test_editing_the_body_reprojects_the_platform_variants(self, product, template, rule):
        template.platform_variants = {"instagram": {"body": "{{product_name}} no forno!"}}
        template.save()
        announcement = campaign.evaluate("production_finished", _context())[0]

        edited = campaign.update_content(announcement.pk, body="Texto do gestor")
        assert edited.content["body"] == "Texto do gestor"
        # O corpo explícito da plataforma é uma decisão editorial independente.
        assert edited.platform_content["instagram"]["body"] == (
            "Croissant Tradicional no forno!"
        )

    def test_hashtags_are_trimmed_and_emptied_out(self, product, rule):
        announcement = campaign.evaluate("production_finished", _context())[0]
        edited = campaign.update_content(announcement.pk, hashtags=[" pao ", "", "fornada"])
        assert edited.content["hashtags"] == ["pao", "fornada"]

    def test_omitted_keys_are_left_alone(self, product, rule):
        announcement = campaign.evaluate("production_finished", _context())[0]
        original = announcement.content["body"]
        assert campaign.update_content(announcement.pk, platforms=["facebook"]).content["body"] == original

    def test_published_post_cannot_be_rewritten(self, product, rule):
        announcement = campaign.evaluate("production_finished", _context())[0]
        campaign.approve(announcement.pk, _user())
        with pytest.raises(campaign.CampaignError):
            campaign.update_content(announcement.pk, body="tarde demais")


def _user():
    return User.objects.create_user(f"gestor-{User.objects.count()}", is_staff=True)


# ── Prévia ───────────────────────────────────────────────────────────


class TestPreview:
    """A prévia resolve pelo MESMO caminho do envio, e é isso que a torna confiável.

    Ela existe porque o gestor escrevia `{{product_name}}` e só descobria o resultado quando
    a mensagem chegava no celular de um cliente. Variável com nome errado renderiza vazio em
    silêncio — foi assim que passaram um `customer_name` que ninguém mandava e uma foto em
    caminho relativo que a Meta não baixa.
    """

    def test_it_resolves_the_variables(self, product):
        result = campaign.preview("{{product_name}} disponível a partir das 10h!", sku=product.sku)

        assert result["body"] == f"{product.name} disponível a partir das 10h!"
        assert result["product_name"] == product.name

    def test_an_unknown_variable_blocks_preview_at_the_field(self, product):
        with pytest.raises(MarketingContractError) as caught:
            campaign.preview("Oi {{nome_errado}}, chegou!", sku=product.sku)

        assert caught.value.code == "unknown_template_variable"
        assert "body" in caught.value.field_errors

    def test_without_a_sku_it_picks_a_real_product(self, product):
        """Prévia que exige SKU de cabeça não é usada. E ela diz qual escolheu."""
        result = campaign.preview("{{product_name}}")

        assert result["sku"] == product.sku
        assert result["body"] == product.name

    def test_the_ai_is_never_called(self, product, monkeypatch):
        """⚠️ Gerar texto a cada tecla gastaria chamada para jogar fora.

        `use_ai` só INFORMA a tela; quem pede sugestão é o botão explícito da revisão.
        """
        from shopman.shop.services import copy_assist

        def _boom(*a, **k):
            raise AssertionError("a prévia não pode chamar a IA")

        monkeypatch.setattr(copy_assist, "suggest", _boom)

        result = campaign.preview("{{product_name}}", sku=product.sku, use_ai=True)

        assert result["ai_writes"] is True

    def test_it_reports_the_fields_the_template_receives(self, product):
        result = campaign.preview("oi", sku=product.sku)

        assert result["fields"]["product_sku"] == product.sku
        # `customer_name` é por destinatário: no momento da prévia ninguém sabe quem é.
        assert "available_qty" in result["fields"]

    def test_an_offer_changes_the_link(self, product):
        """Com oferta, o link deixa de apontar o produto e passa a montar a sacola."""
        from datetime import timedelta

        from shopman.shop.models import Promotion

        now = timezone.now()
        Promotion.objects.create(
            ref="semana", name="Semana", type=Promotion.PERCENT, value=10,
            valid_from=now - timedelta(hours=1), valid_until=now + timedelta(hours=1),
            skus=[product.sku],
        )

        result = campaign.preview("{{link}}", sku=product.sku, promotion_ref="semana")

        assert "/oferta/semana" in result["body"]

    def test_batch_uses_one_fact_snapshot_and_exact_platform_variants(
        self, product, monkeypatch
    ):
        from shopman.shop.models import NotificationTemplate
        from shopman.shop.services.manychat_flows import FlowCatalog

        NotificationTemplate.objects.create(
            event="announcement_published",
            subject="x",
            body="y",
            whatsapp_flow_ns="content_preview_flow",
            version=3,
        )
        checked_at = timezone.now()
        monkeypatch.setattr(
            "shopman.shop.services.manychat_flows.flow_catalog",
            lambda **kwargs: FlowCatalog(
                flows=(("content_preview_flow", "Campanha geral"),),
                state="fresh",
                checked_at=checked_at,
                facts_as_of=checked_at,
                fresh_until=checked_at + timedelta(minutes=5),
                catalog_hash="a" * 64,
            ),
        )
        result = campaign.preview_platforms(
            "Base {{product_name}}",
            sku=product.sku,
            platforms=("instagram", "whatsapp"),
            platform_content={
                "instagram": {
                    "body": "Instagram {{product_name}} por {{price}}",
                    "hashtags": ["insta"],
                },
                "whatsapp": {
                    "body": "WhatsApp {{product_name}}",
                    "template_name": "fornada",
                },
            },
        )

        instagram = result["previews"]["instagram"]["artifact"]
        whatsapp = result["previews"]["whatsapp"]["artifact"]
        assert instagram["body"] == "Instagram Croissant Tradicional por R$ 8,50"
        assert instagram["hashtags"] == ["insta"]
        assert whatsapp["body"] == "WhatsApp Croissant Tradicional"
        assert whatsapp["provider_fields"] == {"template_name": "fornada"}
        assert whatsapp["flow_ref"] == "content_preview_flow"
        assert result["previews"]["whatsapp"]["flow"] == {
            "configured": True,
            "name": "Campanha geral",
            "version": 3,
            "catalog_as_of": checked_at.isoformat(),
        }
        assert (
            instagram["facts_hash"]
            == whatsapp["facts_hash"]
            == result["facts"]["source_hash"]
        )
        assert (
            instagram["facts_as_of"]
            == whatsapp["facts_as_of"]
            == result["facts"]["as_of"]
        )


# ── MKT-20: link relativo não sai nem pelo caminho sem revisão ───────


class TestRelativeLinkNeverAutoPublishes:
    """Decisão do dono (06/11, MKT-20): sem o endereço do site da loja, o link nasce
    ``/produto/<sku>`` e não abre fora da loja. A campanha automática pula a revisão,
    mas não pula esta recusa: o anúncio nasce para revisão e nenhuma Directive sai."""

    def test_auto_post_rule_without_store_address_goes_to_review(
        self, product, rule, settings
    ):
        settings.SHOPMAN_STOREFRONT_BASE_URL = ""
        rule.requires_approval = False
        rule.save()

        announcement = campaign.evaluate("production_finished", _context())[0]

        assert announcement.content["link"] == f"/produto/{SKU}"
        assert announcement.status == AnnouncementStatus.PENDING_REVIEW
        assert not Directive.objects.filter(
            topic__in=[ANNOUNCEMENT_PUBLISH, ANNOUNCEMENT_NOTIFY]
        ).exists()

    def test_scheduled_dispatch_refuses_a_relative_link(self, product, rule, settings):
        rule.requires_approval = False
        rule.save()
        announcement = Announcement.objects.create(
            rule=rule,
            template=rule.template,
            status=AnnouncementStatus.APPROVED,
            content={"body": "Saiu", "link": f"/produto/{SKU}"},
            platforms=["instagram"],
            publish_at=timezone.now() - timedelta(minutes=1),
        )

        assert campaign.dispatch_due() == 0
        announcement.refresh_from_db()
        assert announcement.status == AnnouncementStatus.APPROVED
        assert not Directive.objects.filter(topic=ANNOUNCEMENT_PUBLISH).exists()
