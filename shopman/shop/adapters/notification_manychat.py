"""
ManyChat notification adapter — WhatsApp via ManyChat API.

WhatsApp is ALWAYS via ManyChat, never Meta Cloud API directly.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import timedelta
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.conf import settings

from shopman.shop import notification_copy

logger = logging.getLogger(__name__)

MESSAGE_TEMPLATES: dict[str, str] = {
    "purchase_request": (
        "Olá, {supplier_greeting}! Aqui é da {shop_name}. "
        "Precisamos repor {material_name}: {purchase_qty_display}. "
        "Pode confirmar disponibilidade, prazo e valor final? "
        "(pedido {purchase_ref})"
    ),
    "purchase_receipt_rejected": (
        "Devolução {receipt_ref} registrada para {supplier_name}. "
        "Motivo: {reason}"
    ),
    # Campanha: o corpo ja vem pronto do AnnouncementTemplate (com as variaveis
    # resolvidas), entao o template daqui e so o envelope.
    "announcement_published": "{body}\n\n{cta} {action_url}",
    # Avisos ao cliente: fonte única em `shopman/shop/notification_copy.py`.
    **{event: copy["body"] for event, copy in notification_copy.CUSTOMER_COPY.items()},
}


def _get_config() -> dict:
    """Read ManyChat configuration from settings."""
    return getattr(settings, "SHOPMAN_MANYCHAT", {})


def _resolve_subscriber(recipient: str, config: dict) -> int | None:
    """Resolve recipient to ManyChat subscriber ID."""
    if recipient.isdigit():
        return int(recipient)

    resolver_path = config.get("resolver")
    if resolver_path:
        from ._dotted import import_dotted_attr

        resolver = import_dotted_attr(resolver_path)
        return resolver(recipient)

    return None


def _api_call(endpoint: str, payload: dict, config: dict) -> dict:
    """Make authenticated request to ManyChat API."""
    base_url = config.get("base_url", "https://api.manychat.com/fb")
    api_token = config["api_token"]
    timeout = config.get("timeout", 15)

    url = f"{base_url}{endpoint}"
    data = json.dumps(payload).encode("utf-8")
    request = Request(
        url,
        data=data,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_token}",
        },
        method="POST",
    )

    from shopman.shop.services.observability import observe_provider_response

    try:
        with urlopen(request, timeout=timeout) as response:
            # O provedor aceitou a nossa credencial: a série de recusa na saída fecha.
            observe_provider_response("manychat", 200)
            resp_data = json.loads(response.read().decode("utf-8"))
            if resp_data.get("status") == "success":
                # Subscriber identity is not a delivery receipt.
                return {"success": True}
            return {
                "success": False,
                "error": "provider_rejected",
                "provider_code": _provider_error_code(resp_data),
            }
    except HTTPError as exc:
        # 401/403 em série é a nossa credencial recusada (#3960); o resto é do destinatário.
        observe_provider_response("manychat", exc.code)
        # Explicit request rejection: no acceptance to reconcile. 408/5xx and
        # transport failures remain uncertain, so the chain must stop there.
        if exc.code in {400, 401, 403, 404, 405, 413, 415, 422, 429}:
            try:
                provider_payload = json.loads(exc.read(4096).decode("utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                provider_payload = {}
            return {
                "success": False,
                "error": "provider_rejected",
                "provider_code": _provider_error_code(provider_payload),
                "provider_http_status": exc.code,
            }
        logger.warning(
            "manychat acceptance unconfirmed endpoint=%s transport=http status=%s",
            endpoint,
            exc.code,
        )
        return {"success": False, "error": "acceptance_unconfirmed", "outcome_unknown": True}
    except URLError as exc:
        logger.warning(
            "manychat acceptance unconfirmed endpoint=%s transport=urlerror reason_type=%s",
            endpoint,
            type(exc.reason).__name__,
        )
        return {"success": False, "error": "acceptance_unconfirmed", "outcome_unknown": True}
    except Exception as exc:
        logger.warning(
            "manychat acceptance unconfirmed endpoint=%s transport=unexpected exception_type=%s",
            endpoint,
            type(exc).__name__,
        )
        return {"success": False, "error": "acceptance_unconfirmed", "outcome_unknown": True}


def _provider_error_code(payload) -> str:
    """Keep a bounded provider code without logging bodies or customer data."""
    if not isinstance(payload, dict):
        return "unspecified"
    candidates = [payload.get("code"), payload.get("error_code")]
    details = payload.get("details")
    if isinstance(details, dict):
        candidates.extend([details.get("code"), details.get("error_code")])
    for candidate in candidates:
        if isinstance(candidate, (str, int)) and str(candidate).strip():
            return str(candidate).strip()[:64]
    return "unspecified"


def _build_message(template: str, context: dict) -> str:
    """Build message from template + context.

    Resolution order:
    1. NotificationTemplate DB record (event=template, is_active=True) → body field
    2. MESSAGE_TEMPLATES hardcoded fallback
    3. Generic fallback with order_ref

    As chaves auxiliares (``customer_name_greeting``, ``order_ref_short``, …) são
    derivadas por ``_notification_templates.derive_context``, dentro do
    ``render_message`` — ponto único para WhatsApp, SMS e e-mail.
    """
    from shopman.shop.adapters._notification_templates import render_message

    return render_message(template, context, MESSAGE_TEMPLATES)


# Login começado no site: no computador o botão libera a aba de lá; no celular ela já
# entrou com a mensagem, e o botão só devolve ao navegador de origem (DEV-2026-112).
PHONE_SITE_TEMPLATE = "access_link_site_phone"
SITE_TEMPLATES = frozenset({"access_link_site", PHONE_SITE_TEMPLATE})


def _message_buttons(template: str, context: dict) -> list[dict[str, str]]:
    """Build native WhatsApp URL buttons for access messages.

    Access URLs are credentials. Keeping them behind named actions makes the
    next step legible and prevents the recovery link from dominating the copy.
    Other notifications keep their existing plain text contract.
    """
    from shopman.shop.notification_copy import ACCESS_BUTTON_COPY

    if template not in {"access_link", *SITE_TEMPLATES}:
        return []

    if template == PHONE_SITE_TEMPLATE:
        # Login começado no celular: a aba de origem já entrou, e a resposta não tem botão
        # de volta (no iPhone ele abria o navegador do WhatsApp por cima, DEV-2026-123).
        # Fica só a defesa: "Não fui eu".
        revoke_url = str(context.get("revoke_url") or "").strip()
        return [{"type": "url", "caption": ACCESS_BUTTON_COPY["not_me"], "url": revoke_url}] if revoke_url else []

    if template in SITE_TEMPLATES:
        # Login começado no computador: o botão principal LIBERA a aba de lá e diz qual
        # é ("Liberar o Chrome no Windows"). Sem o link de liberar não há o que mandar:
        # o link de entrada abriria a loja no celular, que não é o que a pessoa pediu.
        release_url = str(context.get("release_url") or "").strip()
        if not release_url:
            return []
        caption = str(context.get("release_caption") or "").strip() or ACCESS_BUTTON_COPY["release_fallback"]
        buttons = [{"type": "url", "caption": caption, "url": release_url}]
        revoke_url = str(context.get("revoke_url") or "").strip()
        if revoke_url:
            buttons.append({"type": "url", "caption": ACCESS_BUTTON_COPY["revoke"], "url": revoke_url})
        return buttons

    access_url = str(context.get("access_url") or "").strip()
    if not access_url:
        return []

    primary_caption = str(context.get("access_caption") or "").strip() or (
        ACCESS_BUTTON_COPY["continue_order"]
        if context.get("has_cart_context")
        else ACCESS_BUTTON_COPY["enter_store"]
    )
    return [{"type": "url", "caption": primary_caption, "url": access_url}]


def _message_contents(
    template: str,
    message: str,
    buttons: list[dict[str, str]],
) -> list[dict]:
    """Build WhatsApp messages within the one URL button per bubble contract.

    The site initiated login needs a primary access action and a defensive revoke
    action. ManyChat allows one URL button in a WhatsApp text bubble, so the
    security action goes first and the primary action remains the final, visually
    dominant bubble. Both are still sent atomically in one SendContent call.
    """
    if template == PHONE_SITE_TEMPLATE and len(buttons) == 1:
        # Versão B do dono (01/12): a confirmação primeiro e sozinha, sem botão; a saída de
        # fraude numa mensagem menor logo abaixo, com o único botão.
        from shopman.shop.notification_copy import ACCESS_BUTTON_COPY

        return [
            {"type": "text", "text": message},
            {"type": "text", "text": ACCESS_BUTTON_COPY["not_me_lead"], "buttons": buttons},
        ]

    if template in SITE_TEMPLATES and len(buttons) == 2:
        from shopman.shop.notification_copy import ACCESS_BUTTON_COPY

        primary, revoke = buttons
        return [
            {
                "type": "text",
                "text": ACCESS_BUTTON_COPY["revoke_lead"],
                "buttons": [revoke],
            },
            {
                "type": "text",
                "text": message,
                "buttons": [primary],
            },
        ]

    message_content: dict = {"type": "text", "text": message}
    if buttons:
        message_content["buttons"] = buttons
    return [message_content]


def _plain_text_button_fallback(message: str, buttons: list[dict[str, str]]) -> str:
    """Restore the URLs only when the provider rejects native buttons."""
    lines = [message.rstrip()]
    for button in buttons:
        url = button["url"]
        if url not in message:
            lines.append(f'{button["caption"]}: {url}')
    return "\n".join(lines)


def _load_db_flow_ns(event: str) -> str | None:
    """Return the ManyChat flow namespace configured in the Admin (NotificationTemplate), or None."""
    try:
        from shopman.shop.models import NotificationTemplate

        obj = NotificationTemplate.objects.filter(event=event, is_active=True).first()
        if obj and (obj.whatsapp_flow_ns or "").strip():
            return obj.whatsapp_flow_ns.strip()
    except Exception:
        logger.warning("manychat template flow lookup failed")

    return None


def sends_as_flow(template: str) -> bool:
    """Este evento tem FLOW (template aprovado), e pode sair por ele?

    O texto do flow mora no ManyChat e é fixo: nada que o código acrescente ao
    corpo (o link da nota, por exemplo) chega ao cliente por ele. Quem quer
    pegar carona numa mensagem pergunta isto antes. Com a conversa aberta ele sai por
    texto (``route``), mas isso só se sabe na hora do envio.
    """
    return bool(_load_db_flow_ns(template) or _get_config().get("flow_map", {}).get(template))


#: Quanto tempo depois da última fala do cliente o texto livre ainda chega. A Meta fecha
#: em 24 h; a folga cobre o tempo entre a decisão e a entrega.
_OPEN_CHAT = timedelta(hours=23, minutes=50)

#: O modelo faz o que o texto livre não faz: seguem pelo flow mesmo com a conversa aberta.
_FLOW_DOES_MORE = frozenset({
    "order_ready_pickup",  # botão "Como chegar", direto no mapa
    "phone_confirmation_requested",  # botão de resposta "Sim, é meu"
    "payment_requested_card_repayment",  # diz que o cartão falhou e nada foi cobrado
    "concierge_answer_ready",  # só existe fora da janela
    "announcement_published",  # campanha: sai exatamente o que foi aprovado
})


def _conversation_open(subscriber_id) -> bool:
    """A pessoa escreveu há menos de um dia? Sem registro ou sem leitura, não."""
    from django.utils import timezone
    from django.utils.dateparse import parse_datetime

    if not subscriber_id:
        return False
    try:
        from shopman.shop.models import ConversationBinding, ConversationMessage

        binding = ConversationBinding.objects.filter(
            provider="manychat", transport_channel="whatsapp", subject=str(subscriber_id),
            status=ConversationBinding.Status.ACTIVE, last_inbound_at__isnull=False,
        ).order_by("-last_inbound_at").first()
        if binding is None:
            return False
        wrote_at = binding.last_inbound_at
        # A mensagem que a varredura buscou depois chega com a hora da busca; vale a da escrita.
        envelope = ConversationMessage.objects.filter(
            binding=binding, kind=ConversationMessage.Kind.INBOUND,
        ).order_by("-pk").values_list("envelope", flat=True).first()
        written = parse_datetime(str((envelope or {}).get("occurred_at") or ""))
        if written is not None and timezone.is_aware(written):
            wrote_at = min(wrote_at, written)
        return timezone.now() - wrote_at < _OPEN_CHAT
    except Exception:
        logger.warning("manychat.conversation_window_unreadable", exc_info=True)
        return False


def route(template: str, ctx: dict, subscriber_id, mc_config: dict) -> tuple[str, str | None, dict, bool]:
    """Por onde o aviso sai: ``(template do flow, flow_ns, contexto, conversa aberta)``.

    Com a conversa aberta vai o texto livre, que leva tudo (``flow_ns`` vazio). O flow
    aprovado, de texto fixo, é para fora da janela e para os de ``_FLOW_DOES_MORE``.
    """
    # O flow do Admin (NotificationTemplate.whatsapp_flow_ns) tem precedência;
    # o flow_map do settings é o fallback de bootstrap.
    flow_ns = _load_db_flow_ns(template) or mc_config.get("flow_map", {}).get(template)
    # O próprio evento, ou a variante: o botão de rastreio quando o `order_dispatched` tem
    # corrida com link, a data quando o `order_accepted` é de encomenda.
    flow_template = template
    if template == "order_dispatched":
        flow_template, flow_ns, ctx = _courier_tracking_variant(template, flow_ns, ctx, mc_config)
    elif template == "order_accepted":
        flow_template, flow_ns = _preorder_accepted_variant(template, flow_ns, ctx, mc_config)
    elif template == "payment_requested":
        flow_template, flow_ns = _card_repayment_variant(template, flow_ns, ctx, mc_config)
    open_chat = flow_template not in _FLOW_DOES_MORE and _conversation_open(subscriber_id)
    return flow_template, None if open_chat else flow_ns, ctx, open_chat


def _flow_lacks_name(template: str, ctx: dict) -> bool:
    """Aviso de pedido cujo template cumprimenta pelo nome, sem nome no despacho."""
    copy = notification_copy.CUSTOMER_COPY.get(template)
    if copy is None or "{order_ref_short}" not in copy["body"]:
        return False
    if "{customer_name_greeting}" not in copy["body"]:
        return False
    return not str(ctx.get("customer_name") or "").strip()


def send(recipient: str, template: str, context: dict | None = None, **config) -> bool | dict:
    """
    Send a notification via ManyChat (WhatsApp).

    Args:
        recipient: Phone number or ManyChat subscriber ID.
        template: Event template name (e.g. "order_accepted").
        context: Template variables (order_ref, customer_name, total, etc.).

    Returns:
        True if sent successfully, False otherwise. A flow send that could not
        reserve the subscriber returns ``{"success": False, "error":
        "subscriber_busy", "retry_after_seconds": N}``: nothing was written, and
        the caller must try again only after ``N`` seconds (see
        ``_reserve_flow_subscriber``). A ``payment_link_sent`` sent as free text
        without an approved flow returns ``{"success": False, "error":
        "acceptance_unconfirmed", "outcome_unknown": True}``, unless the person wrote
        in the last day (``route``): ManyChat accepts
        the call even when Meta will not deliver it outside the 24 h window, so
        acceptance there is not delivery.
    """
    mc_config = _get_config()
    if not mc_config.get("api_token"):
        logger.warning("ManyChat API token not configured")
        return False

    ctx = dict(context or {})
    from shopman.shop.services import manychat_marketing_safety

    sandbox_probe = manychat_marketing_safety.consume_sandbox_probe(ctx)
    sandbox_declared_fields, sandbox_flow_ns, sandbox_flow_override = (
        manychat_marketing_safety.consume_sandbox_probe_contract(ctx)
    )
    if not sandbox_probe:
        # Metadata without the in-process sentinel is untrusted and has already
        # been discarded; callers cannot choose an arbitrary provider flow.
        sandbox_declared_fields = ()
        sandbox_flow_ns = ""
        sandbox_flow_override = False
    if template in manychat_marketing_safety.MARKETING_FLOW_EVENTS and not sandbox_probe:
        # Última porta antes do provedor. O modo (blocked/canary/open) decide antes
        # de resolver o assinante: recusa aqui é zero chamada e zero PII saindo.
        refusal = manychat_marketing_safety.recipient_refusal(ctx.get("customer_ref"))
        if refusal:
            logger.warning("manychat.marketing_blocked code=%s", refusal)
            return False

    from ._external import inert

    if inert("SHOPMAN_MANYCHAT_ALLOW_IN_DEBUG"):
        logger.info(
            "ManyChat externo inerte (trava dev/seed): template=%s",
            template,
        )
        return False  # inerte não é entrega: a cadeia segue (ver _external)
    from shopman.shop.adapters._notification_templates import derive_context

    # Também no caminho de FLOW: as variáveis do template aprovado saem dos campos
    # personalizados, e `customer_name_greeting` é uma delas nos textos semeados.
    ctx = derive_context(ctx)
    subscriber_id = _resolve_subscriber(recipient, mc_config)
    if subscriber_id is None:
        logger.warning("Could not resolve ManyChat subscriber; target redacted")
        if not sandbox_probe and template != "announcement_published":
            # O aviso segue para o próximo canal agora; a nova tentativa fica na fila.
            # Só o anúncio de campanha não agenda: uma onda encheria a fila de tentativas.
            from shopman.shop.services import manychat_retry

            manychat_retry.schedule(recipient)
        return False

    if sandbox_flow_override:
        flow_template, flow_ns, open_chat = template, sandbox_flow_ns, False
    else:
        # A prova do sandbox é do flow: sem assinante, a conversa não entra na conta.
        flow_template, flow_ns, ctx, open_chat = route(
            template, ctx, None if sandbox_probe else subscriber_id, mc_config
        )

    if flow_ns and _flow_lacks_name(template, ctx):
        # O template aprovado diz "Oi, {{1}}!" e a Meta recusa variável vazia; o campo
        # do ManyChat, sem valor novo, guardaria o nome de um envio anterior. Pedido
        # sem nome (raro: o checkout exige) passa a vez para o SMS/e-mail da cadeia.
        logger.info("manychat.flow_sem_nome template=%s", template)
        return False

    if flow_ns:
        if flow_template == "waitlist_available":
            # "Confirme seu pedido {{2}} para garantir": o prazo vai junto do pedido, no
            # campo que o modelo já tem ("A47 até as 9h15").
            ctx = {**ctx, "order_ref_short": f'{ctx["order_ref_short"]}{ctx["waitlist_deadline_note"]}'}
        # ⚠️ UMA mensagem com flow por assinante por vez. Os campos personalizados são
        # estado PERSISTENTE do contato e o flow os lê depois, assíncrono: sem a
        # reserva, a campanha da Baguete e o aviso do Croissant para a mesma pessoa
        # intercalavam as escritas e ela recebia nome, preço e link trocados. A
        # reserva vem ANTES de qualquer campo — quem não reserva não escreve nada.
        busy = _reserve_flow_subscriber(subscriber_id, flow_template)
        if busy is not None:
            return busy
        # ⚠️ O flow do ManyChat NÃO lê o `flow_token`: o texto vive lá dentro, e as
        # variáveis dele saem dos CAMPOS PERSONALIZADOS do assinante. Sem este passo, um
        # template aprovado que diga "O {{product_name}} que você pediu chegou" sai com o
        # nome do produto em branco — e é exatamente o que acontecia, em silêncio, nos
        # dois caminhos que usam flow (alerta de estoque e anúncio de campanha).
        fields_ready = _push_custom_fields(
            subscriber_id,
            ctx,
            mc_config,
            template=flow_template,
            declared_fields=sandbox_declared_fields or None,
        )
        if not fields_ready:
            # Flow lê estado persistente de forma assíncrona. Dispará-lo depois
            # de uma escrita/limpeza parcial pode reutilizar dado da mensagem
            # anterior; falhar fechado é a única saída honesta.
            logger.warning(
                "ManyChat flow não disparado: contrato de campos incompleto template=%s",
                flow_template,
            )
            return False
        payload = {
            "subscriber_id": subscriber_id,
            "flow_ns": flow_ns,
            # Mantido por rastreabilidade do lado do ManyChat; NÃO é a fonte das
            # variáveis do flow (ver acima). Vai o mesmo recorte dos campos: mandar o
            # contexto CRU punha aqui exatamente o que a denylist barrava logo acima.
            "flow_token": _shareable_context(ctx),
        }
        result = _api_call("/sending/sendFlow", payload, mc_config)
    else:
        message = _build_message(template, ctx)
        buttons = _message_buttons(template, ctx)
        payload = {
            "subscriber_id": subscriber_id,
            "data": {
                "version": "v2",
                "content": {
                    # ⚠️ DECLARAR O CANAL. Sem esta linha o ManyChat trata o envio
                    # como Messenger e avalia a janela de 24h DE LÁ — que para um
                    # assinante de WhatsApp nunca abriu. O sintoma foi um 400 com
                    # o código 3011 dizendo "última interação há 19521h" (mais de
                    # dois anos) para alguém que tinha ACABADO de mandar mensagem.
                    # A pista estava na própria recusa: ela fala em "message tag",
                    # que é conceito do Messenger — o WhatsApp tem template e
                    # janela, não tag.
                    "type": "whatsapp",
                    "messages": _message_contents(template, message, buttons),
                },
            },
        }
        result = _api_call("/sending/sendContent", payload, mc_config)
        if buttons and result.get("error") == "provider_rejected":
            # A rejeição explícita significa que nada foi aceito. Tentar uma vez
            # como texto mantém o acesso recuperável sem risco de mensagem dupla.
            logger.warning(
                "manychat.buttons_rejected template=%s provider_code=%s http_status=%s fallback=plain_text",
                template,
                result.get("provider_code", "unspecified"),
                result.get("provider_http_status", "unspecified"),
            )
            fallback_payload = {
                "subscriber_id": subscriber_id,
                "data": {
                    "version": "v2",
                    "content": {
                        "type": "whatsapp",
                        "messages": [
                            {
                                "type": "text",
                                "text": _plain_text_button_fallback(message, buttons),
                            }
                        ],
                    },
                },
            }
            result = _api_call("/sending/sendContent", fallback_payload, mc_config)
            if result.get("success"):
                logger.info("manychat.buttons_fallback_accepted template=%s", template)

    if result.get("success") and template == "payment_link_sent" and not flow_ns and not open_chat:
        # Sem flow aprovado e sem conversa aberta, o aviso do link sai por texto livre, que a Meta só
        # entrega dentro da janela de 24 h. O ManyChat aceita a chamada mesmo
        # fora dela, então este "success" não prova que o cliente recebeu. A
        # cadeia segue para e-mail/SMS; o operador vê o aceite não confirmado e
        # tem o reenvio e o "Copiar link" como saída.
        logger.warning(
            "manychat.payment_link_free_text_unconfirmed template=%s: sem flow "
            "aprovado, o aceite do texto livre não comprova entrega. A cadeia "
            "segue para o próximo canal.",
            template,
        )
        return {
            "success": False,
            "error": "free_text_unconfirmed",
            "outcome_unknown": True,
        }

    if result.get("outcome_unknown"):
        raise RuntimeError("acceptance_unconfirmed")
    if not result["success"]:
        logger.warning("ManyChat send failed; provider detail redacted")
    return result["success"]


#: Nome do template aprovado da variante com rastreio (para o log dizer o que ligar).
COURIER_TRACKING_TEMPLATE_NAME = "pedido_saiu_entrega_rastreio"


def _courier_tracking_path(ctx: dict) -> tuple[str | None, str]:
    """O pedaço do link de rastreio depois da base fixa, ou ``(None, motivo)``.

    O botão aprovado é ``<base>{{1}}``: a Meta só aceita a variável no FIM de um
    prefixo fixo. A base é configuração (``SHOPMAN_MACHINE["tracking_link_base"]``)
    porque o prefixo vive no template aprovado e não se edita.
    """
    url = str(ctx.get("courier_tracking_url") or "").strip()
    base = str(
        (getattr(settings, "SHOPMAN_MACHINE", {}) or {}).get("tracking_link_base") or ""
    ).strip()
    if not base:
        return None, "base_missing"
    if not url.startswith(base):
        return None, "link_outside_base"
    path = url[len(base):].strip()
    if not path:
        return None, "path_empty"
    if _safe_field_value("courier_tracking_path", path, ctx) is None:
        # Mesmo filtro de todo campo: um token de acesso na query não vira campo
        # personalizado, e o botão sem ele sairia quebrado.
        return None, "path_unsafe"
    return path, ""


def _courier_tracking_variant(
    template: str, flow_ns: str | None, ctx: dict, mc_config: dict
) -> tuple[str, str | None, dict]:
    """Trocar o flow do ``order_dispatched`` pelo da variante com rastreio, se der.

    Devolve ``(template do flow, flow_ns, contexto)``. A variante só sai com o link
    inteiro: flow não ligado, base vazia, link fora da base ou resto vazio caem no
    flow do ``order_dispatched`` (sem o botão de rastreio), nunca num botão quebrado.
    Mesma precedência do ``send``: Admin antes do ``flow_map``.
    """
    from shopman.shop.services.manychat_marketing_safety import COURIER_DISPATCH_VARIANT

    if not str(ctx.get("courier_tracking_url") or "").strip():
        return template, flow_ns, ctx
    variant_ns = _load_db_flow_ns(COURIER_DISPATCH_VARIANT) or (
        mc_config.get("flow_map", {}).get(COURIER_DISPATCH_VARIANT)
    )
    if not variant_ns:
        if flow_ns:
            logger.warning(
                "manychat.courier_tracking_flow_missing template=%s: o aviso de saída "
                "para entrega saiu sem o link do entregador. Ligue o flow do modelo "
                "%s em %s.",
                template,
                COURIER_TRACKING_TEMPLATE_NAME,
                COURIER_DISPATCH_VARIANT,
            )
        return template, flow_ns, ctx
    path, reason = _courier_tracking_path(ctx)
    if path is None:
        # Falhar gritando: o flow do rastreio está ligado e o link não cabe no botão
        # aprovado. O cliente recebe o aviso sem o botão; a URL não vai para o log.
        logger.error(
            "manychat.courier_tracking_link_unusable reason=%s template=%s: o link do "
            "entregador não cabe no botão aprovado e o aviso sai pelo template sem "
            "rastreio. Confira SHOPMAN_MACHINE['tracking_link_base'] "
            "(env MACHINE_TRACKING_LINK_BASE) contra o link real da corrida.",
            reason,
            COURIER_TRACKING_TEMPLATE_NAME,
        )
        return template, flow_ns, ctx
    return COURIER_DISPATCH_VARIANT, variant_ns, {**ctx, "courier_tracking_path": path}


#: Nome do modelo aprovado da variante com a data da encomenda (para o log dizer o que ligar).
PREORDER_ACCEPTED_TEMPLATE_NAME = "pedido_encomenda_confirmada"


def _preorder_accepted_variant(
    template: str, flow_ns: str | None, ctx: dict, mc_config: dict
) -> tuple[str, str | None]:
    """Trocar o flow do ``order_accepted`` pelo da encomenda, se der.

    Devolve ``(template do flow, flow_ns)``. A variante só sai na ENCOMENDA, que é
    quando o ``status_note`` do ``order_accepted`` traz a promessa ("retirada amanhã,
    a partir das 9h", ``services/notification._commitment_note``); no pedido do dia ele
    vem vazio e o aviso segue no ``pedido_confirmado``.

    Ligar é ter o flow da variante: ``MANYCHAT_FLOW_MAP["order_accepted_preorder"]``
    ou o ``NotificationTemplate`` desse evento. Enquanto o modelo está em análise na
    Meta não há flow, e a encomenda sai pelo ``pedido_confirmado`` (sem a data), como
    antes. Mesma precedência do ``send``: Admin antes do ``flow_map``.
    """
    from shopman.shop.services.manychat_marketing_safety import PREORDER_ACCEPTED_VARIANT

    if not str(ctx.get("status_note") or "").strip():
        return template, flow_ns
    variant_ns = _load_db_flow_ns(PREORDER_ACCEPTED_VARIANT) or (
        mc_config.get("flow_map", {}).get(PREORDER_ACCEPTED_VARIANT)
    )
    if not variant_ns:
        if flow_ns:
            # Estado esperado enquanto o modelo está em análise: info, não alarme.
            logger.info(
                "manychat.preorder_accepted_flow_pending template=%s: a confirmação da "
                "encomenda saiu sem a data. Ligue o flow do modelo %s em %s.",
                template,
                PREORDER_ACCEPTED_TEMPLATE_NAME,
                PREORDER_ACCEPTED_VARIANT,
            )
        return template, flow_ns
    return PREORDER_ACCEPTED_VARIANT, variant_ns


#: Nome do modelo da cobrança de cartão recusada depois do aceite (para o log).
CARD_REPAYMENT_TEMPLATE_NAME = "pagamento_cartao_falhou"


def _card_repayment_variant(
    template: str, flow_ns: str | None, ctx: dict, mc_config: dict
) -> tuple[str, str | None]:
    """Trocar o flow do ``payment_requested`` pelo do novo pagamento, se der.

    A variante só sai quando o pedido espera o novo pagamento depois da cobrança de
    cartão recusada (``payment.repayment``), com Pix aceito no canal (o modelo
    oferece "Pix ou outro cartão") e com prazo (a Meta não aceita variável vazia).

    Falha fechada: ligar é ter o flow da variante
    (``MANYCHAT_FLOW_MAP["payment_requested_card_repayment"]`` ou o
    ``NotificationTemplate`` desse evento). Enquanto o modelo não está aprovado na
    Meta não há flow, e o aviso sai pelo ``pagamento_solicitado`` aprovado, nunca
    por texto que a Meta não aprovou.
    """
    from shopman.shop.services.manychat_marketing_safety import CARD_REPAYMENT_VARIANT

    payment = ctx.get("payment") if isinstance(ctx.get("payment"), dict) else {}
    repayment = payment.get("repayment") if isinstance(payment.get("repayment"), dict) else None
    if (
        repayment is None
        or not repayment.get("pix_allowed")
        or str(payment.get("method") or "").lower() != "card"
        or not str(ctx.get("payment_deadline") or "").strip()
    ):
        return template, flow_ns
    variant_ns = _load_db_flow_ns(CARD_REPAYMENT_VARIANT) or (
        mc_config.get("flow_map", {}).get(CARD_REPAYMENT_VARIANT)
    )
    if not variant_ns:
        if flow_ns:
            # Estado esperado enquanto o modelo está em análise: info, não alarme.
            logger.info(
                "manychat.card_repayment_flow_pending template=%s: o novo pagamento saiu "
                "pelo pagamento_solicitado. Ligue o flow do modelo %s em %s.",
                template,
                CARD_REPAYMENT_TEMPLATE_NAME,
                CARD_REPAYMENT_VARIANT,
            )
        return template, flow_ns
    return CARD_REPAYMENT_VARIANT, variant_ns


def _reserve_flow_subscriber(subscriber_id, template: str) -> dict | None:
    """Reservar o assinante pela janela de assentamento, ou devolver o adiamento.

    ``cache.add`` é atômico no cache compartilhado: só um processo grava a chave. A
    reserva NÃO é liberada no fim do envio — ela existe justamente para cobrir o tempo
    em que o flow ainda vai ler os campos, e expira sozinha.

    ``None`` = reservado, pode escrever. Um ``dict`` = nada foi escrito; o chamador
    reagenda depois de ``retry_after_seconds``. Nunca é falha final nem ``unknown``.
    """
    import uuid

    from django.core.cache import cache

    from shopman.shop.services import manychat_marketing_safety as safety

    settle = safety.flow_settle_seconds()
    key = f"{safety.FLOW_RESERVATION_KEY_PREFIX}{subscriber_id}"
    try:
        reserved = cache.add(key, f"{template}:{uuid.uuid4().hex}", timeout=settle)
    except Exception:
        # Cache fora do ar: sem a reserva não há como saber se o assinante está livre,
        # então nada é escrito e o envio volta depois da janela (falha fechado).
        logger.warning("manychat.flow_reservation_unavailable template=%s", template, exc_info=True)
        return {
            "success": False,
            "error": safety.FLOW_RESERVATION_UNAVAILABLE_CODE,
            "retry_after_seconds": settle,
        }
    if reserved:
        return None
    logger.info("manychat.flow_subscriber_busy template=%s retry_after=%s", template, settle)
    return {
        "success": False,
        "error": safety.SUBSCRIBER_BUSY_CODE,
        "retry_after_seconds": settle,
    }


#: Chaves que NÃO viram campo personalizado: identificadores internos e coisas que a
#: mensagem nunca deve exibir. Lista explícita porque empurrar contexto inteiro para o
#: perfil do cliente no ManyChat seria vazar estado interno para uma ferramenta de
#: marketing.
#:
#: ``management_note`` é a exceção consciente: o flow configurado só resolve variáveis
#: de campos personalizados, então a nota que contém a capacidade de uma única
#: assinatura fica armazenada no perfil do ManyChat. A capacidade não identifica o
#: contato nem abre a conta, mas continua sendo segredo operacional; ADR-039 e o
#: runbook registram a limitação e os controles exigidos no provedor.
_FIELD_DENYLIST = frozenset({
    "session_key", "sku", "subscriber_id", "recipient", "phone",
    "customer_ref", "customer_uuid", "hold_ids", "management_url",
    # Não é campo do ManyChat: é o VALOR que o campo `order_ref` leva (ver abaixo).
    "order_link_ref",
})

#: O campo do botão aprovado na Meta (`/pedido/{{1}}`) e a chave do contexto com o
#: valor que ele leva: o ref com a capacidade do pedido, `<ref>~<selo>` (DEV-2026-093).
#: O campo `order_ref` só vai em botão, nunca no corpo, então trocar o valor dele não
#: muda texto nenhum e não pede re-submeter modelo.
_ORDER_BUTTON_FIELD = "order_ref"
_ORDER_BUTTON_VALUE_KEY = "order_link_ref"

#: Sufixo das chaves auxiliares: existem só para o link pessoal que SAI daqui poder ser
#: substituído pelo link COMUM (ver `_safe_field_value`). Elas mesmas nunca viajam.
#: É sufixo, e não uma lista, porque qualquer chave que um dia carregar link pessoal
#: ganha a sua gêmea pública pelo mesmo nome; uma lista voltaria a ficar para trás.
_PUBLIC_SUFFIX = "_public"


#: Token de acesso na query (`/a?t=<token>`) — a forma do link pessoal cunhado em
#: `campaign_identity.personal_link`.
_ACCESS_TOKEN_IN_QUERY = re.compile(r"[?&]t=")


def _safe_field_value(name: str, value, ctx: dict):
    """O valor que pode SAIR daqui, ou ``None`` para "não mande este campo".

    ⚠️ O link de campanha (`action_url`) carrega um LINK DE ACESSO PESSOAL: o despacho o
    cunha por destinatário, ele vale horas e cria sessão de cliente identificado. Os
    links do aviso de pedido (`tracking_url`, `payment_url`) levam só a capacidade do
    pedido (`/pedido/<ref>~<selo>`, DEV-2026-093), que não é credencial de login nem de
    conta: abre aquele pedido e nada mais. Passam por aqui intactos; o `reorder_url` é
    o histórico da conta, sem nada. Como campo personalizado, um token passa a viver em texto claro no perfil
    do cliente dentro de uma ferramenta SaaS de marketing — legível por qualquer pessoa
    com acesso à conta, e utilizável enquanto o cliente não clicar.

    ⚠️ E simplesmente NÃO mandar não serve: o flow do ManyChat não lê o `flow_token`,
    as variáveis dele saem dos campos personalizados. Um link ausente sai como botão EM
    BRANCO, e trocar um vazamento por uma CTA quebrada não é conserto.

    Então o que sai é o link COMUM, informado por quem chama em `<nome>_public`. O
    cliente chega anônimo por esse caminho e a loja pede login — é o preço, e é o lado
    seguro dele.

    ⚠️ A recusa vale para QUALQUER chave, não para uma lista delas. Ela nasceu olhando
    só o `action_url` (campanha/estoque), e por isso não via os links do aviso de pedido,
    que naquela época saíam com o token inteiro. Filtro que depende de lembrarem de o
    inscrever não é filtro.
    """
    if not _ACCESS_TOKEN_IN_QUERY.search(str(value)):
        return value
    public = str(ctx.get(f"{name}{_PUBLIC_SUFFIX}") or "").strip()
    if public and not _ACCESS_TOKEN_IN_QUERY.search(public):
        return public
    return None


def _shareable_context(ctx: dict) -> dict:
    """O recorte do contexto que pode SAIR daqui para o ManyChat.

    Um só filtro para os dois caminhos que mandam contexto — os campos personalizados
    e o `flow_token`. Eram dois antes, e o `flow_token` mandava o contexto CRU: o que a
    denylist barrava no perfil saía inteiro no corpo do envio. Filtro que vale em
    metade das saídas não é filtro.
    """
    shareable: dict[str, str] = {}
    ctx = dict(ctx or {})
    if ctx.get(_ORDER_BUTTON_VALUE_KEY) and ctx.get(_ORDER_BUTTON_FIELD):
        ctx[_ORDER_BUTTON_FIELD] = ctx[_ORDER_BUTTON_VALUE_KEY]
    for name, value in ctx.items():
        if (
            name in _FIELD_DENYLIST
            or name.endswith(_PUBLIC_SUFFIX)
            or not isinstance(value, (str, int, float))
        ):
            continue
        safe = _safe_field_value(name, value, ctx)
        if safe is None:
            continue
        text = str(safe).strip()
        if text:
            shareable[name] = text
    return shareable


def _declared_marketing_fields(template: str, ctx: dict) -> dict[str, str] | None:
    """O conjunto completo de um flow conhecido, com vazio para o que faltar.

    ``None`` só para eventos sem contrato canônico. Um link com token pessoal que não
    tem gêmeo público sai VAZIO aqui, e não omitido: omitir deixaria no perfil o link
    da mensagem anterior.
    """
    from shopman.shop.services.manychat_marketing_safety import flow_fields_for_event

    declared = flow_fields_for_event(template)
    if declared is None:
        return None
    shareable = _shareable_context(ctx)
    return {name: shareable.get(name, "") for name in declared}


def _push_custom_fields(
    subscriber_id: str,
    ctx: dict,
    config: dict,
    *,
    template: str = "",
    declared_fields: tuple[str, ...] | None = None,
) -> bool:
    """Gravar os valores do contexto como campos personalizados do assinante.

    É o que faz a variável do template aprovado resolver. Falha de qualquer campo
    interrompe o flow: o perfil é persistente e uma escrita parcial pode deixar o valor
    da mensagem anterior. Cada falha vai para o log porque campo inexistente no ManyChat
    é configuração pendente, não ruído.

    O campo tem de existir no ManyChat com o MESMO nome. Nomes em inglês, como o resto
    do vocabulário de integração.
    """
    if declared_fields is not None:
        shareable = _shareable_context(ctx)
        declared = {name: shareable.get(name, "") for name in declared_fields}
    else:
        declared = _declared_marketing_fields(template, ctx)
    fields = declared if declared is not None else _shareable_context(ctx)
    for name, text in fields.items():
        result = _api_call(
            "/subscriber/setCustomFieldByName",
            {"subscriber_id": subscriber_id, "field_name": name, "field_value": text},
            config,
        )
        if result.get("success"):
            continue
        logger.warning(
            "ManyChat custom field não gravado: %s. O flow não será disparado — "
            "crie o campo com este nome no ManyChat.",
            name,
        )
        return False
    return True


def is_available(recipient: str | None = None, **config) -> bool:
    """Check if ManyChat adapter is configured and available."""
    mc_config = _get_config()
    return bool(mc_config.get("api_token"))


# ── Concierge de WhatsApp ───────────────────────────────────────────────
#
# Dois verbos que a conversa por IA precisa e que as notificações de pedido não
# tinham: texto LIVRE (a resposta do turno, sem template) e o campo personalizado
# que o flow do ManyChat consulta antes de chamar a casa (o gate do handoff).

#: Teto de caracteres de uma mensagem de texto no WhatsApp (via ManyChat).
TEXT_MAX_CHARS = 4000


def _prepare_call(subscriber_id: str | int, what: str) -> tuple[dict | None, int | None]:
    """Config + assinante como int, ou ``(None, None)`` quando não dá para chamar.

    ``what`` só serve para o log. Sem token a chamada nem sai (aviso no log,
    ``False`` para quem chamou); em dev a trava ``inert`` deixa tudo no log.
    """
    mc_config = _get_config()
    if not mc_config.get("api_token"):
        logger.warning("ManyChat API token not configured (%s)", what)
        return None, None
    # Só dígitos: "+5543..." é telefone, não assinante (ver `_resolve_subscriber`).
    raw = str(subscriber_id or "").strip()
    if not raw.isdigit():
        logger.warning("ManyChat %s: subscriber_id inválido: %r", what, subscriber_id)
        return None, None
    return mc_config, int(raw)


def send_text(subscriber_id: str | int, text: str) -> bool:
    """Compatibilidade dos callers existentes; concierge usa resultado estruturado."""
    return bool(send_text_result(subscriber_id, text).get("success"))


def send_text_result(subscriber_id: str | int, text: str) -> dict:
    """Resultado de sendContent, sem perda de certeza ou truncamento.

    O caller verifica janela/capacidade antes da rede. Aceite técnico não é
    entrega; timeout mantém outcome_unknown. Bloco grande não é enviado.
    """
    text = (text or "").strip()
    if not text:
        return {"success": False, "error": "not_applied"}
    mc_config, subscriber = _prepare_call(subscriber_id, "send_text")
    if mc_config is None:
        return {"success": False, "error": "not_applied"}

    if len(text) > TEXT_MAX_CHARS:
        return {"success": False, "error": "block_too_large"}

    from ._external import inert

    if inert("SHOPMAN_MANYCHAT_ALLOW_IN_DEBUG"):
        logger.info("ManyChat externo inerte (trava dev/seed): send_text -> %s: %s", subscriber, text[:120])
        return {"success": False, "error": "inert"}

    payload = {
        "subscriber_id": subscriber,
        "data": {
            "version": "v2",
            "content": {
                "type": "whatsapp",
                "messages": [{"type": "text", "text": text}],
            },
        },
    }
    result = _api_call("/sending/sendContent", payload, mc_config)
    if not result["success"]:
        logger.warning("ManyChat send_text failed: %s", result.get("error"))
    return result


def set_custom_field(subscriber_id: str | int, field_name: str, value: str) -> bool:
    """Grava UM campo personalizado do assinante (``setCustomFieldByName``).

    O concierge usa isso para o handoff: não existe API do ManyChat para pausar a
    automação de um contato, então o combinado entre o flow e a casa é um campo
    (``SHOPMAN_CONCIERGE["handoff_field"]``) que o flow lê ANTES de chamar o
    webhook. ``"1"`` = a equipe está na conversa, o flow não chama; ``"0"`` = o
    concierge responde. O campo precisa existir no ManyChat com o mesmo nome e
    o flow testa igualdade com ``"1"``.
    """
    field_name = (field_name or "").strip()
    if not field_name:
        logger.warning("ManyChat set_custom_field: field_name vazio")
        return False
    mc_config, subscriber = _prepare_call(subscriber_id, "set_custom_field")
    if mc_config is None:
        return False

    from ._external import inert

    if inert("SHOPMAN_MANYCHAT_ALLOW_IN_DEBUG"):
        logger.info(
            "ManyChat externo inerte (trava dev/seed): set_custom_field %s=%r -> %s",
            field_name, value, subscriber,
        )
        return False  # Inércia de teste não comprova sincronização remota.

    result = _api_call(
        "/subscriber/setCustomFieldByName",
        {"subscriber_id": subscriber, "field_name": field_name, "field_value": "" if value is None else str(value)},
        mc_config,
    )
    if not result.get("success"):
        logger.warning(
            "ManyChat custom field não gravado: %s (%s). Crie o campo com este nome no ManyChat.",
            field_name, result.get("error"),
        )
    return bool(result.get("success"))
