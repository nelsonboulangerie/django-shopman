"""Os executores da Concierge: onde o dinheiro é decidido.

Cada função aqui é determinística e só chama services que já existem: o
catálogo da loja, a disponibilidade do Stockman, a sacola do Orderman, os
slots de retirada, o checkout, o pagamento, o acompanhamento e o access link.
Quem chama é a leitura em partes (``intents.execute``), sempre por ``execute``,
que valida a entrada contra ``INPUT_SCHEMAS``; nenhum preço, saldo, prazo ou
código Pix nasce fora daqui.

Três portões:

- ``review_order`` fecha um ORÇAMENTO e devolve um ``quote_token`` que resume
  sacola + fulfillment + total. ``place_order`` só aceita esse token, e só se
  ele ainda bate com a sacola de agora. Mudou a sacola, mudou o token, e o
  pedido volta para a revisão. O token identifica o resumo; compra exige também
  Message de revisão aceita pelo provider e uma nova entrada explícita do cliente.
- ``place_order`` é idempotente pela chave ``concierge:<conversa>:<token>``:
  repetir a chamada não repete o pedido.
- O código Pix vai numa mensagem SEPARADA, montada pela casa (``extra_replies``),
  para o cliente copiar sem ruído.

Todo resultado é um ``dict`` serializável; erro de negócio vira ``{"ok": False,
"error": código, "message": frase}`` e nunca exceção, para quem chama poder
explicar ao cliente o que faltou.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from datetime import date as date_type
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from functools import wraps

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from shopman.utils.formatting import format_local
from shopman.utils.monetary import format_money

from shopman.shop.models import Conversation, ConversationBinding

logger = logging.getLogger(__name__)

MAX_LINE_QTY = 99
MAX_MENU_ITEMS = 12
MAX_PUBLIC_SEARCH_ITEMS = 3
MAX_PUBLIC_SEARCH_ANSWERS = 2
FULFILLMENT_TYPES = ("pickup", "delivery")
#: O link que leva a sacola (OC-18, §4.4): ela vai junto quando a cliente abre o link; quem
#: diz depois onde ela está é ``cart_moved_away``. Só o fato, sem a consequência (régua KISS
#: do dono, a mesma do OC-16).
CART_GOES_ALONG = "Sua sacola vai junto."

WEB_DESTINATIONS = {
    "menu": "/menu",
    "checkout": "/finalizar",
    "account": "/conta",
    "order": "",  # resolvido em runtime: o acompanhamento do pedido mais recente
}
PAYMENT_LABELS = {
    "pix": "Pix",
    "card": "Cartão (link seguro)",
    "cash": "Dinheiro",
}


@dataclass
class ToolContext:
    """O que as ferramentas sabem sobre a conversa, e o que devolvem à casa."""

    conversation: Conversation
    #: Canal comercial: pricing, estoque, fulfillment e pedido.
    channel_ref: str
    #: Origem causal opaca: auditoria e integrações, nunca política comercial.
    provider: str = ""
    account: str = ""
    transport_channel: str = ""
    connection_key: str = ""
    #: Texto humano deste turno, capturado pelo servidor. Uma consulta refinada
    #: por quem chama pode refiná-lo, nunca apagar uma parte da pergunta original.
    customer_text: str = ""
    #: A fala como o cliente escreveu, quando ``customer_text`` é a busca já corrigida
    #: ("campagne" para "pão champagne"). Só desempata nomes, nunca acha item sozinha.
    spoken_text: str = ""
    extra_replies: list[str] = field(default_factory=list)
    handoff: bool = False
    handoff_reason: str = ""
    #: O aviso do handoff montado pela casa (motivo + "já chamei a equipe").
    handoff_ack: str = ""
    order_ref: str = ""
    rendered_results: list[str] = field(default_factory=list)


# ── Helpers ───────────────────────────────────────────────────────────


def _quantity_value(value):
    quantity = Decimal(str(value))
    return int(quantity) if quantity == quantity.to_integral_value() else format(quantity.normalize(), "f")


def _money(value_q) -> str:
    return f"R$ {format_money(int(value_q or 0))}"


def _fold(text: str) -> str:
    """Minúsculas sem acento: "Pão" e "pao" são a mesma busca."""
    normalized = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(ch for ch in normalized if not unicodedata.combining(ch)).lower().strip()


def _storefront_ref() -> str:
    return settings.SHOPMAN_STOREFRONT_CHANNEL_REF


def _order_page_path(order) -> str:
    """A página do pedido com a capacidade dele (``/pedido/<ref>~<selo>``, DEV-2026-093).

    O link que a Nice manda abre o pedido no navegador do WhatsApp sem pedir a entrada
    de novo; não abre a conta nem outro pedido.
    """
    from shopman.shop.services import order_view_link

    return order_view_link.path_for(order)


def _order_page_path_for_ref(ref: str) -> str:
    """Idem, a partir do número; pedido que não existe fica com a página comum."""
    from shopman.shop.services.customer_orders import find_order

    order = find_order(str(ref or ""))
    if order is None:
        return f"/pedido/{ref}/"
    return _order_page_path(order)


def _storefront_base_url() -> str:
    return (getattr(settings, "SHOPMAN_STOREFRONT_BASE_URL", "") or "").rstrip("/")


def _catalog_channel_ref(channel_ref: str) -> str:
    """O canal cujo LISTING o concierge lê.

    O listing comercial é explícito. Ausência não autoriza trocar preço/canal
    silenciosamente pelo catálogo da loja online.
    """
    return channel_ref


def _transport_scope(ctx: ToolContext) -> dict[str, str]:
    """Escopo causal do claim; suporta contextos construídos antes do claim."""
    binding = getattr(ctx.conversation, "_binding", None)
    return {
        "provider": ctx.provider or str(getattr(binding, "provider", "") or ""),
        "account": ctx.account or str(getattr(binding, "account", "") or ""),
        "transport_channel": ctx.transport_channel or str(getattr(binding, "transport_channel", "") or ""),
        "connection_key": ctx.connection_key or str(getattr(binding, "connection_key", "") or ""),
    }


def _transport_origin(ctx: ToolContext) -> str:
    channel = _transport_scope(ctx)["transport_channel"]
    if not channel:
        raise ValueError("transport_context_required")
    return channel


def _open_session(ctx: ToolContext):
    from shopman.shop.services import cart as cart_service

    key = ctx.conversation.session_key
    if not key:
        return None
    session = cart_service.get_open_session(session_key=key, channel_ref=ctx.channel_ref)
    if session is None:
        # Sacola fechada ou abandonada por fora (limpeza, commit): esquecer a chave.
        Conversation.objects.filter(pk=ctx.conversation.pk, session_key=key).update(session_key="")
        ctx.conversation.refresh_from_db(fields=["session_key"])
    return session


def may_change(ctx: ToolContext) -> bool:
    return any(getattr(ctx.conversation, name, False) for name in ("_cart_authority", "_commercial_authority"))


def proven(ctx: ToolContext) -> bool:
    """O número desta conversa está provado (ADR-050)? A casa em só leitura tira o poder de mudar, não a prova: ele segue vendo a sacola dele."""
    from .service import _read_only

    return may_change(ctx) or bool((link := getattr(ctx.conversation, "_binding", None)) and link.identity_assurance == "verified_customer" and _read_only(link))


def shown_session(ctx: ToolContext):
    """A sacola que uma leitura pode mostrar. Sem o número provado, nenhuma: vale o preço do visitante da Loja."""
    return _open_session(ctx) if proven(ctx) else None


def _ensure_session(ctx: ToolContext):
    """A sacola aberta desta conversa, criando se preciso.

    A sessão nasce no canal do concierge, carimbada com a conversa e com o
    cliente (nome, telefone, ref), e presa ao telefone: uma sacola aberta por
    telefone no canal, como no site.
    """
    session = _open_session(ctx)
    if session is not None:
        return session

    from shopman.shop.services import cart as cart_service
    from shopman.shop.services import sessions

    conversation = ctx.conversation
    session, key = cart_service.get_or_create_session(
        session_key=None,
        channel_ref=ctx.channel_ref,
        origin_channel=_transport_origin(ctx),
    )
    ops = [{"op": "set_data", "path": "concierge", "value": {"conversation_id": conversation.pk}}]
    customer = {
        k: v
        for k, v in {
            "name": conversation.customer_name,
            "phone": conversation.phone,
            "ref": conversation.customer_ref,
        }.items()
        if v
    }
    if customer:
        ops.append({"op": "set_data", "path": "customer", "value": customer})
    session = sessions.modify_session(session_key=key, channel_ref=ctx.channel_ref, ops=ops)
    if conversation.phone:
        sessions.assign_phone_handle(session_key=key, channel_ref=ctx.channel_ref, phone=conversation.phone)
    conversation.session_key = key
    conversation.save(update_fields=["session_key", "updated_at"])
    return session


def _set_session_data(ctx: ToolContext, session_key: str, values: dict):
    from shopman.shop.services import sessions

    ops = [{"op": "set_data", "path": path, "value": value} for path, value in values.items()]
    return sessions.modify_session(session_key=session_key, channel_ref=ctx.channel_ref, ops=ops)


def _line_for_sku(session, sku: str) -> dict | None:
    """A linha do SKU SEM escolha no produto.

    A concierge não escolhe sabor nem adicional (Fase 1): a linha que o cliente
    montou com escolha na loja não é dela para mudar pelo SKU.
    """
    from shopman.shop import product_options

    wanted = _fold(sku)
    for item in session.items or []:
        if _fold(item.get("sku", "")) == wanted and not product_options.own_options(
            product_options.line_options(item)
        ):
            return item
    return None


def _availability_label(item) -> str:
    """O rótulo como a loja o mostra (``tileBadge`` do storefront-nuxt).

    O item que espera fornada diz QUANDO fica pronto, com a frase da promessa do
    servidor (``presentation/promise``); "Lista de espera" só sobra sem promessa.
    """
    from shopman.shop.projections.types import Availability

    promise = getattr(item, "promise", None)
    if item.availability == Availability.PLANNED_OK and promise is not None and promise.text:
        return promise.text
    return item.availability_label


def _item_payload(item) -> dict:
    adjustment = item.quote.adjustments[0] if item.quote.adjustments else None
    return {
        "sku": item.sku,
        "name": item.name,
        "price": _money(item.quote.final_unit_price_q),
        "price_q": int(item.quote.final_unit_price_q),
        "availability": str(item.availability),
        "availability_label": _availability_label(item),
        "available_qty": item.available_qty,
        "can_order": bool(item.can_add_to_cart),
        "description": item.short_description or "",
        "promotion": (str(adjustment.badge_label or adjustment.label) if adjustment else ""),
        "unit": item.unit_weight_label or "",
        "collection": item.category or "",
        "keywords": list(item.tags or ()),
    }


def _catalog_item(ctx: ToolContext, sku: str):
    from shopman.storefront.presentation.catalog import build_catalog_items_for_skus

    ref = _catalog_channel_ref(ctx.channel_ref)
    session = shown_session(ctx)  # o que a sacola já segura não faz o item parecer esgotado para ela
    items = build_catalog_items_for_skus([sku], channel_ref=ref, session=session)
    if items:
        return items[0]
    # Tolerância a caixa: o cliente digita "cr", o SKU é "CR".
    try:
        from shopman.offerman.models import Product

        product = Product.objects.filter(sku__iexact=sku).first()
    except Exception:
        logger.debug("concierge.catalog_item: busca por sku degradada", exc_info=True)
        product = None
    if product is None:
        return None
    items = build_catalog_items_for_skus([product.sku], channel_ref=ref, session=session)
    return items[0] if items else None


def _cart_payload(ctx: ToolContext, session) -> dict:
    from shopman.shop.projections.cart import build_cart

    cart = build_cart(session.session_key, ctx.channel_ref)
    data = session.data or {}
    fulfillment = _fulfillment_payload(data)
    payload = {
        "empty": cart.is_empty,
        "count": _quantity_value(cart.count),
        "lines": [
            {
                "sku": line.sku,
                "name": line.name,
                "qty": _quantity_value(line.qty),
                "unit_price": _money(line.unit_price_q),
                "line_total": _money(line.line_total_q),
                "is_available": line.is_available,
                "available_qty": _quantity_value(line.available_qty) if line.available_qty is not None else None,
                "planned_for_date": line.planned_for_date,
                "discount": line.discount_name or "",
            }
            for line in cart.lines
        ],
        "subtotal": _money(cart.subtotal_q),
        "discount_total": _money(cart.discount_total_q) if cart.discount_total_q else "",
        "delivery_fee": (
            ("grátis" if cart.delivery_is_free else _money(cart.delivery_fee_q))
            if cart.delivery_fee_q is not None
            else ""
        ),
        "delivery_out_of_zone": bool(cart.delivery_zone_error),
        "total": _money(cart.grand_total_q),
        "total_q": int(cart.grand_total_q),
        "fulfillment": fulfillment,
        "order_notes": str(data.get("order_notes") or ""),
        "can_checkout": bool(cart.can_checkout),
        "checkout_block_reason": cart.checkout_block_reason or "",
    }
    if cart.minimum_order is not None:
        payload["minimum_order"] = _progress_payload(cart.minimum_order)
    suggestions_on = bool((getattr(settings, "SHOPMAN_CONCIERGE", {}) or {}).get("suggest_add_ons"))
    if suggestions_on and cart.upsell is not None and not (ctx.conversation.flags or {}).get("suggestion_offered"):
        payload["suggestion"] = _upsell_payload(cart.upsell)
    return payload


def _progress_payload(progress) -> dict:
    out = {}
    for name in ("threshold_q", "remaining_q", "reached", "label", "message"):
        value = getattr(progress, name, None)
        if value is None:
            continue
        out[name.replace("_q", "")] = _money(value) if name.endswith("_q") else value
    return out


def _upsell_payload(upsell) -> dict:
    out = {}
    for name in ("sku", "name", "price_display", "message", "label"):
        value = getattr(upsell, name, None)
        if value:
            out["price" if name == "price_display" else name] = value
    return out


def _fulfillment_payload(data: dict) -> dict:
    fulfillment_type = str(data.get("fulfillment_type") or "")
    slot_ref = str(data.get("delivery_time_slot") or "")
    return {
        "type": fulfillment_type,
        "date": str(data.get("delivery_date") or ""),
        "slot_ref": slot_ref,
        "slot_label": _slot_label(fulfillment_type, slot_ref),
        "address": str(data.get("delivery_address") or ""),
    }


def _slot_label(fulfillment_type: str, slot_ref: str) -> str:
    """O rótulo da janela como o cliente lê no WhatsApp.

    Um resolvedor só (``fulfillment_window.window_label``), pelas DUAS grades.
    Partir o ref no hífen para a entrega dava "slot às 09" — o canônico de uma
    encomenda de entrega vazando como texto. Quem decide é a FORMA do ref, não
    o tipo de recebimento.
    """
    if not slot_ref:
        return ""
    from shopman.shop.services.fulfillment_window import window_label

    try:
        return window_label(slot_ref, for_customer=True) or slot_ref
    except Exception:
        logger.debug("concierge.slot_label degraded slot=%s", slot_ref, exc_info=True)
        return slot_ref


def _quote_token(session) -> str:
    """Resumo estável de sacola + fulfillment + total. Mudou algo, muda o token.

    A quantidade entra pelo valor (``json_quantity``), não pelo texto do ``Decimal``: a sacola
    na memória diz ``1`` e a relida do banco diz ``1.000``, e são a mesma sacola.
    """
    from shopman.shop.services.order_helpers import json_quantity

    data = session.data or {}
    lines = sorted(
        (
            str(item.get("sku") or ""),
            str(json_quantity(item.get("qty") or 0)),
            int(item.get("line_total_q") or 0),
        )
        for item in (session.items or [])
    )
    seed = {
        "session_key": session.session_key,
        "revision": session.rev,
        "customer": data.get("customer"),
        "coupon_code": data.get("coupon_code"),
        "order_notes": data.get("order_notes"),
        "payment": data.get("payment"),
        "lines": lines,
        "lines_total_q": _lines_total_q(session),
        "delivery_fee_q": data.get("delivery_fee_q"),
        "fulfillment_type": data.get("fulfillment_type"),
        "delivery_date": data.get("delivery_date"),
        "delivery_time_slot": data.get("delivery_time_slot"),
        "delivery_address": data.get("delivery_address"),
    }
    digest = hashlib.sha256(json.dumps(seed, sort_keys=True, default=str).encode()).hexdigest()
    return digest


def _lines_total_q(session) -> int:
    return sum(int(item.get("line_total_q") or 0) for item in (session.items or []))


def _pricing(session) -> dict:
    """De que é feito o preço deste orçamento: a tabela e a promoção de cada item, e o cupom.

    ``given``: o cupom é o desconto que a casa deu nesta conversa.
    """
    from .discount import is_given

    promotions = {row["sku"]: str(row.get("name") or "") for row in ((session.pricing or {}).get("discount") or {}).get("items") or []
                  if row.get("type") != "coupon"}
    items = {str(item["sku"]): item for item in session.items or []}
    return {
        "coupon": str((session.data or {}).get("coupon_code") or ""),
        "given": is_given(session),
        "list_q": {sku: int((item.get("meta") or {}).get("_list_q") or item.get("unit_price_q") or 0) for sku, item in items.items()},
        "promotion": {sku: promotions.get(sku, "") for sku in items},
    }


def _today_iso() -> str:
    return timezone.localdate().isoformat()


def _summary_when(value: str, slot: str) -> str:
    """O dia do resumo como o acompanhamento diz ("segunda-feira, 23/11, a partir das 15h"), nunca a data ISO.

    O nome do dia e a data, não "amanhã": o resumo fica na conversa e é relido depois.
    """
    from django.utils import formats

    day = _parse_date(str(value or ""))
    text = f"{formats.date_format(day, 'l').lower()}, {formats.date_format(day, 'd/m')}" if day else str(value or "")
    from .order_closing import spoken_hours

    slot = spoken_hours(str(slot or "")).strip()
    if slot:
        text = ", ".join(p for p in (text, f"{slot[:1].lower()}{slot[1:]}") if p)
    return text


def cart_day(ctx: ToolContext) -> date_type | None:
    """O dia para o qual a sacola está marcada, quando não é hoje; ``None`` se é hoje ou sem dia."""
    session = shown_session(ctx)
    day = _parse_date(str(((session.data or {}) if session is not None else {}).get("delivery_date") or ""))
    return None if day is None or day <= timezone.localdate() else day


def orderable_on_cart_date(ctx: ToolContext, item, qty) -> bool:
    """O item entra na sacola na data dela? O cartão do catálogo mede AGORA.

    Com a sacola marcada para outro dia ("amanhã às 16h"), quem decide é a fornada dessa data
    (a mesma decisão da reserva, ``availability.decide``), não a vitrine de hoje: o croissant
    esgotado hoje pode estar no forno de amanhã (WP-14, cartão 1). ``qty`` é o total da linha:
    o que a sacola já segura conta a favor dela.
    """
    day = cart_day(ctx)
    if day is None:
        return bool(getattr(item, "can_add_to_cart", False) if not isinstance(item, dict) else item.get("can_order"))
    from shopman.shop.services import availability

    sku = item.get("sku", "") if isinstance(item, dict) else item.sku
    try:
        return bool(availability.decide(
            sku, Decimal(str(qty or 1)), channel_ref=ctx.channel_ref, target_date=day,
            session_key=ctx.conversation.session_key,
        )["approved"])
    except Exception:  # noqa: BLE001 — sem a decisão da data, vale o cartão de agora
        logger.warning("concierge.tools.orderable_on_cart_date_failed sku=%s", sku, exc_info=True)
        return False


def _parse_date(value: str) -> date_type | None:
    try:
        return date_type.fromisoformat(str(value).strip())
    except (TypeError, ValueError):
        return None


def _error(code: str, message: str, **extra) -> dict:
    return {"ok": False, "error": code, "code": code, "outcome": "not_applied", "message": message, **extra}


# ── Ferramentas ───────────────────────────────────────────────────────


_PUBLIC_SEARCH_STOPWORDS = frozenset(
    {
        "algum",
        "alguma",
        "coisa",
        "como",
        "com",
        "das",
        "dos",
        "ela",
        "ele",
        "eles",
        "essa",
        "esse",
        "esta",
        "este",
        "isso",
        "mais",
        "meu",
        "minha",
        "nos",
        "para",
        "pela",
        "pelo",
        "por",
        "pra",
        "pro",
        "qual",
        "que",
        "quero",
        "queria",
        "sua",
        "tem",
        "uma",
        "vcs",
        "voce",
        "voces",
        "vou",
        # A casa inteira, o gesto de aceitar e o "quanto custa" não dizem o assunto: casavam
        # qualquer pergunta frequente que os citasse (pets recebeu o texto do glúten, que
        # diz "Somos uma padaria", e o de pagamento, que diz "aceitamos"; 20/11/2026).
        "aceita",
        "aceitam",
        "aceitar",
        "aceitamos",
        "algo",
        "aqui",
        "casa",
        "custa",
        "custam",
        "loja",
        "padaria",
        "quanto",
        "quanta",
        "sugere",
        "sugerem",
        "sugestao",
        "indica",
        "indicam",
        "recomenda",
        "recomendam",
    }
)
_MENU_OVERVIEW_TERMS = frozenset(
    {"cardapio", "disponivel", "disponiveis", "menu", "opcoes"}
)


#: Como se escreve o que se ouve: "campanha" é "campagne" (o "gn" francês é o nosso "nh"),
#: "ciabata" é "ciabatta", "capuccino" é "cappuccino", "tradição" é "tradition". A chave
#: compara o som, não a letra.
_SOUND_RULES = (("tion", "sao"), ("cao", "sao"), ("gn", "nh"), ("ph", "f"), ("th", "t"), ("ch", "x"), ("sh", "x"),
                ("y", "i"), ("w", "v"), ("qu", "k"), ("c", "k"))

#: A palavra francesa do cardápio que o cliente diz em português: "pão au chocolat" (observação,
#: 19/11/2026) é o "Pain au Chocolat".
_SPOKEN_AS = {"pain": "pao"}


def sound_key(word: str) -> str:
    key = _fold(word)
    for written, spoken in _SOUND_RULES:
        key = key.replace(written, spoken)
    key = re.sub(r"(.)\1+", r"\1", key)  # letra dobrada soa como uma: "baguette", "ciabatta"
    key = re.sub(r"s$", "", key)  # o plural: "croassants" pede o croissant
    return re.sub(r"[eao]$", "", key)  # a vogal final some na fala: "campagne" e "campanha"


def heard(word: str) -> str:
    """A palavra (dobrada, sem acento) como se ouve: sem o plural e, de cinco letras para cima,
    pela chave do som ("baguete" e "baguette" são a mesma). Palavra curta fica no radical: no
    som, "pão" e "pá" seriam uma só."""
    from shopman.storefront.presentation.public_information import word_stem

    stem = word_stem(_SPOKEN_AS.get(word, word))
    return sound_key(stem) if len(stem) >= 5 else stem


def _public_search_terms(query: str) -> tuple[str, ...]:
    """Meaningful normalized words from a natural customer question."""
    return tuple(
        term
        for term in re.findall(r"[a-z0-9]+", _fold(query))
        if len(term) >= 3 and term not in _PUBLIC_SEARCH_STOPWORDS
    )


def search_storefront(ctx: ToolContext, query: str = "") -> dict:
    """One public search across the live menu and the shared shop/FAQ projection.

    A fala original vem no contexto imutável do turno. ``query`` é apenas um
    refinamento opcional para elipses como "ela é vegana?"; nunca substitui o
    que o cliente de fato escreveu. Assim uma frase composta tem uma única
    porta de leitura, mesmo que quem chama consulte somente "entrega".
    """
    from shopman.shop.models import Shop
    from shopman.storefront.presentation.catalog import build_catalog
    from shopman.storefront.presentation.public_information import search_public_faq, word_stem

    from .small_talk import strip_small_talk

    # Cumprimento não é termo de busca: "bom dia, tudo bem?" casava "bom" com
    # "bom para cachorro quente" e "dia" com "todos os dias" (alpha, 03/10/2026).
    search_text = " ".join(
        dict.fromkeys(
            stripped
            for stripped in (strip_small_talk(text) for text in (ctx.customer_text, query) if text)
            if stripped
        )
    )
    needle = _fold(search_text).strip()
    if not needle and any((text or "").strip() for text in (ctx.customer_text, query)):
        # Sobrou só cortesia: nada a buscar. Sem isto a busca vazia viraria o
        # cardápio inteiro.
        return {
            "ok": True, "code": "no_match", "outcome": "read", "found": False, "count": 0,
            "available_count": 0, "items": [], "answers": [], "links": [], "issues": [],
        }
    issues = []
    catalog = None
    ref = _catalog_channel_ref(ctx.channel_ref)
    try:
        # A busca e a sacola dizem o mesmo: o que esta conversa já segura conta a favor dela.
        catalog = build_catalog(channel_ref=ref, session=shown_session(ctx))
    except Exception:
        logger.exception("concierge.search_storefront catalog failed")
        issues.append({"source": "catalog", "code": "unavailable"})

    items = list(catalog.items) if catalog is not None else []
    if needle and items:
        terms = _public_search_terms(needle)
        said_terms = {heard(word) for word in re.findall(r"[a-z0-9]+", _fold(ctx.spoken_text or ""))} | {
            heard(term) for term in terms
        }
        ranked_items = []
        for index, item in enumerate(items):
            haystack = _fold(
                " ".join(
                    [item.name, item.short_description or "", item.category or "", " ".join(item.search_terms or ())]
                )
            )
            # Como se ouve: "baguete" acha a "Baguette", "pão" acha o "Pain".
            haystack_terms = {heard(word) for word in re.findall(r"[a-z0-9]+", haystack)}
            score = sum(1 for term in terms if heard(term) in haystack_terms)
            name = _fold(item.name)
            score += 4 if name and name in needle else 0
            # No empate, o nome vence a palavra-chave: "croissant" é o Croissant antes do Pain
            # au Chocolat, que leva "croissant" só nas palavras-chave.
            name_terms = {heard(word) for word in re.findall(r"[a-z0-9]+", name)}
            named = sum(1 for term in terms if heard(term) in name_terms)
            # Ainda empatados: o nome que a fala inteira mais cita. "pão champagne" busca só
            # "campagne", e o "pão" da fala é o "Pain" do Pain de Campagne.
            said = len(name_terms & said_terms)
            # E ainda: o que não é variante. "campagne" põe o Pain de Campagne antes do Campagne
            # Redondo e do de passas, que levam no nome uma palavra que o cliente não disse.
            extra = len({heard(word) for word in _public_search_terms(name)} - said_terms - {heard("pao")})
            if score:
                ranked_items.append((-score, -named, -said, extra, index, item))
        ranked_items.sort(key=lambda row: (row[0], row[1], row[2], row[3], 0 if row[5].can_add_to_cart else 1, row[4]))
        if ranked_items:
            best_score = -ranked_items[0][0]
            threshold = max(1, best_score - 1)
            items = [item for score, _named, _said, _extra, _, item in ranked_items if -score >= threshold]
        else:
            items = []
    else:
        items.sort(key=lambda item: (0 if item.can_add_to_cart else 1))
    # Com termo de busca, a ordem é a da relevância, e a disponibilidade só desempata (está na chave acima).
    # Reordenar por disponibilidade por cima empurrava o item pedido e esgotado para fora da lista: no ar
    # (30/11/2026), "pão campagne" com o Pain de Campagne esgotado listava Pão Francês e Pain Perdu sem ele.

    # Cada palavra responde uma vez: a que achou produto fica com o catálogo, e
    # só o resto vai às perguntas frequentes. Sem isso "tem croissant hoje?"
    # trazia a explicação do levain (que cita croissant no corpo) junto do preço.
    matched_words = set()
    if needle:
        for item in items:
            matched_words.update(
                word_stem(word) for word in re.findall(r"[a-z0-9]+", _fold(f"{item.name} {item.category or ''}"))
            )
    faq_terms = [term for term in _public_search_terms(search_text) if word_stem(term) not in matched_words]

    try:
        shop = Shop.load()
        faq_query = " ".join(faq_terms)
        answers = (
            search_public_faq(
                faq_query,
                channel_ref=ctx.channel_ref,
                shop=shop,
                limit=MAX_PUBLIC_SEARCH_ANSWERS,
            )
            if faq_query and shop
            else ()
        )
        if shop is None:
            issues.append({"source": "shop", "code": "unavailable"})
    except Exception:
        logger.exception("concierge.search_storefront public information failed")
        shop = None
        answers = ()
        issues.append({"source": "shop", "code": "unavailable"})
    links = []
    if shop and any(answer.ref == "location" for answer in answers) and shop.maps_url:
        links.append({"label": "Como chegar", "url": shop.maps_url})

    terms = set(_public_search_terms(needle))
    # "O que tem disponível?" é a pergunta do cardápio: ela vence a pergunta frequente que
    # por acaso cite a palavra (ensaio do dono, 21/11/2026: saiu "não tenho essa informação").
    if not items and catalog is not None and terms.intersection(_MENU_OVERVIEW_TERMS):
        return {
            **_menu_overview(list(catalog.items), catalog, available_only=True),
            "answers": [],
            "links": [],
            "issues": issues,
            "found": True,
            "code": "catalog_overview",
            "outcome": "partial" if issues else "read",
        }
    if catalog is None and shop is None:
        return _error(
            "public_information_unavailable",
            "Não consegui consultar as informações públicas da loja agora.",
            issues=issues,
        )
    if not items and not answers:
        return {
            "ok": True,
            "code": "no_match",
            "outcome": "read",
            "found": False,
            "count": 0,
            "available_count": 0,
            "items": [],
            "answers": [],
            "links": [],
            "issues": issues,
        }

    payload = {
        "ok": True,
        "count": len(items),
        "available_count": sum(1 for item in items if item.can_add_to_cart),
        "items": [_item_payload(item) for item in items[:MAX_PUBLIC_SEARCH_ITEMS]],
        "truncated": len(items) > MAX_PUBLIC_SEARCH_ITEMS,
        "answers": [
            {"ref": answer.ref, "question": answer.question, "answer": answer.answer}
            for answer in answers
        ],
        "links": links,
        "issues": issues,
        "found": True,
        "code": "partial_results" if issues else "results",
        "outcome": "partial" if issues else "read",
    }
    return payload


def _menu_overview(items: list, catalog, *, available_only: bool) -> dict:
    """Coleções com contagem de disponíveis e exemplos, no lugar de uma fatia cega."""
    by_collection: dict[str, list] = {}
    for item in items:
        by_collection.setdefault(_fold(item.category or ""), []).append(item)
    collections = []
    for cat in catalog.categories:
        ref = getattr(cat, "ref", "") or ""
        label = getattr(cat, "label", "") or getattr(cat, "name", "") or ref
        members = by_collection.get(_fold(label)) or by_collection.get(_fold(ref)) or []
        available = [item for item in members if item.can_add_to_cart]
        if available_only and not available:
            continue
        collections.append(
            {
                "ref": ref,
                "label": label,
                "available_count": len(available),
                "total_count": len(members),
                "examples": [
                    {"sku": item.sku, "name": item.name, "price": _money(item.quote.final_unit_price_q)}
                    for item in (available or members)[:3]
                ],
            }
        )
    available_count = sum(1 for item in items if item.can_add_to_cart)
    if available_only and not available_count:
        # Nada à venda agora (antes de abrir, depois que acabou): dizer isso, e o caminho
        # que existe, em vez de uma lista vazia com "qual dessas opções?".
        return {
            "ok": True,
            "overview": True,
            "available_count": 0,
            "total_count": len(items),
            "collections": [],
            "message": (
                "Neste momento não há produtos disponíveis para hoje. Dá para encomendar para "
                "outro dia: é só me dizer o produto e o dia."
            ),
        }
    return {
        "ok": True,
        "overview": True,
        "available_count": available_count,
        "total_count": len(items),
        "collections": collections,
        "hint": "Para listar itens, chame de novo com o nome ou a coleção em `query`.",
    }


def _open_elsewhere(ctx: ToolContext) -> list[dict]:
    """As sacolas abertas deste cliente nos outros canais (OC-17, C06).

    Só leitura: a Nice diz que a outra sacola existe e não a toca, nem junta com
    esta. O dono é o ``customer_ref`` da conversa (vínculo verificado), nunca o
    telefone (X7).
    """
    from shopman.shop.projections.cart import items_phrase, open_elsewhere

    ref = ctx.conversation.customer_ref if proven(ctx) else ""  # sem o número provado, nem se diz que ela existe
    if not ref:
        return []
    return [
        {
            "channel": entry.channel_ref,
            "where": "no site" if entry.channel_ref == _storefront_ref() else f"no {entry.channel_name}",
            "items": items_phrase(entry),
            "subtotal": _money(entry.subtotal_q),
        }
        for entry in open_elsewhere(ref, ctx.channel_ref)
    ]


def _with_open_elsewhere(ctx: ToolContext, result: dict) -> dict:
    elsewhere = _open_elsewhere(ctx)
    if elsewhere:
        result["open_elsewhere"] = elsewhere
    return result


def view_cart(ctx: ToolContext) -> dict:
    """A sacola desta conversa, com totais e o que falta para fechar."""
    session = shown_session(ctx)
    if session is None and _open_session(ctx) is not None:  # guardada, não vazia
        return _error("identity_required", f"Sua sacola está guardada. Para vê-la, confirme seu acesso pelo site: {public_site_url()}")
    if session is None:
        return _with_open_elsewhere(
            ctx,
            {"ok": True, "empty": True, "count": 0, "lines": [], "total": _money(0), "fulfillment": _fulfillment_payload({})},
        )
    return _with_open_elsewhere(ctx, {"ok": True, **_cart_payload(ctx, session)})


def set_item(ctx: ToolContext, sku: str, qty: int) -> dict:
    """Define a quantidade ABSOLUTA de um produto na sacola (0 remove).

    Reserva estoque pelo caminho da loja; quando não há, devolve o saldo real e
    os substitutos que o Stockman sugere. Preço vem do listing, nunca do texto.
    """
    from shopman.shop.product_options import OptionSelectionError
    from shopman.shop.services import cart as cart_service
    from shopman.shop.services.cart import CartDateMismatchError, CartUnavailableError

    sku = str(sku or "").strip()
    if not sku:
        return _error("missing_sku", "Diga qual produto.")
    from shopman.offerman.models import Product
    from shopman.utils import units
    product = Product.objects.filter(sku__iexact=sku).first()
    if product is None:
        return _error("unknown_sku", "Não encontrei esse produto no cardápio. Escolha um produto disponível.")
    try:
        if isinstance(qty, bool) or not isinstance(qty, (int, float, str, Decimal)):
            raise ValueError
        parsed = units.convert(qty, product.unit, product.unit)
        from shopman.orderman.models import SessionItem
        precision = Decimal(1).scaleb(-SessionItem._meta.get_field("qty").decimal_places)
        if not parsed.is_finite() or parsed < 0 or parsed > MAX_LINE_QTY or parsed != parsed.quantize(precision):
            raise ValueError
        if units.dimension(product.unit) == units.COUNT:
            units_count = units.convert(parsed, product.unit, "un")
            if units_count != units_count.to_integral_value():
                raise ValueError
        qty = parsed
    except (ValueError, InvalidOperation, units.UnitError):
        return _error("invalid_qty", "Informe uma quantidade válida na unidade do produto, entre 0 e 99; zero remove o item.")
    item = _catalog_item(ctx, product.sku)
    if item is None:
        return _error("unknown_sku", "Esse produto não está disponível neste cardápio.")
    sku = item.sku

    session = _ensure_session(ctx)
    existing = _line_for_sku(session, sku)

    if qty == 0:
        if existing is not None:
            cart_service.remove_item(
                session_key=session.session_key, channel_ref=ctx.channel_ref, line_id=existing["line_id"], sku=sku
            )
        session = _open_session(ctx)
        return {"ok": True, "removed": sku, **(_cart_payload(ctx, session) if session else {"empty": True})}

    if not orderable_on_cart_date(ctx, item, qty):
        return _error(
            "unavailable",
            f"{item.name}: {item.availability_label}.",
            sku=sku,
            availability=str(item.availability),
            available_qty=item.available_qty,
            is_paused=bool(item.is_paused),
        )

    try:
        if existing is not None:
            cart_service.update_qty(
                session_key=session.session_key,
                channel_ref=ctx.channel_ref,
                line_id=existing["line_id"],
                qty=qty,
                sku=sku,
            )
        else:
            cart_service.add_item(
                session_key=session.session_key,
                channel_ref=ctx.channel_ref,
                origin_channel=_transport_origin(ctx),
                sku=sku,
                qty=qty,
                unit_price_q=int(item.quote.final_unit_price_q),
                name=item.name,
            )
    except CartDateMismatchError as exc:
        from shopman.storefront.presentation import present_cart_date_mismatch

        copy = present_cart_date_mismatch(name=item.name, cart_date=exc.cart_date, item_date=exc.item_date)
        return _error(
            exc.error_code,
            copy["detail"],
            sku=sku,
            requested_qty=_quantity_value(qty),
            cart_date=exc.cart_date.isoformat(),
            item_date=exc.item_date.isoformat(),
        )
    except OptionSelectionError as exc:
        # Produto com escolha obrigatória (o sabor do Frappé): a concierge não
        # escolhe pelo cliente. Diz o que falta; a escolha se faz na loja.
        return _error(exc.code, f"{exc.message} Essa escolha se faz pela loja.", sku=sku)
    except CartUnavailableError as exc:
        # ``available_qty`` já é o TETO da linha (o que ela segura + o livre),
        # tanto no ajuste quanto na linha nova: é o que existe para o cliente.
        available_total = Decimal(str(exc.available_qty))
        substitutes = []
        for sub in exc.substitutes or []:
            if isinstance(sub, dict):
                substitutes.append({"sku": sub.get("sku", ""), "name": sub.get("name", sub.get("sku", ""))})
        return _error(
            "insufficient_supply" if not exc.is_paused else "paused",
            (
                f"{item.name}: só há {available_total} agora."
                if available_total
                else f"{item.name}: não está disponível agora."
            ),
            sku=sku,
            requested_qty=_quantity_value(qty),
            available_qty=_quantity_value(available_total),
            is_paused=bool(exc.is_paused),
            planned_for_date=str(getattr(exc, "planned_target_date", "") or ""),
            substitutes=substitutes,
        )
    except Exception:
        logger.exception("concierge.set_item failed sku=%s", sku)
        return _error("cart_error", "Não consegui atualizar a sacola. Suas escolhas foram preservadas; tente consultar a sacola.")

    session = _open_session(ctx)
    return {"ok": True, **_cart_payload(ctx, session)}


def list_fulfillment_slots(ctx: ToolContext, delivery_date: str = "", fulfillment_type: str = "pickup") -> dict:
    """Dias e horários em que a casa consegue entregar/servir esta sacola."""
    from shopman.shop.services.business_calendar import available_dates
    from shopman.shop.services.channel_policy import resolve_channel_policy
    from shopman.storefront.services.pickup_slots import (
        annotate_delivery_windows_for_checkout,
        annotate_slots_for_checkout,
    )

    if fulfillment_type not in resolve_channel_policy(ctx.channel_ref).fulfillment_types:
        label = "entrega" if fulfillment_type == "delivery" else "retirada"
        return _error("fulfillment_unavailable", f"Este canal não oferece {label}.")

    session = shown_session(ctx)
    skus = [str(item.get("sku")) for item in (session.items or [])] if session else []
    when = delivery_date or _today_iso()
    day = _parse_date(when)
    if day is None:
        return _error("invalid_date", "Data inválida. Use AAAA-MM-DD.")

    try:
        dates = [d.isoformat() for d in available_dates(max_count=5)]
    except Exception:
        logger.debug("concierge.available_dates degraded", exc_info=True)
        dates = []

    payload: dict = {"ok": True, "date": when, "available_dates": dates}
    if fulfillment_type == "delivery":
        # A mesma grade anotada do checkout: o horário que começa antes de o item
        # ficar pronto ou antes do prazo de aceite da loja sai indisponível, com o
        # motivo (#3266), em vez de oferecido e recusado depois.
        try:
            windows = annotate_delivery_windows_for_checkout(
                skus, delivery_date=when, channel_ref=ctx.channel_ref,
            ).get("windows") or []
        except Exception:
            logger.debug("concierge.delivery_slots degraded", exc_info=True)
            windows = []
        payload["delivery_slots"] = [
            {
                "ref": window.get("ref"),
                "label": window.get("label"),
                "available": bool(window.get("enabled")),
                "reason": window.get("reason") or "",
            }
            for window in windows
        ]
        return payload

    annotated = annotate_slots_for_checkout(skus, delivery_date=when, channel_ref=ctx.channel_ref)
    payload["pickup_slots"] = [
        {
            "ref": slot.get("ref"),
            "label": slot.get("label"),
            "available": bool(slot.get("enabled")),
            "reason": slot.get("reason") or "",
            "is_earliest": bool(slot.get("is_earliest")),
        }
        for slot in annotated.get("pickup_slots", [])
    ]
    payload["earliest_slot_ref"] = annotated.get("earliest_slot_ref") or ""
    return payload


def set_fulfillment(
    ctx: ToolContext,
    fulfillment_type: str,
    delivery_date: str = "",
    slot_ref: str = "",
    address: str = "",
    tax_id: str = "",
    use_shared_location: bool = False,
    street: str = "",
    street_number: str = "",
    complement: str = "",
    neighborhood: str = "",
    postal_code: str = "",
    city: str = "",
    state: str = "",
    use_saved_address: bool = False,
    saved_address_label: str = "",
    list_saved_addresses: bool = False,
    saved_address_pk: int | None = None,
) -> dict:
    """Retirada ou entrega, quando, e (na entrega) onde. Valida como o checkout do site.

    Na entrega, ``tax_id`` é o CPF/CNPJ PEDIDO para a nota (``fiscal.tax_id``),
    opcional: sem ele a nota sai presencial, consumidor não identificado
    (decisão do dono, 13/10/2026). Informado e inválido, a porta do pedido
    recusa (``DeliveryFiscalIdentityRule``). Vazio não apaga o que já foi informado.

    O endereço é montado na conversa (``concierge/address.py``): pelo
    endereço do cadastro do cliente (``use_saved_address``, o padrão, ``saved_address_label``,
    ou ``saved_address_pk``, o endereço exato que o motor ofereceu e o cliente aceitou), pela localização enviada no WhatsApp
    (``use_shared_location``), pelo texto (``address``) ou pelas partes ditas
    depois (rua, número, complemento, bairro, CEP, cidade, UF), por cima do
    que já está na sacola. O resultado traz ``address_question``: o que ainda
    falta perguntar, pela régua da nota.

    Entrega pedida sem endereço nenhum, por quem tem endereço cadastrado, não
    grava nada: devolve a OFERTA do endereço padrão (``saved_address_offer``),
    para o cliente responder antes de qualquer pergunta.
    """
    from shopman.shop.policies.preorder_date import preorder_date_errors
    from shopman.shop.services import cart as cart_service
    from shopman.storefront.services.pickup_slots import validate_pickup_slot_selection

    fulfillment_type = str(fulfillment_type or "").strip().lower()
    if fulfillment_type not in FULFILLMENT_TYPES:
        return _error("invalid_fulfillment", "Escolha retirada (pickup) ou entrega (delivery).")
    from shopman.shop.services.channel_policy import resolve_channel_policy

    if fulfillment_type not in resolve_channel_policy(ctx.channel_ref).fulfillment_types:
        label = "entrega" if fulfillment_type == "delivery" else "retirada"
        return _error("fulfillment_unavailable", f"Este canal não oferece {label}.")

    session = _open_session(ctx)
    if session is None:
        return _error("no_cart", "Escolha os itens antes da entrega ou retirada.")
    when = str(delivery_date or "").strip() or _today_iso()
    day = _parse_date(when)
    if day is None:
        return _error("invalid_date", "Data inválida. Use AAAA-MM-DD.")

    errors: dict[str, str] = {}
    errors.update(
        preorder_date_errors(
            when,
            cart_lines=list(session.items or []),
            channel_ref=ctx.channel_ref,
            session_key=session.session_key,
        )
    )

    values: dict = {"fulfillment_type": fulfillment_type, "delivery_date": when, "delivery_time_slot": ""}
    structured = None
    base_revision = session.rev
    slot_ref = str(slot_ref or "").strip()

    if fulfillment_type == "pickup":
        # Retirada não leva o CPF da entrega: a nota do balcão só sai com CPF
        # quando a pessoa pede, e aqui ninguém pediu para a retirada.
        values["fiscal"] = {}
        if slot_ref:
            skus = [str(item.get("sku")) for item in (session.items or [])]
            error = validate_pickup_slot_selection(
                slot_ref, delivery_date=when, cart_skus=skus, channel_ref=ctx.channel_ref,
            )
            if error:
                errors["delivery_time_slot"] = error
            else:
                values["delivery_time_slot"] = slot_ref
        values["delivery_address"] = ""
        values["saved_address_id"] = None
    else:
        tax_digits = "".join(ch for ch in str(tax_id or "") if ch.isdigit())
        if tax_digits:
            from shopman.utils.documents import is_valid_tax_id

            from shopman.shop.services.delivery_fiscal_identity import TAX_ID_INVALID_MESSAGE

            if is_valid_tax_id(tax_digits):
                values["fiscal"] = {"tax_id": tax_digits}
            else:
                errors["fiscal_tax_id"] = TAX_ID_INVALID_MESSAGE
        from shopman.storefront.concierge import address as delivery_address

        address = " ".join(str(address or "").split()).strip()
        parts = {
            "street": street, "street_number": street_number, "complement": complement,
            "neighborhood": neighborhood, "postal_code": postal_code, "city": city, "state": state,
        }
        pin = None
        if use_shared_location:
            pin = _shared_location(ctx)
            if pin is None:
                return _error(
                    "no_shared_location",
                    "Não recebi sua localização por aqui. Pode enviar pelo clipe do WhatsApp (Localização) "
                    "ou escrever o endereço com rua, número, bairro e CEP?",
                )
        said_parts = any(str(v or "").strip() for v in parts.values())
        wants_saved = pin is None and not address and (
            use_saved_address or str(saved_address_label or "").strip() or saved_address_pk is not None)
        data = session.data or {}
        current = data.get("delivery_address_structured") if data.get("fulfillment_type") == "delivery" else None
        asks_nothing = pin is None and not address and not said_parts and not current and not wants_saved
        saved_list: list = []
        saved_choice = None
        if list_saved_addresses or wants_saved or asks_nothing:
            # Só o cadastro do cliente desta conversa, com a identidade ainda válida.
            _assert_authority(ctx, for_mutation=False)
            saved_list = delivery_address.saved_addresses(ctx.conversation.customer_ref)
        if list_saved_addresses or wants_saved:
            if not saved_list:
                return _error(
                    "no_saved_address",
                    "Não há endereço no seu cadastro. Pode enviar a localização pelo WhatsApp ou escrever "
                    "rua, número, bairro e CEP.",
                )
            if saved_address_pk is not None:
                # O endereço exato, do cadastro DESTE cliente; nunca "o padrão" escolhido aqui.
                saved_choice = next((saved for saved in saved_list if saved.pk == saved_address_pk), None)
            else:
                saved_choice = delivery_address.pick_saved(saved_list, saved_address_label) if wants_saved else None
            if saved_choice is None:
                if list_saved_addresses and not wants_saved:
                    prefix = ""
                elif len(delivery_address.matching_saved(saved_list, saved_address_label)) > 1:
                    prefix = "Encontrei mais de um endereço assim no seu cadastro. "
                else:
                    prefix = "Não achei esse endereço no seu cadastro. "
                return _saved_addresses_result("saved_addresses", prefix + delivery_address.saved_listing(saved_list), saved_list)
        if asks_nothing and saved_list:
            return _saved_addresses_result("saved_address_offer", delivery_address.saved_offer(saved_list), saved_list)
        if saved_choice is not None or pin is not None or address or said_parts:
            # O endereço do cadastro só vale INTEIRO: completado ou trocado na
            # conversa, o pedido leva o endereço novo (e o checkout o cadastra).
            values["saved_address_id"] = saved_choice.pk if saved_choice is not None and not said_parts else None
        if asks_nothing:
            errors["delivery_address"] = (
                "Qual é o endereço da entrega? Pode enviar a localização pelo WhatsApp ou escrever "
                "rua, número, bairro e CEP."
            )
        else:
            try:
                if saved_choice is not None:
                    current = delivery_address.from_saved(saved_choice)
                if saved_choice is not None and not said_parts:
                    # Inteiro, com o texto do cadastro: o pedido reconhece o
                    # endereço como o mesmo e não cadastra uma cópia.
                    structured = current
                else:
                    structured = delivery_address.compose(current=current, pin=pin, text=address, parts=parts)
            except delivery_address.AddressNotLocated:
                # Sem coordenada não há taxa honesta: o motor de faixas precisa da
                # distância, e cobrar "taxa padrão" por um endereço que não se sabe
                # onde fica é chute com dinheiro. Falha fechado e pede o que resolve.
                return _error(
                    "address_not_located",
                    "Não consegui localizar esse endereço para calcular a entrega. Confira a rua, o número "
                    "e o bairro, ou envie sua localização pelo WhatsApp.",
                    address=address,
                )
            values["delivery_address"] = structured["formatted_address"]
        if slot_ref:
            from shopman.shop.services.fulfillment_window import delivery_window_error
            from shopman.storefront.services.pickup_slots import acceptance_slot_error

            slot_error = delivery_window_error(day, slot_ref) or acceptance_slot_error(
                day, slot_ref, ctx.channel_ref,
            )
            if slot_error:
                errors["delivery_time_slot"] = slot_error
            else:
                values["delivery_time_slot"] = slot_ref

    if errors:
        return {"ok": False, "error": "validation", "errors": errors, "message": " ".join(errors.values())}

    from shopman.orderman.models import Session
    with transaction.atomic():
        locked = Session.objects.select_for_update().get(pk=session.pk)
        if locked.rev != base_revision or locked.state != "open":
            return _error("revision_conflict", "A sacola mudou. Confira as escolhas atuais antes de alterar a entrega.")
        _assert_authority(ctx, for_mutation=CART_LEVEL)
        cart_service.set_delivery_draft(
            session_key=session.session_key, channel_ref=ctx.channel_ref,
            fulfillment_type=fulfillment_type, delivery_address_structured=structured,
        )
        session = _set_session_data(ctx, session.session_key, values)
    payload = _cart_payload(ctx, session)
    result = {"ok": True, **payload}
    if fulfillment_type == "pickup" and not values.get("delivery_time_slot"):
        result["pickup_slots"] = list_fulfillment_slots(ctx, when).get("pickup_slots", [])
    if fulfillment_type == "delivery" and payload.get("delivery_out_of_zone"):
        result["message"] = "Esse endereço está fora da nossa área de entrega."
    elif fulfillment_type == "delivery" and structured:
        from shopman.storefront.concierge import address as delivery_address

        result["address_missing"] = delivery_address.missing_words(structured)
        result["address_question"] = delivery_address.question(structured, from_pin=pin is not None)
    return result


def _saved_addresses_result(code: str, message: str, saved_list: list) -> dict:
    """Oferta ou lista do cadastro: nada gravado, só a frase ao cliente.

    Quem chama recebe os rótulos para repassar a escolha em
    ``saved_address_label``; o cliente recebe a frase (``render_result``).
    """
    from shopman.storefront.concierge import address as delivery_address

    return {
        "ok": True, "code": code, "message": message,
        # Sem etiqueta, o endereço é chamado pela rua (#2775).
        "saved_address_labels": [delivery_address.saved_name(saved) for saved in saved_list],
    }


def _shared_location(ctx: ToolContext) -> tuple[float, float] | None:
    """A última localização (pin) que o cliente mandou NESTA conversa.

    O servidor lê a coordenada do envelope da entrada (``transport``);
    ninguém a digita. ``None`` quando não houve pin.
    """
    from shopman.shop.models import ConversationMessage as Message

    inbound = Message.objects.filter(
        conversation=ctx.conversation, kind=Message.Kind.INBOUND, envelope__message_type="location",
    )
    limit = getattr(ctx.conversation, "_inbound_max_id", None)
    if limit is not None:
        inbound = inbound.filter(pk__lte=limit)
    message = inbound.order_by("-pk").first()
    location = (message.envelope or {}).get("location") if message is not None else None
    if not isinstance(location, dict):
        return None
    latitude, longitude = location.get("latitude"), location.get("longitude")
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (latitude, longitude)):
        return None
    return float(latitude), float(longitude)


def review_order(ctx: ToolContext, payment_method: str = "", order_notes: str | None = None) -> dict:
    """O orçamento: recap completo, o que falta e o token que autoriza o pedido."""
    from shopman.shop.policies.order_payment import conversation_payment_methods, sole_payment_method
    from shopman.shop.policies.preorder_date import preorder_date_errors

    session = _open_session(ctx)
    if session is None or not (session.items or []):
        return _with_open_elsewhere(
            ctx, {"ok": True, "ready": False, "missing": ["items"], "message": "A sacola está vazia."}
        )

    from shopman.shop.services import cart as cart_service
    if order_notes is not None:
        if not isinstance(order_notes, str) or len(order_notes) > 300:
            return _error("invalid_input", "A observação deve ter até 300 caracteres.")
        session = _set_session_data(ctx, session.session_key, {"order_notes": " ".join(order_notes.split())})
    methods = conversation_payment_methods(ctx.channel_ref)
    selected = payment_method or (session.data or {}).get("payment", {}).get("method") or sole_payment_method(methods)
    if selected and selected not in methods:
        return _error("invalid_payment_method", "Escolha uma forma de pagamento disponível.")
    if selected:
        session = _set_session_data(ctx, session.session_key, {"payment": {"method": selected}})
    else:
        session = cart_service.reprice(session_key=session.session_key, channel_ref=ctx.channel_ref)
    payload = _cart_payload(ctx, session)
    data = session.data or {}
    missing: list[str] = []
    if not selected:
        missing.append("payment_method")
    if not payload["can_checkout"]:
        missing.append(payload["checkout_block_reason"] or "cart")
    fulfillment_type = str(data.get("fulfillment_type") or "")
    if fulfillment_type not in FULFILLMENT_TYPES:
        missing.append("fulfillment_type")
    elif fulfillment_type == "pickup" and not data.get("delivery_time_slot"):
        missing.append("delivery_time_slot")
    elif fulfillment_type == "delivery":
        if not data.get("delivery_address"):
            missing.append("delivery_address")
        if data.get("delivery_zone_error"):
            missing.append("delivery_out_of_zone")
    if fulfillment_type == "delivery":
        missing.extend(_delivery_fiscal_missing(ctx, session))
        from shopman.storefront.concierge import address as delivery_address

        structured = data.get("delivery_address_structured") or {}
        if data.get("delivery_address"):
            words = delivery_address.missing_words(structured)
            if words:
                # A entrega pelo WhatsApp fecha com o endereço inteiro (decisão do
                # dono, 25/09): com nota ou sem, o entregador precisa do número.
                if "delivery_address_details" not in missing:
                    missing.append("delivery_address_details")
                payload["address_missing"] = words
    if not ctx.conversation.phone:
        missing.append("customer_phone")
    if data.get("delivery_date"):
        date_errors = preorder_date_errors(
            str(data["delivery_date"]),
            cart_lines=list(session.items or []),
            channel_ref=ctx.channel_ref,
            session_key=session.session_key,
        )
        if date_errors:
            missing.append("delivery_date")
            payload["date_error"] = " ".join(date_errors.values())

    methods = conversation_payment_methods(ctx.channel_ref)
    result = {
        "ok": True,
        "ready": not missing,
        "missing": missing,
        **payload,
        "payment_methods": [{"ref": m, "label": PAYMENT_LABELS.get(m, m)} for m in methods],
        "payment_method": selected,
    }
    # Fora do ``payload``: o resumo (e o orçamento que ele grava) é só desta sacola.
    _with_open_elsewhere(ctx, result)
    if payload.get("suggestion"):
        # Uma sugestão por CONVERSA. Medido em 04/09: Pain Grillé num recap, Água no
        # seguinte; a regra do prompt ("uma vez, nunca de novo") precisa do código.
        flags = dict(ctx.conversation.flags or {})
        flags["suggestion_offered"] = True
        ctx.conversation.flags = flags
        ctx.conversation.save(update_fields=["flags", "updated_at"])
    if not missing:
        token = _quote_token(session)
        previous = ctx.conversation.quote or {}
        if previous.get("token") == token:
            code = offered_quote_code(ctx.conversation, token)  # o mesmo orçamento, o mesmo código
        else:
            # Resumo novo nunca repete o código do anterior desta conversa (#3291): com o mesmo
            # código, o "confirmo" do resumo antigo confirmaria o novo.
            code = quote_code(token, avoid=offered_quote_code(ctx.conversation, previous["token"])
                              if previous.get("token") else "")
        ctx.conversation.quote = {
            "token": token,
            "code": code,
            "session_key": session.session_key,
            "customer_ref": ctx.conversation.customer_ref,
            "phone": ctx.conversation.phone,
            "snapshot": payload,
            "revision": session.rev,
            "payment_method": selected,
            "total_q": int(payload["total_q"]),
            "lines_total_q": _lines_total_q(session),
            "pricing": _pricing(session),
            "issued_at": timezone.now().isoformat(),
            "validity": "session_open_and_current_policy",
        }
        ctx.conversation.save(update_fields=["quote", "updated_at"])
        result["quote_token"] = token
        if not getattr(ctx.conversation, "_commercial_authority", False):
            # Sem identificador de mensagem (ADR-050), o "sim" não prova que veio depois
            # deste resumo: a confirmação leva o código deste orçamento.
            result["quote_code"] = code
    return result


def _delivery_fiscal_missing(ctx: ToolContext, session) -> list[str]:
    """O que falta para a nota da entrega sair — a régua da porta do pedido.

    ``fiscal_tax_id``: o CPF ou CNPJ informado não confere; pedir de novo
    (ou seguir sem ele) e gravar com set_fulfillment.
    ``delivery_address_details``: o endereço dito na conversa não tem rua,
    número, bairro, cidade, estado e CEP separados, que a nota exige; o
    concierge pergunta o que falta (``set_fulfillment`` com as partes).
    """
    from shopman.shop.services import delivery_fiscal_identity as identity

    order = identity.order_view(
        data=session.data or {}, channel_ref=ctx.channel_ref, total_q=_lines_total_q(session),
    )
    missing: list[str] = []
    for gap in identity.delivery_fiscal_gaps(order):
        code = "fiscal_tax_id" if gap.field == identity.TAX_ID_FIELD else "delivery_address_details"
        if code not in missing:
            missing.append(code)
    return missing


def _assert_authority(ctx: ToolContext, *, for_mutation=True):
    from shopman.storefront.concierge import service
    current = service.assert_turn_authority(ctx.conversation, for_mutation=for_mutation)
    if (current.customer_ref, current.phone, current.channel_ref) != (ctx.conversation.customer_ref, ctx.conversation.phone, ctx.channel_ref):
        raise service.TurnRevoked("identity_changed")
    return current


def _occurred_after_offer(message, offered) -> bool:
    from django.utils.dateparse import parse_datetime

    envelope = message.envelope or {}
    raw = envelope.get("occurred_at")
    if not raw or envelope.get("occurred_at_assurance") != "verified":
        return False
    try:
        occurred_at = parse_datetime(str(raw))
    except (TypeError, ValueError):
        return False
    return bool(occurred_at is not None and timezone.is_aware(occurred_at) and occurred_at > offered.created_at)


def _confirmation(ctx: ToolContext, token: str):
    from shopman.shop.models import ConversationMessage as Message
    offered = Message.objects.filter(
        conversation=ctx.conversation, kind=Message.Kind.REPLY,
        transport_state="accepted", envelope__quote_token=token,
    ).order_by("-pk").first()
    if offered is None:
        return None
    inbound = Message.objects.filter(
        conversation=ctx.conversation, kind=Message.Kind.INBOUND, pk__gt=offered.pk,
    )
    limit = getattr(ctx.conversation, "_inbound_max_id", None)
    if limit is not None:
        inbound = inbound.filter(pk__lte=limit)
    messages = list(inbound.order_by("pk"))
    if not messages:
        return None
    # Correção no mesmo envio ou outra intenção intermediária invalida o aceite.
    for message in messages:
        envelope = message.envelope or {}
        if (
            envelope.get("version") != 3
            or envelope.get("event_identity_assurance") != "verified"
            or not envelope.get("event_id")
            or not _occurred_after_offer(message, offered)
        ):
            return None
        if _fold(message.text).rstrip(".! ") not in {"sim", "confirmo", "pode confirmar", "confirmar pedido", "sim, confirmo"}:
            return None
    return messages[-1]


def quote_code(token: str, *, avoid: str = "") -> str:
    """O código curto deste orçamento (ADR-050): quatro dígitos tirados do ``quote_token``.

    Muda quando a sacola, a entrega ou o pagamento mudam (o token muda). Quatro dígitos de
    tokens diferentes podem coincidir (1 em 10.000), e aí um "sim" ao resumo antigo
    confirmaria o novo (#3291): ``avoid`` é o código do resumo anterior da conversa, e a
    derivação continua, com o número da tentativa como sal, até sair outro. Determinística:
    o mesmo token e o mesmo anterior dão sempre o mesmo código.
    """
    attempt = 0
    while True:
        seed = str(token) if attempt == 0 else f"{token}:{attempt}"
        code = f"{int(hashlib.sha256(seed.encode()).hexdigest(), 16) % 10_000:04d}"
        if code != avoid:
            return code
        attempt += 1


def offered_quote_code(conversation, token: str) -> str:
    """O código oferecido ao cliente para o orçamento ``token``: o gravado com ele na conversa."""
    quote = getattr(conversation, "quote", None) or {}
    if quote.get("token") == token and quote.get("code"):
        return str(quote["code"])
    return quote_code(token)


def _code_confirmation(ctx: ToolContext, token: str):
    """A confirmação sem identificador de mensagem: o cliente devolve o código do resumo.

    Toda mensagem depois do resumo tem de ser a confirmação com o código DESTE orçamento
    ("confirmo 4821" ou só "4821"); outra fala no meio invalida, como no ``_confirmation``.
    Repetida (reenvio), é a mesma confirmação: o pedido é um só pelo ``quote_token``.
    """
    from shopman.shop.models import ConversationMessage as Message

    offered = Message.objects.filter(
        conversation=ctx.conversation, kind=Message.Kind.REPLY,
        transport_state="accepted", envelope__quote_token=token,
    ).order_by("-pk").first()
    if offered is None:
        return None
    inbound = Message.objects.filter(conversation=ctx.conversation, kind=Message.Kind.INBOUND, pk__gt=offered.pk)
    limit = getattr(ctx.conversation, "_inbound_max_id", None)
    if limit is not None:
        inbound = inbound.filter(pk__lte=limit)
    messages = list(inbound.order_by("pk"))
    if not messages:
        return None
    code = offered_quote_code(ctx.conversation, token)
    accepted = {code, f"confirmo {code}", f"confirmar {code}", f"sim {code}", f"sim, {code}", f"sim, confirmo {code}"}
    for message in messages:
        if " ".join(_fold(message.text).rstrip(".! ").split()) not in accepted:
            return None
    return messages[-1]


@dataclass(frozen=True)
class EngineConfirmation:
    """A confirmação do motor no lugar do código (ADR-050, emenda de 24/11/2026).

    O "sim" ao "Posso registrar?" do motor (aprovado pelo dono em 23/11) é preso pelo motor aos termos que o
    cliente viu: a concessão, o hash dos termos, a revisão da sacola e a época de posse, que a guarda do Core
    confere dentro do sítio de efeito. ``quote_token`` é a revisão da casa feita NESSE efeito, depois da guarda.
    ``pk``: a mensagem do cliente que confirmou, para o recibo do pedido (como a do código).
    """

    pk: int | None
    grant_id: str
    quote_token: str


#: A confirmação do motor só existe enquanto o sítio de efeito do motor executa o registro
#: (``effect_site._commit_order``, ``engine_confirmed``). Fora dele, a guarda do ADR-050 fica como está.
_ENGINE_CONFIRMATION: ContextVar[EngineConfirmation | None] = ContextVar("concierge_engine_confirmation", default=None)


@contextmanager
def engine_confirmed(proof: EngineConfirmation) -> Iterator[None]:
    token = _ENGINE_CONFIRMATION.set(proof)
    try:
        yield
    finally:
        _ENGINE_CONFIRMATION.reset(token)


def place_order(ctx: ToolContext, quote_token: str, payment_method: str, order_notes: str = "") -> dict:
    """Compra autorizada por revisão oferecida; recibo e efeito local compartilham commit."""
    from shopman.orderman.models import Order, Session

    from shopman.shop.policies.order_payment import conversation_payment_methods
    from shopman.shop.services import checkout as checkout_service
    from shopman.shop.services import remote_mutations
    from shopman.shop.services.customer_orders import customer_identity_filter
    from shopman.storefront.concierge.service import TurnRevoked

    _assert_authority(ctx, for_mutation=CART_LEVEL)
    conversation = ctx.conversation
    current = Conversation.objects.get(pk=conversation.pk)
    if current.customer_ref != conversation.customer_ref or current.phone != conversation.phone or current.channel_ref != ctx.channel_ref:
        return _error("identity_required", "Confirme seu acesso para continuar este pedido.")
    if not conversation.phone:
        return _error("identity_required", "O pedido precisa de identificação pelo acesso seguro do site.")
    if not isinstance(quote_token, str) or not quote_token or not isinstance(payment_method, str) or not isinstance(order_notes, str):
        return _error("invalid_input", "Confira a revisão e a forma de pagamento.")
    payment_method = payment_method.strip().lower()
    methods = conversation_payment_methods(ctx.channel_ref)
    if payment_method not in methods:
        return _error("invalid_payment_method", "Forma de pagamento indisponível neste canal.")
    if len(order_notes) > 300:
        return _error("invalid_input", "A observação deve ter até 300 caracteres.")
    notes = " ".join(order_notes.split()) or str(((current.quote or {}).get("snapshot") or {}).get("order_notes") or "")
    scope = "concierge.purchase:" + hashlib.sha256(f"{conversation.pk}:{ctx.channel_ref}".encode()).hexdigest()[:40]
    payload = {
        "customer_ref": conversation.customer_ref, "phone": conversation.phone,
        "channel_ref": ctx.channel_ref, "revision": quote_token, "payment_method": payment_method, "notes": notes,
    }
    try:
        receipt = remote_mutations.lookup_idempotent_mutation(
            scope=scope,
            key=quote_token,
            payload=payload,
            allow_changed_payload_after_rejection=True,
        )
        if receipt:
            body = dict(receipt.response_body)
            if not body.get("ok"):
                return body
            identity = customer_identity_filter(customer_ref=conversation.customer_ref or None, phone=conversation.phone)
            if identity is None or not Order.objects.filter(identity, ref=body.get("order_ref")).exists():
                return _error("identity_required", "Confirme seu acesso para consultar este pedido.")
            return _placed_result(ctx, body["order_ref"], payment_method, replayed=True)
    except remote_mutations.RemoteMutationConflict:
        return _error("intent_conflict", "Esta confirmação já foi usada com outras escolhas. Consulte o pedido registrado.")
    except remote_mutations.RemoteMutationInProgress:
        return _error("in_progress", "Sua confirmação está em processamento. Consulte o resultado sem fazer outro pedido.")
    quote = current.quote or {}
    if quote_token != quote.get("token"):
        return _error("quote_stale", "A revisão mudou. Confira a sacola antes de confirmar.")
    if payment_method != quote.get("payment_method"):
        return _error("revision_conflict", "A forma de pagamento mudou. Confira uma nova revisão.")
    if getattr(ctx.conversation, "_commercial_authority", False):
        confirmation = _confirmation(ctx, quote_token)
    else:
        # Sem identificador de mensagem (ADR-050): só o código deste orçamento confirma.
        confirmation = _code_confirmation(ctx, quote_token)
    if confirmation is None:
        # O "sim" do motor (emenda de 24/11): só dentro do sítio de efeito dele, e só para a revisão feita nele.
        proof = _ENGINE_CONFIRMATION.get()
        if proof is not None and proof.quote_token == quote_token:
            confirmation = proof
    if confirmation is None:
        return _error("confirmation_required", "Confira o resumo enviado e confirme o pedido em uma nova mensagem.")
    if quote.get("phone") != current.phone or quote.get("customer_ref") != current.customer_ref:
        return _error("identity_required", "Sua identificação mudou. Confira uma nova revisão.")
    session = _open_session(ctx)
    if session is None or not session.items:
        # O commit do Orderman pode ter vencido e o processo morrido antes de
        # gravar o recibo do orquestrador. A chave canônica recupera esse único
        # pedido mesmo depois de a Session deixar de ser uma sacola aberta.
        session_key = str(quote.get("session_key") or "")
        order_key = hashlib.sha256(f"concierge:{conversation.pk}:{quote_token}".encode()).hexdigest()
        completed = checkout_service.recover_committed_checkout(
            session_key=session_key,
            channel_ref=ctx.channel_ref,
            idempotency_key=order_key,
        )
        if completed is None:
            return _error("no_cart", "Não há sacola aberta. Consulte seus pedidos para recuperar um pedido já registrado.")

        def recover_committed():
            Conversation.objects.filter(pk=conversation.pk).update(
                session_key="",
                last_order_ref=completed.order_ref,
            )
            return {
                "ok": True,
                "code": "order_registered",
                "outcome": "applied",
                "order_ref": completed.order_ref,
                "intent_ref": quote_token,
                "revision": quote_token,
                "confirmation_message_id": confirmation.pk,
            }, 200

        try:
            receipt = remote_mutations.run_idempotent_mutation(
                scope=scope,
                key=quote_token,
                payload=payload,
                execute=recover_committed,
                local_atomic=False,
                in_progress_ttl=timedelta(seconds=30),
            )
        except remote_mutations.RemoteMutationInProgress:
            return _error("in_progress", "Sua confirmação está em processamento. Consulte o resultado sem fazer outro pedido.")
        return _placed_result(ctx, receipt.response_body["order_ref"], payment_method, replayed=True)

    def commit_local():
        with transaction.atomic():
            latest = Conversation.objects.select_for_update().get(pk=conversation.pk)
            if (latest.quote or {}).get("token") != quote_token:
                return _error("revision_conflict", "A revisão mudou. Confira o resumo atual."), 409
            locked = Session.objects.select_for_update().get(pk=session.pk)
            _assert_authority(ctx, for_mutation=CART_LEVEL)
            if locked.state != "open" or quote_token != _quote_token(locked):
                return _error("revision_conflict", "A sacola mudou. Suas escolhas estão preservadas; confira o novo resumo."), 409
            fresh = _cart_payload(ctx, locked)
            if fresh["total_q"] != quote["total_q"]:
                return _error("revision_conflict", "O total mudou; confira a diferença antes de confirmar.", previous_total_q=quote["total_q"], current_total_q=fresh["total_q"]), 409
            from shopman.shop.policies.preorder_date import preorder_date_errors
            errors = preorder_date_errors(str(locked.data.get("delivery_date") or ""), cart_lines=locked.items,
                channel_ref=ctx.channel_ref, session_key=locked.session_key)
            if locked.data.get("fulfillment_type") == "pickup":
                from shopman.storefront.services.pickup_slots import validate_pickup_slot_selection
                slot_error = validate_pickup_slot_selection(locked.data.get("delivery_time_slot", ""),
                    delivery_date=locked.data.get("delivery_date", ""), cart_skus=[str(i.get("sku")) for i in locked.items],
                    channel_ref=ctx.channel_ref)
                if slot_error:
                    errors["delivery_time_slot"] = slot_error
            elif locked.data.get("fulfillment_type") == "delivery" and locked.data.get("delivery_time_slot"):
                from shopman.shop.services.fulfillment_window import delivery_window_error
                from shopman.storefront.services.pickup_slots import acceptance_slot_error
                locked_day = _parse_date(locked.data.get("delivery_date", ""))
                locked_slot = locked.data["delivery_time_slot"]
                if (
                    locked_day is None
                    or delivery_window_error(locked_day, locked_slot)
                    or acceptance_slot_error(locked_day, locked_slot, ctx.channel_ref)
                ):
                    errors["delivery_time_slot"] = "O horário não está mais disponível para entrega."
            if errors:
                return _error("revision_conflict", "A data mudou de disponibilidade. Escolha um horário válido.", errors=errors), 409

            locked_data = dict(locked.data or {})
            data = {key: value for key, value in locked_data.items() if key in {
                "fulfillment_type", "delivery_address", "delivery_address_structured", "delivery_date",
                "delivery_time_slot", "saved_address_id", "order_notes", "is_gift", "recipient",
                "gift_message", "gift_hide_values", "fiscal",
            }}
            data.update(customer={k: v for k, v in {
                "name": latest.customer_name,
                "phone": latest.phone,
                "ref": latest.customer_ref,
            }.items() if v}, payment={"method": payment_method})
            if notes:
                if notes != str(locked_data.get("order_notes") or ""):
                    return _error("revision_conflict", "Inclua a observação na sacola e confira o novo resumo antes de confirmar."), 409
                data["order_notes"] = notes
            session_key = locked.session_key
            expected_revision = locked.rev

        def effect_guard():
            # A conferência acima soltou a trava ao fechar o bloco. O pedido nasce no
            # commit do Orderman: a posse é reconferida ali, na mesma transação (#2625).
            from .effect_authority import lock_turn_authority

            lock_turn_authority(conversation, channel_ref=ctx.channel_ref, level=CART_LEVEL)

        try:
            result = checkout_service.process(
                session_key, ctx.channel_ref, data,
                idempotency_key=hashlib.sha256(f"concierge:{conversation.pk}:{quote_token}".encode()).hexdigest(),
                ctx={"actor": "concierge", "conversation_id": conversation.pk},
                expected_total_q=int(quote["lines_total_q"]), expected_revision=expected_revision,
                expected_grand_total_q=int(quote["total_q"]),
                effect_guard=effect_guard,
            )
        except Exception as exc:
            logger.debug("concierge checkout refused before seal", exc_info=True)
            if getattr(exc, "code", "") == "total_changed":
                return _error(
                    "revision_conflict",
                    "O total mudou. Confira a diferença antes de confirmar.",
                    facts=getattr(exc, "context", {}),
                ), 409
            raise
        Conversation.objects.filter(pk=conversation.pk).update(session_key="", last_order_ref=result.order_ref)
        return {"ok": True, "code": "order_registered", "outcome": "applied", "order_ref": result.order_ref,
            "intent_ref": quote_token, "revision": quote_token, "confirmation_message_id": confirmation.pk}, 200
    try:
        receipt = remote_mutations.run_idempotent_mutation(
            scope=scope,
            key=quote_token,
            payload=payload,
            execute=commit_local,
            local_atomic=False,
            in_progress_ttl=timedelta(seconds=30),
            cache_response=lambda body, code: bool(body.get("ok")) and code < 500,
            allow_changed_payload_after_rejection=True,
        )
    except remote_mutations.RemoteMutationConflict:
        return _error("intent_conflict", "Esta confirmação já tem outras escolhas. Consulte o pedido registrado.")
    except remote_mutations.RemoteMutationInProgress:
        return _error(
            "in_progress",
            "Sua confirmação está em processamento. Consulte o resultado sem fazer outro pedido.",
        )
    except TurnRevoked:
        # A posse mudou antes do efeito: nenhum pedido nasceu, e o turno para aqui
        # (o serviço preserva as entradas para quem assumiu). Não é falha de checkout.
        raise
    except Exception as exc:
        logger.exception("concierge.place_order refused conversation=%s", conversation.pk)
        try:
            recovered = remote_mutations.lookup_idempotent_mutation(
                scope=scope,
                key=quote_token,
                payload=payload,
            )
        except (
            remote_mutations.RemoteMutationConflict,
            remote_mutations.RemoteMutationInProgress,
        ):
            recovered = None
        if recovered and recovered.response_body.get("order_ref"):
            return _placed_result(ctx, recovered.response_body["order_ref"], payment_method, replayed=True)
        from shopman.shop.services.delivery_fiscal_identity import REFUSAL_CODES

        if getattr(exc, "code", "") in REFUSAL_CODES:
            # A porta recusa CPF/CNPJ informado e INVÁLIDO, ou endereço
            # incompleto. CPF em branco passa: a nota sai presencial (ADR-035).
            # Quem chama precisa saber O QUE consertar, não que "não deu".
            return _error(
                exc.code,
                f"{exc.message} Se o CPF ou CNPJ está errado, peça o número certo ao cliente ou siga sem ele "
                "(set_fulfillment com tax_id); se o endereço estiver incompleto, ofereça o site "
                "(send_web_link) ou a retirada.",
            )
        if getattr(exc, "code", "") == "total_changed":
            return _error("revision_conflict", "O total mudou. Confira a diferença antes de confirmar.", facts=getattr(exc, "context", {}))
        from shopman.shop.policies.order_date_before_batch import ORDER_DATE_BEFORE_BATCH

        if getattr(exc, "code", "") == ORDER_DATE_BEFORE_BATCH:
            # Um pedido, uma data: a sacola espera uma fornada que sai depois da
            # data combinada. A mensagem já traz o item e o dia; o conserto é a data.
            return _error(
                exc.code,
                f"{exc.message} Combine a nova data com o cliente (set_fulfillment) e confira o resumo de novo.",
                facts=getattr(exc, "context", {}),
            )
        return _error("checkout_unavailable", "Não consegui concluir a confirmação. Consulte o resultado usando esta mesma confirmação.")
    if not receipt.response_body.get("ok"):
        return receipt.response_body
    conversation.session_key = ""
    return _placed_result(ctx, receipt.response_body["order_ref"], payment_method, replayed=receipt.replayed)


def _placed_result(ctx, order_ref, payment_method, *, replayed=False):
    from shopman.orderman.models import Order
    order = Order.objects.get(ref=order_ref)
    payment = (order.data or {}).get("payment") or {}
    pix_code = str(payment.get("copy_paste") or "").strip()
    if pix_code:
        ctx.extra_replies.append(pix_code)
    ctx.order_ref = order.ref
    pending = payment_method in {"pix", "card"} and not (pix_code or payment.get("checkout_url"))
    return {
        "ok": True, "code": "payment_pending" if pending else "order_registered",
        "outcome": "already_applied" if replayed else ("partial" if pending else "applied"),
        "order_ref": order.ref, "resource_ref": order.ref, "status": order.status,
        "total": _money(order.total_q), "items_count": order.items.count(),
        "tracking_url": f"{_storefront_base_url()}{_order_page_path(order)}",
        "pending_effects": ["payment_setup"] if pending else [],
        "payment": {"method": payment_method, "pix_code_prepared_separately": bool(pix_code),
            "checkout_url": str(payment.get("checkout_url") or ""),
            "expires_at": str(payment.get("expires_at") or ""), "pending_setup": pending},
    }


def order_status(ctx: ToolContext, order_ref: str = "") -> dict:
    """Onde estão os pedidos deste cliente (o último, ou um ref específico)."""
    from shopman.orderman.models import Order

    from shopman.shop.services.conversation import build_order_conversation
    from shopman.shop.services.customer_orders import customer_identity_filter
    from shopman.shop.services.order_composition import effective_total_q

    from . import cancellation

    conversation = ctx.conversation
    identity = customer_identity_filter(
        customer_ref=conversation.customer_ref or None, phone=conversation.phone or None
    )
    if identity is None:
        return {"ok": True, "orders": [], "message": "Ainda não sei quem é o cliente."}

    qs = Order.objects.filter(identity).distinct().order_by("-created_at")
    order_ref = str(order_ref or "").strip()
    if order_ref:
        qs = qs.filter(ref__iexact=order_ref)
    orders = []
    for order in qs[:3]:
        try:
            from shopman.storefront.services.orders import resolve_timeouts_if_due
            resolve_timeouts_if_due(order)
            order.refresh_from_db()
            projection = build_order_conversation(order, channel_ref=ctx.channel_ref)
            # A frase do momento é a MESMA da página do pedido: a projeção de
            # conversa carrega o estado, e o texto ao cliente vem da apresentação
            # da loja (L2 da revisão das Entregas: "Diego vem buscar seu pedido").
            from shopman.storefront.presentation.order_tracking import build_order_tracking

            page_promise = build_order_tracking(order).promise
            day, slot = ((order.data or {}).get(key) or "" for key in ("delivery_date", "delivery_time_slot"))
        except Exception:
            logger.exception("concierge.order_status projection failed order=%s", order.ref)
            return _error("projection_unavailable", "O pedido está registrado, mas não consegui atualizar a consulta. Tente consultar novamente.", resource_ref=order.ref)
        orders.append(
            {
                "order_ref": projection.order_ref,
                "status": projection.order_status,
                "state": projection.state,
                "title": page_promise.title,
                "message": page_promise.message,
                "when": _summary_when(day, _slot_label("", slot) if slot else ""),
                "paid": _paid_word(order),
                **_partly_paid(order),
                "discounted": order.events.filter(type="concierge_discount").exists(),
                "day": str(order.data.get("delivery_date") or ""),
                "delivery": order.data.get("fulfillment_type") == "delivery",
                "items": list(projection.items_summary),
                "total": projection.total_display or _money(effective_total_q(order)),  # a projeção do pagamento não o traz
                "deadline_at": projection.deadline_at,
                "tracking_url": f"{_storefront_base_url()}{projection.tracking_url}",
                "needs_payment": projection.source_projection == "payment",
                # Cancelar é da Loja, e só se oferece aqui se esta conversa pode cancelar.
                "actions": [asdict(action) for action in projection.actions if action.ref != "cancel_order" or cancellation.may_cancel(conversation)],
                "source_projection": projection.source_projection,
                "payment_url": projection.payment_url,
                "requires_payment_gate": projection.requires_payment_gate,
                "supports_access_link": projection.supports_access_link,
                "created_at": format_local(order.created_at, "%d/%m {clock}"),
                "pix_sent_at": _pix_sent_at(conversation, order) if projection.source_projection == "payment" else "",
            }
        )
        orders[-1]["actions"].extend(_amendment_actions(conversation, order))
    if order_ref and not orders:
        return {"ok": True, "orders": [], "message": f"Não achei o pedido {order_ref} para este cliente."}
    return {"ok": True, "orders": orders}


def _paid_word(order) -> str:
    """O pagamento do pedido numa palavra."""
    from shopman.shop.services.payment_status import get_payment_status, has_sufficient_captured_payment

    if get_payment_status(order) == "refunded":
        return "devolvido"
    if has_sufficient_captured_payment(order):
        return "recebido"
    return "não recebido" if order.status in type(order).TERMINAL_STATUSES else "aguardando"


def _partly_paid(order) -> dict:
    """O que já entrou e o que falta, só quando entrou uma parte."""
    from shopman.shop.services import payment

    received, due = payment.captured_balance_q(order), payment.balance_due_q(order)
    partly = received and due and _paid_word(order) == "aguardando"
    return {"received": _money(received) if partly else "", "due": _money(due) if partly else ""}


def _amendment_actions(conversation, order) -> list[dict]:
    """As alterações que a Nice faz neste pedido agora (OC-11), como ações de conversa.

    Só com a autoridade que a ``amend_order`` exige, e só as que o serviço do balcão aceita
    agora (``order_amendment.offered``, X1): a resposta oferece ("Posso…, se quiser"), nunca um endereço.
    """
    if not (getattr(conversation, "_cart_authority", False) or getattr(conversation, "_commercial_authority", False)):
        return []
    from . import order_addition, order_amendment

    try:
        refs = order_amendment.offered(order) + [ref for ref in ("add_item",) if order_addition.offered(conversation, order)]
    except Exception:
        logger.warning("concierge.order_status amendment offer unavailable order=%s", order.ref, exc_info=True)
        return []
    return [
        {"ref": ref, "label": OFFER_GESTURES[ref], "kind": "conversation", "enabled": True, "href": "", "method": ""}
        for ref in refs
    ]


#: Estados de saída em que a mensagem chegou ao fornecedor (``ConversationMessage.transport_state``).
_SENT_STATES = ("accepted", "delivered", "read")


def _pix_sent_at(conversation, order) -> str:
    """Quando este chat recebeu o código Pix VIGENTE do pedido: "às 14h12", ou vazio (OC-10).

    Vale o aviso do pedido gravado na conversa (``notification._note_in_conversation``)
    e a resposta da própria Concierge que já saiu. Código regenerado não conta o velho.
    """
    from django.db.models import Q

    from shopman.shop.models import ConversationMessage
    from shopman.shop.services.notification import ORDER_NOTICE_NOTE

    code = str(((order.data or {}).get("payment") or {}).get("copy_paste") or "").strip()
    if not code or conversation is None or not conversation.pk:
        return ""
    sent = (
        ConversationMessage.objects.filter(conversation=conversation, text__contains=code)
        .filter(
            Q(kind=ConversationMessage.Kind.NOTE, envelope__kind=ORDER_NOTICE_NOTE, envelope__order_ref=order.ref)
            | Q(kind=ConversationMessage.Kind.REPLY, transport_state__in=_SENT_STATES)
        )
        .order_by("-pk")
        .values_list("created_at", flat=True)
        .first()
    )
    if sent is None:
        return ""
    if timezone.localdate(sent) == timezone.localdate():
        return format_local(sent, "às {clock}")
    return format_local(sent, "em %d/%m, às {clock}")


#: Pagar de novo ou de outra forma, como o cliente pede (OC-12): um pedido de pagamento
#: ("manda outro Pix", "o Pix venceu", "tenta de novo", "quero pagar com cartão") e a forma
#: que ele quer, quando diz. Só lê a fala: quem decide o que dá para fazer é a projeção.
_PAYMENT_NOUN = re.compile(r"\b(?:pix|cartao|cartoes|pagamento|pagar|cobranca|codigo|qr)\b")
_PAYMENT_ASK = re.compile(
    r"\b(?:manda|mande|mandar|envia|envie|enviar|reenvia|reenvie|gera|gere|gerar|outro|outra|novo|nova"
    r"|de novo|novamente|troca|troque|trocar|muda|mude|mudar|tenta|tente|tentar|venceu|vencido|vencida"
    r"|expirou|expirado|expirada|recusou|recusado|recusada|nao passou|nao chegou|nao veio"
    r"|quero pagar|prefiro pagar|vou pagar|pagar com|pagar no|pagar por|pagar pelo|pagar pela)\b"
)
#: A forma pedida vem depois da preposição ("pagar COM Pix", "troca o Pix PELO cartão").
_PAYMENT_TARGET = re.compile(r"\b(?:com|por|pelo|pela|para|pra|no|em)\s+(?:o\s+|a\s+|um\s+)?(pix|cartao)\b")
_PAYMENT_FORMS = {"pix": "pix", "cartao": "card"}


def payment_request(text: str) -> str | None:
    """O que o cliente pede para pagar: ``None`` (não pede), ``""`` (a mesma forma) ou a forma.

    A forma é ``"pix"`` ou ``"card"``: a que vem depois de "com/por/para" ("o cartão não
    passou, quero pagar com Pix"), ou a única citada ("o Pix venceu, manda outro").
    """
    folded = _fold(text)
    if not (_PAYMENT_NOUN.search(folded) and _PAYMENT_ASK.search(folded)):
        return None
    targets = _PAYMENT_TARGET.findall(folded)
    if targets:
        return _PAYMENT_FORMS[targets[-1]]
    cited = {form for word, form in _PAYMENT_FORMS.items() if re.search(rf"\b{word}\b", folded)}
    return cited.pop() if len(cited) == 1 else ""


def _payment_entry(ctx: ToolContext, order_ref: str) -> tuple[dict, dict | None]:
    """A consulta (``order_status``) e o pedido de que se fala: o citado, ou o mais recente
    que espera pagamento ou cujo prazo de pagar venceu, ou o mais recente."""
    status = order_status(ctx, order_ref)
    entries = (status.get("orders") or []) if status.get("ok") else []
    entry = next(
        (item for item in entries if item.get("needs_payment") or item.get("state") == "payment_expired"),
        entries[0] if entries else None,
    )
    return status, entry


def _repay_refusal(order, entry: dict, *, want: str, current: str) -> tuple[str, bool]:
    """Por que não dá (a chave de ``REPAY_REFUSED``) e se o pedido ainda pede pagamento.

    Não decide nada novo: lê o estado do pedido, as formas aceitas no canal e o motivo que
    o serviço de pagamento já dá para a troca do cartão por Pix (``pix_switch_blocker``).
    """
    from shopman.orderman.models import Order

    from shopman.shop.config import ChannelConfig
    from shopman.shop.services import payment as payment_service

    cancelled = order.status == Order.Status.CANCELLED
    if entry.get("state") == "payment_expired":
        return ("payment_expired_cancelled" if cancelled else "payment_expired"), False
    if cancelled:
        return "order_cancelled", False
    if payment_service.has_sufficient_captured_payment(order) is True:
        return "already_paid", False
    if (payment_service.get_payment_status(order) or "").lower() == "authorized":
        return "card_authorized", False
    if not entry.get("needs_payment"):
        return "not_awaiting_payment", False
    accepted = {
        str(method or "").lower() for method in ChannelConfig.for_channel(order.channel_ref).payment.available_methods
    }
    if want == "card" and not accepted & payment_service.HOSTED_CHECKOUT_METHODS:
        return "method_not_accepted", True
    if want == "pix" and "pix" not in accepted:
        return "method_not_accepted", True
    if want == "card":
        return "pix_to_card", True
    if want == "pix":
        blocker = payment_service.pix_switch_blocker(order) if current == "card" else ""
        return ("card_to_pix_after_decline" if blocker == "not_declined" else "card_to_pix"), True
    return "not_awaiting_payment", True


def repay_order(ctx: ToolContext, order_ref: str = "", method: str = "") -> dict:
    """Pagar de novo ou de outra forma pela conversa (OC-12), pelo mesmo serviço da página.

    A Nice só faz o que a página do pedido oferece agora (as ações da projeção, X1):

    - ``pay_with_pix`` e o cliente quer Pix: a troca do cartão recusado por Pix
      (``switch_declined_card_to_pix``, ou ``switch_repayment_to_pix`` na espera do novo
      pagamento), o mesmo comando do botão "Pagar com Pix";
    - ``retry_payment``: a conferência que refaz a cobrança que não nasceu
      (``check_payment``), o mesmo comando do "Tentar novamente";
    - cobrança de pé na forma pedida: nada muda, e a resposta traz o mesmo código ou o
      mesmo link (pedir duas vezes não abre outra cobrança, X4).

    Fora disso, a recusa com o motivo. O Pix cujo prazo venceu não renasce: o prazo de
    pagar cancela o pedido (ADR-036, ``handlers/payment_timeout``).
    """
    from shopman.orderman.models import Order

    from shopman.shop.services import payment as payment_service
    from shopman.storefront.services import orders as order_service

    want = {"pix": "pix", "card": "card"}.get(str(method or "").strip().lower(), "")
    status, entry = _payment_entry(ctx, order_ref)
    if entry is None:
        return status
    order = Order.objects.get(ref=entry["order_ref"])
    current = str(((order.data or {}).get("payment") or {}).get("method") or "").lower()
    same_form = want in {"", current} or (want == "card" and current in payment_service.HOSTED_CHECKOUT_METHODS)
    offered = {action.get("ref") for action in entry.get("actions", []) if action.get("enabled")}
    code = "ready"
    _assert_authority(ctx, for_mutation=CART_LEVEL)  # a leitura acima pode ter ido ao provedor: a cobrança só se refaz na vez deste turno
    if not want and offered & {"pay_with_pix", "pay_card", "retry_payment"} == {"pay_with_pix"}:
        want = "pix"  # cartão desligado: "quero pagar" só tem esta saída
    if want == "pix" and "pay_with_pix" in offered:
        if payment_service.awaiting_repayment(order) is not None:
            try:
                payment_service.switch_repayment_to_pix(order)
            except payment_service.RepaymentSwitchRefused as refusal:
                return {"ok": True, "code": "refused", "order_ref": order.ref, "lead": _sentence(refusal.message),
                        "orders": [entry], "payable": False}
        elif not order_service.switch_declined_card_to_pix(order):
            return {"ok": True, "code": "refused", "order_ref": order.ref, "payable": False,
                    "lead": REPAY_REFUSED["card_to_pix"].format(ref=order.ref), "orders": [entry]}
        code = "switched_to_pix"
    elif "retry_payment" in offered and same_form:
        order_service.check_payment(order)
        code = "retried"
    elif not (same_form and offered & {"copy_pix", "pay_card"}):
        reason, still_due = _repay_refusal(order, entry, want=want, current=current)
        lead = REPAY_REFUSED[reason].format(ref=order.ref, method=PAYMENT_FORM_WORDS.get(want, ""))
        if reason in {"payment_expired_cancelled", "payment_expired"} and current == "pix":
            lead = f"{lead} {OLD_PIX_CODE_WARNING}"
        if reason == "payment_expired_cancelled":
            # Variante "oferecer": o pedido vencido não renasce, mas pode ser remontado.
            lead = f"{lead}\n{REPEAT_OFFER}"
        # Recusada a troca, a cobrança que vale continua embaixo (o código ou o link).
        return {"ok": True, "code": reason, "order_ref": order.ref, "lead": lead, "payable": False,
                "orders": [entry] if still_due else [], "order_url": entry["tracking_url"]}
    if code == "ready":
        return {"ok": True, "code": code, "order_ref": order.ref, "lead": "", "orders": [entry], "payable": True}
    status, entry = _payment_entry(ctx, order.ref)
    if entry is None:
        return status
    payable_now = any(
        action.get("enabled") and (action.get("ref") == "pay_card" or str(action.get("value") or "").strip())
        for action in entry.get("actions", [])
    )
    lead = REPAY_DONE[code if payable_now else "still_failing"].format(ref=order.ref)
    return {"ok": True, "code": code, "order_ref": order.ref, "lead": lead, "orders": [entry], "payable": payable_now}


def amend_order(ctx: ToolContext, kind: str = "", order_ref: str = "", code: str = "", **said) -> dict:
    """Alterar o pedido já feito pela conversa (OC-11): remarcar, tirar um item, trocar o endereço.

    Sem ``code``, a prévia: o efeito (horário, item, endereço, taxa, total) e o código de
    confirmação, ou a pergunta do que falta, ou a recusa com o motivo. Com ``code``, aplica
    pelo ``order_edit.edit`` do balcão, se o pedido ainda é o da prévia (X5); a mesma
    confirmação de novo não aplica outra vez (X4). Regra nenhuma mora aqui: a porta, a data,
    a taxa e o dinheiro são do ``order_edit`` (``concierge/order_amendment.py``).
    """
    from . import order_amendment

    return order_amendment.run_tool(ctx, kind=kind, order_ref=order_ref, code=code, **said)


#: "Monta de novo", "repete o pedido": o cliente aceita a oferta de remontar o pedido que
#: venceu sem pagamento (OC-12, variante "oferecer"). Também vale o "sim" logo depois da oferta.
_REPEAT_ASK = re.compile(
    r"\b(?:monta|monte|montar|refaz|refaca|refazer|repete|repita|repetir)\b.{0,24}"
    r"\b(?:de novo|novamente|outra vez|o pedido|mesmo pedido|o mesmo)\b"
    r"|\bmesmo pedido de novo\b"
)
_REPEAT_YES = frozenset({
    "sim", "s", "pode", "pode sim", "sim pode", "sim, pode", "quero", "quero sim", "isso", "por favor",
    "sim por favor", "sim, por favor", "pode montar", "monta", "monte", "claro", "ok", "beleza",
})


def asks_to_repeat(text: str, *, offered) -> bool:
    """O cliente pede para remontar o pedido: pela frase, ou pelo "sim" à oferta da Nice.

    ``offered`` é ``bool`` ou uma função sem argumento (``repeat_was_offered``), chamada
    só quando a fala é um "sim": a conversa não paga a leitura da última resposta à toa.
    """
    folded = " ".join(_fold(text).replace("!", " ").replace(".", " ").split())
    if _REPEAT_ASK.search(folded):
        return True
    return folded in _REPEAT_YES and bool(offered() if callable(offered) else offered)


class _ConversationCart:
    """A sacola da conversa no lugar da sacola da página, para ``add_reorder_items``.

    A recompra é a da loja (``customer_orders.add_reorder_items``: a taxa de entrega não
    volta, o que não se vende mais fica de fora); cada linha entra pelo ``set_item`` da
    conversa, que reserva o estoque e põe o preço de AGORA. A escolha de sabor ou
    adicional não é da Concierge (``_line_for_sku``): a linha com escolha fica de fora.
    """

    def __init__(self, ctx: ToolContext):
        self.ctx = ctx

    def add_item(self, request, *, sku, qty, unit_price_q, name, options):
        from shopman.shop import product_options
        from shopman.shop.services.cart import CartUnavailableError

        if options:
            raise product_options.OptionSelectionError("option_required", "A escolha não vem pela conversa.")
        session = _open_session(self.ctx)
        line = _line_for_sku(session, sku) if session is not None else None
        current = Decimal(str((line or {}).get("qty") or 0))
        result = set_item(self.ctx, sku, int(current + Decimal(str(qty))))
        if not result.get("ok"):
            raise CartUnavailableError(sku, int(qty), 0, False, [], str(result.get("error") or "unavailable"))


def repeat_order(ctx: ToolContext, order_ref: str = "") -> dict:
    """Remontar na sacola o pedido cujo prazo de pagar venceu (OC-12, variante "oferecer").

    Só o pedido que a Nice ofereceu: o mais recente do cliente cancelado pelo prazo de pagar.
    Pelo caminho de recompra da loja, com preço e disponibilidade de agora; o pedido novo
    nasce pelo fechamento de sempre (dia, recebimento, forma e o código de confirmação).
    """
    from shopman.orderman.models import Order

    from shopman.shop.services.customer_orders import add_reorder_items

    _status, entry = _payment_entry(ctx, order_ref)
    if entry is None or entry.get("state") != "payment_expired" or entry.get("status") != Order.Status.CANCELLED:
        return {"ok": True, "code": "not_offered"}
    order = Order.objects.get(ref=entry["order_ref"])
    skipped = add_reorder_items(None, order, cart_service=_ConversationCart(ctx), channel_ref=_catalog_channel_ref(ctx.channel_ref))
    cart = view_cart(ctx)
    if not cart.get("lines"):
        return {"ok": True, "code": "nothing_available", "order_ref": order.ref,
                "lead": REPEAT_NOTHING.format(ref=order.ref)}
    lead = REPEAT_DONE.format(ref=order.ref)
    if skipped:
        lead = f"{lead}\n{REPEAT_SKIPPED.format(items=', '.join(skipped))}"
    return {"ok": True, "code": "repeated", "order_ref": order.ref, "lead": lead, "cart": cart}


def add_to_order(ctx: ToolContext, order_ref: str, sku: str, qty: int) -> dict:
    """Acrescentar a um pedido JÁ FEITO do cliente: só a PERGUNTA, nada muda aqui.

    Pelo mesmo serviço do balcão (``order_addition`` → ``order_edit``). Devolve a
    pergunta de uma linha da casa (itens, pedido, total novo, saldo) ou o motivo
    de não dar com o caminho que existe; a pergunta fica pendente na memória da
    conversa e o "sim" do cliente é aplicado pelo servidor, sem modelo.
    """
    from . import order_addition

    outcome = order_addition.propose(
        ctx.conversation, order_ref=str(order_ref or ""), additions=[{"sku": sku, "qty": qty}]
    )
    if outcome.handoff:
        ctx.handoff = True
        ctx.handoff_reason = outcome.handoff_reason
        ctx.handoff_ack = outcome.text
    return {"ok": True, "code": outcome.code, "message": outcome.text, "pending": outcome.pending}


def last_order(ctx: ToolContext) -> dict:
    """O último pedido do cliente, para o "o de sempre"."""
    from shopman.shop.services.auth import customer_by_ref
    from shopman.shop.services.customer_orders import last_reorder_context

    ref = ctx.conversation.customer_ref
    customer = customer_by_ref(ref) if ref else None
    if customer is None:
        return {"ok": True, "order_ref": "", "items": [], "message": "Sem histórico para este cliente."}
    order_ref, items = last_reorder_context(customer_uuid=customer.uuid, min_days=0)
    if not order_ref:
        return {"ok": True, "order_ref": "", "items": [], "message": "Sem pedido anterior."}
    return {
        "ok": True,
        "order_ref": order_ref,
        "items": [
            {"sku": item.get("sku", ""), "name": item.get("name", ""), "qty": str(Decimal(str(item.get("qty") or 0)))}
            for item in items
        ],
    }


def _full_authority(ctx: ToolContext) -> bool:
    """O turno tem a autoridade comercial completa? Pela mesma régua do guarda, nunca um atalho.

    Só a falta da autoridade comercial vira ``False``; qualquer outra revogação do turno
    (cerca, vínculo, prazo) sobe e o guarda recusa a ferramenta inteira.
    """
    from shopman.storefront.concierge import service

    try:
        _assert_authority(ctx, for_mutation=True)
    except service.TurnRevoked as revoked:
        if str(revoked) != "commercial_authority_missing":
            raise
        return False
    return True


def send_web_link(ctx: ToolContext, destination: str = "menu", order_ref: str = "") -> dict:
    """Acesso ao alvo exato; navegar não implica transferir uma sacola.

    Com a autoridade comercial completa, o link é um acesso à conta (como sempre). Só com a
    autoridade de sacola (a entrada sem identificador de mensagem do ManyChat, ADR-050), a
    Coordenação decidiu na #3529 que o convite com a sacola vale, em três condições:
    (1) o link leva só itens e quantidades e a troca não abre sessão (``items_only`` e
    ``cart_only``: nada de nome, endereço, telefone ou pagamento chega ao site antes da prova
    lá); (2) é o mesmo ``AccessLink`` de uso único e prazo curto do convite de hoje; (3) sai
    só como resposta deste turno, nesta conversa: o guarda (``_assert_authority``) prende a
    cunhagem à cerca do turno e ao vínculo, e a ferramenta não aceita destinatário.
    """
    if destination not in WEB_DESTINATIONS:
        return _error("invalid_input", "Escolha cardápio, conta, sacola ou pedido.")
    full = _full_authority(ctx)
    if not full and destination != "checkout":
        # Só a sacola viaja com a autoridade de sacola; um acesso à conta, nunca.
        return _error("authority_unavailable", "O atendimento automático está pausado. Suas escolhas foram preservadas.")
    path = WEB_DESTINATIONS[destination]
    public_path = path
    if destination == "order":
        if not order_ref:
            available = order_status(ctx)
            if not available.get("ok"):
                return available
            return _error("target_required", "Escolha qual pedido quer abrir.", orders=available.get("orders", []))
        selected = order_status(ctx, order_ref)
        if not selected.get("ok"):
            return selected
        if not selected.get("orders"):
            return _error("not_found", "Não encontrei esse pedido para este acesso.")
        selected_ref = selected['orders'][0]['order_ref']
        path = f"/pedido/{selected_ref}/"
        # Sem a entrada, o link leva a capacidade do pedido (DEV-2026-093): abre o
        # pedido no navegador do WhatsApp e mais nada. Com a entrada, o link de acesso
        # já entra na conta e volta ao pedido pelo caminho limpo.
        public_path = _order_page_path_for_ref(selected_ref)
    public_url = f"{_storefront_base_url()}{public_path}"
    info = _auth_customer_info(ctx)
    if info is None:
        return {"ok": True, "url": public_url, "logged_in": False, "cart_carried": False,
            "message": "Continue pelo site; confirme seu acesso para abrir dados pessoais."}
    if destination == "checkout" and not _transfer_enabled():
        return _error("transfer_disabled", "Sua sacola está preservada aqui. A continuação desta sacola no site ainda não está disponível.")
    from shopman.shop.services import session_transfer

    try:
        from shopman.doorman.models import AccessLink
        from shopman.doorman.services.access_link import AccessLinkService

        # Mint é local. Oferecer não toca a sacola: quem a leva é o aceite, na troca
        # do link (``session_transfer.accept``); até lá ela segue aberta aqui.
        with transaction.atomic():
            current = Conversation.objects.select_for_update().get(pk=ctx.conversation.pk)
            _assert_authority(ctx, for_mutation=True if full else CART_LEVEL)
            metadata = {
                "next": path,
                "conversation_id": ctx.conversation.pk,
                "transport": _transport_scope(ctx),
            }
            carried = None
            if destination == "checkout":
                carried = session_transfer.offer(
                    ctx.channel_ref, current.session_key, _storefront_ref(),
                    customer_ref=current.customer_ref, actor="concierge", items_only=not full,
                )
                metadata[session_transfer.TRANSFER_METADATA_KEY] = carried.as_metadata()
                if not full:
                    metadata[session_transfer.CART_ONLY_METADATA_KEY] = True
            result = AccessLinkService.create_token(info, audience=AccessLink.Audience.WEB_GENERAL,
                source=AccessLink.Source.API, metadata=metadata)
            if result is None or not result.success or not result.url:
                raise ValueError("access_link_unavailable")
        return {"ok": True, "url": result.url, "logged_in": full, "cart_carried": carried is not None,
            "order_ref": order_ref, "resource_ref": carried.offer_id if carried else order_ref,
            "expires_at": str(getattr(result, "expires_at", "") or "")}
    except session_transfer.TransferRefused as refused:
        if refused.code == "no_cart":
            return _error("no_cart", "Não há sacola para transferir. Consulte seus pedidos para continuar uma compra registrada.")
        return _error(refused.code, refused.message)
    except Exception:
        ctx.conversation.refresh_from_db()
        logger.exception("concierge.send_web_link failed")
        return _error("access_unavailable", "Não consegui preparar o acesso. Sua sacola foi preservada; podemos continuar aqui.")


def receive_site_cart(ctx: ToolContext, offer_data) -> dict:
    """A sacola que a cliente mandou da loja chega a esta conversa (OC-16, C02).

    Quem decide tudo é ``session_transfer.accept``: a sacola com dono só vem para o
    dono; a anônima só para quem tem vínculo ``verified_customer``, e passa a ser
    dele no aceite; a revisão da loja mudou ⇒ ``source_changed``; com sacola na
    conversa, os itens entram nela (o mesmo item soma). O mesmo aceite outra vez
    devolve o mesmo recibo (X4). Aqui só se prende à conversa a sacola nova, como
    ``_ensure_session`` prende a que nasce nela.
    """
    from shopman.shop.services import session_transfer, sessions
    from shopman.storefront.concierge import service

    try:
        carried = session_transfer.TransferOffer.from_metadata(offer_data)
    except session_transfer.TransferRefused as refused:
        return _error(refused.code, refused.message)
    if carried.dest_channel != ctx.channel_ref:
        return _error("invalid_offer", session_transfer.REFUSAL_MESSAGES["invalid_offer"])
    binding = getattr(ctx.conversation, "_binding", None)
    verified = bool(
        binding is not None
        and binding.identity_assurance == ConversationBinding.IdentityAssurance.VERIFIED_CUSTOMER
    )
    if not (getattr(ctx.conversation, "_cart_authority", False) or getattr(ctx.conversation, "_commercial_authority", False)):
        # Sem autoridade de sacola neste turno (número não verificado, conexão só leitura):
        # a sacola fica onde está, e a conversa diz isso em vez de calar o turno.
        return _error("not_authorized", session_transfer.REFUSAL_MESSAGES["not_authorized"])
    try:
        with transaction.atomic():
            current = Conversation.objects.select_for_update().get(pk=ctx.conversation.pk)
            _assert_authority(ctx, for_mutation=CART_LEVEL)
            receipt = session_transfer.accept(
                carried,
                dest_context=session_transfer.TransferDestination(
                    customer_ref=current.customer_ref,
                    verified_customer=verified,
                    session_key=current.session_key,
                    origin_channel=_transport_origin(ctx),
                ),
                actor="concierge",
            )
            key = receipt.dest_session_key
            if current.session_key != key:
                customer = {
                    k: v
                    for k, v in {"name": current.customer_name, "phone": current.phone, "ref": current.customer_ref}.items()
                    if v
                }
                session = _open_cart(ctx, key)
                ops = [{"op": "set_data", "path": "concierge", "value": {"conversation_id": current.pk}}]
                if session is not None and customer:
                    merged = {**((session.data or {}).get("customer") or {}), **customer}
                    ops.append({"op": "set_data", "path": "customer", "value": merged})
                if session is not None:
                    sessions.modify_session(session_key=key, channel_ref=ctx.channel_ref, ops=ops)
                    if current.phone:
                        sessions.assign_phone_handle(session_key=key, channel_ref=ctx.channel_ref, phone=current.phone)
                current.session_key = key
                current.save(update_fields=["session_key", "updated_at"])
                ctx.conversation.session_key = key
    except session_transfer.TransferRefused as refused:
        return _error(refused.code, refused.message)
    except service.TurnRevoked:
        raise
    return {
        "ok": True,
        "replayed": receipt.replayed,
        "differences": list(receipt.differences),
        "source_total_q": receipt.source_total_q,
        "dest_total_q": receipt.dest_total_q,
        "resource_ref": receipt.offer_id,
    }


def _open_cart(ctx: ToolContext, session_key: str):
    from shopman.shop.services import cart as cart_service

    return cart_service.get_open_session(session_key=session_key, channel_ref=ctx.channel_ref)


def public_site_url(destination: str = "menu") -> str:
    """O endereço público do site, sem acesso nem sacola: o que se manda sem autoridade comercial."""
    return f"{_storefront_base_url()}{WEB_DESTINATIONS[destination]}"


def _transfer_enabled() -> bool:
    return bool((getattr(settings, "SHOPMAN_CONCIERGE", {}) or {}).get("transfer_enabled", False))


def cart_moved_away(ctx: ToolContext) -> dict | None:
    """A sacola desta conversa que foi para outro canal (OC-18, §4.4), ou ``None``.

    Lê a sacola que a conversa ainda aponta: abandonada pelo aceite da passagem, com
    ``Session.data["transferred_to"]``. Esquece a chave (como ``_open_session`` faria),
    então a conversa diz onde a sacola está UMA vez. ``open`` diz se a sacola do outro
    lado ainda está aberta; fechada (virou pedido, venceu), não há o que dizer dela.
    """
    from shopman.orderman.models import Session

    from shopman.shop.projections.cart import offered_cart

    key = ctx.conversation.session_key
    if not key:
        return None
    source = Session.objects.filter(session_key=key, channel_ref=ctx.channel_ref).exclude(state="open").first()
    moved = (source.data or {}).get("transferred_to") if source is not None else None
    if not isinstance(moved, dict) or not moved.get("channel_ref"):
        return None
    Conversation.objects.filter(pk=ctx.conversation.pk, session_key=key).update(session_key="")
    ctx.conversation.session_key = ""
    channel = str(moved["channel_ref"])
    there = offered_cart(channel, str(moved.get("session_key") or ""))
    site = channel == _storefront_ref()
    found = {"channel": channel, "site": site, "where": "no site" if site else f"no canal {channel}", "open": False}
    if there is not None:
        found.update(open=True, **cart_elsewhere_summary(there))
    return found


def cart_elsewhere_summary(entry) -> dict:
    """Quanto há numa sacola de outro canal, como a Nice diz: ``{"items": "2 itens", "subtotal": "R$ 1,80"}``."""
    from shopman.shop.projections.cart import items_phrase

    return {"items": items_phrase(entry), "subtotal": _money(entry.subtotal_q)}


def site_cart(ctx: ToolContext):
    """A sacola aberta, com itens, que o cliente desta conversa tem no site; ``None`` se não tem.

    Leitura pura (``open_elsewhere``, OC-17): o dono é o ``customer_ref`` da conversa,
    nunca o telefone (X7).
    """
    from shopman.orderman.models import Session

    from shopman.shop.projections.cart import offered_cart, open_elsewhere

    ref = ctx.conversation.customer_ref
    if not ref:
        return None
    site = _storefront_ref()
    found = next((entry for entry in open_elsewhere(ref, ctx.channel_ref) if entry.channel_ref == site), None)
    if found is not None:
        return found
    # A sacola que ESTA conversa mandou ao site só com itens (#3529) chega sem dono, então
    # não aparece pelo cliente: a conversa a acha pelo ``transferred_to`` da sacola dela.
    sent = (
        Session.objects.filter(
            channel_ref=ctx.channel_ref, data__concierge__conversation_id=ctx.conversation.pk,
            data__transferred_to__channel_ref=site,
        )
        .exclude(state="open")
        .order_by("-pk")
        .values_list("data", flat=True)
        .first()
    )
    moved = (sent or {}).get("transferred_to") if isinstance(sent, dict) else None
    return offered_cart(site, str(moved.get("session_key") or "")) if isinstance(moved, dict) else None


def bring_site_cart(ctx: ToolContext) -> dict:
    """A oferta inversa (OC-18, §4.4): a sacola que a cliente tem aberta no site vem para a conversa.

    O mesmo gesto do "Trazer para cá" da loja, do lado da Nice: oferta e aceite no
    mesmo turno, pelo serviço de transferência (``receive_site_cart`` →
    ``session_transfer.accept``), que decide dono, revisão, conflito e reserva. Só a
    sacola com o MESMO dono da conversa (``open_elsewhere`` lê pelo ``customer_ref``,
    nunca pelo telefone, X7).
    """
    from shopman.shop.services import session_transfer

    if not _transfer_enabled():
        return _error("transfer_disabled", "Não consigo trazer a sacola do site agora.")
    entry = site_cart(ctx)
    if entry is None:
        return _error("no_cart", session_transfer.REFUSAL_MESSAGES["no_cart"])
    try:
        carried = session_transfer.offer(
            entry.channel_ref, entry.session_key, ctx.channel_ref, customer_ref=ctx.conversation.customer_ref,
            actor="concierge",
        )
    except session_transfer.TransferRefused as refused:
        return _error(refused.code, refused.message)
    return receive_site_cart(ctx, carried.as_metadata())


def _auth_customer_info(ctx: ToolContext):
    from shopman.shop.services.auth import identity_by_customer_ref

    return identity_by_customer_ref(ctx.conversation.customer_ref)


def notify_when_available(ctx: ToolContext, sku: str) -> dict:
    """Disclosure oferecido e aceite posterior são a prova da inscrição canônica."""
    from shopman.shop.models import ConversationMessage as Message
    from shopman.storefront.services import stock_alerts
    item = _catalog_item(ctx, sku)
    if item is None:
        return _error("unknown_sku", "Não encontrei esse produto no cardápio.")
    text = stock_alerts.STOCK_ALERT_DISCLOSURE
    version = stock_alerts.STOCK_ALERT_DISCLOSURE_VERSION
    token = hashlib.sha256(f"{ctx.conversation.pk}:{item.sku}:{version}:{text}".encode()).hexdigest()
    offered = Message.objects.filter(conversation=ctx.conversation, kind=Message.Kind.REPLY,
        transport_state="accepted", envelope__disclosure__token=token).order_by("-pk").first()
    accepted = None
    if offered:
        messages = Message.objects.filter(conversation=ctx.conversation, kind=Message.Kind.INBOUND, pk__gt=offered.pk)
        limit = getattr(ctx.conversation, "_inbound_max_id", None)
        if limit is not None:
            messages = messages.filter(pk__lte=limit)
        messages = list(messages.order_by("pk"))
        if messages and all(
            (message.envelope or {}).get("version") == 3
            and (message.envelope or {}).get("event_identity_assurance") == "verified"
            and (message.envelope or {}).get("event_id")
            and _occurred_after_offer(message, offered)
            and _fold(message.text).rstrip(".! ")
            in {"sim", "aceito", "quero o aviso", "sim, aceito"}
            for message in messages
        ):
            accepted = messages[-1]
    if accepted is None:
        return {"ok": True, "code": "consent_required", "message": f"Aviso para {item.name}: {text} Deseja receber este aviso?",
            "disclosure": {"sku": item.sku, "text": text, "version": version, "token": token}}
    if not ctx.conversation.phone:
        return _error("identity_required", "Confirme seu contato no site para receber o aviso.")
    from shopman.shop.services.auth import customer_by_ref

    customer = customer_by_ref(ctx.conversation.customer_ref) if ctx.conversation.customer_ref else None
    with transaction.atomic():
        Conversation.objects.select_for_update().get(pk=ctx.conversation.pk)
        _assert_authority(ctx)
        subscription = stock_alerts.subscribe(item.sku, channel_ref=ctx.channel_ref, customer=customer,
            phone=ctx.conversation.phone, disclosure_text=offered.envelope["disclosure"]["text"],
            disclosure_version=offered.envelope["disclosure"]["version"], adult_declared=True)
        if subscription is None:
            return _error("subscribe_failed", "Não consegui registrar o aviso. Suas escolhas estão preservadas.")
        # A inscrição é a fonte de consentimento; Message só liga a prova que o originou.
        envelope = dict(accepted.envelope or {})
        envelope["subscription_ref"] = str(subscription.ref)
        envelope["disclosure_message_id"] = offered.pk
        accepted.envelope = envelope
        accepted.save(update_fields=["envelope"])
    return {"ok": True, "code": "subscribed", "message": f"Aviso de disponibilidade registrado para {item.name}.",
        "resource_ref": str(subscription.ref)}


#: O nível de autoridade da sacola; o mesmo valor de ``service.CART_AUTHORITY`` (ADR-050).
CART_LEVEL = "cart"
#: O que só lê. Não pede autoridade de mudança.
READ_TOOLS = frozenset({"search_storefront", "view_cart", "last_order", "order_status", "list_fulfillment_slots"})
#: Sacola e fechamento pelo código (ADR-050): valem com a autoridade de sacola. O
#: ``place_order`` sem a autoridade completa exige o código do orçamento.
CART_TOOLS = frozenset({"set_item", "set_fulfillment", "review_order", "place_order"})


#: Pagar o próprio pedido de novo ou de outra forma, e remontar na sacola o que venceu sem
#: pagamento (OC-12): a autoridade de sacola basta.
PAYMENT_TOOLS = frozenset({"repay_order", "repeat_order"})
#: Alterar o próprio pedido (OC-11): a autoridade de sacola, com a confirmação pelo código da
#: prévia (ADR-050), como o pedido fechado na conversa.
AMEND_TOOLS = frozenset({"amend_order"})
#: O convite com a sacola (OC-18, decisão da Coordenação na #3529): vale com a autoridade de
#: sacola, mas aí o link só leva itens e quantidades e não abre sessão no site; o resto do
#: ``send_web_link`` (cardápio, conta, pedido: um acesso à conta) pede a autoridade completa,
#: conferida dentro dele.
INVITE_TOOLS = frozenset({"send_web_link"})


def _authority_level(name: str):
    if name in READ_TOOLS:
        return False
    return CART_LEVEL if name in CART_TOOLS | PAYMENT_TOOLS | AMEND_TOOLS | INVITE_TOOLS else True


def _guard(handler):
    @wraps(handler)
    def guarded(ctx, *args, **kwargs):
        level = _authority_level(handler.__name__)
        try:
            _assert_authority(ctx, for_mutation=level)
            if handler.__name__ in {"set_item", "review_order"}:
                from shopman.orderman.models import Session
                with transaction.atomic():
                    current = Conversation.objects.select_for_update().get(pk=ctx.conversation.pk)
                    _assert_authority(ctx, for_mutation=level)
                    ctx.conversation.session_key = current.session_key
                    if current.session_key:
                        Session.objects.select_for_update().filter(session_key=current.session_key, channel_ref=ctx.channel_ref).first()
                    result = handler(ctx, *args, **kwargs)
                    if not result.get("ok"):
                        transaction.set_rollback(True)
                    return result
            return handler(ctx, *args, **kwargs)
        except Exception:
            logger.exception("concierge.command_blocked tool=%s", handler.__name__)
            return _error("authority_unavailable", "O atendimento automático está pausado. Suas escolhas foram preservadas.")
    return guarded


for _name in ("search_storefront", "view_cart", "last_order", "order_status", "list_fulfillment_slots", "set_item", "set_fulfillment", "review_order", "place_order", "add_to_order", "send_web_link", "notify_when_available"):
    globals()[_name] = _guard(globals()[_name])
#: Refazer ou trocar a cobrança do PRÓPRIO pedido é pagar (D3: o número verificado pede,
#: vê os pedidos recentes e paga): vale com a autoridade de sacola, a mesma que fecha o
#: pedido pelo código (ADR-050). Não move dinheiro: só refaz o código ou troca a forma.
repay_order = _guard(repay_order)
#: Alterar o PRÓPRIO pedido (OC-11) é mudar compromisso: a autoridade de sacola, e nada se
#: aplica sem o código da prévia que o cliente viu (ADR-050), conferido na transação.
amend_order = _guard(amend_order)
repeat_order = _guard(repeat_order)


def _display_text(value) -> str:
    """Dado exibido não cria linhas factuais nem links fora de campos de Action.

    Não interpreta frases nem preços: normaliza controles/espaçamento e neutraliza
    URLs em texto livre. Links autorizados usam campos estruturados intactos.
    """
    text = str(value or "")
    text = re.sub(r"(?i)\b(?:[a-z][a-z0-9+.-]*://|www\.)\S+", "[link omitido]", text)
    text = "".join(" " if unicodedata.category(char).startswith("C") else char for char in text)
    return " ".join(text.split())


def _display_name(value) -> str:
    """Nome de catálogo explicitamente citado, distinto da prosa factual."""
    text = _display_text(value).replace("“", "'").replace("”", "'")
    return f"“{text}”"


def _sentence(text) -> str:
    """A frase como sai ao cliente: sem espaço sobrando e com UM fecho ("Preparando…" não vira "Preparando….")."""
    text = " ".join(str(text or "").split())
    if not text:
        return ""
    return text if text[-1] in ".!?…:" else text + "."


#: O código Pix sai SOZINHO na mensagem seguinte (``extra_replies``), para o cliente
#: copiar no WhatsApp sem ruído; esta é a linha que avisa, no pedido e na consulta.
PIX_CODE_FOLLOWS = "Mando o código Pix copia e cola na próxima mensagem."
#: O que este chat já recebeu (OC-10), sozinho ou com o código indo de novo, numa linha só.
PIX_SENT = "Já te mandei o código Pix por aqui {when}."
PIX_SENT_AGAIN = "Já te mandei o código Pix por aqui {when}. Mando de novo na próxima mensagem."


#: O que a Nice faz pela conversa quando a ação da projeção é um comando (POST/API), não
#: uma página: a instrução no lugar do endereço. Ação de comando fora desta lista some da
#: resposta, porque endereço de API não abre como link (X3). Cancelar é a J4 da Nice
#: (``concierge/cancellation.py``, pela mesma régua do site). Tentar pagar de novo e pagar
#: com Pix são a J4 do pagamento (``repay_order``, pelo mesmo serviço dos botões, OC-12).
CONVERSATION_EQUIVALENTS = {
    "cancel_order": "Posso cancelar, se quiser.",
    "retry_payment": "Posso gerar a cobrança de novo, se quiser.",
    "pay_with_pix": "Posso trocar para Pix, se preferir.",
    # As alterações do pedido já feito (OC-11, ``amend_order``), só quando o serviço do
    # balcão aceita agora (``order_amendment.offered``). Juntas, saem numa linha só.
    "reschedule_order": "Posso trocar o dia ou o horário, se quiser.",
    "remove_item": "Posso tirar um item, se quiser.",
    "add_item": "Posso acrescentar um item, se quiser.",
    "change_address": "Posso trocar o endereço da entrega, se quiser.",
}


#: As alterações do pedido já feito (OC-11), como entram na frase quando são mais de uma
#: ("Posso remarcar ou tirar um item, se quiser"; e no motivo que a equipe lê).
AMEND_GESTURES = {
    "reschedule_order": "remarcar",
    "remove_item": "tirar um item",
    "change_address": "trocar o endereço da entrega",
}
#: Cancelar e as alterações, juntos na mesma oferta da consulta.
OFFER_GESTURES = {**AMEND_GESTURES, "add_item": "acrescentar um item", "cancel_order": "cancelar"}
AMEND_OFFER = "Posso {gestures}, se quiser."
AMEND_MODE_WORDS = {"pickup": "retirada", "delivery": "entrega"}
#: A prévia da alteração (OC-11): o efeito em fatos do sistema e o código que confirma.
AMEND_PREVIEW_LEAD = "Confira a alteração do pedido {ref}:"
AMEND_EFFECT = {
    "when": "{mode} passa para {when}.",
    "removed": "Sai do pedido: {items}.",
    "reduced": "{name} passa de {before} para {after}.",
    "address": "Novo endereço: {address}.",
    "fee": "Taxa de entrega: {after} (era {before}).",
    "fee_same": "Taxa de entrega: continua {fee}.",
    "fee_none": "Sem taxa de entrega.",
    "total": "Total: {after} (era {before}).",
    "total_same": "Total: continua {total}.",
    "collect": "A pagar na {mode}: {amount}.",
    # Pix aberto e nada pago: o Pix antigo é cancelado e o novo sai pelo valor novo
    # (decisão do dono, 24/11/2026).
    "new_pix": "O código Pix muda para o novo valor.",
}
AMEND_CONFIRM = "Para confirmar, responda: confirmo {code}"
AMEND_STALE = "O pedido {ref} mudou. Confira de novo:"
AMEND_DONE = {
    "applied": "Pronto, alterei o pedido {ref}.",
    "already_applied": "Essa alteração do pedido {ref} já está feita.",
}
#: O que a Nice pergunta quando falta o que mudar.
AMEND_ASK = {
    "reschedule_order": "Qual horário fica melhor para {day}? {options}",
    "no_slots": "Não tenho horário de {mode} para {day}. Me diga outro dia (dia/mês).",
    "remove_item": "Qual item sai do pedido {ref}? {options}",
    "change_address": "Qual o endereço novo? Rua, número, bairro e CEP.",
    "address_incomplete": (
        "Falta {words} no endereço. Mande rua, número, bairro e CEP."
    ),
}
#: Por que a Nice não altera o pedido. O que o serviço recusa com motivo próprio (data,
#: horário, estoque) sai com a frase dele; o que pede gente sai com a equipe chamada.
AMEND_STATUS_REFUSED = {
    "ready": "O pedido {ref} já está pronto e não muda mais.",
    "dispatched": "O pedido {ref} já saiu para entrega e não muda mais.",
    "delivered": "O pedido {ref} já foi entregue.",
    "completed": "O pedido {ref} já foi concluído.",
    "cancelled": "O pedido {ref} foi cancelado.",
    "returned": "O pedido {ref} foi devolvido.",
}
AMEND_REFUSED = {
    "no_order": "Não achei pedido seu por aqui.",
    "many_orders": "Você tem mais de um pedido em andamento ({refs}). Qual quer alterar?",
    "nothing_pending": "Não há alteração de pedido esperando confirmação.",
    "unchanged": "O pedido {ref} já está assim.",
    "marketplace_order": "O pedido {ref} é do iFood. Para alterar, use o iFood.",
    "marketplace_schedule": "O pedido {ref} é do iFood. Para alterar, use o iFood.",
    "test_order": "O pedido {ref} é de teste e não se altera.",
    "fiscal_authorized": "A nota fiscal do pedido {ref} já foi emitida.",
    "already_in_preparation": "O pedido {ref} já está em preparo e o dia não muda mais.",
    "ride_called": "O entregador do pedido {ref} já foi chamado.",
    "no_slot_at": "Não tenho horário de {mode} às {time} para {day}.",
    "slot_closed": "O horário {slot} não está disponível para {day}: {reason}.",
    "item_not_found": "Não achei {item} no pedido {ref}. O pedido tem: {items}.",
    "empty_order": "Esse é o único item do pedido {ref}. Para tirá-lo, só cancelando o pedido.",
    "pickup_order": "O pedido {ref} é para retirada na loja, sem entrega.",
    "delivery_out_of_area": "Esse endereço fica fora da nossa área de entrega.",
    "address_not_located": "Não consegui localizar esse endereço.",
    "manager_approval_required": "O pedido {ref} já está pago, e a mudança devolve {amount}.",
    "open_digital_charge": (
        "O pedido {ref} tem um pagamento em aberto, e o valor não muda por aqui."
    ),
    "delivery_payment_method_required": (
        "Com a mudança, fica um valor a pagar na entrega."
    ),
    "mixed_payment_refund": "O pedido {ref} foi pago em mais de uma forma.",
    "on_account_total_locked": "O pedido {ref} está na conta da casa, e o valor não muda por aqui.",
    "split_pending_tenders": (
        "O pagamento do pedido {ref} está dividido em mais de uma forma."
    ),
    "payment_unreadable": "Não consegui conferir o pagamento do pedido {ref} agora.",
    "pix_paid_meanwhile": "O Pix do pedido {ref} acabou de ser pago.",
    "open_pix_not_cancelled": (
        "Não consegui cancelar o código Pix antigo do pedido {ref}. O pedido não mudou."
    ),
    "activation_running": "O pedido {ref} está indo para a cozinha neste instante.",
    "generic": "Não consigo fazer essa alteração no pedido {ref} por aqui.",
}
AMEND_TEAM_SUFFIX = "Já chamei a equipe para ver isso com você."


#: O que a Nice diz depois de refazer ou trocar a cobrança pela conversa (OC-12). O código
#: novo segue sozinho na mensagem seguinte (``PIX_CODE_FOLLOWS``); o link do cartão, na linha.
REPAY_DONE = {
    "switched_to_pix": "Pronto, troquei o pagamento do pedido {ref} para Pix.",
    "retried": "Pronto, gerei de novo a cobrança do pedido {ref}.",
    "still_failing": "Ainda não consegui gerar a cobrança do pedido {ref}. Tente de novo daqui a pouco.",
}
#: Por que a Nice não refaz nem troca a cobrança (OC-12): o estado do pedido, as formas do
#: canal e o motivo que o serviço de pagamento dá, ditos ao cliente. Sem "acabou" (a R2 o
#: troca por "indisponível") e sem "pedido ... confirmado" (promessa da R6 sem recibo).
REPAY_REFUSED = {
    "payment_expired_cancelled": "O prazo para pagar o pedido {ref} venceu, e o pedido foi cancelado.",
    "payment_expired": "O prazo para pagar o pedido {ref} venceu.",
    "order_cancelled": "O pedido {ref} foi cancelado.",
    "already_paid": "O pedido {ref} já está pago.",
    "card_authorized": "O cartão do pedido {ref} já foi autorizado.",
    "not_awaiting_payment": "O pedido {ref} não está esperando pagamento agora.",
    "method_not_accepted": "Por aqui, não aceitamos pagamento com {method}.",
    "pix_to_card": "Neste pedido, não dá para trocar o Pix por cartão.",
    "card_to_pix_after_decline": "A troca do cartão por Pix só vale se o cartão for recusado.",
    "card_to_pix": "Neste pedido, não dá para trocar o cartão por Pix.",
}
#: Prazo de pagar vencido num pedido de Pix: o código antigo não se paga (o aviso da página).
OLD_PIX_CODE_WARNING = "Não pague o código Pix antigo."
#: A forma de pagar como entra na frase ("não aceitamos pagamento com cartão").
PAYMENT_FORM_WORDS = {"pix": "Pix", "card": "cartão"}
#: Variante "oferecer" (OC-12): o pedido que venceu sem pagamento pode ser remontado na
#: sacola, pela recompra da loja, com preço e disponibilidade de agora e confirmação nova.
REPEAT_OFFER = "Se quiser, monto o mesmo pedido de novo, com os preços de agora."
REPEAT_DONE = "Pronto, montei o pedido {ref} de novo na sacola, com os preços de agora."
REPEAT_SKIPPED = "Não está disponível agora: {items}."
REPEAT_NOTHING = "Nenhum item do pedido {ref} está disponível agora."


def _opens_as_page(action: dict) -> bool:
    """A ação leva a uma página que o cliente abre (GET), e não a um comando da API.

    Decide pela natureza do destino, não pelo nome: tem endereço, o método é GET (ou
    nenhum), não é comando (``mutation``) e o endereço fica fora de ``/api/``.
    """
    from urllib.parse import urlsplit

    href = str(action.get("href") or "")
    method = str(action.get("method") or "GET").upper()
    return (
        bool(href)
        and method == "GET"
        and action.get("kind") != "mutation"
        and not urlsplit(href).path.startswith("/api/")
    )


def copy_texts(result: dict) -> list[str]:
    """O que as ações de copiar da consulta copiam (o copia-e-cola do Pix), um por mensagem.

    A conversa não tem botão de copiar: o texto da ação ``copy`` vai em mensagem própria,
    e a linha de ``render_result`` só avisa. Nunca o ``href``: link com o rótulo
    "Copiar código Pix" é rótulo que mente (X3).
    """
    texts: list[str] = []
    for order in result.get("orders", []) if result.get("ok") else []:
        for action in order.get("actions", []):
            value = str(action.get("value") or "").strip()
            if action.get("enabled") and action.get("kind") == "copy" and value and value not in texts:
                texts.append(value)
    return texts


def _open_elsewhere_rows(result: dict) -> list[str]:
    """Uma linha por sacola aberta em outro canal: avisa, não sincroniza (OC-17)."""
    rows = []
    for entry in result.get("open_elsewhere") or []:
        where = _display_text(entry.get("where", ""))
        rows.append(
            f"{where[:1].upper()}{where[1:]}, você tem outra sacola aberta, "
            f"com {_display_text(entry.get('items', ''))} ({_display_text(entry.get('subtotal', ''))})."
        )
    return rows


def render_result(name: str, result: dict) -> str:
    """Somente fatos do servidor; texto livre nunca entra na resposta."""
    text = _render_facts(name, result)
    if name in {"view_cart", "review_order"} and result.get("ok") and result.get("open_elsewhere"):
        return "\n".join(part for part in (text, *_open_elsewhere_rows(result)) if part)
    return text


def _render_facts(name: str, result: dict) -> str:
    if not result.get("ok"):
        return _display_text(result.get("message") or "Não consegui concluir. Suas escolhas estão preservadas.")
    if result.get("message") and (
        name == "notify_when_available"
        or not any(result.get(key) for key in ("lines", "orders", "items", "collections", "payment", "url", "pickup_slots", "delivery_slots"))
    ):
        return _display_text(result["message"])
    if name == "search_storefront":
        if result.get("found") is False:
            return "Não encontrei essa informação no conteúdo público da loja. Posso chamar a equipe."
        if result.get("overview"):
            rows = [f"{_display_name(c['label'])}: {c['available_count']} disponíveis. " + "; ".join(f"{_display_name(i['name'])} ({i['price']})" for i in c['examples']) for c in result.get("collections", [])]
        else:
            rows = [f"{_display_name(i['name'])}: {i['price']}. {_display_text(i['availability_label'])}" for i in result.get("items", [])]
        rows.extend(_display_text(answer.get("answer")) for answer in result.get("answers", []))
        for link in result.get("links", []):
            url = str(link.get("url") or "")
            if url.startswith("https://www.google.com/maps/"):
                rows.append(f"{_display_text(link.get('label'))}: {url}")
        if result.get("overview"):
            rows.append("Qual dessas opções você quer ver?")
        elif len(result.get("items", [])) > 1:
            rows.append("Qual deles você prefere?")
        return "\n".join(rows)
    if name in {"view_cart", "set_item", "set_fulfillment", "review_order"}:
        rows = [f"{i['qty']} × {_display_name(i['name'])}: {i['line_total']}" for i in result.get("lines", [])]
        if not rows:
            return "Sua sacola está vazia. Escolha um produto para começar."
        rows.append(f"Total: {result.get('total', '')}")
        fulfillment = result.get("fulfillment") or {}
        if fulfillment.get("type"):
            when = _summary_when(fulfillment.get("date", ""), _display_text(fulfillment.get("slot_label", "")))
            rows.append(f"{'Retirada' if fulfillment['type'] == 'pickup' else 'Entrega'}: {when}")
        if fulfillment.get("address"):
            rows.append(_display_text(fulfillment['address']))
        if result.get("order_notes"):
            rows.append(f"Observação: {_display_text(result['order_notes'])}")
        if result.get("delivery_fee"):
            rows.append(f"Entrega: {result['delivery_fee']}")
        if name == "set_fulfillment" and result.get("address_question"):
            rows.append(_display_text(result["address_question"]))
        if name == "review_order":
            methods = ", ".join(p["label"] for p in result.get("payment_methods", []))
            rows.append(f"Pagamento: {PAYMENT_LABELS.get(result.get('payment_method'), '') or methods}.")
            if result.get("ready"):
                # Sem identificador de mensagem (ADR-050), a confirmação leva o código do resumo.
                reply = f"confirmo {result['quote_code']}" if result.get("quote_code") else "confirmo"
                rows.append(f"Confira o resumo. Ao confirmar, seu pedido será registrado; pagamento é uma etapa separada. Responda ‘{reply}’ para registrar.")
            else:
                labels = {"items": "escolher os produtos", "payment_method": "escolher como pagar", "customer_phone": "confirmar seu contato", "fulfillment_type": "escolher entrega ou retirada", "delivery_time_slot": "escolher o horário", "delivery_date": "escolher uma data disponível", "delivery_address": "informar o endereço", "delivery_out_of_zone": "escolher um endereço atendido ou retirada", "fiscal_tax_id": "corrigir o CPF ou CNPJ da nota (ou seguir sem ele)", "delivery_address_details": "completar o endereço da entrega (rua, número, bairro e CEP)", "cart": "conferir a sacola"}
                if result.get("address_missing"):
                    from shopman.shop.services.delivery_fiscal_identity import join_words

                    labels["delivery_address_details"] = f"completar o endereço da entrega: {join_words(result['address_missing'])}"
                rows.append("Ainda falta: " + ", ".join(labels.get(field, "conferir a disponibilidade da sacola") for field in result.get("missing", [])))
        return "\n".join(rows)
    if name == "place_order":
        payment = result.get("payment") or {}
        text = f"Pedido {result['order_ref']} registrado. Total: {result['total']}."
        if payment.get("pending_setup"):
            text += " O pagamento ainda não está disponível; consulte o mesmo pedido para acompanhar."
        elif payment.get("pix_code_prepared_separately"):
            text += f" {PIX_CODE_FOLLOWS}"
        elif payment.get("checkout_url"):
            # Cartão: o link do gateway já no pedido, com o mesmo rótulo da consulta.
            text += f"\nPagar com cartão: {payment['checkout_url']}"
        text += f"\nAcompanhar: {result['tracking_url']}"
        return text
    if name == "order_status":
        rows = []
        for order in result.get("orders", []):
            # A data diz de QUAL pedido se fala (o de 17/11 não é a sacola de hoje); frase vazia
            # não vira "Total: ." e reticências não ganham ponto (ensaio do dono, 21/11/2026).
            when = f", de {order['created_at']}" if order.get("created_at") else ""
            parts = [_sentence(order.get("title")), _sentence(order.get("message"))]
            if str(order.get("total") or "").strip():
                parts.append(f"Total: {order['total']}.")
            rows.append(f"Pedido {order['order_ref']}{when}: " + " ".join(p for p in parts if p))
            pix_follows = any(
                action.get("enabled") and action.get("kind") == "copy" and action.get("ref") == "copy_pix"
                and str(action.get("value") or "").strip()
                for action in order.get("actions", [])
            )
            if order.get("pix_sent_at"):
                # O que este chat já recebeu (OC-10): "cadê o Pix?" depois do aviso com o código.
                # Com o código indo de novo, as duas coisas numa linha só.
                template = PIX_SENT_AGAIN if pix_follows else PIX_SENT
                rows.append(template.format(when=order["pix_sent_at"]))
            elif pix_follows:
                rows.append(PIX_CODE_FOLLOWS)
            offers = [
                action["ref"] for action in order.get("actions", [])
                if action.get("enabled") and action.get("ref") in OFFER_GESTURES
            ]
            for action in order.get("actions", []):
                if action.get("ref") in OFFER_GESTURES:
                    continue  # cancelar e as alterações do pedido saem juntos, numa linha só (abaixo)
                if action.get("enabled") and action.get("kind") == "copy":
                    # O que se copia vai sozinho na mensagem seguinte (``copy_texts``), avisado
                    # acima; sem o texto, a ação fica de fora: o link do pedido segue no "Acompanhar".
                    continue
                elif action.get("enabled") and _opens_as_page(action):
                    href = action["href"]
                    if href.startswith("/") and not href.startswith("//"):
                        href = _storefront_base_url() + href
                    rows.append(f"{action['label']}: {href}")
                elif action.get("enabled") and CONVERSATION_EQUIVALENTS.get(action.get("ref")):
                    # Comando que a Nice faz pela conversa: a instrução, nunca o endereço.
                    rows.append(CONVERSATION_EQUIVALENTS[action["ref"]])
            # Cancelar por último: "Posso remarcar, tirar um item ou cancelar, se quiser."
            offers.sort(key=lambda ref: ref == "cancel_order")
            if len(offers) == 1:
                rows.append(CONVERSATION_EQUIVALENTS[offers[0]])
            elif offers:
                gestures = [OFFER_GESTURES[ref] for ref in offers]
                rows.append(AMEND_OFFER.format(gestures=", ".join(gestures[:-1]) + " ou " + gestures[-1]))
            rows.append(f"Acompanhar: {order['tracking_url']}")
        return "\n".join(rows) or "Não encontrei pedidos para este acesso."
    if name == "repay_order":
        # O que a Nice fez (ou por que não fez) e, embaixo, o pedido como a consulta o mostra:
        # o mesmo código, o mesmo link, as mesmas instruções (OC-12).
        if not result.get("orders") and not result.get("lead"):
            return render_result("order_status", result)
        rows = [result["lead"]] if result.get("lead") else []
        if result.get("orders"):
            rows.append(render_result("order_status", result))
        elif result.get("order_url"):
            # A página do pedido (``/pedido/<ref>/``), não o link do entregador: esse só
            # se lê por ``courier.proven_tracking``.
            rows.append(f"Acompanhar: {result['order_url']}")
        return "\n".join(rows)
    if name == "amend_order":
        # O que a Nice fez, mostrou ou perguntou, e o código quando há o que confirmar (OC-11).
        rows = [result["lead"]] if result.get("lead") else []
        rows.extend(result.get("lines") or [])
        if result.get("confirm_code") and result.get("code") in {"proposed", "stale"}:
            rows.append(AMEND_CONFIRM.format(code=result["confirm_code"]))
        return "\n".join(rows)
    if name == "repeat_order":
        if not result.get("cart"):
            return _display_text(result.get("lead") or "")
        # O "pode fechar" vem de quem compõe o turno (``CONCIERGE_CART_NEXT``), como na sacola.
        return "\n".join(part for part in (result["lead"], render_result("view_cart", result["cart"])) if part)
    if name == "send_web_link":
        if result.get("cart_carried"):
            # A sacola só passa na troca do link (o aceite); até lá ela segue aqui (OC-18, §4.4).
            return f"Continue no site: {result['url']}\n{CART_GOES_ALONG}"
        return f"Continue no site: {result['url']}"
    if name == "last_order":
        return "\n".join(f"{i['qty']} × {_display_name(i['name'])}" for i in result.get("items", [])) or "Sem pedido anterior."
    if name == "list_fulfillment_slots":
        slots = result.get("pickup_slots", result.get("delivery_slots", []))
        return "\n".join(_display_text(i['label']) for i in slots if i.get("available", True)) or "Nenhum horário disponível nessa data."
    return _display_text(result.get("message") or "Suas escolhas foram preservadas. Podemos continuar.")


# ── Registro ──────────────────────────────────────────────────────────


#: O que cada executor aceita: os campos, o tipo e os valores fechados. ``execute`` valida
#: toda entrada contra isto antes de chamar o executor (campo a mais, obrigatório faltando,
#: tipo ou valor fora da lista viram ``invalid_input``, nunca exceção).
INPUT_SCHEMAS: dict[str, dict] = {
    "search_storefront": {
        "properties": {
            "query": {"type": "string"},
        },
        "required": [],
    },
    "view_cart": {
        "properties": {},
        "required": [],
    },
    "set_item": {
        "properties": {
            "sku": {"type": "string"},
            "qty": {"type": "number"},
        },
        "required": ["sku", "qty"],
    },
    "list_fulfillment_slots": {
        "properties": {
            "delivery_date": {"type": "string"},
            "fulfillment_type": {"type": "string", "enum": ["pickup", "delivery"]},
        },
        "required": [],
    },
    "set_fulfillment": {
        "properties": {
            "fulfillment_type": {"type": "string", "enum": ["pickup", "delivery"]},
            "delivery_date": {"type": "string"},
            "slot_ref": {"type": "string"},
            "address": {"type": "string"},
            "tax_id": {"type": "string"},
            "use_shared_location": {"type": "boolean"},
            "street": {"type": "string"},
            "street_number": {"type": "string"},
            "complement": {"type": "string"},
            "neighborhood": {"type": "string"},
            "postal_code": {"type": "string"},
            "city": {"type": "string"},
            "state": {"type": "string"},
            "use_saved_address": {"type": "boolean"},
            "saved_address_label": {"type": "string"},
            "list_saved_addresses": {"type": "boolean"},
        },
        "required": ["fulfillment_type"],
    },
    "review_order": {
        "properties": {
            "payment_method": {"type": "string"},
            "order_notes": {"type": "string"},
        },
        "required": [],
    },
    "place_order": {
        "properties": {
            "quote_token": {"type": "string"},
            "payment_method": {"type": "string"},
            "order_notes": {"type": "string"},
        },
        "required": ["quote_token", "payment_method"],
    },
    "order_status": {
        "properties": {
            "order_ref": {"type": "string"},
        },
        "required": [],
    },
    "add_to_order": {
        "properties": {
            "order_ref": {"type": "string"},
            "sku": {"type": "string"},
            "qty": {"type": "integer"},
        },
        "required": ["order_ref", "sku", "qty"],
    },
    "repeat_order": {
        "properties": {"order_ref": {"type": "string"}},
        "required": [],
    },
    "repay_order": {
        "properties": {
            "order_ref": {"type": "string"},
            "method": {"type": "string", "enum": ["", "pix", "card"]},
        },
        "required": [],
    },
    "amend_order": {
        "properties": {
            "kind": {"type": "string", "enum": ["", "reschedule_order", "remove_item", "change_address"]},
            "order_ref": {"type": "string"},
            "day": {"type": "string"},
            "minutes": {"type": "integer"},
            "time_text": {"type": "string"},
            "pick": {"type": "integer"},
            "item": {"type": "string"},
            "qty": {"type": "integer"},
            "address": {"type": "string"},
            "code": {"type": "string"},
        },
        "required": [],
    },
    "last_order": {
        "properties": {},
        "required": [],
    },
    "send_web_link": {
        "properties": {
            "destination": {"type": "string", "enum": ["menu", "checkout", "account", "order"]},
            "order_ref": {"type": "string"},
        },
        "required": [],
    },
    "notify_when_available": {
        "properties": {
            "sku": {"type": "string"},
        },
        "required": ["sku"],
    },
}

_HANDLERS = {
    "search_storefront": search_storefront,
    "view_cart": view_cart,
    "set_item": set_item,
    "list_fulfillment_slots": list_fulfillment_slots,
    "set_fulfillment": set_fulfillment,
    "review_order": review_order,
    "place_order": place_order,
    "order_status": order_status,
    "add_to_order": add_to_order,
    "repay_order": repay_order,
    "amend_order": amend_order,
    "repeat_order": repeat_order,
    "last_order": last_order,
    "send_web_link": send_web_link,
    "notify_when_available": notify_when_available,
}

def execute(name: str, arguments: dict, ctx: ToolContext) -> dict:
    """Roda a ferramenta ``name``. Nunca levanta: erro vira resultado explicável."""
    handler = _HANDLERS.get(name)
    if handler is None:
        return _error("unknown_tool", f"Ferramenta desconhecida: {name}")
    schema = INPUT_SCHEMAS[name]
    if not isinstance(arguments, dict) or set(arguments) - set(schema["properties"]) or any(key not in arguments for key in schema["required"]):
        return _error("invalid_input", "Confira os dados necessários para esta ação.")
    for key, value in arguments.items():
        prop = schema["properties"][key]
        kind = prop["type"]
        valid = ((kind == "string" and isinstance(value, str) and len(value) <= 2000)
            or (kind == "integer" and isinstance(value, int) and not isinstance(value, bool))
            or (kind == "number" and isinstance(value, (int, float)) and not isinstance(value, bool))
            or (kind == "boolean" and isinstance(value, bool)))
        if not valid or ("enum" in prop and value not in prop["enum"]):
            return _error("invalid_input", "Confira o campo informado.", field=key)
    try:
        return handler(ctx, **arguments)
    except Exception:
        logger.exception("concierge.tool_failed tool=%s", name)
        return _error("tool_failed", "Não consegui concluir esta ação. Suas escolhas foram preservadas.")
