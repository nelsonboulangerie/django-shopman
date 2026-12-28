"""As portas da Nice para o framework de comércio conversacional: canal, modelo e posse (N4).

- ``NiceChannel`` (``ChannelPort``): fachada sobre o ``ConversationAdapter`` da conexão do
  WhatsApp. ``normalize`` traduz o envelope de entrada da Concierge (``InboundEvent.as_envelope``)
  em ``InteractionEvent``; ``capabilities()`` traduz as ``ChannelCapabilities`` da conexão. No
  alpha a identidade do evento **não** é verificada (``stable_event_identity_verified=false``),
  e a porta diz isso: o evento sai ``provider_claimed``, nunca ``verified``. Enviar, consultar a
  entrega e pedir transferência estão declarados e **não suportados** aqui: o envio da Nice
  segue pelo caminho legado até o N9, e a sombra (N5) nunca envia.
- ``LocalReader`` (``ModelPort``): o leitor local por regra da Concierge
  (``intents.local_acts``), o mesmo do ``--reader local`` do placar. Nenhuma chamada a modelo,
  custo ``Unavailable`` (nunca zero). ``draft`` e ``score`` não existem (corte C1).
- ``ConversationOwnership`` (``Ownership`` do comércio): o sujeito do contexto confiável é a
  conversa (``conversation:<pk>``); a sacola, o cliente e os pedidos são os dela.

O texto do cliente não passa por aqui: o evento leva só a referência (``message:<pk>``), e o
leitor resolve a referência do lado do Shopman (N23).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from conversational_commerce.contracts import ExposureEvent, InteractionEvent, Producer, Understanding, sha256_hash
from conversational_commerce.ports import Capabilities, Consumption, PortError, TrustedContext
from conversational_commerce.ports.channel import OPERATIONS as CHANNEL_OPERATIONS
from conversational_commerce.ports.model import OPERATIONS as MODEL_OPERATIONS

from shopman.shop.conversational.commerce_read import instant

SUBJECT_PREFIX = "conversation:"
MESSAGE_PREFIX = "message:"
TEXT_PREFIX = "text:"
READER = Producer(name="concierge-local-rules", version="2")
UNAVAILABLE = {"status": "unavailable", "reason": "no_calibration"}

# Ato da Concierge (``intents``) → ato da lista fechada do framework. O que não tem par vira
# ``unknown``: o núcleo nunca recebe ato fora da lista dele (K05).
ACT_MAP = {
    "greet": "greet",
    "thanks": "thank",
    "product_question": "ask_item",
    "order": "change_quantity",
    "hours_delivery": "ask_hours",
    "complaint": "complain",
    "cancel_order": "cancel_order",
    "human": "request_human",
    "order_status": "ask_order",
    "negotiation": "ask_discount",
}


def subject_of(conversation_id: int | str) -> str:
    return f"{SUBJECT_PREFIX}{conversation_id}"


#: A sacola que a conversa ainda não tem: o alvo do primeiro pedido pelo motor. Nasce no efeito.
NEW_CART_PREFIX = "new-cart:"


def new_cart_ref(conversation_id: int | str) -> str:
    return f"{NEW_CART_PREFIX}{subject_of(conversation_id)}"


def open_cart_key(conversation) -> str:
    """A sacola da conversa, se ela ainda está aberta; vazio quando fechou (OC-18: aceita no site, virou pedido).

    Uma regra só para o turno (o alvo do pedido) e para a posse (o que a porta aceita): ao vivo, 02/12, a posse
    aceitava a sacola fechada e negava a nova, e toda referência do turno caía em ``object_forbidden``.
    """
    from shopman.shop.services import cart as cart_service

    key = conversation.session_key
    if not key:
        return ""
    open_cart = cart_service.get_open_session(session_key=key, channel_ref=conversation.channel_ref or "whatsapp")
    return key if open_cart is not None else ""


def _conversation(ctx: TrustedContext):
    from shopman.shop.models import Conversation

    subject = ctx.subject or ""
    if not subject.startswith(SUBJECT_PREFIX):
        return None
    try:
        return Conversation.objects.filter(pk=int(subject[len(SUBJECT_PREFIX):])).first()
    except ValueError:
        return None


class ConversationCartsElsewhere:
    """A sacola que o cliente da conversa tem aberta no site (OC-18), como a porta ``cart_elsewhere`` a pede.

    Lê pelas ferramentas da passagem (``tools.site_cart``: o dono é o ``customer_ref`` da conversa, nunca o
    telefone, X7). ``moved_from_here``: é a sacola que esta conversa mandou e que o site aceitou
    (``transferred_from`` aponta uma sacola desta conversa). ``can_bring``: a ponte ligada e a conversa com a
    autoridade que a passagem pede (X1, ADR-050), a mesma regra da oferta inversa de antes.
    """

    def __init__(self, conversation, channel_ref: str) -> None:
        self.conversation = conversation
        self.channel_ref = channel_ref

    def cart_elsewhere(self, ctx: TrustedContext) -> dict | None:
        from shopman.orderman.models import Session

        from .service import transfer_bridge_channel
        from .tools import ToolContext, site_cart

        conversation = self.conversation
        entry = site_cart(ToolContext(conversation=conversation, channel_ref=self.channel_ref))
        if entry is None:
            return None
        there = Session.objects.filter(session_key=entry.session_key, channel_ref=entry.channel_ref).first()
        origin = ((there.data or {}).get("transferred_from") or {}) if there is not None else {}
        moved = bool(origin.get("channel_ref") == self.channel_ref and Session.objects.filter(
            session_key=str(origin.get("session_key") or ""), channel_ref=self.channel_ref,
            data__concierge__conversation_id=conversation.pk).exists())
        authority = getattr(conversation, "_cart_authority", False) or getattr(conversation, "_commercial_authority",
                                                                                False)
        return {"ref": entry.session_key, "channel": entry.channel_ref,
                "count": {"items": entry.items_count, "lines": entry.lines_count},
                "subtotal": {"price_minor": int(entry.subtotal_q), "currency": "BRL"},
                "can_bring": bool(transfer_bridge_channel() and conversation.customer_ref and authority),
                "moved_from_here": moved}


class ConversationOwnership:
    """A sacola, o cliente e os pedidos da conversa do contexto confiável; de mais ninguém."""

    def cart(self, ctx: TrustedContext) -> str | None:
        conversation = _conversation(ctx)
        return (open_cart_key(conversation) or None) if conversation is not None else None

    def new_cart(self, ctx: TrustedContext) -> str | None:
        """A sacola nova da conversa, enquanto ela não tem nenhuma aberta (nasce no efeito, nunca na leitura)."""
        conversation = _conversation(ctx)
        if conversation is None or open_cart_key(conversation):
            return None
        return new_cart_ref(conversation.pk)

    def customer(self, ctx: TrustedContext) -> str | None:
        conversation = _conversation(ctx)
        return (conversation.customer_ref or None) if conversation is not None else None

    def owns_order(self, ctx: TrustedContext, order_ref: str) -> bool:
        """O mesmo filtro de identidade que o ``order_status`` da Concierge usa."""
        from shopman.orderman.models import Order

        from shopman.shop.services.customer_orders import customer_identity_filter

        conversation = _conversation(ctx)
        if conversation is None or not order_ref:
            return False
        identity = customer_identity_filter(customer_ref=conversation.customer_ref or None,
                                            phone=conversation.phone or None)
        if identity is None:
            return False
        return Order.objects.filter(identity).filter(ref__iexact=order_ref).exists()

    def order_owner(self, ctx: TrustedContext):
        """O cliente e o telefone que o canal transportou: o mesmo par com que o ``order_status`` de hoje acha os
        pedidos. Quem casa o pedido é o Shopman (``customer_identity_filter``); aqui se diz só quem fala."""
        from shopman.shop.conversational.commerce_read import OrderOwner

        conversation = _conversation(ctx)
        if conversation is None or not (conversation.customer_ref or conversation.phone):
            return None
        return OrderOwner(customer_ref=conversation.customer_ref or None, phone=conversation.phone or None,
                          conversation_id=conversation.pk)


def present_order(order) -> dict:
    """A frase do momento do pedido como a página do pedido a diz, e o endereço dela: o mesmo do ``order_status`` de
    hoje (L2 da revisão das Entregas, "Diego vem buscar seu pedido")."""
    from shopman.shop.services.conversation import build_order_conversation
    from shopman.storefront.presentation.order_tracking import build_order_tracking

    from .tools import _storefront_base_url

    promise = build_order_tracking(order).promise
    path = build_order_conversation(order).tracking_url
    return {"title": promise.title, "message": promise.message, "order_url": f"{_storefront_base_url()}{path}"}


#: O estado do envio da Concierge (``OutboundAttempt.State``) no vocabulário da exposição.
EXPOSURE_STATE = {"prepared": "prepared", "executing": "submitted", "accepted": "accepted",
                  "not_applied": "not_applied", "unknown": "unknown", "delivered": "delivered", "read": "read"}
EXPOSURE_PREFIX = "exp-msg-"
REALIZER = Producer(name="concierge-channel", version="1")


@dataclass
class NiceChannel:
    """``ChannelPort`` sobre o adaptador da conexão da Concierge.

    O envio (decisão de 22/11/2026, "o motor fala") passa pelo MESMO caminho da resposta de
    hoje: ``service.send_out_of_turn`` prepara com as regras da casa e a prova de janela, e o
    ``_dispatch_reply`` envia. O texto vem de ``bodies`` (o ``Engine.bodies`` do turno, pelo
    ``body_ref``). A exposição diz o que de fato aconteceu: o hash é o do texto que saiu (as
    regras da casa podem consertar a frase) e o estado é o do transporte.
    """

    adapter: Any
    bodies: Mapping[str, str] | None = None
    #: Os pedidos de transferência do turno (``request_handoff``). A entrega à equipe é a de hoje
    #: (``service.mark_handoff``), feita DEPOIS que o turno do motor fecha: ela sobe a cerca do turno e tira a
    #: conversa da Concierge, e no meio do turno revogaria a resposta que diz ao cliente que a equipe vem.
    handoffs: list[str] | None = None
    PORT = "channel"

    def capabilities(self) -> Capabilities:
        caps = self.adapter.capabilities
        window = caps.response_window
        return Capabilities(
            port="channel", operations=CHANNEL_OPERATIONS,
            unsupported=("request_handoff",),
            guarantees={"stable_event_identity_verified": bool(caps.stable_event_identity_verified),
                        "read_receipts": False, "delivery_receipts": bool(caps.delivery_receipts),
                        "supports_handoff": bool(caps.supports_handoff),
                        "response_window_seconds": int(window.total_seconds()) if window else None,
                        "max_text_chars": int(caps.max_text_chars)})

    def normalize(self, ctx: TrustedContext, raw: Mapping[str, Any], received_at: str) -> InteractionEvent:
        """O envelope da Concierge (``InboundEvent.as_envelope``), com ``message_ref`` opcional."""
        event_id = str(raw.get("event_id") or "")
        verified = bool(self.adapter.capabilities.stable_event_identity_verified)
        # Sem verificação da conexão, o id do provedor é só alegado; sem id, não há identidade.
        identity = ({"id": event_id, "assurance": "verified" if verified and raw.get("event_identity_assurance")
                     == "verified" else "provider_claimed"} if event_id else {"assurance": "none"})
        subject = str(raw.get("subject") or "")
        message_ref = raw.get("message_ref")
        if not event_id and message_ref:
            # O ManyChat não manda id. A mensagem é a que a casa autenticou e gravou, e nunca passa de alegada: é o
            # bastante para a sacola e para o "sim" preso aos termos (ADR-050, §1 e §6). O resto o ponto de efeito recusa.
            identity = {"id": f"{MESSAGE_PREFIX}{message_ref}", "assurance": "provider_claimed"}
        return InteractionEvent(
            # Sem id do provedor, a mensagem gravada: o hash do texto é o mesmo quando o cliente repete a frase.
            id=f"evt-{raw.get('connection_key', 'conn')}-{event_id or message_ref or raw.get('payload_hash') or received_at}",
            tenant=ctx.tenant, environment=ctx.environment, trace_id=f"trace-{event_id or received_at}",
            occurred_at=_iso_instant(raw.get("occurred_at")) or received_at,
            producer={"name": "concierge-channel", "version": "1"},
            channel_binding={"channel": str(raw.get("transport_channel") or "whatsapp"),
                             "conversation_ref": subject or "unknown"},
            actor="customer", event_identity=identity, type="message",
            content_ref=f"{MESSAGE_PREFIX}{message_ref}" if message_ref else None,
            # O telefone do WhatsApp só é transportado; nada promove identidade aqui (P03).
            identity_evidence=[{"kind": "channel_identity", "ref": subject, "assurance": "transported"}]
            if subject else [])

    def send(self, ctx, prepared, idempotency_key):
        from .service import send_out_of_turn

        conversation = _conversation(ctx)
        if conversation is None:
            raise PortError("object_forbidden", "o contexto não é uma conversa da Concierge")
        text = (self.bodies or {}).get(prepared.body_ref)
        if not text:
            raise PortError("invalid_content", f"sem o texto de {prepared.body_ref}: nada foi enviado")
        from shopman.shop.models import Conversation

        # Com a conversa na equipe, só sai o que fala do atendimento humano (``handoff_ack``, o mesmo propósito do
        # aviso de hoje): o aviso do prazo que o encaminhamento prometeu ("te aviso por aqui até…") é isso.
        purpose = "handoff_ack" if conversation.state == Conversation.State.HANDOFF else "reply"
        message = send_out_of_turn(conversation, text, purpose=purpose, send_key=idempotency_key)
        if message is None:
            raise PortError("provider_unavailable", "a conversa não tem entrada por vínculo ativo: nada foi enviado")
        return self._exposure(ctx, message, decision_id=prepared.decision_id, recipient=prepared.recipient)

    def delivery_status(self, ctx, exposure_id):
        from shopman.shop.models import ConversationMessage

        conversation = _conversation(ctx)
        ref = exposure_id[len(EXPOSURE_PREFIX):].split("-", 1)[0] if exposure_id.startswith(EXPOSURE_PREFIX) else ""
        message = (ConversationMessage.objects.filter(pk=int(ref), conversation=conversation).first()
                   if ref.isdigit() and conversation is not None else None)
        if message is None:
            raise PortError("object_forbidden", f"exposição que não é desta conversa: {exposure_id}")
        envelope = message.envelope or {}
        return self._exposure(ctx, message, decision_id=str(envelope.get("decision_id") or ""),
                              recipient=str(envelope.get("recipient") or ""))

    def _exposure(self, ctx, message, *, decision_id: str, recipient: str) -> ExposureEvent:
        if decision_id and recipient and not (message.envelope or {}).get("decision_id"):
            message.envelope = {**(message.envelope or {}), "decision_id": decision_id, "recipient": recipient}
            message.save(update_fields=["envelope"])
        state = EXPOSURE_STATE.get(str(message.transport_state or ""), "unknown")
        attempts = max(1, message.outbound_attempts.count())
        return ExposureEvent(
            id=f"{EXPOSURE_PREFIX}{message.pk}-{state}", tenant=ctx.tenant, environment=ctx.environment,
            trace_id=f"trace-{decision_id or message.pk}", occurred_at=instant(datetime.now(UTC)),
            producer=REALIZER, decision_id=decision_id or f"message-{message.pk}",
            content_hash=sha256_hash({"text": message.text}), realizer=REALIZER,
            recipient=recipient or "unknown", attempt=attempts, state=state)

    def request_handoff(self, ctx, request):
        """Anota o pedido de transferência; quem transfere é o serviço, ao fechar o turno (``handoffs``)."""
        if self.handoffs is None:
            raise PortError("capability_missing", "canal sem turno do motor: a transferência segue pelo caminho de hoje")
        self.handoffs.append(str(request.reason or "customer_request"))


def _cart_fields(act, text: str) -> dict:
    """O que o ``change_cart`` do framework pede, como a regra local leu: o trecho do produto, o número dito e
    como ele muda a sacola. Qual item é, e o resultado, o motor decide pela porta e pela sacola
    (``engine.reference``, O2). A regra local é a queda quando a IA cai: as palavras dela ficam aqui, na borda.
    """
    from . import answer_reading, order_closing
    from .local_reader import _FULFILLMENT_WORDS, _ORDER_FILLER, _REMOVE_WORDS, _order_qty

    tokens = answer_reading.words(act.span or text)
    qty, relative = _order_qty(act)
    # "retirar" é tirar da sacola só sem dia, hora nem "para retirar" (WP-14, cartão 1).
    removing = bool(set(tokens) & _REMOVE_WORDS) and not order_closing.fulfillment_cue(act.span or text)
    mention = act.product or " ".join(
        token for token in tokens
        if token not in _ORDER_FILLER and token not in _FULFILLMENT_WORDS and token not in _REMOVE_WORDS
        and token not in answer_reading._NUMBER_WORDS and not any(ch.isdigit() for ch in token) and token != "mais")
    change = "remove_all" if removing else "add" if relative else "set"
    fields: dict = {"change": change}
    if mention.strip():
        fields["mention"] = mention.strip()
    if qty and change != "remove_all":
        fields["quantity"] = str(qty)
    return fields


def _repayment_acts(text: str, allowed: set) -> list[dict]:
    """Pagar de novo ("o pix venceu, manda outro") e montar de novo ("monta de novo") pela regra local (OC-12).

    As mesmas réguas da conversa de hoje (``tools.payment_request``, ``tools.asks_to_repeat``): sem modelo, o
    pedido de pagar ou de remontar não cai em ``unknown``.
    """
    from . import tools

    method = tools.payment_request(text)
    if method is not None and (not allowed or "pay_again" in allowed):
        return [{"act": "pay_again", "fields": {"method": method} if method else {}, "confidence": UNAVAILABLE}]
    if (not allowed or "repeat_order" in allowed) and tools.asks_to_repeat(text, offered=False):
        return [{"act": "repeat_order", "fields": {}, "confidence": UNAVAILABLE}]
    return []


#: As palavras das perguntas "tem X?" e "quanto custa X?" que não são o produto (a queda sem modelo; as palavras ficam
#: na borda).
_ASK_FILLER = frozenset({"tem", "teria", "voces", "vcs", "vc", "ainda", "hoje", "agora", "ha", "algum", "alguma",
                         "existe", "vende", "vendem", "sai", "saiu", "quanto", "custa", "custam", "custaria", "esta",
                         "estao", "ta", "qual", "quais", "preco", "precos", "valor", "valores", "queria",
                         "gostaria", "quero", "saber"})
#: As palavras que fazem da fala uma pergunta de preço, mesmo com verbo de pedido ("queria saber quanto custa...").
_PRICE_WORDS = frozenset({"quanto", "preco", "precos", "valor", "valores"})
#: O que liga a pergunta ao nome e sobra na frente dele ("o preço DO brioche", "quanto É o brioche").
_ASK_LINKS = frozenset({"e", "o", "a", "os", "as", "um", "uma", "de", "do", "da", "dos", "das"})


def _asked_name(words) -> str:
    """Só o nome do produto perguntado, sem as palavras da pergunta."""
    kept = [word for word in words if word not in _ASK_FILLER]
    while kept and kept[0] in _ASK_LINKS:
        kept.pop(0)
    while kept and kept[-1] in _ASK_LINKS:
        kept.pop()
    return " ".join(kept)


def _item_fields(act, text: str) -> dict:
    """O que o ``ask_item`` pede, como a regra local leu: só o trecho do produto ("tem pão francês?"). Qual item é,
    o motor decide pela porta (``engine.reference``, O2), como na leitura pela IA."""
    mention = _asked_name(_cart_fields(act, text).get("mention", "").split())
    return {"mention": mention} if mention else {}


#: O "e" entre dois nomes: "pão de campagne e o folhado de maçã" são dois itens.
_AND_SPLIT = r"\s+e\s+(?:(?:o|a|os|as|um|uma)\s+)?"


def _named_items(span: str, entries) -> list[str]:
    """Os trechos da fala que nomeiam o catálogo, na ordem; vazio: nenhum.

    Ao vivo, 02/12: quando a IA cai, a regra local não lia o nome solto ("campagne!", "chausson!", "pão de campagne e
    o folhado de maçã") e a Nice dizia "não entendi". O trecho nomeia o catálogo quando a porta de leitura o acha pelo
    nome, pelas palavras-chave ou pela descrição (``reference.candidates``), ou o ouve como quase o nome
    (``reference.corrected``): a mesma leitura da via pela IA, sem lista de palavras aqui."""
    from shopman.shop.conversational import reference

    from . import answer_reading

    found = []
    for part in re.split(_AND_SPLIT, span or ""):
        part = re.sub(r"^(?:o|a|os|as|um|uma)\s+", "", part.strip())
        mention = _asked_name(answer_reading.words(part))
        if mention and (reference.candidates(mention, entries) or reference.corrected(mention, entries)):
            found.append(mention)
    return found


class LocalReader:
    """``ModelPort`` pelo leitor local por regra da Concierge: sem modelo, sem custo inventado."""

    PORT = "model"

    def capabilities(self) -> Capabilities:
        return Capabilities(port="model", operations=MODEL_OPERATIONS, unsupported=("draft", "score", "adjudicate"),
                            guarantees={"priced": False, "calls_model": False})

    def interpret(self, ctx: TrustedContext, request) -> tuple[Understanding, Consumption]:
        from . import answer_reading
        from .channel_reading import channel_acts
        from .local_closing import closing_acts
        from .local_reader import local_acts

        if request.request.data_class == "personal":
            raise PortError("object_forbidden", "dado pessoal não vai ao leitor")
        text = resolve_text(request.content_ref)
        allowed = set(request.allowed_acts)
        acts = _repayment_acts(text, allowed)
        if not acts:
            acts = [{**act, "confidence": UNAVAILABLE}
                    for act in closing_acts(text, request.context, allowed)]
        entries, leftover = None, ""
        for act in () if acts else local_acts(text):
            name = ACT_MAP.get(act.act, "unknown")
            said = answer_reading.words(act.span or text)
            if name == "change_quantity" and _PRICE_WORDS & set(said):
                name = "ask_item"
            if allowed and name not in allowed:
                name = "unknown"
            if name in {"unknown", "ask_item"} and said and not _asked_name(said):
                leftover = leftover or name  # só palavras da pergunta ("quanto é", "qual o preço"): o produto está noutro trecho
                continue
            if name in {"unknown", "ask_item"} and (not allowed or "ask_item" in allowed):
                # O trecho que nomeia o catálogo é pergunta pelo item, um por nome ("X e Y" são dois).
                if entries is None:
                    from shopman.shop.conversational.reference import catalog_entries

                    entries = catalog_entries()
                named = _named_items(act.span or text, entries)
                if named:
                    acts.extend({"act": "ask_item", "fields": {"mention": mention}, "confidence": UNAVAILABLE}
                                for mention in named)
                    continue
            fields = _cart_fields(act, text) if name == "change_quantity" else _item_fields(act, text) if (
                name == "ask_item") else {}
            acts.append({"act": name, "fields": fields, "confidence": UNAVAILABLE})
        if leftover and not any(act["fields"].get("mention") for act in acts):
            acts.append({"act": leftover, "fields": {}, "confidence": UNAVAILABLE})
        passage = [act for act in channel_acts(text) if not allowed or act["act"] in allowed]
        if passage:
            # A passagem lida responde sozinha, como respondia antes do motor (OC-18): o resto da fala não
            # vira pedido ("traz a sacola" não é "traz" de produto).
            acts = [{**act, "confidence": UNAVAILABLE} for act in passage]
        now = instant(datetime.now(UTC))
        understanding = Understanding(
            id=f"und-{request.event_id}", tenant=ctx.tenant, environment=ctx.environment,
            trace_id=f"trace-{request.event_id}", occurred_at=now, producer=READER, event_id=request.event_id,
            acts=acts or [{"act": "unknown", "fields": {}, "confidence": UNAVAILABLE}],
            signals={"friction": "unknown", "risk": "unknown"}, reader=READER)
        return understanding, Consumption(model=READER, calls=0, cost={"status": "unavailable",
                                                                       "reason": "no_model_call"})

    def draft(self, ctx, request, plan):
        raise PortError("capability_missing", "a Nice não redige por modelo (corte C1)")

    def score(self, ctx, request):
        raise PortError("capability_missing", "o leitor local não pontua")

    def adjudicate(self, ctx, request):
        raise PortError("capability_missing", "o leitor local não verifica leitura")


def resolve_text(content_ref: str | None) -> str:
    """A referência protegida do conteúdo: ``message:<pk>`` (a mensagem gravada) ou ``text:`` (teste).

    A rajada (``burst:``, várias bolhas numa fala) sai bolha a bolha pelo núcleo, uma por linha.
    """
    from conversational_commerce.workflow import burst

    from shopman.shop.models import ConversationMessage

    if not content_ref:
        return ""
    if content_ref.startswith(burst.PREFIX):
        return burst.read(content_ref, resolve_text)
    if content_ref.startswith(TEXT_PREFIX):
        return content_ref[len(TEXT_PREFIX):]
    if content_ref.startswith(MESSAGE_PREFIX):
        try:
            message = ConversationMessage.objects.filter(pk=int(content_ref[len(MESSAGE_PREFIX):])).first()
        except ValueError:
            return ""
        return message.text if message is not None else ""
    return ""


def shared_location_of(content_ref: str | None) -> bool:
    """A fala é a localização enviada pelo WhatsApp (o pin): o endereço sai dela, nunca de texto digitado."""
    from shopman.shop.models import ConversationMessage

    if not content_ref or not content_ref.startswith(MESSAGE_PREFIX):
        return False
    try:
        message = ConversationMessage.objects.filter(pk=int(content_ref[len(MESSAGE_PREFIX):])).first()
    except ValueError:
        return False
    return message is not None and (message.envelope or {}).get("message_type") == "location"


def _iso_instant(value: Any) -> str | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return instant(moment)


def nice_channel() -> NiceChannel | None:
    """A porta de canal sobre a conexão ativa do WhatsApp, ou ``None`` sem conexão."""
    from .transport import adapter_for_connection, configured_connections

    for connection in configured_connections():
        if connection.channel == "whatsapp":
            adapter = adapter_for_connection(connection)
            if adapter is not None:
                return NiceChannel(adapter)
    return None
