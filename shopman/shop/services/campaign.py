"""CampaignService — evento operacional vira conteúdo, conteúdo vira announcement.

O fluxo inteiro (FOMO-MARKETING-SPECS §2.2):

    fornada concluída → evaluate() → casa Campaigns → resolve conteúdo
    → resolve audiência → cria Announcement → notifica o gestor
    → approve() → Directives por plataforma

Duas escolhas estruturais:

- **Directive por plataforma.** Publicar é I/O externo e falível. Cada
  plataforma vira uma Directive com dedupe_key própria, então retry e
  idempotência vêm de graça do Core (ADR-003) e uma falha no Instagram não
  derruba o Google Business.
- **A audiência é resolvida na criação, mas os destinatários não são
  persistidos.** ``Announcement.audience`` guarda só contagens; a lista real
  é recalculada no despacho. Anúncio que dorme 20 min esperando aprovação não
  pode disparar para uma audiência congelada e vencida.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from shopman.utils.formatting import format_clock

from shopman.shop.directives import ANNOUNCEMENT_NOTIFY, ANNOUNCEMENT_PUBLISH, create_deduped
from shopman.shop.models import (
    Announcement,
    AnnouncementStatus,
    Campaign,
    MarketingTestReceipt,
    Trigger,
)
from shopman.shop.services import audience as audience_service
from shopman.shop.services import campaign_schedule
from shopman.shop.services.availability_copy import availability_phrase
from shopman.shop.services.marketing_capabilities import publication_platform_refs
from shopman.shop.services.marketing_contracts import MarketingContractError

logger = logging.getLogger(__name__)

#: Plataformas que publicam conteúdo (vs. notificar audiência direta).
POSTING_PLATFORMS = publication_platform_refs()

_REVERSIBLE_ANNOUNCEMENT_STATUSES = frozenset(
    {
        AnnouncementStatus.DRAFT,
        AnnouncementStatus.PENDING_REVIEW,
        AnnouncementStatus.APPROVED,
    }
)


class CampaignError(Exception):
    """Erro de negócio da campanha (announcement inexistente, estado inválido)."""


class CampaignVersionConflict(CampaignError):
    """O rascunho mudou depois da versão que a superfície carregou."""

    def __init__(self, current_version: int):
        super().__init__("O anúncio mudou enquanto você revisava.")
        self.current_version = current_version


class MarketingTestConflict(CampaignError):
    """A mesma idempotency key foi reutilizada para outro payload."""


class MarketingTestUnavailable(CampaignError):
    """A lane sandbox não está pronta; nenhum fallback externo é permitido."""

    def __init__(self, message: str, *, receipt_ref: str):
        super().__init__(message)
        self.receipt_ref = receipt_ref


class MarketingTestForbidden(CampaignError):
    """Capability foi revogada depois da reserva, antes do efeito."""

    def __init__(self, message: str, *, receipt_ref: str):
        super().__init__(message)
        self.receipt_ref = receipt_ref


class MarketingTestBindingChanged(CampaignError):
    """O flow mudou entre a reserva do comprovante e o efeito externo."""

    def __init__(self, message: str, *, receipt_ref: str):
        super().__init__(message)
        self.receipt_ref = receipt_ref


class MarketingTestThrottled(CampaignError):
    """Quota conservadora do G-H04 atingida."""

    def __init__(self, retry_after: int):
        super().__init__("Limite de testes atingido. Aguarde antes de tentar novamente.")
        self.retry_after = max(1, int(retry_after))


# ── Avaliação ────────────────────────────────────────────────────────


def evaluate(trigger: str, context: dict | None = None) -> list[Announcement]:
    """Avaliar as regras ativas de um trigger e criar os announcements que couberem.

    Args:
        trigger: valor de ``Trigger`` (ex.: ``production_finished``).
        context: snapshot do evento — ``sku``, ``quality``, ``quantity``,
            ``work_order_ref``, ``available_qty``…

    Returns:
        Os announcements criados. Lista vazia é resposta normal (nenhuma regra casou).
    """
    context = dict(context or {})
    rules = Campaign.objects.filter(trigger=trigger, is_active=True).select_related(
        "template"
    )

    announcements = []
    for rule in rules:
        try:
            if not matches_filter(rule, context):
                continue
            announcements.append(_create_announcement(rule, context))
        except Exception:
            # Uma regra quebrada não pode calar as outras nem derrubar a
            # transação da fornada que a disparou.
            logger.warning(
                "campaign.rule_failed rule=%s trigger=%s", rule.pk, trigger, exc_info=True
            )
    return announcements


def fire_now(
    campaign_id: int,
    *,
    context: dict | None = None,
    audience_rules: dict | None = None,
    body: str = "",
    author=None,
    force_review: bool = False,
    resolved_audience=None,
    prepared_content: dict | None = None,
) -> Announcement:
    """Disparar UMA campanha agora, sem esperar evento. É a Action do gestor.

    Existe porque campanha manual não tem evento que a acorde: quem decide é a pessoa,
    e ela decide agora. Reusa `_create_announcement` inteiro em vez de duplicar a
    montagem de conteúdo, audiência, expiração e notificação — duplicar isso seria
    criar um segundo caminho de criação que divergiria do primeiro no primeiro ajuste.

    ``audience_rules`` permite escolher o público neste disparo sem alterar a campanha
    salva: a mesma campanha "novidade da semana" serve a públicos diferentes em semanas
    diferentes. Vazio usa o público da campanha.

    ``body`` é o texto que o gestor escreveu na hora. Quando ele vem, **o anúncio publica
    direto**, com o autor registrado como aprovador: não existe segundo par de olhos quando
    o autor e o revisor são a mesma pessoa (ADR-020 §8). Vazio mantém o caminho de sempre —
    o texto vem do modelo, então quem escreveu foi o sistema, e aí a revisão tem função.

    Levanta ``CampaignError`` se a campanha não existe ou está inativa — disparar uma
    campanha desligada é quase sempre engano, e o silêncio esconderia o engano.
    """
    rule = (
        Campaign.objects.filter(pk=campaign_id, is_active=True)
        .select_related("template")
        .first()
    )
    if rule is None:
        raise CampaignError("Campanha não encontrada ou inativa.")

    payload = dict(context or {})
    payload.setdefault("trigger", Trigger.MANUAL)

    if audience_rules:
        # A campanha salva NÃO muda — é escolha deste disparo. Mas a escolha tem de
        # VIAJAR COM O ANÚNCIO: o handler de envio re-resolve a audiência na hora de
        # despachar (de propósito, porque entre a criação e a aprovação favoritos e
        # alertas mudam), e sem isto ele releria as regras da campanha e alcançaria
        # ninguém — o anúncio prometeria 3 pessoas na tela e enviaria para 0.
        rule.audience_rules = dict(audience_rules)
        payload["audience_rules"] = dict(audience_rules)

    if force_review:
        # O comando seguro de disparo cria a ocasião, nunca a publicação. Mesmo uma
        # campanha automática passa pela revisão humana quando acordada manualmente.
        rule.requires_approval = True

    written = (body or "").strip()
    if written:
        # Escrito pelo gestor: não passa por revisão, e o `requires_approval` da campanha
        # não é atropelado em silêncio — ele vale para o que a OPERAÇÃO gerou (fornada,
        # estoque baixo), que é o caso em que existe alguém diferente para conferir.
        rule.requires_approval = False
    announcement = _create_announcement(
        rule,
        payload,
        body=written,
        resolved_audience=resolved_audience,
        prepared_content=prepared_content,
    )

    if written and author is not None and getattr(author, "pk", None):
        # O autor fica gravado como aprovador porque foi ele quem decidiu publicar. Sem
        # isso, um anúncio publicado sem revisão não teria nenhum nome atrás.
        Announcement.objects.filter(pk=announcement.pk).update(
            approved_by=author, approved_at=timezone.now()
        )
        announcement.refresh_from_db(fields=["approved_by", "approved_at"])
    return announcement


def _create_announcement(
    rule: Campaign,
    context: dict,
    *,
    occurrence_key: str = "",
    body: str = "",
    resolved_audience=None,
    prepared_content: dict | None = None,
) -> Announcement:
    sku = context.get("sku", "")
    content = (
        dict(prepared_content)
        if prepared_content is not None
        else resolve_content(
            rule.template, context, promotion_ref=rule.promotion_ref, override_body=body
        )
    )
    resolved = resolved_audience or audience_service.resolve(
        rule.audience_rules, sku=sku, campaign_id=rule.pk
    )
    if resolved.degraded_sources:
        raise CampaignError(
            "Não foi possível validar toda a audiência. Nenhum anúncio foi criado."
        )

    # Fora da janela preferida, o announcement nasce com hora marcada. Vale para os dois
    # caminhos: no automático o ``dispatch_due`` abre a porta na hora; no que
    # exige revisão a hora fica como sugestão da regra, e o gestor confirma ou
    # atropela.
    publish_at = campaign_schedule.next_publish_at(rule.schedule)

    platform_content = _platform_content(
        rule.template,
        content,
        platforms=rule.platforms,
    )
    # Campanha automática (ou texto escrito na hora) pula a revisão, mas não pula o
    # MKT-20: com link relativo o anúncio nasce para revisão, onde a prévia mostra o
    # motivo e a aprovação recusa enquanto ele durar.
    requires_review = rule.requires_approval or bool(
        _publish_blockers(content, platform_content)
    )
    announcement = Announcement.objects.create(
        rule=rule,
        template=rule.template,
        status=AnnouncementStatus.PENDING_REVIEW if requires_review else AnnouncementStatus.APPROVED,
        content=content,
        platform_content=platform_content,
        platforms=list(rule.platforms or []),
        audience=resolved.summary(),
        trigger_context=context,
        occurrence_key=occurrence_key,
        publish_at=publish_at,
        expires_at=_expiry(rule),
    )

    if requires_review:
        notify_reviewers(rule, announcement)
    elif publish_at is None:
        dispatch(announcement)
    return announcement


def matches_filter(rule: Campaign, context: dict) -> bool:
    """Condições extras do ``trigger_filter``. Filtro ausente = casa sempre."""
    rule_filter = rule.trigger_filter or {}

    collections = rule_filter.get("collections")
    if collections:
        item_collections = context.get("collections") or []
        if not any(ref in collections for ref in item_collections):
            return False

    skus = rule_filter.get("skus")
    if skus and context.get("sku") not in skus:
        return False

    quality_min = rule_filter.get("quality_min")
    if quality_min:
        partition = context.get("output_partition")
        if partition:
            # Fornada ótima COM unidades fora dispara — com piso (ADR-017 §6):
            # share = unidades em grau >= quality_min ÷ PREVISTO, limitado a
            # 100. O previsto é o denominador de propósito, para a perda pesar.
            # Ausente = 100 (fornada limpa): o default falha para o lado
            # seguro; afrouxar é decisão consciente do marketing.
            min_share = rule_filter.get("quality_min_share")
            required = int(min_share) if min_share is not None else 100
            if _quality_share(partition, quality_min, context.get("planned_qty")) < required:
                return False
        elif not _quality_at_least(context.get("quality"), quality_min):
            return False

    max_remaining = rule_filter.get("max_remaining")
    if max_remaining is not None:
        try:
            if int(context.get("available_qty") or 0) > int(max_remaining):
                return False
        except (TypeError, ValueError):
            logger.warning(
                "campaign.rule_filter_unreadable key=max_remaining raw=%r available=%r",
                max_remaining,
                context.get("available_qty"),
            )
            return False

    return True


def reconcile_quality_correction(work_order, after_partition) -> dict:
    """Close production announcements invalidated by a later QC correction.

    The production correction and this reconciliation are one database fact:
    callers invoke this service inside their mutation transaction.  Rows are
    locked so a queued directive either becomes ``running`` first (and is
    reported as irreversible) or sees the announcement as ``superseded`` when
    its handler eventually runs.

    Only quality-filtered announcements born from this exact work order are in
    scope.  Messages that still satisfy their campaign remain untouched.
    ``published`` announcements and any announcement whose directive is already
    ``running``/``done`` cannot honestly be recalled, so their immutable impact
    is returned to the correction event instead of changing their status.
    """
    from shopman.orderman.models import Directive

    from shopman.shop.models import UserNotification

    work_order_ref = str(getattr(work_order, "ref", "") or "").strip()
    if not work_order_ref:
        raise CampaignError("A correção de qualidade precisa identificar a fornada.")

    corrected_quality, output_partition = _corrected_campaign_quality(after_partition)
    result = {
        "superseded_announcement_ids": [],
        "irreversible_announcements": [],
        "closed_review_notification_ids": [],
    }

    with transaction.atomic():
        announcements = list(
            Announcement.objects.select_for_update(of=("self",))
            .select_related("rule")
            .filter(trigger_context__work_order_ref=work_order_ref)
            .order_by("pk")
        )
        announcements = [
            announcement
            for announcement in announcements
            if (announcement.trigger_context or {}).get("trigger")
            == Trigger.PRODUCTION_FINISHED
        ]
        if not announcements:
            return result

        announcement_ids = [announcement.pk for announcement in announcements]
        directives = list(
            Directive.objects.select_for_update()
            .filter(
                topic__in=(ANNOUNCEMENT_PUBLISH, ANNOUNCEMENT_NOTIFY),
                payload__announcement_id__in=announcement_ids,
            )
            .order_by("pk")
        )
        directives_by_announcement = defaultdict(list)
        for directive in directives:
            announcement_id = (directive.payload or {}).get("announcement_id")
            try:
                announcement_id = int(announcement_id)
            except (TypeError, ValueError):  # silêncio-deliberado: o filtro por announcement_id__in já só traz ids inteiros
                continue
            directives_by_announcement[announcement_id].append(directive)

        now = timezone.now()
        for announcement in announcements:
            rule = announcement.rule
            if rule is None or not (rule.trigger_filter or {}).get("quality_min"):
                continue

            corrected_context = {
                **(announcement.trigger_context or {}),
                "quality": corrected_quality,
                "output_partition": output_partition,
            }
            if _matches_corrected_quality(rule, corrected_context):
                continue

            related = directives_by_announcement.get(announcement.pk, [])
            directive_states = [
                {"id": directive.pk, "topic": directive.topic, "status": directive.status}
                for directive in related
            ]
            has_irreversible_directive = any(
                directive.status in (Directive.Status.RUNNING, Directive.Status.DONE)
                for directive in related
            )

            if announcement.status == AnnouncementStatus.PUBLISHED or has_irreversible_directive:
                result["irreversible_announcements"].append(
                    {
                        "announcement_id": announcement.pk,
                        "status": announcement.status,
                        "published_at": (
                            announcement.published_at.isoformat()
                            if announcement.published_at
                            else ""
                        ),
                        "directives": directive_states,
                    }
                )
                continue

            publishing_is_reversible = (
                announcement.status == AnnouncementStatus.PUBLISHING
                and all(directive.status == Directive.Status.QUEUED for directive in related)
            )
            if not (
                announcement.status in _REVERSIBLE_ANNOUNCEMENT_STATUSES
                or publishing_is_reversible
            ):
                # A partially failed/unknown delivery state is not safe to
                # describe as recalled.  Preserve it and make the uncertainty
                # part of the correction's audit impact.
                if announcement.status == AnnouncementStatus.PUBLISHING:
                    result["irreversible_announcements"].append(
                        {
                            "announcement_id": announcement.pk,
                            "status": announcement.status,
                            "published_at": "",
                            "directives": directive_states,
                        }
                    )
                continue

            announcement.status = AnnouncementStatus.SUPERSEDED
            announcement.publish_at = None
            announcement.save(update_fields=["status", "publish_at"])
            result["superseded_announcement_ids"].append(announcement.pk)

            review_notifications = list(
                UserNotification.objects.select_for_update()
                .filter(action_url=f"/campaign/announcements/{announcement.pk}/")
                .order_by("pk")
            )
            for notification in review_notifications:
                update_fields = []
                if notification.is_actionable:
                    notification.is_actionable = False
                    update_fields.append("is_actionable")
                if not notification.is_read:
                    notification.is_read = True
                    notification.read_at = now
                    update_fields.extend(("is_read", "read_at"))
                if update_fields:
                    notification.save(update_fields=update_fields)
                result["closed_review_notification_ids"].append(notification.pk)

    return result


def _corrected_campaign_quality(after_partition) -> tuple[str, list[dict]]:
    """Translate the correction contract into campaign's compact QC context."""
    if not isinstance(after_partition, (list, tuple)):
        raise CampaignError("A partição corrigida de qualidade é inválida.")

    output_partition = []
    totals: dict[str, Decimal] = {}
    for group in after_partition:
        if not isinstance(group, dict):
            raise CampaignError("A partição corrigida de qualidade é inválida.")
        if bool(group.get("loss")):
            continue
        grade_ref = str(
            group.get("quality_grade_ref") or group.get("grade_ref") or ""
        ).strip()
        try:
            quantity = Decimal(str(group.get("quantity") or "0"))
        except InvalidOperation as exc:
            raise CampaignError("A partição corrigida de qualidade é inválida.") from exc
        if quantity <= 0:
            continue
        output_partition.append({"grade_ref": grade_ref, "quantity": str(quantity)})
        totals[grade_ref] = totals.get(grade_ref, Decimal("0")) + quantity

    if not totals:
        return "", output_partition

    from shopman.shop.models import QualityGrade

    ranks = dict(QualityGrade.objects.values_list("ref", "rank"))
    dominant = max(totals, key=lambda ref: (totals[ref], ranks.get(ref, 0)))
    return dominant, output_partition


def _matches_corrected_quality(rule: Campaign, context: dict) -> bool:
    """Re-evaluate only the quality gate that the correction can change."""
    rule_filter = rule.trigger_filter or {}
    quality_min = rule_filter.get("quality_min")
    if not quality_min:
        return True
    partition = context.get("output_partition") or []
    if not partition:
        return False
    min_share = rule_filter.get("quality_min_share")
    try:
        required = int(min_share) if min_share is not None else 100
    except (TypeError, ValueError):
        # A regra da campanha não se lê: ela deixa de casar sem ninguém saber.
        logger.warning("campaign.rule_filter_unreadable key=quality_min_share raw=%r", min_share)
        return False
    return _quality_share(partition, quality_min, context.get("planned_qty")) >= required


def _quality_share(partition, minimum, planned_qty) -> int:
    """Percentual (0–100) de unidades em grau >= ``minimum`` sobre o PREVISTO.

    Perda pesa: 32 ótimas numa fornada prevista de 40 são 80%, não 100%.
    Refs desconhecidas contam como abaixo do mínimo (fail-safe). Sem previsto
    utilizável, cai no total produzido como denominador.
    """
    from decimal import Decimal, InvalidOperation

    from shopman.shop.models import QualityGrade

    ranks = dict(QualityGrade.objects.values_list("ref", "rank"))
    min_rank = ranks.get(str(minimum))
    if min_rank is None:
        return 0

    good = Decimal("0")
    produced = Decimal("0")
    for group in partition:
        try:
            qty = Decimal(str(group.get("quantity") or "0"))
        except InvalidOperation:
            # A quantidade da fornada não se lê: a parte boa da produção sai errada.
            logger.warning("campaign.partition_quantity_unreadable raw=%r", group.get("quantity"))
            continue
        produced += qty
        rank = ranks.get(str(group.get("grade_ref") or ""))
        if rank is not None and rank >= min_rank:
            good += qty

    try:
        denominator = Decimal(str(planned_qty or "0"))
    except InvalidOperation:
        denominator = Decimal("0")
    if denominator <= 0:
        denominator = produced
    if denominator <= 0:
        return 0
    return min(100, int(good * 100 / denominator))


def _quality_at_least(quality, minimum) -> bool:
    """Hierarquia = ``QualityGrade.rank`` (maior = melhor), lida do catálogo.

    Era o literal ``QUALITY_LEVELS`` triplicado em três módulos; o rank do
    catálogo é a fonte única (ADR-017). Ref desconhecida = False, fail-safe:
    campanha não dispara por causa de um valor que ninguém reconhece.
    Qualidade não informada cai no grau padrão do catálogo.
    """
    from shopman.shop.models import QualityGrade

    ranks = dict(QualityGrade.objects.values_list("ref", "rank"))
    if not quality:
        default = QualityGrade.objects.filter(is_default=True).values_list("ref", flat=True).first()
        quality = default or ""
    quality = str(quality)
    minimum = str(minimum)
    if quality not in ranks or minimum not in ranks:
        return False
    return ranks[quality] >= ranks[minimum]


def _expiry(rule: Campaign):
    minutes = int(rule.expires_after_minutes or 0)
    if minutes <= 0 or not rule.requires_approval:
        return None
    return timezone.now() + timedelta(minutes=minutes)


# ── Conteúdo ─────────────────────────────────────────────────────────


def resolve_content(
    template, context: dict, *, promotion_ref: str = "", override_body: str = ""
) -> dict:
    """Renderizar o template com as variáveis do evento.

    ``override_body`` vazio é o caminho normal; preenchido, é o gestor escrevendo na hora.

    Quando a campanha anuncia uma oferta, o `{{link}}` deixa de apontar para o produto e
    passa a apontar para a **oferta** — é o link que vai na mensagem, e mandar o cliente
    para a página do produto quando existe uma promoção atrás desperdiçaria o clique.
    A `Action` vai junto, para a superfície montar a sacola (ADR-012 + ADR-020 §9).
    """
    variables = resolve_variables(context, promotion_ref=promotion_ref)
    from shopman.shop.services import marketing_facts

    facts = marketing_facts.resolve_facts(
        sku=str(context.get("sku") or ""),
        promotion_ref=promotion_ref,
        referenced=marketing_facts.referenced_variables(
            override_body or template.body,
            getattr(template, "platform_variants", {}),
        ),
        seed_variables=variables,
    )
    variables.update(facts.variable_values())
    # Birth is deterministic.  AI is available only as a separate suggestion during
    # human review; it can never enter this path and therefore can never inherit a
    # campaign's ``requires_approval=False`` auto-dispatch permission.
    body = render(
        override_body or template.body,
        variables,
        field="body",
    )
    content = {
        "body": body,
        "hashtags": variables["hashtags_list"],
        "link": variables["link"],
        "image_url": _image_url(template, context),
        "variables": {k: v for k, v in variables.items() if not k.endswith("_list")},
        "facts": facts.as_payload(),
    }
    if promotion_ref:
        from shopman.shop.services.offers import offer_action

        content["actions"] = [offer_action(promotion_ref)]
    return content


@dataclass(frozen=True)
class TestSend:
    """Receipt seguro do teste; target real e resposta do vendor não atravessam."""

    accepted: bool
    backend: str
    target_ref: str
    event: str
    fields: dict
    receipt_ref: str
    state: str
    detail: str
    replayed: bool = False
    sandbox: bool = True
    max_targets: int = 1


@dataclass(frozen=True)
class _MarketingTestTarget:
    ref: str
    label: str
    recipient: str
    backend: str


_TEST_TARGET_REF = re.compile(r"^[a-z0-9][a-z0-9_-]{0,79}$")
_TEST_IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9._:-]{16,128}$")
_TEST_USER_HOURLY_LIMIT = 5

_TRANSACTIONAL_TEST_VALUES = {
    "access_url": "https://shopman.invalid/teste/acesso",
    "account_url": "https://shopman.invalid/teste/conta",
    "action_url": "https://shopman.invalid/teste/produto",
    "availability_note": "Disponível para o teste controlado.",
    "availability_phrase": "2 unidades disponíveis",
    "available_qty": "2",
    "cart_note": "Carrinho sintético de teste.",
    "checkout_url": "https://shopman.invalid/teste/pagamento",
    "contact_name": "Fornecedor teste",
    "courier_tracking_suffix": " Acompanhe pelo link de teste.",
    "cta": "Abra o link de teste:",
    "customer_name": "Cliente teste",
    "danfe_url": "https://shopman.invalid/teste/nota-fiscal",
    "deadline_note": "Reserva sintética até amanhã às 10h.",
    "fiscal_test_note": "Documento sintético, sem valor fiscal.",
    "management_note": "Teste controlado do Shopman.",
    "material_name": "Farinha teste",
    "order_ref": "TESTE-20260926-A47",
    "order_total_display": "R$ 42,00",
    "origin_note": "Solicitação sintética do teste controlado.",
    "payment_deadline": "amanhã às 10h",
    "payment_deadline_note": " Até amanhã às 10h.",
    "payment_url": "https://shopman.invalid/teste/pagamento",
    "pix_suffix": " Use o PIX sintético exibido no teste.",
    "product_image_url": "https://shopman.invalid/teste/produto.jpg",
    "product_name": "Produto teste",
    "product_sku": "TESTE-SKU",
    "product_url": "https://shopman.invalid/teste/produto",
    "purchase_qty_display": "2 kg",
    "purchase_ref": "COMPRA-TESTE-A47",
    "refund_amount_display": "R$ 12,00",
    "release_target": "o Chrome no Windows",
    "release_url": "https://shopman.invalid/teste/liberar",
    "reorder_url": "https://shopman.invalid/teste/refazer",
    "reserve_note": "Reserva sintética para validar o modelo.",
    "revoke_url": "https://shopman.invalid/teste/revogar",
    "shop_name": "Loja teste",
    "status_note": " Nova data de teste: amanhã às 10h.",
    "supplier_name": "Fornecedor teste",
    "tracking_url": "https://shopman.invalid/teste/pedido",
}
_TEST_SHOP_DAILY_LIMIT = 20


def _marketing_test_targets() -> dict[str, _MarketingTestTarget]:
    raw = getattr(settings, "SHOPMAN_MARKETING_TEST_TARGETS", {}) or {}
    if not isinstance(raw, dict):
        return {}

    targets: dict[str, _MarketingTestTarget] = {}
    for raw_ref, config in raw.items():
        ref = str(raw_ref).strip()
        if not _TEST_TARGET_REF.fullmatch(ref) or not isinstance(config, dict):
            continue
        recipient = str(config.get("recipient") or "").strip()
        backend = str(config.get("backend") or "").strip()
        verified = config.get("ownership_verified") is True or config.get("synthetic") is True
        if (
            not recipient
            or "," in recipient
            or any(character.isspace() for character in recipient)
            or backend != "manychat"
            or config.get("sandbox") is not True
            or not verified
        ):
            continue
        targets[ref] = _MarketingTestTarget(
            ref=ref,
            label=str(config.get("label") or ref).strip()[:80],
            recipient=recipient,
            backend=backend,
        )
    return targets


def marketing_test_target_options() -> list[dict[str, str]]:
    """Opções seguras para o operador; recipient real nunca é projetado."""
    return [
        {"ref": target.ref, "label": target.label, "backend": target.backend}
        for target in sorted(_marketing_test_targets().values(), key=lambda item: item.label)
    ]


def _test_hash(domain: str, value: str) -> str:
    return hmac.new(
        str(settings.SECRET_KEY).encode("utf-8"),
        f"marketing-test:{domain}:{value}".encode(),
        hashlib.sha256,
    ).hexdigest()


def _actor_has_test_capability(actor) -> bool:
    actor_id = getattr(actor, "pk", None)
    if not actor_id:
        return False
    from django.contrib.auth import get_user_model

    return get_user_model().objects.filter(pk=actor_id, is_active=True).filter(
        Q(is_superuser=True)
        | Q(user_permissions__codename="send_marketing_test")
        | Q(groups__permissions__codename="send_marketing_test")
    ).exists()


def _test_throttle_retry_after(actor, now) -> int | None:
    per_actor = MarketingTestReceipt.objects.filter(
        actor_id=actor.pk,
        created_at__gte=now - timedelta(hours=1),
    ).order_by("created_at")
    if per_actor.count() >= _TEST_USER_HOURLY_LIMIT:
        first = per_actor.values_list("created_at", flat=True).first()
        return max(1, int(((first + timedelta(hours=1)) - now).total_seconds()))

    per_shop = MarketingTestReceipt.objects.filter(
        created_at__gte=now - timedelta(days=1),
    ).order_by("created_at")
    if per_shop.count() >= _TEST_SHOP_DAILY_LIMIT:
        first = per_shop.values_list("created_at", flat=True).first()
        return max(1, int(((first + timedelta(days=1)) - now).total_seconds()))
    return None


def _reserve_test_receipt(
    *, actor, key_hash: str, payload_hash: str, artifact_hash: str, target: _MarketingTestTarget,
) -> tuple[MarketingTestReceipt, bool]:
    from django.contrib.contenttypes.models import ContentType

    with transaction.atomic():
        # Um lock canônico serializa a reserva de todos os test-sends. A taxa é
        # minúscula (máx. 20/dia), e isso torna as duas quotas verdadeiras mesmo
        # com atores/workers concorrentes, sem segurar lock durante o provider.
        content_type = ContentType.objects.get_for_model(MarketingTestReceipt)
        ContentType.objects.select_for_update().get(pk=content_type.pk)

        receipt = MarketingTestReceipt.objects.filter(
            actor_id=actor.pk, idempotency_key_hash=key_hash
        ).first()
        if receipt is not None:
            if receipt.payload_hash != payload_hash:
                raise MarketingTestConflict(
                    "Esta chave de idempotência já pertence a outro teste. Gere uma nova chave."
                )
            return receipt, True

        now = timezone.now()
        retry_after = _test_throttle_retry_after(actor, now)
        if retry_after is not None:
            raise MarketingTestThrottled(retry_after)

        return MarketingTestReceipt.objects.create(
            actor_id=actor.pk,
            idempotency_key_hash=key_hash,
            payload_hash=payload_hash,
            artifact_hash=artifact_hash,
            target_ref=target.ref,
            backend=target.backend,
            retention_until=now + timedelta(days=180),
        ), False


def _test_send_result(receipt, fields: dict, *, event: str, replayed: bool) -> TestSend:
    return TestSend(
        accepted=receipt.state == MarketingTestReceipt.State.ACCEPTED_UNCONFIRMED,
        backend=receipt.backend,
        target_ref=receipt.target_ref,
        event=event,
        fields=fields,
        receipt_ref=str(receipt.ref),
        state=receipt.state,
        detail=receipt.failure_code or receipt.state,
        replayed=replayed,
    )


def _transactional_test_contract(
    event: str,
    *,
    sku: str,
) -> tuple[dict, dict[str, str], tuple[str, ...]]:
    """Build representative, non-customer data for exactly one approved flow.

    The declared tuple is also a cleanup contract: the ManyChat sandbox writes
    every field in it, including empty values, so an earlier test cannot make a
    later one look healthy with stale persistent data.
    """
    from shopman.shop.adapters._notification_templates import derive_context
    from shopman.shop.services.manychat_marketing_safety import flow_fields_for_event

    declared = set(flow_fields_for_event(event) or ())
    if not declared:
        raise CampaignError(
            "Este aviso ainda não possui campos declarados para teste externo."
        )

    product_fields = test_fields(sku=sku, name="Cliente teste")
    raw_context = dict(_TRANSACTIONAL_TEST_VALUES)
    raw_context.update({name: value for name, value in product_fields.items() if value})
    raw_context["sku"] = str(sku or "").strip() or "TESTE-SKU"
    resolved = derive_context(raw_context)
    declared_fields = tuple(sorted(declared))
    display_fields = {
        name: str(resolved.get(name, "") or "") for name in declared_fields
    }
    return resolved, display_fields, declared_fields


def _test_binding_snapshot(event: str, *, backend: str) -> dict:
    """Effective flow binding that a sandbox receipt promises to exercise."""
    from shopman.shop.models import NotificationTemplate

    template = NotificationTemplate.objects.filter(event=event).first()
    row_flow = (
        (template.whatsapp_flow_ns or "").strip()
        if template is not None and template.is_active
        else ""
    )
    fallback_flow = ""
    if backend == "manychat" and not row_flow:
        fallback_flow = str(
            (getattr(settings, "SHOPMAN_MANYCHAT", {}) or {})
            .get("flow_map", {})
            .get(event, "")
            or ""
        ).strip()
    return {
        "exists": template is not None,
        "active": bool(template and template.is_active),
        "version": template.version if template is not None else 0,
        "flow_ns": row_flow or fallback_flow,
    }


def send_test(
    target_ref: str,
    *,
    actor,
    idempotency_key: str,
    event: str = "announcement_published",
    sku: str = "",
    body: str = "",
) -> TestSend:
    """Envia por lane sandbox allowlisted, max-1 e idempotente, sem audiência."""
    from shopman.shop.notifications import get_backend

    ref = str(target_ref or "").strip()
    target = _marketing_test_targets().get(ref)
    if target is None:
        raise CampaignError(
            "Escolha um destino sandbox verificado. Nenhum número livre é aceito."
        )
    key = str(idempotency_key or "").strip()
    if not _TEST_IDEMPOTENCY_KEY.fullmatch(key):
        raise CampaignError("Idempotency-Key inválida ou ausente.")
    if not _actor_has_test_capability(actor):
        raise CampaignError("A capacidade de teste não está mais disponível. Atualize a tela.")

    from shopman.shop.services.marketing_platform_configuration import (
        EVENT as ANNOUNCEMENT_EVENT,
    )
    from shopman.shop.services.marketing_platform_configuration import (
        TRANSACTIONAL_WHATSAPP_EVENTS,
        WHATSAPP_EVENT_LABELS,
    )

    safe_event = str(event or ANNOUNCEMENT_EVENT).strip()
    if safe_event not in WHATSAPP_EVENT_LABELS:
        raise CampaignError("Escolha uma mensagem do WhatsApp disponível para teste.")

    # Campanha ainda pode testar o fallback de texto que já existia. Para avisos
    # transacionais, porém, o propósito deste botão é provar o FLOW escolhido —
    # cair silenciosamente em texto livre daria um falso verde operacional.
    binding = _test_binding_snapshot(safe_event, backend=target.backend)
    flow_ns = binding["flow_ns"]
    if safe_event in TRANSACTIONAL_WHATSAPP_EVENTS:
        if not binding["exists"]:
            raise CampaignError(
                "Este aviso ainda não existe neste ambiente. Aplique as migrações antes do teste."
            )
        if not binding["active"]:
            raise CampaignError("Este aviso está inativo. Ative-o antes do teste.")
        if not flow_ns:
            raise CampaignError(
                "Escolha um modelo aprovado para este aviso antes do teste."
            )

    message = (body or "").strip() or (
        "Teste do Shopman: se você recebeu isto, o template está de pé."
    )
    declared_fields: tuple[str, ...] = ()
    if safe_event in TRANSACTIONAL_WHATSAPP_EVENTS:
        test_context, fields, declared_fields = _transactional_test_contract(
            safe_event,
            sku=sku,
        )
    else:
        fields = test_fields(sku=sku, name="Cliente teste")
        test_context = {
            "body": message,
            "cta": "Garanta o seu:",
            "action_url": fields.get("link", ""),
            **fields,
        }
    payload = json.dumps(
        {
            "target_ref": target.ref,
            "event": safe_event,
            "sku": str(sku or "").strip(),
            "body": message,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    artifact = json.dumps(
        {
            "event": safe_event,
            "flow_ns": flow_ns,
            "binding": binding,
            "body": message,
            "fields": fields,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    receipt, replayed = _reserve_test_receipt(
        actor=actor,
        key_hash=_test_hash("idempotency", key),
        payload_hash=_test_hash("payload", payload),
        artifact_hash=_test_hash("artifact", artifact),
        target=target,
    )
    if replayed:
        return _test_send_result(receipt, fields, event=safe_event, replayed=True)

    transport = get_backend(target.backend)
    probe = getattr(transport, "is_available", None) if transport is not None else None
    if transport is None or (probe is not None and not probe(target.recipient)):
        receipt.state = MarketingTestReceipt.State.FAILED_FINAL
        receipt.failure_code = "sandbox_transport_unavailable"
        receipt.finished_at = timezone.now()
        receipt.save(update_fields=["state", "failure_code", "finished_at"])
        raise MarketingTestUnavailable(
            "O sandbox de teste não está disponível agora.",
            receipt_ref=str(receipt.ref),
        )

    # Recheck fresco imediatamente antes do efeito: cache de request não pode
    # manter uma capability revogada enquanto a Action estava aberta.
    if not _actor_has_test_capability(actor):
        receipt.state = MarketingTestReceipt.State.DENIED
        receipt.failure_code = "capability_revoked"
        receipt.finished_at = timezone.now()
        receipt.save(update_fields=["state", "failure_code", "finished_at"])
        raise MarketingTestForbidden(
            "A capacidade de teste foi revogada. Nenhuma mensagem saiu.",
            receipt_ref=str(receipt.ref),
        )
    from shopman.shop.services.marketing_security import (
        MarketingAuthorizationError,
        require_external_effects_enabled,
    )

    try:
        require_external_effects_enabled()
    except MarketingAuthorizationError as exc:
        receipt.state = MarketingTestReceipt.State.DENIED
        receipt.failure_code = "marketing_frozen"
        receipt.finished_at = timezone.now()
        receipt.save(update_fields=["state", "failure_code", "finished_at"])
        raise MarketingTestForbidden(
            "Marketing está congelado. Nenhuma mensagem saiu.",
            receipt_ref=str(receipt.ref),
        ) from exc

    if target.backend == "manychat":
        # Read once more at the last in-process point, then pass the exact sealed
        # flow to the adapter.  The adapter must not re-read a different binding.
        current_binding = _test_binding_snapshot(safe_event, backend=target.backend)
        if current_binding != binding:
            receipt.state = MarketingTestReceipt.State.DENIED
            receipt.failure_code = "template_binding_changed"
            receipt.finished_at = timezone.now()
            receipt.save(update_fields=["state", "failure_code", "finished_at"])
            raise MarketingTestBindingChanged(
                "O modelo mudou durante o teste. Atualize a tela e tente novamente; "
                "nenhuma mensagem saiu.",
                receipt_ref=str(receipt.ref),
            )

    try:
        from shopman.shop.services.manychat_marketing_safety import (
            sandbox_probe_context,
        )

        if target.backend == "manychat":
            test_context = sandbox_probe_context(
                test_context,
                declared_fields=declared_fields,
                flow_ns=flow_ns,
            )
        raw_result = transport.send(
            recipient=target.recipient,
            template=safe_event,
            context=test_context,
        )
        # ⚠️ `bool(dict)` é True: o adiamento do ManyChat ({"success": False, ...})
        # virava "aceito" aqui. Dict fala pela chave `success`, nunca pela verdade dele.
        accepted = (
            raw_result.get("success") is True
            if isinstance(raw_result, dict)
            else bool(raw_result)
        )
        deferred_code = (
            str(raw_result.get("error") or "") if isinstance(raw_result, dict) else ""
        )
    except Exception as exc:  # outcome pós-boundary é desconhecido; nunca retry automático
        receipt.state = MarketingTestReceipt.State.UNKNOWN
        receipt.failure_code = "provider_outcome_unknown"
        logger.warning(
            "campaign.test_send receipt=%s state=unknown exception_class=%s",
            receipt.ref,
            type(exc).__name__,
        )
    else:
        from shopman.shop.services.manychat_marketing_safety import is_flow_deferral

        if not accepted and is_flow_deferral(deferred_code):
            # Nada foi escrito: o contato de teste ainda tem uma mensagem com flow
            # assentando. Não é recusa do provedor, é "espere a janela".
            receipt.state = MarketingTestReceipt.State.DENIED
            receipt.failure_code = deferred_code
            receipt.finished_at = timezone.now()
            receipt.save(update_fields=["state", "failure_code", "finished_at"])
            raise MarketingTestUnavailable(
                "Este contato recebeu uma mensagem com flow há pouco. Aguarde uns "
                "minutos e tente de novo. Nenhuma mensagem saiu.",
                receipt_ref=str(receipt.ref),
            )
        receipt.state = (
            MarketingTestReceipt.State.ACCEPTED_UNCONFIRMED
            if accepted
            else MarketingTestReceipt.State.FAILED_FINAL
        )
        receipt.failure_code = "" if accepted else "provider_rejected"

    receipt.finished_at = timezone.now()
    receipt.save(update_fields=["state", "failure_code", "finished_at"])
    logger.info(
        "campaign.test_send receipt=%s backend=%s state=%s sandbox=true max_targets=1",
        receipt.ref,
        receipt.backend,
        receipt.state,
    )
    return _test_send_result(receipt, fields, event=safe_event, replayed=False)


def test_fields(*, sku: str = "", name: str = "") -> dict:
    """As variáveis que o template aprovado espera, com valores reais quando houver.

    `available_qty` sai da disponibilidade de VERDADE: número inventado validaria a
    fiação e mentiria sobre o conteúdo. `availability_phrase` é a frase pronta:
    usa o número quando há contagem confiável e uma frase neutra quando não há.
    """
    sku = (sku or "").strip()
    fields = {
        "customer_name": (name or "").strip(),
        "product_name": "",
        "product_sku": sku,
        "available_qty": "",
        "availability_phrase": availability_phrase(None),
        "product_image_url": "",
        "link": "",
    }
    if not sku:
        return fields

    product = _product(sku)
    fields["product_name"] = getattr(product, "name", "") or sku
    fields["product_image_url"] = product_image_url(sku)

    try:
        from shopman.shop.handlers.campaign import _available_qty

        qty = _available_qty(sku)
        fields["available_qty"] = str(qty) if qty else ""
        fields["availability_phrase"] = availability_phrase(qty)
    except Exception:
        logger.warning("campaign.test_qty_failed sku=%s", sku, exc_info=True)

    fields["link"] = _product_link(sku)
    return fields


def preview(
    body: str,
    *,
    sku: str = "",
    promotion_ref: str = "",
    use_ai: bool = False,
    platform: str = "instagram",
    platform_content: dict | None = None,
    content_version: int = 1,
) -> dict:
    """Como a mensagem VAI FICAR, resolvida pelo mesmo caminho do envio.

    Variável desconhecida bloqueia a prévia e aponta o campo antes de o conteúdo chegar à
    aprovação. O operador corrige no mesmo contexto, sem descobrir o erro no dispositivo.

    ⚠️ **Mesmo resolvedor do envio, de propósito.** Se a prévia tivesse a própria montagem,
    ela concordaria com o envio hoje e divergiria no primeiro ajuste — e uma prévia que mente
    é pior que prévia nenhuma, porque ela é acreditada.

    ⚠️ **A IA não é chamada aqui.** `use_ai` só informa que o modelo oferece uma sugestão
    separada durante a revisão; gerar texto a cada tecla gastaria uma chamada para jogar
    fora. Quem pede é o botão explícito, e a sugestão nunca substitui esta prévia sozinha.

    ``sku`` vazio escolhe um produto real da loja, para a prévia funcionar sem o gestor ter de
    saber um SKU de cabeça — e devolve qual usou, porque prévia com produto anônimo não
    explica o que está vendo.
    """
    normalized_platform = str(platform or "").strip()
    batch = preview_platforms(
        body,
        sku=sku,
        promotion_ref=promotion_ref,
        use_ai=use_ai,
        platforms=(normalized_platform,),
        platform_content=platform_content,
        content_version=content_version,
    )
    resolved = batch["previews"][normalized_platform]
    artifact = resolved["artifact"]
    return {
        **{key: value for key, value in batch.items() if key != "previews"},
        "body": artifact["body"],
        "product_image_url": artifact["image_url"],
        "link": artifact["link"],
        "hashtags": artifact["hashtags"],
        "artifact": artifact,
        "artifact_hash": resolved["artifact_hash"],
    }


def preview_platforms(
    body: str,
    *,
    platforms,
    sku: str = "",
    promotion_ref: str = "",
    use_ai: bool = False,
    platform_content: dict | None = None,
    content_version: int = 1,
) -> dict:
    """Resolve every selected platform from one fact read and one request epoch."""

    normalized_platforms = tuple(dict.fromkeys(
        str(value or "").strip() for value in platforms if str(value or "").strip()
    ))
    if not normalized_platforms:
        raise MarketingContractError(
            code="preview_platform_required",
            detail="Escolha ao menos uma plataforma para a prévia.",
            field_errors={"platforms": ("Escolha ao menos uma plataforma.",)},
        )
    raw_variants = platform_content if platform_content is not None else {}
    if not isinstance(raw_variants, dict):
        raise MarketingContractError(
            code="invalid_platform_variants",
            detail="As variantes da prévia precisam ser um objeto.",
            field_errors={"platform_content": ("Use um objeto por plataforma.",)},
        )

    # O WhatsApp sem fluxo sai antes de qualquer leitura: ele não entra nas variantes,
    # nos fatos nem nos artefatos desta prévia (beta 05/11, ge:MKT-08).
    flow_binding, normalized_platforms, platform_problems = _preview_whatsapp_binding(
        normalized_platforms
    )
    sample = (sku or "").strip() or _sample_sku(promotion_ref)
    variables = resolve_variables({"sku": sample}, promotion_ref=promotion_ref)
    from shopman.shop.services import marketing_facts
    from shopman.shop.services.marketing_artifacts import (
        resolve_all_dispatch_artifacts,
    )

    selected_variants = {
        platform: raw_variants[platform]
        for platform in normalized_platforms
        if platform in raw_variants
    }
    facts = marketing_facts.resolve_facts(
        sku=sample,
        promotion_ref=promotion_ref,
        referenced=marketing_facts.referenced_variables(body, selected_variants),
        seed_variables=variables,
    )
    variables.update(facts.variable_values())
    rendered_variants = _render_platform_variants(
        raw_variants,
        variables=variables,
        platforms=normalized_platforms,
    )
    from shopman.shop.services.marketing_artifacts import normalize_platform_content

    rendered_variants = normalize_platform_content(
        platforms=normalized_platforms,
        platform_content=rendered_variants,
    )
    if "google_business" in normalized_platforms:
        from shopman.shop.services import marketing_google_post, marketing_time

        rendered_variants = marketing_google_post.prepare_platform_content(
            rendered_variants,
            facts=facts.as_payload(),
            image_url=variables["product_image_url"],
            timezone_name=marketing_time.configured_timezone_name(),
            now=timezone.now(),
        )
    platform_bindings = (
        {"whatsapp": flow_binding.artifact_payload()}
        if flow_binding is not None
        else {}
    )
    preview_content = {
        "body": render(body or "", variables, field="body"),
        "hashtags": variables["hashtags_list"],
        "link": variables["link"],
        "image_url": variables["product_image_url"],
    }
    artifacts = resolve_all_dispatch_artifacts(
        platforms=normalized_platforms,
        content=preview_content,
        platform_content=rendered_variants,
        content_version=content_version,
        facts_as_of=facts.as_of.isoformat(),
        facts_hash=facts.source_hash,
        platform_bindings=platform_bindings,
    )
    return {
        "sku": sample,
        "sample": not bool((sku or "").strip()),
        "product_name": variables["product_name"],
        # Os campos discretos que o template aprovado recebe. O operador vê os valores
        # usados sem precisar conferir o dispositivo ou memorizar o contexto do evento.
        "fields": {
            key: variables[key]
            for key in (
                "customer_name",
                "product_name",
                "product_sku",
                "available_qty",
                "availability_phrase",
            )
            if key in variables
        },
        "ai_writes": bool(use_ai),
        "facts": facts.as_payload(),
        "platform_problems": platform_problems,
        "publish_blockers": _publish_blockers(preview_content, rendered_variants),
        "previews": {
            artifact.platform: {
                "artifact": artifact.as_payload(),
                "artifact_hash": artifact.artifact_hash,
                **(
                    {"flow": flow_binding.display_payload()}
                    if artifact.platform == "whatsapp" and flow_binding is not None
                    else {}
                ),
            }
            for artifact in artifacts
        },
    }


def preview_announcement(
    announcement,
    *,
    platforms,
    body: str | None = None,
    hashtags: list[str] | None = None,
    google_business: dict[str, str] | None = None,
) -> dict:
    """Prévia da REVISÃO: o conteúdo gravado do anúncio, montado como a aprovação monta.

    ⚠️ Não passa por `preview_platforms`. Aquela é a prévia do formulário, onde ainda não
    existe anúncio e um produto de exemplo explica o modelo; aqui o anúncio existe e o que
    sai é `announcement.content` + as edições (texto, hashtags, plataformas), sem ler
    catálogo de novo. Medido em 25/09/2026 (anúncio 31, só Google, sem ``[Link]``): o
    conteúdo gravado não tinha link, a aprovação publicou sem link, e a prévia mostrava o
    link de um produto de exemplo — "o que você conferir é o que será disparado", mentindo.
    """
    from shopman.shop.services import marketing_facts
    from shopman.shop.services.marketing_artifacts import (
        normalize_platform_content,
        resolve_all_dispatch_artifacts,
    )

    normalized_platforms = tuple(dict.fromkeys(
        str(value or "").strip() for value in platforms if str(value or "").strip()
    ))
    if not normalized_platforms:
        raise MarketingContractError(
            code="preview_platform_required",
            detail="Escolha ao menos uma plataforma para a prévia.",
            field_errors={"platforms": ("Escolha ao menos uma plataforma.",)},
        )
    # O mesmo recorte do approve (`backstage/api/marketing.py`, `_post_command`).
    content = dict(announcement.content or {})
    if body is not None:
        content["body"] = body
    if hashtags is not None:
        content["hashtags"] = list(hashtags)
    stored_platform_content = dict(announcement.platform_content or {})
    if google_business is not None:
        from shopman.shop.services.marketing_google_post import with_review_options

        stored_platform_content = with_review_options(
            stored_platform_content, google_business
        )
    platform_content = normalize_platform_content(
        platforms=normalized_platforms,
        platform_content=stored_platform_content,
    )
    raw_facts = content.get("facts")
    facts = marketing_facts.from_payload(raw_facts) if raw_facts is not None else None
    if "google_business" in normalized_platforms:
        from shopman.shop.services import marketing_google_post, marketing_time

        # As mesmas travas e o mesmo selo da oferta que a aprovação aplica.
        platform_content = marketing_google_post.prepare_platform_content(
            platform_content,
            facts=facts.as_payload() if facts is not None else None,
            image_url=str(content.get("image_url") or ""),
            timezone_name=marketing_time.configured_timezone_name(),
            now=timezone.now(),
        )
    flow_binding, normalized_platforms, platform_problems = _preview_whatsapp_binding(
        normalized_platforms
    )
    if platform_problems:
        platform_content = {
            key: value for key, value in platform_content.items() if key not in platform_problems
        }
    artifacts = resolve_all_dispatch_artifacts(
        platforms=normalized_platforms,
        content=content,
        platform_content=platform_content,
        content_version=announcement.version + 1,
        facts_as_of=facts.as_of.isoformat() if facts is not None else "",
        facts_hash=facts.source_hash if facts is not None else "",
        platform_bindings=(
            {"whatsapp": flow_binding.artifact_payload()}
            if flow_binding is not None
            else {}
        ),
    )
    sku = str((announcement.trigger_context or {}).get("sku") or "")
    variables = facts.variable_values() if facts is not None else {}
    return {
        "sku": sku,
        "sample": False,
        "product_name": variables.get("product_name", ""),
        "fields": {},
        "ai_writes": False,
        "facts": facts.as_payload() if facts is not None else None,
        "platform_problems": platform_problems,
        "publish_blockers": _publish_blockers(content, platform_content),
        "previews": {
            artifact.platform: {
                "artifact": artifact.as_payload(),
                "artifact_hash": artifact.artifact_hash,
                **(
                    {"flow": flow_binding.display_payload()}
                    if artifact.platform == "whatsapp" and flow_binding is not None
                    else {}
                ),
            }
            for artifact in artifacts
        },
    }


def _publish_blockers(content: dict, platform_content: object) -> list[dict]:
    """O que a aprovação vai recusar, mostrado na prévia sem derrubá-la (MKT-20)."""
    from shopman.shop.policies.marketing_public_link import public_link_problem
    from shopman.shop.services.storefront_links import storefront_base_url

    problem = public_link_problem(
        content, platform_content, store_address_configured=bool(storefront_base_url())
    )
    return [problem.as_payload()] if problem is not None else []


def _preview_whatsapp_binding(
    platforms: tuple[str, ...],
) -> tuple[object | None, tuple[str, ...], dict[str, dict[str, str]]]:
    """O fluxo do WhatsApp para a prévia, isolado das outras plataformas.

    A prévia é por plataforma: o WhatsApp sem fluxo aprovado (ou com o catálogo fora do
    ar) não derruba a prévia do Instagram. Ele sai desta prévia com o motivo, e a
    aprovação continua recusando do mesmo jeito (beta 05/11, ge:MKT-08). Sozinho, o
    erro dele é o da prévia. Vale para a prévia do formulário e para a da revisão.
    """
    from shopman.shop.services.marketing_platform_configuration import (
        verified_whatsapp_flow_binding,
    )

    if "whatsapp" not in platforms:
        return None, platforms, {}
    try:
        return verified_whatsapp_flow_binding(), platforms, {}
    except MarketingContractError as exc:
        if platforms == ("whatsapp",):
            raise
        remaining = tuple(platform for platform in platforms if platform != "whatsapp")
        return None, remaining, {"whatsapp": {"code": exc.code, "detail": exc.detail}}


def _sample_sku(promotion_ref: str = "") -> str:
    """Um produto real para a prévia, ou vazio numa loja sem catálogo.

    Com oferta, o exemplo sai de dentro dela: um produto fora do alcance da oferta fazia
    a prévia da campanha recusar "a oferta não alcança o produto do anúncio" por causa
    de uma escolha nossa, não do gestor (beta 05/11, ge:MKT-12).
    """
    try:
        from shopman.offerman.models import Product

        products = Product.objects.filter(is_published=True, is_sellable=True)
        if promotion_ref:
            from shopman.shop.models import Promotion
            from shopman.shop.services.offers import offer_skus

            promotion = Promotion.objects.filter(ref=promotion_ref).first()
            # O alcance é o da oferta (SKUs diretos ou pelas coleções): o mesmo
            # `offer_skus` que decide se ela pode ir numa campanha.
            reach = offer_skus(promotion) if promotion is not None else ()
            scoped = products.filter(sku__in=list(reach))
            if reach and scoped.exists():
                products = scoped
        product = products.order_by("name").only("sku").first()
        return product.sku if product else ""
    except Exception:
        logger.warning("campaign.preview_sample_failed", exc_info=True)
        return ""


def _platform_content(
    template,
    content: dict,
    *,
    platforms=None,
) -> dict:
    """Resolve only explicit variant fields; absent fields inherit at dispatch."""

    variables = content.get("variables")
    variables = variables if isinstance(variables, dict) else {}
    rendered = _render_platform_variants(
        template.platform_variants or {},
        variables=variables,
        platforms=platforms,
    )
    from shopman.shop.services.marketing_artifacts import normalize_platform_content

    return normalize_platform_content(
        platforms=tuple(platforms or rendered),
        platform_content=rendered,
    )


def _render_platform_variants(variants, *, variables: dict, platforms=None) -> dict:
    """Render variant fields for both persisted content and the faithful preview."""

    selected = set(platforms) if platforms is not None else None
    if not isinstance(variants, dict):
        raise MarketingContractError(
            code="invalid_platform_variants",
            detail="As variantes por plataforma precisam ser um objeto.",
            field_errors={
                "platform_variants": ("Use um objeto indexado pela plataforma.",)
            },
        )
    out = {}
    for platform, variant in variants.items():
        if selected is not None and platform not in selected:
            continue
        field = f"platform_variants.{platform}"
        if not isinstance(variant, dict):
            raise MarketingContractError(
                code="invalid_platform_variant",
                detail="Cada variante precisa ser um objeto.",
                field_errors={field: ("Use um objeto de campos da plataforma.",)},
            )
        out[platform] = {
            key: _render_variant_value(
                value,
                variables=variables,
                field=f"{field}.{key}",
            )
            for key, value in variant.items()
        }
    return out


def render(body: str, variables: dict, *, field: str = "body") -> str:
    """Substitute known variables and reject every unknown placeholder."""

    referenced = {
        match.group(1).strip()
        for match in re.finditer(r"\{\{\s*([\w_]+)\s*\}\}", body or "")
    }
    unknown = sorted(referenced - set(variables))
    if unknown:
        joined = ", ".join(unknown)
        raise MarketingContractError(
            code="unknown_template_variable",
            detail="O conteúdo usa uma variável desconhecida.",
            field_errors={field: (f"Variável não reconhecida: {joined}.",)},
        )

    def _replace(match):
        return str(variables.get(match.group(1).strip(), ""))

    rendered = re.sub(r"\{\{\s*([\w_]+)\s*\}\}", _replace, body or "")
    if "{{" in rendered or "}}" in rendered:
        raise MarketingContractError(
            code="malformed_template_variable",
            detail="O conteúdo contém uma variável malformada.",
            field_errors={field: ("Revise a abertura e o fechamento com {{variavel}}.",)},
        )
    # Um {{price}} vazio no meio da frase deixa espaço duplo.
    return re.sub(r"[ \t]{2,}", " ", rendered).strip()


def _render_variant_value(value, *, variables: dict, field: str):
    if isinstance(value, str):
        return render(value, variables, field=field)
    if isinstance(value, list):
        return [
            render(item, variables, field=f"{field}.{index}")
            if isinstance(item, str)
            else item
            for index, item in enumerate(value)
        ]
    return value


def resolve_variables(context: dict, *, promotion_ref: str = "") -> dict:
    """As variáveis disponíveis para um template (FOMO-MARKETING-SPECS §3.2)."""
    sku = context.get("sku", "")
    product = _product(sku)
    hashtags = _hashtags(product)

    return {
        "product_name": getattr(product, "name", "") or sku,
        #: ⚠️ Havia `sku` E `product_sku` aqui, com o MESMO valor e as duas anunciadas ao
        #: gestor — duas formas de escrever a mesma coisa num vocabulário que existe para
        #: ser pequeno. `sku` saiu: `product_sku` é o nome que a mensagem usa (o sufixo que
        #: o template gruda no fim do link do botão) e o único que vira campo no ManyChat.
        #: O `sku` interno continua vivo onde é interno, no `trigger_context`.
        "product_sku": sku,
        "price": _price(product),
        "hashtags": " ".join(f"#{tag}" for tag in hashtags),
        "hashtags_list": hashtags,
        "link": _offer_link(promotion_ref) if promotion_ref else _product_link(sku),
        #: Quantas há AGORA — a única contagem que a mensagem conhece. O nome é o mesmo
        #: do caminho de alerta de estoque, de propósito: um template genérico serve os
        #: dois, e dois nomes para a mesma pergunta garantiriam que um renderizasse vazio.
        #:
        #: ⚠️ Não existe variável de "quantas saíram na fornada", e é decisão do dono:
        #: essa contagem não interessa a quem recebe, e oferecê-la só criaria a chance de
        #: anunciar um número que já não é verdade.
        "available_qty": str(context.get("available_qty", "") or ""),
        #: Frase inteira para WhatsApp aprovado. O ManyChat não deve montar
        #: "temos {{available_qty}} unidades" porque o campo pode ser vazio quando
        #: o backend não tem uma contagem honesta.
        "availability_phrase": availability_phrase(context.get("available_qty")),
        #: Foto do produto, absoluta. O prefixo `product_` é namespacing: o campo vive no
        #: perfil do assinante no ManyChat, ao lado de tudo o que já existe lá, e
        #: `image_url` solto colidiria com qualquer outra imagem que a conta use.
        #:
        #: ⚠️ Não confundir com `content["image_url"]`, que é a imagem DO ANÚNCIO (card
        #: do gestor e post externo). Consumidores diferentes, nomes diferentes.
        "product_image_url": product_image_url(sku),
        "time": format_clock(timezone.localtime()),
        "store_name": _brand_name(),
        # O RÓTULO do grau, nunca a ref: `{{quality}}` cai em copy de cliente, e
        # "excellent" no meio de uma frase em português é jargão vazando
        # (jargão interno nunca chega na UI). Minúsculo porque entra no
        # meio da copy ("Croissant — grau ótimo").
        "quality": _quality_label(context.get("quality", "")),
    }


def _quality_label(ref: str) -> str:
    """Rótulo do catálogo para a ref do grau; a própria ref se não achar."""
    from shopman.shop.models import QualityGrade

    ref = str(ref or "")
    if not ref:
        return ""
    label = QualityGrade.objects.filter(ref=ref).values_list("label", flat=True).first()
    return (label or ref).lower()


def available_variables() -> tuple[str, ...]:
    """Nomes válidos num template — documentação viva para o Admin."""
    return (
        "product_name", "product_sku", "price", "hashtags", "link",
        "available_qty", "availability_phrase", "product_image_url", "time",
        "store_name", "quality", "customer_name",
    )


def _product(sku: str):
    if not sku:
        return None
    try:
        from shopman.shop.projections import catalog_context

        return catalog_context.get_product(sku)
    except Exception:
        # O post sai sem o produto: sem nome, preço nem foto.
        logger.warning("campaign.product_lookup_failed sku=%s", sku, exc_info=True)
        return None


def _price(product) -> str:
    if product is None:
        return ""
    try:
        from shopman.utils.monetary import format_money

        price_q = int(getattr(product, "base_price_q", 0) or 0)
        return f"R$ {format_money(price_q)}" if price_q else ""
    except Exception:
        logger.warning("campaign.price_failed", exc_info=True)
        return ""


def _hashtags(product) -> list[str]:
    """Hashtags do PIM social, em ``Product.metadata["social"]["hashtags"]``.

    Leitura direta do JSONField (schema em docs/reference/data-schemas.md) em
    vez de importar ``offerman.contrib.social``: o shop consome APIs públicas
    do kernel, nunca submódulos internos.
    """
    metadata = getattr(product, "metadata", None)
    if not isinstance(metadata, dict):
        return []
    social = metadata.get("social")
    if not isinstance(social, dict):
        return []
    tags = social.get("hashtags") or []
    return [str(tag) for tag in tags if str(tag).strip()]


def _offer_link(promotion_ref: str) -> str:
    """Link NÃO autenticado da oferta. Ver `services/offers.py` para o porquê."""
    try:
        from shopman.shop.services import storefront_links

        return storefront_links.offer_url(promotion_ref)
    except Exception:
        # O post sai sem o link da oferta.
        logger.warning("campaign.offer_link_failed ref=%s", promotion_ref, exc_info=True)
        return ""


def _product_link(sku: str) -> str:
    if not sku:
        return ""
    try:
        from shopman.shop.services import storefront_links

        return storefront_links.product_url(sku)
    except Exception:
        logger.warning("campaign.link_failed sku=%s", sku, exc_info=True)
        return ""


def _brand_name() -> str:
    try:
        from shopman.shop.models import Shop

        shop = Shop.load()
        return (getattr(shop, "brand_name", "") or getattr(shop, "name", "")) if shop else ""
    except Exception:
        logger.warning("campaign.brand_failed", exc_info=True)
        return ""


def product_image_url(sku: str) -> str:
    """Foto do produto, sempre ABSOLUTA — ou vazia.

    O cabeçalho de mídia de um template aprovado é buscado pelos servidores da Meta, não
    pelo navegador do cliente: caminho relativo simplesmente não carrega, e o template
    chega sem imagem. Então relativo é resolvido contra a base da loja, e o que não der
    para absolutizar volta vazio — melhor sem foto que com foto quebrada.
    """
    raw = str(getattr(_product(sku), "image_url", "") or "").strip()
    if not raw or raw.startswith(("http://", "https://")):
        return raw
    try:
        from shopman.shop.services import storefront_links

        base = storefront_links.storefront_base_url()
    except Exception:
        logger.warning("campaign.image_base_failed sku=%s", sku, exc_info=True)
        return ""
    if not base:
        return ""
    return f"{base}/{raw.lstrip('/')}"


def _image_url(template, context: dict) -> str:
    source = getattr(template, "image_source", "product")
    if source == "none":
        return ""
    if source == "custom":
        variants = template.platform_variants or {}
        # Compatibility for the old, undocumented top-level shape plus the
        # platform-scoped shape written by the operator UI.
        legacy = variants.get("image_url") if isinstance(variants, dict) else ""
        if legacy:
            return str(legacy)
        for platform in ("instagram", "facebook", "google_business", "whatsapp"):
            variant = variants.get(platform, {}) if isinstance(variants, dict) else {}
            if isinstance(variant, dict) and variant.get("image_url"):
                return str(variant["image_url"])
        return ""
    product = _product(context.get("sku", ""))
    return str(getattr(product, "image_url", "") or "")


# ── Aprovação e despacho ─────────────────────────────────────────────


def approve(announcement_id: int, user, *, publish_at=None, respect_schedule: bool = True) -> Announcement:
    """Gestor aprova e o announcement sai. Idempotente para quem clica duas vezes.

    Com ``publish_at`` no futuro, o announcement fica APROVADO e agendado: quem
    despacha é ``dispatch_due`` no ciclo de manutenção. Reagendar um announcement que
    ainda não saiu é permitido (só muda a hora); um já despachado, não.

    Sem ``publish_at``, a hora sugerida pela regra na criação (janela preferida)
    é honrada — aprovar às 5h um announcement cuja regra pede 7h agenda para as 7h.
    ``respect_schedule=False`` é o "Publicar agora" do gestor, que vence a
    janela.
    """
    with transaction.atomic():
        try:
            announcement = Announcement.objects.select_for_update().get(pk=announcement_id)
        except Announcement.DoesNotExist as exc:
            raise CampaignError("Anúncio não encontrado.") from exc

        now = timezone.now()
        if publish_at is None and respect_schedule:
            publish_at = announcement.publish_at
        scheduled = publish_at is not None and publish_at > now

        if announcement.status in {
            AnnouncementStatus.PUBLISHED,
            AnnouncementStatus.PUBLISHING,
            AnnouncementStatus.SETTLED,
            AnnouncementStatus.FAILED,
            AnnouncementStatus.CANCELLED,
        }:
            return announcement
        if announcement.status == AnnouncementStatus.APPROVED and not announcement.publish_at:
            # Já despachado (aprovação imediata anterior) — nada a refazer.
            return announcement
        if announcement.status == AnnouncementStatus.EXPIRED or announcement.is_expired(now=now):
            raise CampaignError("Este anúncio expirou. O momento dele já passou.")
        if announcement.status == AnnouncementStatus.REJECTED:
            raise CampaignError("Este anúncio foi recusado. Crie outro em vez de reaproveitar.")
        if announcement.status == AnnouncementStatus.SUPERSEDED:
            raise CampaignError(
                "Este anúncio foi substituído por uma correção da fornada e não pode ser publicado."
            )

        announcement.status = AnnouncementStatus.APPROVED
        announcement.approved_by = user if getattr(user, "pk", None) else None
        announcement.approved_at = now
        announcement.publish_at = publish_at if scheduled else None
        announcement.save(update_fields=["status", "approved_by", "approved_at", "publish_at"])

        if not scheduled:
            dispatch(announcement)
        return announcement


def update_content(
    announcement_id: int,
    *,
    body=None,
    hashtags=None,
    platforms=None,
    image_url=None,
    base_version: int | None = None,
) -> Announcement:
    """Editar o announcement antes de aprovar. Só o que o gestor de fato mexeu.

    Texto gerado por regra é rascunho, não sentença: o gestor ajusta o tom e as
    plataformas no próprio card. Depois de sair, não se reescreve o passado.
    """
    with transaction.atomic():
        try:
            announcement = Announcement.objects.select_for_update().get(pk=announcement_id)
        except Announcement.DoesNotExist as exc:
            raise CampaignError("Anúncio não encontrado.") from exc

        if base_version is not None and announcement.version != base_version:
            raise CampaignVersionConflict(announcement.version)
        if announcement.status not in (AnnouncementStatus.DRAFT, AnnouncementStatus.PENDING_REVIEW):
            raise CampaignError("Este announcement não está mais em revisão.")

        content = dict(announcement.content or {})
        if body is not None:
            variables = content.get("variables")
            content["body"] = render(
                str(body),
                variables if isinstance(variables, dict) else {},
                field="body",
            )
        if hashtags is not None:
            content["hashtags"] = [str(tag).strip() for tag in hashtags if str(tag).strip()]
        if image_url is not None:
            content["image_url"] = str(image_url)

        announcement.content = content
        if platforms is not None:
            announcement.platforms = [str(platform) for platform in platforms]
        announcement.platform_content = (
            _platform_content(
                announcement.template,
                content,
                platforms=announcement.platforms,
            )
            if announcement.template_id
            else {}
        )
        announcement.version += 1
        announcement.save(update_fields=["content", "platform_content", "platforms", "version"])
        return announcement


def reject(announcement_id: int, by=None, *, reason: str = "") -> Announcement:
    """Recusar um anúncio: o gestor viu e disse não.

    ⚠️ Antes isto marcava `expired`, colapsando duas coisas diferentes. Vencimento é o
    relógio ganhando de todo mundo; recusa é decisão de alguém — e só a segunda diz algo
    sobre o modelo de campanha. Uma campanha cujos anúncios são recusados toda semana
    está configurada errado, e essa pergunta era literalmente impossível de responder.

    O motivo é opcional de propósito: exigir justificativa só ensina o gestor a digitar
    "não" para se livrar do campo.
    """
    try:
        announcement = Announcement.objects.get(pk=announcement_id)
    except Announcement.DoesNotExist as exc:
        raise CampaignError("Anúncio não encontrado.") from exc

    # `publishing` entra junto: as Directives já estão na fila, então "recusar" daria
    # ao gestor a impressão de ter parado algo que sai de qualquer jeito. Aprovado COM
    # hora marcada segue recusável de propósito — esse ainda está na mão dele.
    if announcement.status in {
        AnnouncementStatus.PUBLISHED,
        AnnouncementStatus.PUBLISHING,
        AnnouncementStatus.SETTLED,
        AnnouncementStatus.FAILED,
        AnnouncementStatus.CANCELLED,
    }:
        raise CampaignError("Este anúncio já saiu. Não dá para recusar o que foi publicado.")

    announcement.status = AnnouncementStatus.REJECTED
    announcement.rejected_by = by if by is not None and getattr(by, "pk", None) else None
    announcement.rejected_at = timezone.now()
    announcement.rejected_reason = (reason or "").strip()[:200]
    announcement.save(
        update_fields=["status", "rejected_by", "rejected_at", "rejected_reason"]
    )
    return announcement


def dispatch(announcement: Announcement) -> int:
    """Enfileirar uma Directive por plataforma. Retorna quantas foram criadas.

    A releitura travada é deliberada: um caller pode carregar o anúncio antes
    de uma correção de QC supersedê-lo.  Confiar na instância stale faria o
    ``dispatch`` ressuscitar a mensagem já retirada.
    """
    with transaction.atomic():
        # ``of=("self",)``: só o anúncio muda aqui, e ``rule`` é FK anulável; o
        # PostgreSQL recusa ``FOR UPDATE`` no lado anulável do OUTER JOIN.
        current = (
            Announcement.objects.select_for_update(of=("self",))
            .select_related("rule")
            .get(pk=announcement.pk)
        )
        if current.status == AnnouncementStatus.SUPERSEDED:
            announcement.status = current.status
            logger.info("campaign.dispatch_superseded announcement=%s", current.pk)
            return 0
        # MKT-20: o caminho sem selo (automático, agendado) também não sai com link
        # relativo. Recusa antes de marcar PUBLISHING; o agendado espera a causa sumir.
        blockers = _publish_blockers(current.content or {}, current.platform_content)
        if blockers:
            raise CampaignError(blockers[0]["detail"])

        current.status = AnnouncementStatus.PUBLISHING
        current.save(update_fields=["status"])
        announcement.status = current.status

        created = 0
        for platform in current.platforms or []:
            if platform in POSTING_PLATFORMS:
                created += _queue_announcement(current, platform)
            elif platform == "whatsapp":
                created += _queue_notify(current)
            else:
                logger.warning(
                    "campaign.unknown_platform announcement=%s platform=%s",
                    current.pk,
                    platform,
                )

        if not created:
            logger.info("campaign.nothing_dispatched announcement=%s", current.pk)
        return created


def _queue_announcement(announcement: Announcement, platform: str) -> int:
    directive = create_deduped(
        ANNOUNCEMENT_PUBLISH,
        payload={"announcement_id": announcement.pk, "platform": platform},
        dedupe_key=f"announcement:{announcement.pk}:{platform}",
    )
    return 1 if directive else 0


def _queue_notify(announcement: Announcement) -> int:
    """WhatsApp: uma onda por directive. VIP-first vira duas, com atraso.

    A audiência é resolvida de novo no handler, não aqui: entre a criação do
    announcement e a aprovação, favoritos e alertas mudam.

    O plano sai de ``AudienceResult.waves()``: o VIP abre, o geral espera
    ``vip_first_minutes``, e quem tem hora habitual conhecida ganha onda própria
    dentro da janela da regra (F11 + F12). Sem VIP na audiência a divisão por
    privilégio é abandonada lá dentro, para ninguém esperar à toa.

    A resolução aqui serve só para *planejar* as ondas; quem envia resolve de
    novo com ``audience.select_wave(rules, wave_key, sku=sku)``, porque entre a
    aprovação e o disparo favoritos e alertas mudam. Por isso a onda-base sai
    mesmo com audiência vazia agora: quem entrar na fila do "me avise" no
    intervalo ainda é alcançado, e o envio no-op se ela seguir vazia.
    """
    rules = (announcement.rule.audience_rules or {}) if announcement.rule_id else {}
    sku = (announcement.trigger_context or {}).get("sku", "")

    resolved = audience_service.resolve(rules, sku=sku, announcement=announcement)
    if resolved.degraded_sources:
        raise CampaignError(
            "Não foi possível revalidar toda a audiência. O envio permanece bloqueado."
        )
    waves = resolved.waves()
    wave_keys = [wave.key for wave in waves]

    created = 0
    for wave in waves:
        directive = create_deduped(
            ANNOUNCEMENT_NOTIFY,
            payload={
                "announcement_id": announcement.pk,
                "wave": wave.key,
                "wave_keys": wave_keys,
                "sku": sku,
                "waves_expected": len(waves),
            },
            dedupe_key=f"announcement:{announcement.pk}:wa:{wave.key}",
            available_at=(
                timezone.now() + timedelta(minutes=wave.delay_minutes)
                if wave.delay_minutes
                else None
            ),
        )
        created += 1 if directive else 0
    return created



# ── Notificação do gestor ────────────────────────────────────────────


def notify_reviewers(rule: Campaign, announcement: Announcement) -> int:
    """Criar ``UserNotification`` acionável para quem pode aprovar.

    Destinatários: ``rule.notify_users`` quando declarado, senão todo mundo
    com ``shop.approve_marketing_announcements``. Retorna quantas notificações criou.
    """
    from shopman.shop.models import NotificationCategory, NotificationSeverity
    from shopman.shop.services.user_notifications import (
        ANNOUNCEMENT_REVIEW,
        ESCALATION_OPS,
        OWNER_PRODUCT,
        create_condition_alert,
    )

    users = _reviewers(rule)
    if not users:
        logger.warning("campaign.no_reviewers announcement=%s rule=%s", announcement.pk, rule.pk)
        return 0

    total = announcement.audience.get("total", 0)
    message = announcement.body
    if total:
        message = f"{message}\n\nAudiência: {total} cliente(s)."

    created = 0
    for user in users:
        source_ref = f"announcement:{announcement.pk}"
        result = create_condition_alert(
            user=user,
            category=NotificationCategory.CAMPAIGN,
            title=f"Anúncio pronto para revisão: {rule.name}",
            message=message,
            source_condition=ANNOUNCEMENT_REVIEW,
            source_ref=source_ref,
            source_version=announcement.version,
            action_data={
                "announcement_id": announcement.pk,
                "resource_ref": source_ref,
                "base_version": announcement.version,
            },
            severity=NotificationSeverity.ACTION_REQUIRED,
            owner_role=OWNER_PRODUCT,
            escalation_role=ESCALATION_OPS,
            expires_at=announcement.expires_at,
        )
        created += int(result.created)
    return created


def _reviewers(rule: Campaign):
    from django.contrib.auth import get_user_model
    from django.db.models import Q

    User = get_user_model()
    explicit = [int(uid) for uid in (rule.notify_users or []) if str(uid).isdigit()]
    capable = (
        Q(is_superuser=True)
        | Q(user_permissions__codename="approve_marketing_announcements")
        | Q(groups__permissions__codename="approve_marketing_announcements")
    )
    users = User.objects.filter(capable, is_active=True)
    if explicit:
        users = users.filter(pk__in=explicit)
    return list(users.distinct())


def push_user_notification(notification) -> None:
    """Compatibilidade para imports antigos; emissão vive no serviço de alertas."""

    from shopman.shop.services.user_notifications import push_user_notification as push

    push(notification)


# ── Manutenção ───────────────────────────────────────────────────────


def arm_scheduled(*, now=None, horizon_minutes: int = 60) -> int:
    """Armar as ocasiões que vão acontecer no próximo horizonte. Retorna quantas.

    **A vassoura arma; a fila dispara.** Este é o ponto todo da F9: em vez de esperar o
    ciclo de manutenção coincidir com as 17h30 (o que dá até 5 minutos de atraso numa
    relâmpago cuja graça é o minuto), o ciclo cria uma Directive com ``available_at`` no
    instante exato. Quem executa é ``process_directives --watch``, que roda a cada ~2
    segundos.

    Nenhum threshold da ADR-003 muda, e não entra broker: é o mesmo padrão que o atraso
    da onda VIP já usa e que o ``PREORDER_ACTIVATE`` estabeleceu.

    O ``dedupe_key`` é a ocasião. Rodar duas vezes, ou dois workers ao mesmo tempo, não
    arma em dobro — e se a Directive já foi consumida, o unique parcial de
    ``Announcement.occurrence_key`` fecha a segunda porta.
    """
    from shopman.shop.directives import CAMPAIGN_OCCUR, create_deduped
    from shopman.shop.services import campaign_schedule

    now = now or timezone.now()
    horizon = now + timedelta(minutes=max(1, horizon_minutes))

    armed = 0
    campaigns = Campaign.objects.filter(is_active=True, trigger=Trigger.SCHEDULE)
    for rule in campaigns:
        try:
            moment = campaign_schedule.next_occurrence(rule.schedule, now=now)
        except Exception:
            logger.warning("campaign.occurrence_failed rule=%s", rule.pk, exc_info=True)
            continue
        if moment is None or moment > horizon:
            continue

        key = occurrence_key(rule, moment)
        directive = create_deduped(
            CAMPAIGN_OCCUR,
            payload={"campaign_id": rule.pk, "occurrence_key": key, "at": moment.isoformat()},
            dedupe_key=key,
            available_at=moment,
        )
        if directive:
            armed += 1
    return armed


def occurrence_key(rule, moment) -> str:
    """Identidade de UMA ocasião: campanha + instante, ao minuto.

    Ao minuto, e não ao segundo, porque o instante vem de config em ``HH:MM`` — arredondar
    para baixo garante que dois cálculos da mesma janela produzam a mesma chave, que é o
    que faz o dedupe funcionar.
    """
    stamp = timezone.localtime(moment).strftime("%Y%m%dT%H%M")
    return f"campaign:{rule.pk}:{stamp}"


def create_for_occurrence(campaign_id: int, *, key: str, context: dict | None = None):
    """Criar o anúncio de uma ocasião agendada. Devolve ``None`` se já existia.

    ``None`` não é erro: é o dedupe funcionando. Duas tentativas para a mesma ocasião
    acontecem em operação normal (retry da fila, dois workers), e a segunda tem de ser
    silenciosa em vez de mandar a mensagem de novo.
    """
    from django.db import IntegrityError, transaction

    rule = (
        Campaign.objects.filter(pk=campaign_id, is_active=True)
        .select_related("template")
        .first()
    )
    if rule is None:
        logger.info("campaign.occurrence_rule_gone campaign=%s", campaign_id)
        return None

    if Announcement.objects.filter(occurrence_key=key).exists():
        return None

    payload = dict(context or {})
    payload.setdefault("trigger", Trigger.SCHEDULE)
    payload.setdefault("occurrence_key", key)

    try:
        with transaction.atomic():
            return _create_announcement(rule, payload, occurrence_key=key)
    except IntegrityError:
        # O unique parcial ganhou a corrida: outro worker criou a mesma ocasião.
        logger.info("campaign.occurrence_deduped key=%s", key)
        return None


def dispatch_due(*, now=None) -> int:
    """Despachar os announcements agendados cuja hora chegou. Retorna quantos saíram.

    ``publish_at`` volta a NULL no despacho: é a marca de "ainda não saiu", e
    zerá-la impede que um ciclo seguinte despache o mesmo announcement de novo.
    """
    now = now or timezone.now()
    due_ids = list(
        Announcement.objects.filter(
            status=AnnouncementStatus.APPROVED,
            publish_at__isnull=False,
            publish_at__lte=now,
            marketing_outbox_entries__isnull=True,
        )
        .order_by("pk")
        .values_list("pk", flat=True)
    )

    dispatched = 0
    for announcement_id in due_ids:
        try:
            with transaction.atomic():
                announcement = Announcement.objects.select_for_update().get(pk=announcement_id)
                if (
                    announcement.status != AnnouncementStatus.APPROVED
                    or announcement.publish_at is None
                    or announcement.publish_at > now
                ):
                    continue
                announcement.publish_at = None
                announcement.save(update_fields=["publish_at"])
                dispatch(announcement)
                dispatched += 1
        except Exception:
            logger.warning(
                "campaign.scheduled_dispatch_failed announcement=%s",
                announcement_id,
                exc_info=True,
            )
    return dispatched


def expire_stale_announcements(*, now=None) -> int:
    """Caducar announcements com version, receipt e audit por item."""
    from shopman.shop.services.marketing_transitions import expire_due

    return expire_due(now=now)
