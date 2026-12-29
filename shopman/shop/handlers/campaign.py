"""Handlers de campanha — evento operacional → CampaignService.evaluate().

Os receivers aqui são a ponte entre o que acontece na padaria e o engine de
campanha. Três cuidados que valem por todo o módulo:

- **Depois do COMMIT.** A avaliação lê estoque e catálogo; rodar dentro da
  transação da fornada leria estado ainda não visível.
- **Nunca derruba quem disparou.** Marketing não pode quebrar a operação: toda
  falha vira log, jamais exceção de volta para o ``finish`` da fornada.
- **Contexto rico na origem.** O evaluate() recebe coleções, qualidade e
  quantidade já resolvidas, porque só aqui elas estão baratas de obter.
"""

from __future__ import annotations

import logging

from django.db import transaction

from shopman.shop.handlers._resilient import resilient_receiver

logger = logging.getLogger(__name__)


def connect() -> None:
    """Conectar os receivers às fontes de evento."""
    from shopman.craftsman.signals import production_changed

    production_changed.connect(
        on_production_changed,
        dispatch_uid="shopman.shop.handlers.campaign.on_production_changed",
        weak=False,
    )

    try:
        from shopman.offerman.signals import availability_changed, product_created

        availability_changed.connect(
            on_availability_changed,
            dispatch_uid="shopman.shop.handlers.campaign.on_availability_changed",
            weak=False,
        )
        product_created.connect(
            on_product_created,
            dispatch_uid="shopman.shop.handlers.campaign.on_product_created",
            weak=False,
        )
    except ImportError:  # silêncio-deliberado: OfferMan é integração opcional deste app
        pass


# ── Receivers ────────────────────────────────────────────────────────


@resilient_receiver
def on_production_changed(sender, product_ref, date, action, work_order, **kwargs) -> None:
    """Fornada concluída → avalia as regras de ``production_finished``.

    A qualidade é DERIVADA das linhas de OUTPUT (ADR-017 §3 — não existe mais
    ``meta["quality"]``). O contexto leva a partição inteira: ``quality`` é o
    grau dominante (rótulo/log), mas o gate ``quality_min`` usa
    ``output_partition`` + ``planned_qty`` — o dominante esconderia 8 unidades
    mínimas atrás de 32 ótimas. Roda em ``on_commit``, DEPOIS das linhas
    gravadas, então dá para lê-las daqui.
    """
    if action != "finished" or not product_ref:
        return

    from shopman.shop.services import quality as quality_service

    context = {
        "sku": product_ref,
        "trigger": "production_finished",
        "quality": quality_service.derived_quality(work_order),
        "output_partition": quality_service.output_partition(work_order),
        "planned_qty": str(getattr(work_order, "quantity", "") or ""),
        "quantity": str(getattr(work_order, "finished", "") or ""),
        "work_order_ref": getattr(work_order, "ref", ""),
        "finished_at": _iso(getattr(work_order, "finished_at", None)),
        "collections": _collections(product_ref),
    }
    _evaluate_later("production_finished", context)


def on_availability_changed(sender, instance=None, sku=None, listing_ref=None, **kwargs) -> None:
    """Disponibilidade mudou → ``low_stock`` ou ``stock_back``, nunca os dois.

    O trigger sai da quantidade atual: zero não anuncia nada (não há o que
    vender), pouco vira escassez, e voltar do zero vira reposição.
    """
    sku = sku or getattr(instance, "sku", "") or getattr(
        getattr(instance, "product", None), "sku", ""
    )
    if not sku:
        return

    available = _available_qty(sku)
    was_out = bool(kwargs.get("was_out_of_stock"))

    if was_out and available > 0:
        trigger = "stock_back"
    elif 0 < available <= _low_stock_threshold(sku):
        trigger = "low_stock"
    else:
        return

    _evaluate_later(
        trigger,
        {
            "sku": sku,
            "trigger": trigger,
            "available_qty": available,
            "listing_ref": listing_ref or "",
            "collections": _collections(sku),
        },
    )


def on_product_created(sender, instance=None, sku=None, **kwargs) -> None:
    """Produto novo no catálogo → ``product_created``."""
    sku = sku or getattr(instance, "sku", "")
    if not sku:
        return
    _evaluate_later(
        "product_created",
        {"sku": sku, "trigger": "product_created", "collections": _collections(sku)},
    )


# ── Helpers ──────────────────────────────────────────────────────────


def _evaluate_later(trigger: str, context: dict) -> None:
    transaction.on_commit(lambda: _evaluate(trigger, context))


def _evaluate(trigger: str, context: dict) -> None:
    from shopman.shop.services import campaign

    try:
        announcements = campaign.evaluate(trigger, context)
    except Exception:
        logger.warning("campaign.evaluate_failed trigger=%s", trigger, exc_info=True)
        return
    if announcements:
        logger.info(
            "campaign.evaluated trigger=%s sku=%s announcements=%d",
            trigger, context.get("sku", ""), len(announcements),
        )


def _collections(sku: str) -> list[str]:
    try:
        from shopman.shop.projections import catalog_context

        return list(catalog_context.collection_refs_by_sku([sku]).get(sku, []))
    except Exception:
        # A regra por coleção deixa de casar com este produto.
        logger.warning("campaign.collections_failed sku=%s", sku, exc_info=True)
        return []


def _available_qty(sku: str) -> int:
    from decimal import Decimal

    try:
        from shopman.shop.services import availability

        result = availability.check(sku, Decimal("1"))
        return int(result.get("available_qty") or 0)
    except Exception:
        # O produto parece esgotado para a campanha.
        logger.warning("campaign.availability_failed sku=%s", sku, exc_info=True)
        return 0


def _low_stock_threshold(sku: str) -> int:
    """O limiar de "acabando" do SKU: a régua única da loja e do balcão (#3376)."""
    from shopman.shop.services.running_low import day_thresholds

    return day_thresholds([sku]).get(sku, 0)


def _iso(value) -> str:
    return value.isoformat() if value is not None else ""


# ── Directive handlers ───────────────────────────────────────────────


def _stage_durable_delivery(*, message, topic: str) -> bool:
    """Route v2 outbox payloads through fan-out/ledger, preserving legacy input."""

    payload = message.payload if isinstance(message.payload, dict) else {}
    if not payload.get("outbox_ref"):
        return False
    from shopman.orderman.exceptions import (
        DirectiveTerminalError,
        DirectiveTransientError,
    )

    from shopman.shop.services.marketing_contracts import MarketingContractError
    from shopman.shop.services.marketing_delivery_runtime import stage_outbox_directive

    try:
        report = stage_outbox_directive(payload=payload, topic=topic)
    except MarketingContractError as exc:
        error_class = DirectiveTransientError if exc.retryable else DirectiveTerminalError
        raise error_class(exc.code) from None
    logger.info(
        "marketing.delivery_staged outbox=%s platform=%s targets=%d queued=%d replayed=%s",
        report.outbox_ref,
        report.platform,
        report.targets,
        report.queued,
        str(report.replayed).lower(),
    )
    return True


class AnnouncementHandler:
    """Publica o announcement numa plataforma externa. Topic: announcement.publish

    Enquanto não houver adapter de posting configurado (F5/F6 das specs), o
    handler registra o conteúdo como **pendente de publicação manual** em vez
    de falhar: o gestor copia o texto pronto para o app nativo. Falhar aqui
    encheria a fila de retries por uma credencial que ainda não existe.
    """

    topic = "announcement.publish"

    def handle(self, *, message, ctx: dict) -> None:
        if _stage_durable_delivery(message=message, topic=self.topic):
            return
        from shopman.shop.models import Announcement, AnnouncementStatus

        payload = message.payload or {}
        platform = payload.get("platform", "")
        announcement = Announcement.objects.filter(pk=payload.get("announcement_id")).first()
        if announcement is None:
            logger.warning("campaign.announcement_missing directive=%s", message.pk)
            return
        if announcement.status == AnnouncementStatus.SUPERSEDED:
            logger.info(
                "campaign.announcement_superseded directive=%s announcement=%s",
                message.pk,
                announcement.pk,
            )
            return

        adapter = _posting_adapter(platform)
        if adapter is None:
            _record_result(
                announcement, platform,
                {"status": "pending_manual", "reason": "sem adapter de posting configurado"},
            )
            _settle(announcement)
            return

        from shopman.shop.services.marketing_security import (
            MarketingAuthorizationError,
            require_external_effects_enabled,
        )

        try:
            require_external_effects_enabled()
        except MarketingAuthorizationError:
            _record_result(
                announcement,
                platform,
                {"status": "cancelled", "reason": "marketing_frozen"},
            )
            _settle(announcement)
            return
        from shopman.shop.services import marketing_url_policy
        from shopman.shop.services.marketing_contracts import MarketingContractError

        content = announcement.content if isinstance(announcement.content, dict) else {}
        try:
            marketing_url_policy.validate_customer_link(content.get("link"))
            marketing_url_policy.validate_media_url(content.get("image_url"))
        except MarketingContractError as exc:
            _record_result(
                announcement,
                platform,
                {"status": "failed", "reason": exc.code},
            )
            _settle(announcement)
            return
        try:
            result = adapter.publish(announcement, platform=platform)
        except Exception as exc:
            _record_result(announcement, platform, {"status": "failed", "error": str(exc)})
            _settle(announcement)
            raise  # retry/backoff do worker cuida do resto

        _record_result(announcement, platform, {"status": "published", **(result or {})})
        _settle(announcement)


class CampaignOccurrenceHandler:
    """A ocasião agendada chegou: cria o anúncio. Topic: campaign.occur

    Este handler é a metade "dispara" do par armar/disparar. Ele roda dentro do
    ``process_directives --watch`` (~2s de cadência), e a Directive foi armada com
    ``available_at`` no instante exato — é isso que faz uma relâmpago das 17h30 sair às
    17h30, em vez de esperar o próximo ciclo de manutenção.

    Ocasião repetida é silenciosa, não erro: retry da fila e dois workers concorrendo são
    operação normal, e a segunda tentativa não pode mandar a mensagem de novo.
    """

    topic = "campaign.occur"

    def on_terminal_failure(self, *, message) -> None:
        """Esgotou as tentativas: o Marketing fica sabendo que o anúncio não saiu (#5901)."""
        from shopman.shop.services import campaign_alerts

        payload = message.payload or {}
        campaign_alerts.occurrence_failed(
            payload.get("campaign_id"), at=str(payload.get("at") or ""), error=str(message.last_error or ""),
            refusal=getattr(message, "house_refusal", ""),
        )

    def handle(self, *, message, ctx: dict) -> None:
        from shopman.shop.services import campaign as campaign_service
        from shopman.shop.services.marketing_contracts import MarketingContractError

        payload = message.payload or {}
        campaign_id = payload.get("campaign_id")
        key = str(payload.get("occurrence_key") or "")
        if not campaign_id or not key:
            logger.warning("campaign.occurrence_payload_invalid directive=%s", message.pk)
            return

        try:
            announcement = campaign_service.create_for_occurrence(campaign_id, key=key)
        except (campaign_service.CampaignError, MarketingContractError) as exc:
            # A recusa que a casa escreveu é a frase que o aviso mostra. A fila entrega este mesmo ``message`` ao
            # ``on_terminal_failure``. Fonte fora do ar (``retryable``) não é recusa: fica como erro técnico.
            if not getattr(exc, "retryable", False):
                message.house_refusal = str(exc)
            raise
        if announcement is None:
            logger.info("campaign.occurrence_skipped key=%s", key)
            return
        logger.info(
            "campaign.occurrence_created announcement=%s key=%s", announcement.pk, key
        )


class AnnouncementNotifyHandler:
    """Dispara a audiência direta (WhatsApp). Topic: announcement.notify

    A audiência é resolvida AQUI, não na criação do announcement: entre a fornada e a
    aprovação do gestor, favoritos e alertas mudam. Cada onda (vip/general)
    chega numa directive própria.
    """

    topic = "announcement.notify"

    def handle(self, *, message, ctx: dict) -> None:
        if _stage_durable_delivery(message=message, topic=self.topic):
            return
        from shopman.shop.models import Announcement, AnnouncementStatus
        from shopman.shop.services import audience as audience_service

        payload = message.payload or {}
        wave = payload.get("wave", "all")
        announcement = Announcement.objects.filter(pk=payload.get("announcement_id")).first()
        if announcement is None:
            logger.warning("campaign.notify_announcement_missing directive=%s", message.pk)
            return
        if announcement.status == AnnouncementStatus.SUPERSEDED:
            logger.info(
                "campaign.notify_announcement_superseded directive=%s announcement=%s",
                message.pk,
                announcement.pk,
            )
            return

        context = announcement.trigger_context or {}
        sku = context.get("sku", "")
        # O público ESCOLHIDO no disparo manual vence o da campanha: ele viaja no
        # contexto do anúncio justamente porque este handler re-resolve na hora de
        # enviar. Sem esta linha, um disparo manual com público escolhido prometeria
        # N pessoas na tela e enviaria para as da campanha salva (muitas vezes zero).
        chosen = context.get("audience_rules")
        if isinstance(chosen, dict) and chosen:
            rules = chosen
        else:
            rules = (announcement.rule.audience_rules or {}) if announcement.rule_id else {}
        recipients = audience_service.select_wave(
            rules,
            wave,
            sku=sku,
            available_wave_keys=payload.get("wave_keys"),
            announcement=announcement,
        )
        only_refs = payload.get("only_customer_refs")
        if isinstance(only_refs, list):
            # Reenvio de quem estava OCUPADO (outra mensagem com flow assentando): a
            # onda já saiu para os demais, então só estes voltam a ser tentados.
            wanted = {str(ref) for ref in only_refs}
            recipients = tuple(r for r in recipients if (r.customer_ref or "") in wanted)

        busy_refs: list[str] = []
        sent, failed = _send_to(recipients, announcement=announcement, busy_refs=busy_refs)
        if busy_refs:
            _requeue_busy_recipients(message, payload, announcement=announcement, wave=wave, refs=busy_refs)
        _record_wave(announcement, wave, sent=sent, failed=failed,
                     expected=int(payload.get("waves_expected") or 1))
        _settle(announcement)
        logger.info(
            "campaign.notified announcement=%s wave=%s sent=%d failed=%d", announcement.pk, wave, sent, failed
        )


def _whatsapp_backend() -> str | None:
    """Resolve only the ADR-009 ManyChat lane (plus an inert local console).

    ⚠️ Este handler chamava ``notify()`` **sem nomear backend**, e o default é
    ``"console"`` — registrado só em DEBUG. Em staging e produção isso significava
    ``Backend not found: default`` para CADA destinatário: a onda registrava
    ``sent=0, failed=N`` e ninguém recebia nada. O caminho de pedido
    (``services/notification.py``) já resolvia backend por config e checava
    ``is_available()``; a campanha ignorava tudo isso e reimplementava mal a mesma
    pergunta.

    ⚠️ **`sms` NÃO entra na lista, e isso é consentimento, não preferência.** A
    audiência exige consentimento do canal ``whatsapp``
    (``audience.DELIVERY_CONSENT_CHANNEL``); entregar por SMS seria alcançar a pessoa
    num canal que ela não autorizou. Minha primeira versão desta função incluía `sms`
    como fallback e, sem token de ManyChat, ela escolhia SMS — uma campanha inteira
    sairia pelo canal errado. Qualquer revisão de fornecedor exige nova decisão da
    ADR-009; não nasce como fallback oportunista neste resolver.

    Meta Cloud API direto deixou de ser fallback de Marketing. Console existe apenas
    em development/test para tornar fluxos locais observáveis e nunca conta como
    readiness de produção.
    """
    from django.conf import settings

    from shopman.shop.notifications import get_backend

    names = ["manychat"]
    if getattr(settings, "SHOPMAN_ENVIRONMENT", "development") in {
        "development",
        "test",
    }:
        names.append("console")
    for name in names:
        adapter = get_backend(name)
        if adapter is None:
            continue
        probe = getattr(adapter, "is_available", None)
        if probe is not None and not probe():
            continue
        return name
    return None


def _requeue_busy_recipients(message, payload: dict, *, announcement, wave: str, refs: list[str]) -> None:
    """Reagendar, depois da janela de assentamento, só quem estava ocupado.

    A directive legada não tem recibo por destinatário: repetir a onda inteira mandaria
    de novo para quem já recebeu. A nova directive carrega os refs (identificador
    interno, nunca telefone) e o handler filtra a onda por eles.
    """
    from datetime import timedelta

    from django.utils import timezone

    from shopman.shop.directives import ANNOUNCEMENT_NOTIFY, create_deduped
    from shopman.shop.services import manychat_marketing_safety

    settle = manychat_marketing_safety.flow_settle_seconds()
    create_deduped(
        ANNOUNCEMENT_NOTIFY,
        payload={**payload, "only_customer_refs": sorted(set(refs))},
        dedupe_key=f"announcement:{announcement.pk}:wa:{wave}:busy:{getattr(message, 'pk', '')}",
        available_at=timezone.now() + timedelta(seconds=settle),
    )
    logger.info(
        "campaign.busy_recipients_requeued announcement=%s wave=%s count=%d retry_after=%d",
        announcement.pk, wave, len(set(refs)), settle,
    )


def _send_to(recipients, *, announcement, busy_refs: list[str] | None = None) -> tuple[int, int]:
    """Enviar a onda; devolve ``(enviados, falhas)``.

    ``busy_refs``, quando informado, recebe o ``customer_ref`` de quem o ManyChat
    recusou por OCUPADO (nada foi escrito) — esses não contam como falha, porque quem
    chama os reagenda. Ocupado sem ref (assinatura anônima) não tem como ser
    reencontrado e conta como falha.
    """
    from shopman.shop.notifications import notify
    from shopman.shop.services import campaign_identity, manychat_marketing_safety

    # Materializa UMA vez: `recipients` pode ser gerador, e contá-lo duas vezes
    # devolveria zero na segunda.
    targets = tuple(recipients)

    backend = _whatsapp_backend()
    if backend is None:
        # Nenhum transporte pronto: contar como falha é honesto (ninguém recebeu) e o
        # painel mostra "0 enviados, N falharam" em vez de fingir entrega.
        logger.warning(
            "campaign.no_whatsapp_backend announcement=%s recipients=%d",
            announcement.pk, len(targets),
        )
        return 0, len(targets)

    if backend == "manychat":
        safety = manychat_marketing_safety.safety_state()
        if safety.state == manychat_marketing_safety.STATE_CANARY:
            # Ensaio do WhatsApp: quem está fora da lista não é tentado (o adapter
            # recusaria) e não conta como falha — não é defeito do envio, é o ensaio.
            kept = tuple(
                r for r in targets
                if not manychat_marketing_safety.recipient_refusal(
                    getattr(r, "customer_ref", "") or "", state=safety,
                )
            )
            if len(kept) != len(targets):
                logger.info(
                    "campaign.canary_excluded announcement=%s excluded=%d",
                    announcement.pk, len(targets) - len(kept),
                )
            targets = kept

    body = announcement.body
    content = announcement.content or {}
    link = content.get("link", "")

    # Campos DISCRETOS, e não só o corpo renderizado. Um template aprovado da Meta
    # preenche `{{1}}..{{n}}` com pedaços — produto, preço, hora —, e um template cujo
    # corpo é uma variável só é recusado por genérico. Enquanto não há template, o
    # `body` continua sendo usado (texto livre dentro da janela de 24h); com template, o
    # flow do ManyChat mapeia estes campos.
    # `resolve_content` já guardou as variáveis resolvidas em `content["variables"]`
    # (produto, preco, loja, horario, sku…). Lê-las de lá em vez de reinventar chaves:
    # uma pergunta, um dono.
    variables = content.get("variables") or {}
    shared = {
        "body": body,
        "action_url": link,
        "cta": "Garanta o seu:",
        **{k: str(v) for k, v in variables.items() if isinstance(v, (str, int, float))},
    }

    # O destino do clique, em caminho relativo: é ele que vai dentro do token de cada
    # destinatário. Vem do MESMO `link` que o anúncio já resolveu, para não haver duas
    # opiniões sobre onde a mensagem leva.
    destination = _relative_destination(link)

    sent = failed = 0
    from shopman.shop.services.marketing_security import (
        MarketingAuthorizationError,
        require_external_effects_enabled,
    )

    for index, recipient in enumerate(targets):
        try:
            require_external_effects_enabled()
        except MarketingAuthorizationError:
            # Legacy directives have no per-target receipt.  Stop at the first
            # reversible target and do not raise/retry the already-sent prefix.
            failed += len(targets) - index
            break
        try:
            # ⚠️ Link PESSOAL por destinatário. O link comum fazia a pessoa chegar anônima
            # e o checkout pedir login — num canal onde escolhemos o número justamente
            # porque sabemos de quem é. Sem UUID (assinante anônimo de alerta), cai no
            # link comum, que é a resposta certa: não há identidade a pôr nele.
            personal = campaign_identity.personal_link(
                customer_uuid=getattr(recipient, "customer_uuid", "") or "",
                destination=destination,
                announcement=announcement,
            )
            result = notify(
                event="announcement_published",
                recipient=recipient.phone,
                # `nome` é por destinatário; o resto é do anúncio. `getattr` porque o
                # handler não deve exigir a forma exata do destinatário — quem chama
                # pode passar qualquer objeto com `phone`.
                # `customer_name` e não `nome`: é o mesmo nome que o alerta de estoque
                # usa, e é o que o gestor cria no ManyChat. Um template genérico atende
                # os dois caminhos só se os dois falarem igual.
                context={
                    **shared,
                    # Não vira campo no ManyChat (denylist do adapter): é o que a última
                    # porta antes do provedor confere contra a lista do ensaio.
                    "customer_ref": getattr(recipient, "customer_ref", "") or "",
                    "action_url": personal or link,
                    # O link COMUM viaja junto para o ManyChat ter o que PERSISTIR no
                    # perfil sem levar o token de sessão do cliente para dentro do SaaS.
                    # Ver `_safe_field_value` no adapter — os canais que interpolam na
                    # hora (SMS, e-mail) seguem usando o `action_url` pessoal.
                    "action_url_public": link,
                    "customer_name": getattr(recipient, "first_name", "") or "",
                },
                backend=backend,
            )
            ref = getattr(recipient, "customer_ref", "") or ""
            if (
                busy_refs is not None
                and ref
                and not getattr(result, "success", False)
                and manychat_marketing_safety.is_flow_deferral(getattr(result, "error", None))
            ):
                busy_refs.append(ref)
                continue
            sent += 1 if getattr(result, "success", False) else 0
            failed += 0 if getattr(result, "success", False) else 1
        except Exception:
            failed += 1
            logger.warning("campaign.send_failed announcement=%s", announcement.pk, exc_info=True)
    return sent, failed


def _relative_destination(link: str) -> str:
    """O caminho relativo de um link da loja ("https://loja/oferta/x" → "/oferta/x").

    O token guarda CAMINHO, não URL: o destino é resolvido pelo backend no resgate
    (`_access_link_redirect`), e aceitar URL absoluta ali seria abrir redirect.

    Link de outro host (ou vazio) devolve a sacola: é o destino honesto de uma mensagem que
    convida a comprar, e nunca um caminho que não controlamos.
    """
    from shopman.shop.services import marketing_url_policy, storefront_links

    if not link:
        return storefront_links.path_cart()
    return (
        marketing_url_policy.canonical_customer_path(link)
        or storefront_links.path_cart()
    )


def _posting_adapter(platform: str):
    """Adapter de posting da plataforma, ou ``None`` enquanto não houver."""
    try:
        from shopman.shop.adapters import get_adapter

        return get_adapter("posting", method=platform)
    except Exception:
        # A campanha não publica nesta plataforma.
        logger.warning("campaign.no_posting_adapter platform=%s", platform, exc_info=True)
        return None


def _record_result(announcement, platform: str, result: dict, *, merge: bool = False) -> None:
    results = dict(announcement.platform_results or {})
    if merge and isinstance(results.get(platform), dict):
        results[platform] = {**results[platform], **result}
    else:
        results[platform] = result
    announcement.platform_results = results
    announcement.save(update_fields=["platform_results"])


def _platform_settled(platform: str, entry) -> bool:
    """Esta plataforma já respondeu por inteiro?

    O WhatsApp é o único que responde em partes: com VIP-first, dar o announcement por
    publicado na primeira onda marcaria como concluído um disparo que ainda tem
    a metade geral por sair.
    """
    if not isinstance(entry, dict):
        return False
    if platform == "whatsapp":
        expected = int(entry.get("waves_expected") or 1)
        return len(entry.get("waves") or []) >= expected
    return bool(entry.get("status"))


def _record_wave(announcement, wave: str, *, sent: int, failed: int, expected: int) -> None:
    """Acumular o resultado de uma onda de WhatsApp no mesmo registro.

    Ondas são disparos independentes (o geral sai 15 min depois do VIP), então
    os totais somam e as ondas concluídas ficam listadas: é o que permite ao
    ``_settle`` saber que o WhatsApp ainda tem gente para receber.
    """
    entry = dict((announcement.platform_results or {}).get("whatsapp") or {})
    waves = list(entry.get("waves") or [])
    if wave not in waves:
        waves.append(wave)

    total_sent = int(entry.get("sent") or 0) + sent
    total_failed = int(entry.get("failed") or 0) + failed

    # ⚠️ O status dizia sempre "sent", inclusive com `sent=0, failed=3` — o painel
    # mostrava "enviado" para uma onda que não entregou a ninguém. Status é a primeira
    # coisa que o gestor lê; ele não pode contradizer os números logo ao lado.
    if total_sent and total_failed:
        status = "partial"
    elif total_sent:
        status = "sent"
    elif total_failed:
        status = "failed"
    else:
        status = "sent"  # onda vazia: ninguém a alcançar não é falha

    _record_result(announcement, "whatsapp", {
        "status": status,
        "waves": waves,
        "waves_expected": expected,
        "sent": total_sent,
        "failed": total_failed,
    })


def _settle(announcement) -> None:
    """Fechar o announcement quando toda plataforma já respondeu.

    ``pending_manual`` conta como resposta: o sistema fez a parte dele e
    entregou o conteúdo pronto. Qualquer falha marca o announcement inteiro como
    falho, para o gestor ver que algo não saiu.
    """
    from django.utils import timezone

    from shopman.shop.models import AnnouncementStatus

    current_status = (
        announcement.__class__.objects.filter(pk=announcement.pk)
        .values_list("status", flat=True)
        .first()
    )
    if current_status == AnnouncementStatus.SUPERSEDED:
        announcement.status = current_status
        return

    results = announcement.platform_results or {}
    if not all(_platform_settled(name, results.get(name)) for name in announcement.platforms or []):
        return

    statuses = {entry.get("status") for entry in results.values() if isinstance(entry, dict)}
    announcement.status = AnnouncementStatus.FAILED if "failed" in statuses else AnnouncementStatus.PUBLISHED
    announcement.published_at = announcement.published_at or timezone.now()
    announcement.save(update_fields=["status", "published_at"])
