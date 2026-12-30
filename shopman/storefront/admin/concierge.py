"""Concierge no Admin: a transcrição, lida; a conversa, devolvida.

Aqui o gestor faz duas coisas, e só duas: LÊ o que o concierge conversou com o
cliente (transcrição em ordem, com as chamadas de ferramenta resumidas) e
DEVOLVE ao bot uma conversa que está com a equipe. Nada se edita: a conversa é
registro do que aconteceu, e o único verbo que muda estado passa pelo service
(``return_to_concierge``), que sincroniza a posse nos vínculos configurados.

``ConversationMessage`` não tem admin próprio de propósito: a mensagem só faz
sentido dentro da conversa, e é ali que ela é lida.
"""

from __future__ import annotations

import json

from django.contrib import admin, messages
from django.db.models import BooleanField, Exists, OuterRef, Prefetch, Value
from django.utils.html import format_html, format_html_join
from django.utils.translation import gettext_lazy as _
from shopman.utils import unfold_badge, unfold_component
from unfold.admin import ModelAdmin, StackedInline
from unfold.decorators import display

from shopman.shop.models import Conversation, ConversationBinding, ConversationMessage

#: Copy de cliente que o concierge usa (``service.copy_message``). Documentada aqui
#: como literal para o guardrail de chaves órfãs (``test_omotenashi_copy_keys``)
#: enxergar o consumidor, e para o gestor saber o que editar em Copy Omotenashi.
CONCIERGE_COPY_KEYS = (
    "CONCIERGE_UNAVAILABLE",
    "CONCIERGE_MEDIA_UNSUPPORTED",
    "CONCIERGE_HANDOFF_ACK",
    "CONCIERGE_TURN_LIMIT",
    "CONCIERGE_NO_PHONE",
    "CONCIERGE_SMALL_TALK_OFFER",
    "CONCIERGE_SMALL_TALK_INTRO",
    "CONCIERGE_SMALL_TALK_HOW_ARE_YOU",
    "CONCIERGE_SMALL_TALK_THANKS",
    "CONCIERGE_ENGINE_ASK_MORE",
    "CONCIERGE_ENGINE_EFFECT_FAILED",
    "CONCIERGE_ENGINE_HANDOFF_ROUTED",
    "CONCIERGE_ENGINE_HANDOFF_ROUTED_NO_DEADLINE",
    "CONCIERGE_ENGINE_HANDOFF_NOT_ACCEPTED",
    "CONCIERGE_ENGINE_TOTAL_CHANGED",
    "CONCIERGE_ENGINE_ORDER_PLACED",
    "CONCIERGE_ENGINE_CART_UPDATED",
    "CONCIERGE_ENGINE_TERMS_CONFIRM",
    "CONCIERGE_ENGINE_PAYMENT_SET",
    "CONCIERGE_ENGINE_ADDRESS_SET",
    "CONCIERGE_ENGINE_ADDRESS_DETAILS",
    "CONCIERGE_ENGINE_ADDRESS_COMPLEMENT",
    "CONCIERGE_ENGINE_ADDRESS_NOT_DELIVERED",
    "CONCIERGE_ENGINE_ADDRESS_NOT_LOCATED",
    "CONCIERGE_ENGINE_OFFER_TEAM",
    "CONCIERGE_ENGINE_HOURS_CLOSED",
    "CONCIERGE_ENGINE_HOURS_CLOSED_FOR",
    "CONCIERGE_ENGINE_HOURS_CLOSED_UNTIL",
    "CONCIERGE_ENGINE_HOURS_ON",
    "CONCIERGE_ENGINE_HOURS_ON_CLOSED",
    "CONCIERGE_ENGINE_HOURS_ON_CLOSED_FOR",
    "CONCIERGE_ENGINE_HOURS_ON_CLOSED_ONLY",
    "CONCIERGE_ENGINE_NOT_ON_MENU",
    "CONCIERGE_ENGINE_DID_YOU_MEAN",
    "CONCIERGE_ENGINE_NOT_ON_MENU_OFFER",
    "CONCIERGE_ENGINE_ITEM_AVAILABLE",
    "CONCIERGE_ENGINE_ITEM_AVAILABLE_FROM",
    "CONCIERGE_ENGINE_ITEM_AVAILABLE_ASK",
    "CONCIERGE_ENGINE_ITEM_AVAILABLE_FROM_ASK",
    "CONCIERGE_ENGINE_ITEM_UNAVAILABLE",
    "CONCIERGE_ENGINE_ITEM_NOT_FOR_SALE",
    "CONCIERGE_ENGINE_ASK_WHICH",
    "CONCIERGE_ENGINE_ASK_WHICH_OF_THREE",
    "CONCIERGE_ENGINE_SUBSTITUTE",
    "CONCIERGE_ENGINE_SUBSTITUTE_FROM",
    "CONCIERGE_ENGINE_REPAY_RETRIED",
    "CONCIERGE_ENGINE_REPAY_SWITCHED",
    "CONCIERGE_ENGINE_REPAY_UNCHANGED",
    "CONCIERGE_ENGINE_REPAY_STILL_FAILING",
    "CONCIERGE_ENGINE_REPAY_EXPIRED",
    "CONCIERGE_ENGINE_REPAY_EXPIRED_OLD_CODE",
    "CONCIERGE_ENGINE_REPAY_EXPIRED_CANCELLED",
    "CONCIERGE_ENGINE_REPAY_EXPIRED_CANCELLED_OLD_CODE",
    "CONCIERGE_ENGINE_REPAY_CANCELLED",
    "CONCIERGE_ENGINE_REPAY_ALREADY_PAID",
    "CONCIERGE_ENGINE_REPAY_AUTHORIZED",
    "CONCIERGE_ENGINE_REPAY_NOT_AWAITING",
    "CONCIERGE_ENGINE_REPAY_METHOD_NOT_ACCEPTED",
    "CONCIERGE_ENGINE_REPAY_SWITCH_REFUSED",
    "CONCIERGE_ENGINE_REPAY_SWITCH_NEEDS_DECLINE",
    "CONCIERGE_ENGINE_REPEAT_DONE",
    "CONCIERGE_ENGINE_REPEAT_DONE_SKIPPED",
    "CONCIERGE_ENGINE_REPEAT_DONE_SHORT",
    "CONCIERGE_ENGINE_REPEAT_NOTHING",
    "CONCIERGE_ENGINE_HOURS_OPEN",
    "CONCIERGE_ENGINE_FAQ",
    "CONCIERGE_ENGINE_ORDERS",
    "CONCIERGE_ENGINE_SITE_LINK",
    "CONCIERGE_ENGINE_SITE_LINK_WITH_CART",
    "CONCIERGE_ENGINE_SITE_LINK_CART_STAYS",
    "CONCIERGE_ENGINE_SITE_LINK_CART_THERE",
    "CONCIERGE_ENGINE_CART_BROUGHT",
    "CONCIERGE_ENGINE_CART_BROUGHT_CHANGED",
    "CONCIERGE_ENGINE_CART_BROUGHT_SHORT",
    "CONCIERGE_ENGINE_CART_ELSEWHERE",
    "CONCIERGE_ENGINE_CART_ELSEWHERE_OFFER",
    "CONCIERGE_ENGINE_STAY_HERE_CART_ELSEWHERE",
    "CONCIERGE_ENGINE_STAY_HERE_CART_ELSEWHERE_OFFER",
    "CONCIERGE_ENGINE_STAY_HERE_CART",
    "CONCIERGE_ENGINE_CART_ALREADY_HERE",
    "CONCIERGE_ENGINE_STAY_HERE_ASK",
    "CONCIERGE_ENGINE_NO_SITE_CART",
    "CONCIERGE_ENGINE_COPY_TEXT",
    "CONCIERGE_ENGINE_HOURS_OPEN_CLOSURE",
    "CONCIERGE_ENGINE_CART_UPDATED_SHORT",
    "CONCIERGE_ENGINE_CART_UPDATED_TOTAL",
    "CONCIERGE_ENGINE_CONFIRM_READING",
    "CONCIERGE_ENGINE_ASK_DELIVERY_WINDOW",
    "CONCIERGE_ENGINE_FULFILLMENT_UPDATED",
    "CONCIERGE_ENGINE_ORDER_PLACED_SHORT",
    "CONCIERGE_ENGINE_EFFECT_HELD",
    "CONCIERGE_ENGINE_SAVED_ADDRESS_OFFER",
    "CONCIERGE_ENGINE_SAVED_ADDRESS_OFFER_MANY",
    "CONCIERGE_ENGINE_SAVED_ADDRESS_LIST",
    "CONCIERGE_ENGINE_EFFECT_PENDING",
    "CONCIERGE_ENGINE_WAIT_OVERDUE",
    "CONCIERGE_ENGINE_WAIT_OVERDUE_NO_DEADLINE",
    "CONCIERGE_SMALL_TALK_FAREWELL",
    "CONCIERGE_ALLERGY_TEAM_OFFER",
    "CONCIERGE_ALLERGY_ASK_WHICH",
    "CONCIERGE_ALLERGY_PRODUCT_DECLARED",
    "CONCIERGE_ALLERGY_PRODUCT_UNDECLARED",
    "CONCIERGE_PRICE_NEGOTIATION",
    "CONCIERGE_IDENTITY",
    "CONCIERGE_PARTS_TEAM",
    "CONCIERGE_PARTS_ORDER_WITH_TEAM",
    "CONCIERGE_PARTS_NOT_FOUND",
    "CONCIERGE_DELIVERY_FEE_ASK_ADDRESS",
    "CONCIERGE_PARTS_OFFER_TEAM",
    "CONCIERGE_PARTS_UNCLEAR",
    "CONCIERGE_PARTS_REPEAT_LEAD",
    "CONCIERGE_PARTS_REPEAT_ASK",
    "CONCIERGE_DISCOUNT_GRANTED",
    "CONCIERGE_DISCOUNT_APPLIED",
    "CONCIERGE_DISCOUNT_ABOVE_CAP",
    "CONCIERGE_DISCOUNT_ALREADY_GIVEN",
    "CONCIERGE_DISCOUNT_COUPON_IN_USE",
    "CONCIERGE_DISCOUNT_NO_CART",
    "CONCIERGE_VERIFY_ANSWER",
    "CONCIERGE_VERIFY_ASKED",
    "CONCIERGE_VERIFY_ASKED_LATER",
    "CONCIERGE_VERIFY_HANDOFF",
    "CONCIERGE_VERIFY_JOINED",
    "CONCIERGE_VERIFY_NO_PROMISE",
    "CONCIERGE_VERIFY_NO_PROMISE_UNKNOWN",
    "CONCIERGE_VERIFY_NUDGE",
    "CONCIERGE_VERIFY_WAITING",
    "CONCIERGE_CANCEL_CONFIRM",
    "CONCIERGE_CANCEL_DONE",
    "CONCIERGE_CANCEL_KEPT",
    "CONCIERGE_CART_UPDATED",
    "CONCIERGE_CART_REMOVED",
    "CONCIERGE_CART_ASK_QTY",
    "CONCIERGE_CART_UNAVAILABLE",
    "CONCIERGE_CART_NEXT",
    "CONCIERGE_CART_FULFILLMENT_NOTED",
    "CONCIERGE_CART_NO_BATCH_ON_DAY",
    "CONCIERGE_CART_NEXT_BATCH",
    "CONCIERGE_CART_NOW",
    "CONCIERGE_COMPLAINT_HEARD",
    "CONCIERGE_NOT_IN_MENU",
    "CONCIERGE_NOT_FOR_SALE",
    "CONCIERGE_ASKED_UNAVAILABLE",
    "CONCIERGE_LATE_REPLY",
    "CONCIERGE_ALTERNATIVES",
    "CONCIERGE_CLOSE_ASK_DATE",
    "CONCIERGE_CLOSE_ASK_FULFILLMENT",
    "CONCIERGE_CLOSE_ASK_SLOT",
    "CONCIERGE_CLOSE_NO_SLOTS",
    "CONCIERGE_CLOSE_SLOT_REFUSED",
    "CONCIERGE_CLOSE_NO_PICKUP_AT",
    "CONCIERGE_CLOSE_NO_DELIVERY_AT",
    "CONCIERGE_CLOSE_ASK_ADDRESS",
    "CONCIERGE_CLOSE_ASK_PAYMENT",
    "CONCIERGE_CLOSE_NO_CASH",
    "CONCIERGE_CLOSE_CONFIRM_CODE",
    "CONCIERGE_CLOSE_GAVE_UP",
    "CONCIERGE_MEMORY_ASK_WHAT",
    "CONCIERGE_MEMORY_ASK_WHICH",
    "CONCIERGE_MEMORY_ASK_WHICH_EACH",
    "CONCIERGE_MEMORY_ASK_PRODUCT",
    "CONCIERGE_MEMORY_ASK_QTY_PRODUCT",
    "CONCIERGE_MEMORY_ASK_ORDER_OR_NEW",
    "CONCIERGE_MEMORY_ASK_NEW_AFTER_CLOSED",
    "CONCIERGE_MEMORY_DECLINED",
    "CONCIERGE_MEMORY_STILL_HERE",
    "CONCIERGE_MEMORY_STILL_HERE_HELP",
    "CONCIERGE_MEMORY_ARRIVED_THANKS",
    "CONCIERGE_MEMORY_ORDER_THANKS",
    "CONCIERGE_ADD_CONFIRM",
    "CONCIERGE_ADD_CONFIRM_TOTAL",
    "CONCIERGE_ADD_DONE",
    "CONCIERGE_ADD_REFUSED_NEW",
    "CONCIERGE_ADD_REFUSED_TEAM",
)

_STATE_LABEL = {
    Conversation.State.ACTIVE: "Ativa",
    Conversation.State.HANDOFF: "Com a equipe",
    Conversation.State.CLOSED: "Encerrada",
}

_KIND_COLOR = {
    ConversationMessage.Kind.INBOUND: "blue",
    ConversationMessage.Kind.REPLY: "green",
    ConversationMessage.Kind.TOOL_CALL: "base",
    ConversationMessage.Kind.TOOL_RESULT: "base",
    ConversationMessage.Kind.NOTE: "yellow",
}

_SUMMARY_CHARS = 200


def _compact_json(value) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        return str(value)


def _clip(text: str, limit: int = _SUMMARY_CHARS) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def message_summary(message: ConversationMessage) -> str:
    """Uma linha por mensagem, sempre texto puro (quem escapa é o template).

    Cliente e resposta: o próprio texto. Chamada de ferramenta: nome + input.
    Resultado: os primeiros 200 caracteres do conteúdo devolvido.
    """
    if message.text:
        return message.text
    blocks = message.content if isinstance(message.content, list) else []
    parts: list[str] = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        if kind == "tool_use":
            parts.append(f"{block.get('name') or '?'}({_compact_json(block.get('input') or {})})")
        elif kind == "tool_result":
            raw = block.get("content")
            if isinstance(raw, list):
                raw = " ".join(str(b.get("text", "")) for b in raw if isinstance(b, dict))
            elif not isinstance(raw, str):
                raw = _compact_json(raw)
            parts.append(_clip(raw))
        elif kind == "text":
            parts.append(_clip(str(block.get("text") or "")))
    return " · ".join(p for p in parts if p) or "(vazio)"


_TRANSPORT_LABELS = {
    "prepared": ("Preparada; envio pendente", "base"),
    "executing": ("Envio em execução; aguarde evidência", "yellow"),
    "accepted": ("Aceita pelo fornecedor; entrega não comprovada", "blue"),
    "not_applied": ("Envio não aplicado; verificar próxima ação", "yellow"),
    "unknown": ("Envio desconhecido; não reenviar sem verificar", "yellow"),
    "delivered": ("Entrega comprovada", "green"),
    "read": ("Leitura comprovada", "green"),
}


def transport_badge(message):
    """Evidência do envio é distinta de pedido e pagamento."""
    if message.kind != ConversationMessage.Kind.REPLY:
        return ""
    label, color = _TRANSPORT_LABELS.get(
        message.transport_state,
        ("Estado do envio indisponível", "base"),
    )
    return unfold_badge(label, color)


def processing_badge(message):
    """Distingue captura passiva de uma entrada que aguarda a Concierge."""
    if message.automation_eligible:
        return ""
    retention = (
        message.retention_until.strftime("%d/%m/%Y")
        if message.retention_until
        else "prazo indisponível"
    )
    return unfold_badge(f"Observação · descarte {retention}", "base")


_READER_REASONS = {
    "sem_conexao": "sem conexão com a IA",
    "sem_texto": "fala sem texto",
    "resposta_ilegivel": "resposta da IA ilegível",
}


def reader_badge(message):
    """Quem leu a fala do cliente (``envelope["reader"]``): a IA, o portão sem IA ou a regra local da queda."""
    envelope = message.envelope if isinstance(message.envelope, dict) else {}
    badges = []
    if envelope.get("correlation_ref") == "inbound_sweep":
        badges.append(unfold_badge("Reentregue pela varredura", "yellow"))
    reader = envelope.get("reader")
    if message.kind == ConversationMessage.Kind.INBOUND and isinstance(reader, dict):
        path = str(reader.get("path") or "")
        if path == "ia":
            badges.append(unfold_badge("Leitura: IA", "green"))
        elif path == "portao":
            badges.append(unfold_badge("Leitura: portão, sem IA", "blue"))
        elif path.startswith("regra_local"):
            reason = path.partition(":")[2]
            label = "Leitura: regra local"
            if reason:
                label = f"{label} · {_READER_REASONS.get(reason, reason)}"
            badges.append(unfold_badge(label, "yellow"))
    return format_html_join("", "{}", ((badge,) for badge in badges))


def reader_detail(message) -> str:
    """O que a leitura entendeu e o que o motor fez com ela, numa linha de texto puro (quem escapa é o template)."""
    envelope = message.envelope if isinstance(message.envelope, dict) else {}
    reader = envelope.get("reader")
    if message.kind != ConversationMessage.Kind.INBOUND or not isinstance(reader, dict):
        return ""
    acts = []
    for act in reader.get("acts") or ():
        if not isinstance(act, dict):
            continue
        fields = act.get("fields") if isinstance(act.get("fields"), dict) else {}
        inner = ", ".join(f"{key}={value}" for key, value in fields.items() if value not in (None, "", [], {}))
        acts.append(f"{act.get('act') or '?'}({inner})")
    parts = [f"leu: {' · '.join(acts) or 'nada'}"]
    if reader.get("gate"):
        parts.append(f"portão: {reader['gate']}")
    if reader.get("moves"):
        parts.append(f"respondeu com: {', '.join(str(move) for move in reader['moves'])}")
    if reader.get("fallbacks"):
        parts.append(f"quedas: {', '.join(str(item) for item in reader['fallbacks'])}")
    return " | ".join(parts)


_HANDOFF_SYNC_LABELS = {
    "executing": "Sincronização em andamento",
    "accepted": "Sincronização aceita pelo provedor",
    "unknown": "Não confirmada; atendimento humano preservado",
    "routing_mismatch": "Roteamento divergente; atendimento humano preservado",
}


class ConversationBindingInline(StackedInline):
    """Endereços de atendimento são evidência operacional, nunca editáveis."""

    model = ConversationBinding
    extra = 0
    can_delete = False
    fields = (
        "provider",
        "account",
        "transport_channel",
        "subject",
        "connection_key",
        "status",
        "identity_assurance_display",
        "handoff_evidence_display",
        "last_inbound_at",
        "last_outbound_at",
    )
    readonly_fields = fields
    ordering = ("transport_channel", "provider", "id")

    def has_view_permission(self, request, obj=None):
        # O vínculo explica por onde a conversa chegou; acompanha a mesma
        # permissão de leitura da conversa e não ganha uma porta própria.
        return request.user.has_perm("shop.view_conversation")

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @display(description="garantia de identidade")
    def identity_assurance_display(self, obj):
        return {
            "verified_customer": "Cliente verificado pelo resolver canônico",
            "transport_subject": "Endereço autenticado do transporte",
            "configured_transport": "Escopo configurado; cliente não verificado",
            "unverified": "Sem verificação",
        }.get(obj.identity_assurance, obj.identity_assurance or "Sem verificação")

    @display(description="sincronização do atendimento")
    def handoff_evidence_display(self, obj):
        if obj.handoff_sync_state == "not_applied":
            if obj.conversation.state == Conversation.State.HANDOFF:
                return "Não aplicada; atendimento humano preservado"
            return "Sem sincronização aplicada"
        return _HANDOFF_SYNC_LABELS.get(
            obj.handoff_sync_state,
            "Verificar evidência de sincronização",
        )


class TriageDestinationFilter(admin.SimpleListFilter):
    """A fila da triagem (D32): com a equipe, outra mesa, respondida pelo bot.

    "Outra mesa" é vaga, parceria e fornecedor: lida no dia, sem acordar o balcão.
    """

    title = _("triagem")
    parameter_name = "triage"

    def lookups(self, request, model_admin):
        from shopman.storefront.concierge.triage import DESTINATION_LABELS

        return [(key, _(label)) for key, label in DESTINATION_LABELS.items()]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(flags__triage__destination=self.value())
        return queryset


@admin.register(Conversation)
class ConversationAdmin(ModelAdmin):
    list_display = (
        "who_display",
        "state_badge",
        "engine_display",
        "triage_display",
        "usage_badge",
        "bindings_display",
        "last_inbound_at",
        "turns_today",
        "handoff_reason",
        "tokens_display",
    )
    list_filter = (TriageDestinationFilter, "state", "last_inbound_at")
    search_fields = (
        "phone",
        "customer_name",
        "customer_ref",
        "transport_bindings__subject",
        "transport_bindings__provider",
        "transport_bindings__account",
        "transport_bindings__transport_channel",
    )
    ordering = ("-last_inbound_at", "-id")
    date_hierarchy = "last_inbound_at"
    list_per_page = 50
    actions = ["return_to_concierge_selected", "attend_with_new", "attend_with_old"]
    inlines = [ConversationBindingInline]

    readonly_fields = (
        "triage_display",
        "bindings_display",
        "last_order_display",
        "phone",
        "customer_name",
        "customer_ref",
        "channel_ref",
        "state",
        "handoff_reason",
        "handoff_at",
        "session_key",
        "quote_display",
        "summary",
        "turns_day",
        "turns_today",
        "consecutive_failures",
        "tokens_display",
        "last_inbound_at",
        "last_outbound_at",
        "created_at",
        "updated_at",
        "transcript_display",
    )
    fieldsets = (
        (
            None,
            {
                "fields": (
                    ("customer_name", "phone"),
                    ("customer_ref", "channel_ref"),
                    "state",
                    "triage_display",
                    "summary",
                    "bindings_display",
                    ("handoff_reason", "handoff_at"),
                    ("last_inbound_at", "last_outbound_at"),
                ),
            },
        ),
        (_("Transcrição"), {"fields": ("transcript_display",), "classes": ("tab",)}),
        (
            _("Pedido em andamento"),
            {"fields": ("session_key", "last_order_display", "quote_display"), "classes": ("tab",)},
        ),
        (
            _("Consumo"),
            {
                "fields": (
                    ("turns_day", "turns_today"),
                    "consecutive_failures",
                    "tokens_display",
                    ("created_at", "updated_at"),
                ),
                "classes": ("tab",),
            },
        ),
    )

    # ── Permissões: leitura, e um verbo só ─────────────────────────────

    def has_add_permission(self, request):
        # Conversa nasce de um evento de atendimento, nunca à mão.
        return False

    def has_delete_permission(self, request, obj=None):
        # A transcrição é registro de atendimento; observações expiram pela
        # rotina de retenção, não por um gesto destrutivo nesta tela.
        return False

    def has_change_permission(self, request, obj=None):
        # Nada se edita; o único verbo é a action, que passa pelo service.
        return False

    def get_queryset(self, request):
        observed = ConversationMessage.objects.filter(
            conversation_id=OuterRef("pk"),
            automation_eligible=False,
        )
        eligible = ConversationMessage.objects.filter(
            conversation_id=OuterRef("pk"),
            automation_eligible=True,
        )
        can_review_observations = request.user.has_perm(
            "shop.review_conversation_observations"
        )
        queryset = super().get_queryset(request)
        visible_messages = ConversationMessage.objects.order_by("id")
        if can_review_observations:
            queryset = queryset.annotate(
                _has_observed=Exists(observed),
                _has_eligible=Exists(eligible),
            )
        else:
            # Uma permissão ampla de leitura da conversa não concede acesso ao
            # corpus observado. Conversas só de observação desaparecem; em uma
            # conversa mista, a transcrição operacional continua disponível.
            # Conversas vazias já existiam como estado operacional e continuam
            # diagnosticáveis. Escondemos apenas a conversa que contém
            # observação e não contém nenhuma mensagem operacional.
            queryset = queryset.filter(~Exists(observed) | Exists(eligible)).annotate(
                _has_observed=Value(False, output_field=BooleanField()),
                _has_eligible=Exists(eligible),
            )
            visible_messages = visible_messages.filter(automation_eligible=True)
        return queryset.prefetch_related(
            "transport_bindings",
            Prefetch("messages", queryset=visible_messages, to_attr="_visible_messages"),
        )

    # ── Colunas ────────────────────────────────────────────────────────

    @display(description="cliente", ordering="customer_name")
    def who_display(self, obj):
        name = obj.customer_name or "(sem nome)"
        return f"{name} · {obj.phone}" if obj.phone else name

    @display(
        description="estado",
        ordering="state",
        label={"Ativa": "success", "Com a equipe": "warning", "Encerrada": "base"},
    )
    def state_badge(self, obj):
        return _STATE_LABEL.get(obj.state, obj.state)

    @display(description="quem atende")
    def engine_display(self, obj):
        from shopman.storefront.concierge.service import is_kernel

        return "Concierge nova" if is_kernel(obj) else "Concierge antiga"

    @display(
        description="uso",
        label={"Atendimento": "success", "Observação": "info", "Misto": "warning"},
    )
    def usage_badge(self, obj):
        observed = bool(getattr(obj, "_has_observed", False))
        eligible = bool(getattr(obj, "_has_eligible", False))
        if observed and eligible:
            return "Misto"
        if observed:
            return "Observação"
        return "Atendimento"

    @display(description="triagem")
    def triage_display(self, obj):
        """Intenção e urgência da última mensagem, e para onde ela foi."""
        from shopman.storefront.concierge.triage import (
            DEFAULT_LABELS,
            DESTINATION_LABELS,
            URGENCY_LABELS,
        )

        triage = (obj.flags or {}).get("triage") or {}
        if not triage.get("intent"):
            return "Sem triagem"
        intent = DEFAULT_LABELS.get(triage["intent"], triage["intent"])
        urgency = URGENCY_LABELS.get(triage.get("urgency"), triage.get("urgency") or "")
        destination = DESTINATION_LABELS.get(triage.get("destination"), "")
        return f"{intent} · {urgency} · {destination}"

    @display(description="tokens (in / out / cache)")
    def tokens_display(self, obj):
        return f"{obj.input_tokens:,} / {obj.output_tokens:,} / {obj.cache_read_tokens:,}".replace(",", ".")

    @display(description="canais de atendimento")
    def bindings_display(self, obj):
        if obj.pk is None:
            return "—"
        bindings = list(obj.transport_bindings.all())
        if not bindings:
            return "Sem vínculo de atendimento"
        return " · ".join(
            f"{binding.transport_channel} / {binding.provider} ({binding.get_status_display()})" for binding in bindings
        )

    @display(description="pedido vinculado")
    def last_order_display(self, obj):
        return obj.last_order_ref or "—"

    # ── Detalhe ────────────────────────────────────────────────────────

    @display(description="orçamento vigente")
    def quote_display(self, obj):
        if not obj.quote:
            return "—"
        return format_html(
            '<pre class="text-xs whitespace-pre-wrap">{}</pre>',
            json.dumps(obj.quote, ensure_ascii=False, indent=2, default=str),
        )

    @display(description="transcrição")
    def transcript_display(self, obj):
        if obj.pk is None:
            return "—"
        # Objetos vindos do Admin carregam `_visible_messages` conforme a
        # permissão do request. O fallback é deliberadamente restrito.
        rows = getattr(obj, "_visible_messages", None)
        if rows is None:
            rows = list(obj.messages.filter(automation_eligible=True).order_by("id"))
        if not rows:
            return unfold_component(
                "unfold/components/text.html",
                children=str(_("Sem mensagens ainda.")),
                **{"class": "text-base-500"},
            )
        body = format_html_join(
            "",
            '<li class="border-b border-base-200 dark:border-base-700 py-1.5 text-sm">'
            '<span class="font-mono text-base-500">{}</span> '
            "{} "
            '<span class="break-words whitespace-pre-wrap">{}</span>'
            "{}"
            "{}"
            "</li>",
            (
                (
                    m.created_at.strftime("%d/%m %H:%M:%S") if m.created_at else "—",
                    unfold_badge(m.get_kind_display(), _KIND_COLOR.get(m.kind, "base")),
                    message_summary(m),
                    format_html("{}{}{}", processing_badge(m), transport_badge(m), reader_badge(m)),
                    format_html('<span class="block font-mono text-xs text-base-500 break-words">{}</span>', detail)
                    if (detail := reader_detail(m))
                    else "",
                )
                for m in rows
            ),
        )
        return format_html('<ul class="flex flex-col">{}</ul>', body)

    # ── Action ─────────────────────────────────────────────────────────

    def has_return_to_bot_permission(self, request):
        from shopman.storefront.concierge.service import config

        return bool(config().get("human_return_enabled")) and request.user.has_perm("shop.change_conversation")

    @admin.action(description=_("Devolver ao concierge"), permissions=["return_to_bot"])
    def return_to_concierge_selected(self, request, queryset):
        from shopman.storefront.concierge.service import return_to_concierge

        done = 0
        skipped = 0
        for conversation in queryset:
            if conversation.state != Conversation.State.HANDOFF:
                skipped += 1
                continue
            if return_to_concierge(conversation):
                done += 1
            else:
                skipped += 1
        if done:
            messages.success(request, _("%(n)d conversa(s) devolvida(s) ao concierge.") % {"n": done})
        if skipped:
            messages.warning(
                request,
                _(
                    "%(n)d conversa(s) ignorada(s): retorno indisponível ou não confirmado; atendimento humano preservado."
                )
                % {"n": skipped},
            )

    def has_switch_permission(self, request):
        return request.user.has_perm("shop.change_conversation")

    @admin.action(description=_("Atender com a Concierge nova"), permissions=["switch"])
    def attend_with_new(self, request, queryset):
        self._switch(request, queryset, kernel=True)

    @admin.action(description=_("Voltar à Concierge antiga"), permissions=["switch"])
    def attend_with_old(self, request, queryset):
        self._switch(request, queryset, kernel=False)

    def _switch(self, request, queryset, *, kernel):
        """Cada troca começa outra conversa com o mesmo contato; a que não troca diz por quê e fica como estava."""
        from shopman.storefront.conversation import switch

        done = 0
        for conversation in queryset:
            try:
                switch.start_over(conversation, kernel=kernel)
                done += 1
            except switch.CannotSwitch as error:
                messages.warning(request, _("Conversa %(pk)d: %(why)s.") % {"pk": conversation.pk, "why": error})
        if done:
            messages.success(request, _("%(n)d conversa(s) recomeçada(s) com a Concierge escolhida.") % {"n": done})
