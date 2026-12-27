"""Palavras da resposta do cliente e os fatos de pedido da conversa, sem modelo.

Veio do caminho antigo (``dialogue``, apagado no corte O7, D-045). Aqui mora só o que fica em uso:
o sim e o não de uma resposta curta (``answer_kind``), a escolha por número ou nome
(``selection``, ``named_options``), o rótulo do pedido e os fatos de sacola e pedido que a
devolução da equipe grava para auditoria (``load_facts``)."""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from django.utils import timezone

logger = logging.getLogger(__name__)


FLAG_KEY = "dialogue"


MAX_LISTED = 5


DEFAULT_RECENT_ORDER_DAYS = 7


#: Status em que o pedido ainda recebe conversa de "pedido aberto".
OPEN_ORDER_STATUSES = frozenset({"new", "accepted", "preparing", "ready", "dispatched"})


#: Quando cada status fechado aconteceu (campo do ``Order``).
CLOSED_AT_FIELDS = (
    ("delivered", "delivered_at"),
    ("completed", "completed_at"),
    ("cancelled", "cancelled_at"),
    ("returned", "returned_at"),
)


@dataclass(frozen=True)
class OrderFact:
    ref: str
    status: str
    label: str  # "pedido ABC, retirada hoje a partir das 15h": dados do sistema
    fulfillment_type: str = ""
    closed_at: datetime | None = None

    @property
    def is_open(self) -> bool:
        return self.status in OPEN_ORDER_STATUSES


@dataclass
class Facts:
    """O que o sistema sabe agora. A memória só aponta; a verdade mora aqui."""

    now: datetime
    quote_token: str = ""
    cart: dict = field(default_factory=dict)  # sku -> {"name", "qty"}
    open_order: OrderFact | None = None  # o pedido aberto mais recente do cliente
    recent_order: OrderFact | None = None  # o último pedido, fechado há pouco
    order_status: dict = field(default_factory=dict)  # ref -> status, dos pedidos lidos


def _parse_day(value) -> date | None:
    try:
        return date.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def _fold(text: str) -> str:
    return "".join(
        char for char in unicodedata.normalize("NFKD", str(text or "").casefold()) if not unicodedata.combining(char)
    )


def words(text: str) -> list[str]:
    """Palavras dobradas, sem pontuação, com letra repetida colapsada ("issoooo" → "isso")."""
    folded = re.sub(r"[^a-z0-9]+", " ", _fold(text))
    return [re.sub(r"([a-z])\1{2,}", r"\1", word) for word in folded.split()]


_YES_STRONG = {
    "sim", "s", "ss", "isso", "exato", "exatamente", "pode", "quero", "claro", "confirmo",
    "confirmado", "confirma", "fechado", "bora", "manda", "aham", "uhum", "yes", "positivo",
}


_YES_WEAK = {"ok", "okay", "certo", "beleza", "blz", "perfeito", "otimo", "combinado", "ta", "bom", "ah", "tudo", "bem"}


_YES_FILLER = {"mesmo", "ser", "sim", "favor", "por", "pfv", "pf", "entao", "isso", "com", "certeza", "pode", "quero", "e", "ai", "ver"}


_NO = {"nao", "n", "nem", "negativo", "deixa", "agora", "obrigado", "obrigada", "pra", "la", "para", "precisa", "nada"}


def answer_kind(tokens: list[str]) -> str:
    """``yes``/``weak_yes``/``no`` quando a fala é SÓ isso; vazio quando tem conteúdo."""
    if not tokens:
        return ""
    if tokens[0] in {"nao", "n", "negativo"} and all(t in _NO for t in tokens):
        return "no"
    if tokens == ["deixa"] or tokens[:2] == ["deixa", "pra"]:
        return "no"
    if any(t in _YES_STRONG for t in tokens) and all(t in _YES_STRONG | _YES_FILLER | _YES_WEAK for t in tokens):
        return "yes"
    if all(t in _YES_WEAK | {"e", "entao", "sim"} for t in tokens):
        return "weak_yes"
    return ""


_ORDINALS = {
    "primeiro": 1, "primeira": 1, "segundo": 2, "segunda": 2, "terceiro": 3, "terceira": 3,
    "quarto": 4, "quarta": 4, "quinto": 5, "quinta": 5,
}


_NUMBER_WORDS = {
    "um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6,
    "sete": 7, "oito": 8, "nove": 9, "dez": 10, "meia": 6, "duzia": 12,
}


_SELECT_FILLER = {"o", "a", "os", "as", "opcao", "numero", "n", "quero", "esse", "essa", "e", "pode", "ser", "vou", "querer", "do", "da", "de"}


def selection(tokens: list[str], size: int) -> int:
    """Índice (1..size) quando a fala só escolhe da lista: "o segundo", "o 2", "o último"."""
    if not tokens or size <= 0:
        return 0
    picks = []
    previous = ""
    for token in tokens:
        if token in _ORDINALS:
            picks.append(_ORDINALS[token])
        elif token in {"ultimo", "ultima"}:
            picks.append(size)
        elif token.isdigit() and len(token) <= 2:
            # "o 2" escolhe; "quero 2" é quantidade: o número só escolhe sozinho
            # ou depois de artigo.
            if len(tokens) > 1 and previous not in {"o", "a", "opcao", "numero", "n"}:
                return 0
            picks.append(int(token))
        elif token not in _SELECT_FILLER:
            return 0
        previous = token
    if len(picks) != 1 or not 1 <= picks[0] <= size:
        return 0
    return picks[0]


_NUDGE_RE = re.compile(
    r"(?:\b(?:voce|vc|voces|vcs|ninguem)\s+(?:ainda\s+)?)?\bnao\s+(?:me\s+|nos\s+)?respond\w*"
    r"|\brespond\w*\s+(?:nao|nada)\b"
    r"|\b(?:e|cade|e\s+ai)\s+(?:a\s+)?(?:minha|a)\s+(?:pergunta|duvida|resposta)\b"
    r"|\b(?:minha|minhas)\s+(?:pergunta|perguntas|duvida|duvidas)\b(?:\s+(?:ficou|ficaram|sem)\b[\w\s]{0,20})?"
    r"|\b(?:ficou|ficaram|fiquei|continuo|to|estou)\s+sem\s+resposta\b"
    r"|\bcade\s+(?:a\s+)?resposta\b"
    r"|\besqueceu\s+(?:de\s+)?(?:responder|me\s+responder|da\s+minha\s+pergunta)\b"
    r"|\bficou\s+faltando\b"
)


#: Queixa explícita: com ela, a fala é reclamação mesmo trazendo "não respondeu".
_EXPLICIT_COMPLAINT_RE = re.compile(
    r"\b(?:absurd\w*|descaso|pessim\w*|horrivel|ridicul\w*|vergonh\w*|desrespeit\w*|falta\s+de\s+respeito|"
    r"decepcion\w*|irritad\w*|indignad\w*|inaceitavel|palhacada|ofendid\w*|demor\w*|reclam\w*|"
    r"lamentavel|que\s+raiva|pouco\s+caso)\b"
)


def asks_again(text: str) -> bool:
    """A fala cobra uma resposta que não veio, sem queixa explícita."""
    from .handoff import classify_handoff_request

    folded = _fold(text)
    if not _NUDGE_RE.search(folded):
        return False
    return not (_EXPLICIT_COMPLAINT_RE.search(folded) or classify_handoff_request(text) == "complaint")


def _stem(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") else word


#: Palavras de nome que não distinguem uma opção de outra.
_GENERIC_NAME_WORDS = {"de", "do", "da", "com", "sem", "pao", "paes", "the"}


def named_options(tokens: list[str], options: list[dict]) -> list[dict]:
    """As opções da lista no ar cujo nome a fala cita ("as 2 baguettes" → Baguette de Tradition)."""
    said = {_stem(t) for t in tokens if len(t) > 2 and t not in _GENERIC_NAME_WORDS}
    return [
        option for option in options
        if said & {_stem(w) for w in words(option.get("name", "")) if len(w) > 2 and w not in _GENERIC_NAME_WORDS}
    ]


def _options_text(options: list[dict]) -> str:
    return "; ".join(f"{item['n']}) {item.get('name') or item.get('ref')}" for item in options[:MAX_LISTED])


def recent_order_days() -> int:
    from django.conf import settings

    cfg = getattr(settings, "SHOPMAN_CONCIERGE", {}) or {}
    try:
        return max(0, int(cfg.get("recent_order_days", DEFAULT_RECENT_ORDER_DAYS)))
    except (TypeError, ValueError):
        return DEFAULT_RECENT_ORDER_DAYS


def _day_phrase(day: date | None, today: date) -> str:
    if day is None:
        return ""
    if day == today:
        return "hoje"
    if day == today + timedelta(days=1):
        return "amanhã"
    return day.strftime("%d/%m")


def order_label(order, *, now: datetime) -> str:
    """"pedido ABC, retirada hoje a partir das 15h", só com dado do pedido."""
    data = order.data or {}
    parts = [f"pedido {order.ref}"]
    kind = str(data.get("fulfillment_type") or "")
    if kind in {"pickup", "delivery"}:
        today = timezone.localtime(now).date()
        day = _parse_day(data.get("delivery_date")) or timezone.localtime(order.created_at).date()
        when = " ".join(
            part
            for part in (
                "retirada" if kind == "pickup" else "entrega",
                _day_phrase(day, today),
                _slot_label(str(data.get("delivery_time_slot") or "")),
            )
            if part
        )
        parts.append(when)
    return ", ".join(parts)


def _slot_label(slot_ref: str) -> str:
    if not slot_ref:
        return ""
    from .tools import _slot_label as label

    text = label("", slot_ref)
    # O rótulo do horário é título ("A partir das 9h"); no meio da frase, minúscula.
    return text[:1].lower() + text[1:]


def _closed_at(order):
    for status, attr in CLOSED_AT_FIELDS:
        if order.status == status:
            return getattr(order, attr, None) or order.updated_at
    return None


def load_facts(conversation, *, now: datetime | None = None, channel_ref: str = "") -> Facts:
    """O que o sistema sabe agora: orçamento, sacola e pedidos do cliente."""
    now = now or timezone.now()
    facts = Facts(now=now, quote_token=str((conversation.quote or {}).get("token") or ""))
    try:
        from shopman.shop.services import cart as cart_service

        if conversation.session_key:
            session = cart_service.get_open_session(
                session_key=conversation.session_key, channel_ref=channel_ref or conversation.channel_ref
            )
            for item in (session.items if session else []) or []:
                sku = str(item.get("sku") or "")
                if sku:
                    facts.cart[sku] = {"name": item.get("name") or sku, "qty": item.get("qty")}
    except Exception:
        # Alto: sem a sacola, a Concierge responde como se ela estivesse vazia (K2, #3918).
        logger.warning("concierge.facts.cart_failed conversation=%s", conversation.pk, exc_info=True)
    try:
        from shopman.orderman.models import Order

        from shopman.shop.services.customer_orders import customer_identity_filter

        identity = customer_identity_filter(
            customer_ref=conversation.customer_ref or None, phone=conversation.phone or None
        )
        orders = list(Order.objects.filter(identity).distinct().order_by("-created_at")[:5]) if identity is not None else []
        state = (conversation.flags or {}).get(FLAG_KEY) or {}
        focus_ref = (state.get("order") or {}).get("ref")
        if focus_ref and all(order.ref != focus_ref for order in orders):
            orders.extend(Order.objects.filter(ref=focus_ref)[:1])
        facts.order_status = {order.ref: order.status for order in orders}
        open_orders = [order for order in orders if order.status in OPEN_ORDER_STATUSES]
        if open_orders:
            order = open_orders[0]
            facts.open_order = OrderFact(order.ref, order.status, order_label(order, now=now),
                                         str((order.data or {}).get("fulfillment_type") or ""))
        latest = orders[0] if orders else None
        closed_at = _closed_at(latest) if latest else None
        if latest and closed_at and now - closed_at <= timedelta(days=recent_order_days()):
            facts.recent_order = OrderFact(latest.ref, latest.status, order_label(latest, now=now),
                                           str((latest.data or {}).get("fulfillment_type") or ""), closed_at)
    except Exception:
        # Alto: sem os pedidos, a Concierge responde como se o cliente não tivesse nenhum (K2, #3918).
        logger.warning("concierge.facts.orders_failed conversation=%s", conversation.pk, exc_info=True)
    return facts

