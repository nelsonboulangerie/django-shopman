"""Handlers de campanha — receivers de evento e handlers de directive.

Dois contratos: (1) marketing nunca derruba a operação que o disparou; (2) a
audiência é resolvida no despacho, não na criação do announcement.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from shopman.offerman.models import Product

from shopman.shop.handlers import campaign as handlers
from shopman.shop.models import Announcement, AnnouncementStatus, AnnouncementTemplate, Campaign

pytestmark = pytest.mark.django_db

SKU = "croissant-trad"


@pytest.fixture
def product():
    return Product.objects.create(sku=SKU, name="Croissant", base_price_q=850, is_sellable=True)


@pytest.fixture
def rule():
    template = AnnouncementTemplate.objects.create(name="T", body="{{product_name}} disponível a partir das 10h")
    return Campaign.objects.create(
        name="Fornada",
        trigger="production_finished",
        template=template,
        platforms=["instagram"],
    )


def _work_order(**overrides):
    fields = {
        "ref": "WO-2026-00001",
        "meta": {"quality": "excellent"},
        "finished": 40,
        "finished_at": None,
        "output_sku": SKU,
    }
    return SimpleNamespace(**{**fields, **overrides})


# ── Receiver de produção ─────────────────────────────────────────────


class TestProductionReceiver:
    def _fire(self, *, action="finished", work_order=None):
        with patch("django.db.transaction.on_commit", side_effect=lambda fn: fn()):
            handlers.on_production_changed(
                sender=None,
                product_ref=SKU,
                date=None,
                action=action,
                work_order=work_order or _work_order(),
            )

    def test_finished_bake_creates_a_post(self, product, rule):
        self._fire()
        assert Announcement.objects.count() == 1

    def test_other_actions_are_ignored(self, product, rule):
        for action in ("planned", "started", "adjusted", "voided"):
            self._fire(action=action)
        assert Announcement.objects.count() == 0

    def test_quality_derives_from_output_lines(self, product, rule):
        """meta["quality"] morreu (ADR-017): o receiver deriva das linhas de
        OUTPUT e leva a partição inteira no contexto."""
        partition = [{"grade_ref": "excellent", "quantity": "40"}]
        with (
            patch("shopman.shop.services.quality.derived_quality", return_value="excellent"),
            patch("shopman.shop.services.quality.output_partition", return_value=partition),
        ):
            self._fire()
        context = Announcement.objects.get().trigger_context
        assert context["quality"] == "excellent"
        assert context["output_partition"] == partition
        assert context["planned_qty"] == ""  # o dublê não tem quantity

    def test_missing_partition_defaults_to_catalog_default(self, product, rule):
        """Dublê sem pk = partição vazia = grau padrão (marketing nunca
        derruba a operação, e sender estranho não pode explodir)."""
        self._fire(work_order=_work_order(meta={}))
        assert Announcement.objects.get().trigger_context["quality"] == "standard"

    def test_evaluation_failure_never_breaks_the_bake(self, product, rule):
        """Marketing quebrado não pode impedir o operador de fechar a fornada."""
        with patch("shopman.shop.services.campaign.evaluate", side_effect=RuntimeError("boom")):
            self._fire()  # não levanta

    def test_evaluation_waits_for_commit(self, product, rule):
        """Avaliar dentro da transação leria estoque que ainda não existe."""
        with patch("django.db.transaction.on_commit") as on_commit:
            handlers.on_production_changed(
                sender=None,
                product_ref=SKU,
                date=None,
                action="finished",
                work_order=_work_order(),
            )
        on_commit.assert_called_once()
        assert Announcement.objects.count() == 0


# ── Receiver de disponibilidade ──────────────────────────────────────


class TestAvailabilityReceiver:
    def _fire(self, *, available, was_out=False, threshold=5):
        with (
            patch.object(handlers, "_available_qty", return_value=available),
            patch.object(handlers, "_low_stock_threshold", return_value=threshold),
            patch("django.db.transaction.on_commit", side_effect=lambda fn: fn()),
        ):
            handlers.on_availability_changed(sender=None, sku=SKU, was_out_of_stock=was_out)

    def _rule(self, trigger: str):
        template = AnnouncementTemplate.objects.create(name=trigger, body="{{product_name}}")
        return Campaign.objects.create(name=trigger, trigger=trigger, template=template, platforms=["instagram"])

    def test_scarce_stock_triggers_low_stock(self, product):
        self._rule("low_stock")
        self._fire(available=2)
        assert Announcement.objects.count() == 1

    def test_healthy_stock_triggers_nothing(self, product):
        self._rule("low_stock")
        self._fire(available=50)
        assert Announcement.objects.count() == 0

    def test_sold_out_announces_nothing(self, product):
        """Sem estoque não há o que anunciar."""
        self._rule("low_stock")
        self._fire(available=0)
        assert Announcement.objects.count() == 0

    def test_coming_back_triggers_stock_back(self, product):
        self._rule("stock_back")
        self._fire(available=20, was_out=True)
        assert Announcement.objects.count() == 1

    def test_missing_sku_is_ignored(self, product):
        self._rule("low_stock")
        handlers.on_availability_changed(sender=None, sku="")
        assert Announcement.objects.count() == 0


class TestLowStockReadsTheSkuRule:
    """O gatilho ``low_stock`` lê a mesma régua da loja e do balcão: a % do SKU (#3376)."""

    def _shelf(self, product, *, pronto: int, percent: int) -> None:
        from shopman.stockman.models import Move, Position, PositionKind
        from shopman.stockman.services.movements import StockMovements

        product.metadata = {**(product.metadata or {}), "running_low_percent": percent}
        product.save(update_fields=["metadata"])
        vitrine, _ = Position.objects.get_or_create(
            ref="vitrine", defaults={"name": "Vitrine", "kind": PositionKind.PHYSICAL, "is_saleable": True}
        )
        StockMovements.receive(pronto, SKU, position=vitrine, reason="teste", kind=Move.Kind.MAKE)
        template = AnnouncementTemplate.objects.create(name="low_stock", body="{{product_name}}")
        Campaign.objects.create(name="low_stock", trigger="low_stock", template=template, platforms=["instagram"])

    def _fire(self):
        with patch("django.db.transaction.on_commit", side_effect=lambda fn: fn()):
            handlers.on_availability_changed(sender=None, sku=SKU)

    def test_three_left_of_three_is_not_running_low(self, product):
        """20% de 3 = 1: três pães que acabaram de ficar prontos não são "últimas"."""
        self._shelf(product, pronto=3, percent=20)
        self._fire()
        assert Announcement.objects.count() == 0

    def test_the_sku_percent_decides(self, product):
        self._shelf(product, pronto=3, percent=100)
        self._fire()
        assert Announcement.objects.count() == 1


# ── Directive: announcement.publish ────────────────────────────────────────


class TestPostHandler:
    def _announcement(self, rule) -> Announcement:
        return Announcement.objects.create(
            rule=rule,
            template=rule.template,
            status=AnnouncementStatus.PUBLISHING,
            content={"body": "Croissant disponível a partir das 10h"},
            platforms=["instagram"],
        )

    def _handle(self, announcement, platform="instagram"):
        message = SimpleNamespace(pk=1, payload={"announcement_id": announcement.pk, "platform": platform})
        handlers.AnnouncementHandler().handle(message=message, ctx={})

    def test_without_an_adapter_the_post_waits_for_manual_publishing(self, rule):
        """Sem credencial (F5/F6), o conteúdo fica pronto e o gestor copia."""
        announcement = self._announcement(rule)
        self._handle(announcement)
        announcement.refresh_from_db()
        assert announcement.platform_results["instagram"]["status"] == "pending_manual"

    def test_manual_publishing_still_closes_the_post(self, rule):
        announcement = self._announcement(rule)
        self._handle(announcement)
        announcement.refresh_from_db()
        assert announcement.status == AnnouncementStatus.PUBLISHED
        assert announcement.published_at is not None

    def test_a_working_adapter_publishes(self, rule):
        announcement = self._announcement(rule)
        adapter = MagicMock()
        adapter.publish.return_value = {"post_id": "ig_123", "url": "https://ig/p/123"}
        with patch.object(handlers, "_posting_adapter", return_value=adapter):
            self._handle(announcement)
        announcement.refresh_from_db()
        # A chave `post_id` aqui é do INSTAGRAM, não nossa: o adapter devolve o dicionário
        # dele e o handler o repassa opaco. Renomear seria inventar vocabulário na
        # plataforma alheia.
        assert announcement.platform_results["instagram"]["post_id"] == "ig_123"
        assert announcement.status == AnnouncementStatus.PUBLISHED

    def test_adapter_failure_marks_the_post_and_reraises_for_retry(self, rule):
        announcement = self._announcement(rule)
        adapter = MagicMock()
        adapter.publish.side_effect = RuntimeError("meta fora do ar")
        with (
            patch.object(handlers, "_posting_adapter", return_value=adapter),
            pytest.raises(RuntimeError),
        ):
            self._handle(announcement)
        announcement.refresh_from_db()
        assert announcement.status == AnnouncementStatus.FAILED

    def test_a_post_is_only_settled_once_every_platform_answered(self, rule):
        announcement = self._announcement(rule)
        announcement.platforms = ["instagram", "google_business"]
        announcement.save()
        self._handle(announcement)
        announcement.refresh_from_db()
        assert announcement.status == AnnouncementStatus.PUBLISHING

        self._handle(announcement, platform="google_business")
        announcement.refresh_from_db()
        assert announcement.status == AnnouncementStatus.PUBLISHED

    def test_missing_post_is_a_no_op(self):
        message = SimpleNamespace(pk=1, payload={"announcement_id": 9999, "platform": "instagram"})
        handlers.AnnouncementHandler().handle(message=message, ctx={})


# ── Directive: announcement.notify ──────────────────────────────────────


class TestNotifyHandler:
    def _announcement(self) -> Announcement:
        template = AnnouncementTemplate.objects.create(name="T", body="{{product_name}}")
        rule = Campaign.objects.create(
            name="Audiência",
            trigger="production_finished",
            template=template,
            platforms=["whatsapp"],
            audience_rules={"favorites": True},
        )
        return Announcement.objects.create(
            rule=rule,
            template=template,
            status=AnnouncementStatus.PUBLISHING,
            content={"body": "Disponível a partir das 10h", "link": "https://loja/p/x"},
            platforms=["whatsapp"],
            trigger_context={"sku": SKU},
        )

    def _handle(self, announcement, wave="all"):
        message = SimpleNamespace(pk=1, payload={"announcement_id": announcement.pk, "wave": wave})
        handlers.AnnouncementNotifyHandler().handle(message=message, ctx={})

    def test_audience_is_resolved_at_dispatch_not_at_creation(self):
        """Entre a fornada e a aprovação, favoritos e alertas mudam."""
        announcement = self._announcement()
        with patch("shopman.shop.services.audience.resolve") as resolve:
            resolve.return_value.all_recipients.return_value = ()
            self._handle(announcement)
        resolve.assert_called_once()
        # `sku` é keyword desde a F8: campanha manual não tem evento nem SKU, então a
        # assinatura virou `resolve(rules, *, sku="")`.
        assert resolve.call_args.kwargs["sku"] == SKU

    def test_each_recipient_gets_the_message(self):
        announcement = self._announcement()
        recipients = (
            SimpleNamespace(phone="+5543999990001"),
            SimpleNamespace(phone="+5543999990002"),
        )
        # ⚠️ O mock agora é `select_wave`, e não `resolve`. Mockar `resolve` e montar
        # a divisão de ondas à mão codificava exatamente o dicionário de três chaves
        # que ERA o bug: `general@14` caía no vazio e o anúncio fechava como enviado.
        with (
            patch("shopman.shop.services.audience.select_wave") as select_wave,
            patch("shopman.shop.notifications.notify") as notify,
        ):
            select_wave.return_value = recipients
            notify.return_value = SimpleNamespace(success=True)
            self._handle(announcement)
        assert notify.call_count == 2
        announcement.refresh_from_db()
        assert announcement.platform_results["whatsapp"]["sent"] == 2

    def test_a_failed_send_is_counted_not_swallowed(self):
        announcement = self._announcement()
        with (
            patch("shopman.shop.services.audience.select_wave") as select_wave,
            patch("shopman.shop.notifications.notify", side_effect=RuntimeError("wa off")),
        ):
            select_wave.return_value = (SimpleNamespace(phone="+5543999990001"),)
            self._handle(announcement)
        announcement.refresh_from_db()
        assert announcement.platform_results["whatsapp"]["failed"] == 1

    def test_the_vip_wave_only_reaches_vips(self):
        announcement = self._announcement()
        with (
            patch("shopman.shop.services.audience.select_wave") as select_wave,
            patch("shopman.shop.notifications.notify") as notify,
        ):
            select_wave.return_value = (SimpleNamespace(phone="+5543999990010"),)
            notify.return_value = SimpleNamespace(success=True)
            self._handle(announcement, wave="vip")
        assert notify.call_count == 1
        # E o handler PERGUNTOU pela onda pedida, em vez de traduzir por conta própria.
        assert select_wave.call_args.args[1] == "vip"

    def test_a_onda_de_hora_habitual_chega_em_alguem(self):
        """`general@14` caía no default VAZIO do dicionário de três chaves.

        Zero destinatários, onda gravada com "0 enviados, 0 falharam" e — como "onda
        vazia não é falha" — status `sent`. O anúncio fechava como publicado, ninguém
        daquela onda recebia, e NADA indicava isso.

        Latente hoje (só o Admin escreve a janela de hora preferida), mas latente com o
        mecanismo pronto, e com o pior modo de falha que esta superfície tem: relatório
        de entrega mentindo.
        """
        announcement = self._announcement()
        with (
            patch("shopman.shop.services.audience.select_wave") as select_wave,
            patch("shopman.shop.notifications.notify") as notify,
        ):
            select_wave.return_value = (SimpleNamespace(phone="+5543999990020"),)
            notify.return_value = SimpleNamespace(success=True)
            self._handle(announcement, wave="general@14")

        assert select_wave.call_args.args[1] == "general@14"
        assert notify.call_count == 1

    def test_empty_audience_still_closes_the_post(self):
        announcement = self._announcement()
        with patch("shopman.shop.services.audience.resolve") as resolve:
            resolve.return_value.all_recipients.return_value = ()
            self._handle(announcement)
        announcement.refresh_from_db()
        assert announcement.status == AnnouncementStatus.PUBLISHED


# ── E2E: a fila do "Avise-me" na fornada real ─────────────────────────
#
# A dupla cobertura do finish é deliberada: o aviso direto do storefront
# (`review_bake_ready`, que carimba `notified_at`) e o announcement sugerido do
# marketing (que conta a fila PENDENTE) escutam o MESMO sinal. A ordem dos
# receivers (shop conecta antes de storefront — INSTALLED_APPS) garante que o
# announcement nasce ANTES da drenagem. Se alguém reordenar os apps ou mover a
# drenagem para antes da avaliação, a contagem zera em silêncio e o card do
# gestor diz "Ninguém para avisar" com gente na fila — foi exatamente o
# sintoma investigado em 2026-08-14 (era dado de staging, não código; este
# teste impede que vire código).


class TestAlertQueueSurvivesTheRealFinish:
    @pytest.fixture
    def terrain(self, product):
        from decimal import Decimal

        from shopman.craftsman.models import Recipe
        from shopman.stockman.models import Position

        from shopman.shop.models import QualityGrade

        position = Position.objects.create(ref="vitrine-e2e", name="Vitrine", is_saleable=True, is_default=True)
        QualityGrade.objects.all().delete()
        QualityGrade.objects.create(
            ref="standard",
            label="Padrão",
            rank=30,
            markdown_percent=0,
            is_default=True,
        )
        recipe = Recipe.objects.create(
            ref="croissant-e2e",
            output_sku=SKU,
            batch_size=Decimal("10"),
            is_active=True,
            name="Croissant",
        )
        template = AnnouncementTemplate.objects.create(
            name="Fornada no ar", body="Saiu {{product_name}}!", is_active=True
        )
        Campaign.objects.create(
            name="Fornada pronta e2e",
            trigger="production_finished",
            template=template,
            platforms=["whatsapp"],
            audience_rules={"favorites": True, "alerts": True, "vip_first_minutes": 15},
            requires_approval=True,
            is_active=True,
        )
        return recipe, position

    @pytest.mark.django_db(transaction=True)
    def test_announcement_counts_the_pending_queue(self, terrain):
        recipe, position = terrain

        from shopman.backstage.services import production as production_service
        from shopman.storefront.services import stock_alerts

        sub = stock_alerts.subscribe(SKU, phone="+5543999990099", alert_type="production_ready", adult_declared=True)
        assert sub is not None

        production_service.apply_quick_finish(
            recipe_id=recipe.pk,
            quantity="10",
            position_id=position.pk,
            actor="test",
            partition=[{"quantity": "10", "quality_grade_ref": "standard"}],
            idempotency_key="campaign-announcement-quick-finish",
        )

        announcement = Announcement.objects.get()
        audience = announcement.audience or {}
        assert audience.get("alerts_count") == 1
        assert audience.get("total", 0) >= 1
