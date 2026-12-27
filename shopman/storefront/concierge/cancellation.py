"""Cancelamento pela Concierge, conforme a etapa (dono, 03/10/2026).

"Depende da etapa: se nada foi feito ainda, ela poderia confirmar sim. E isso
deve ser transparente para todos: algo como 'Concierge cancelou conforme
solicitado pelo cliente'."

A regra é a do site, não uma nova:

- **Quando**: exatamente quando o próprio cliente poderia cancelar pela conta
  (``customer_orders.can_cancel``: preparo ainda não começado, pago ou não; o
  que entrou volta pelo próprio cancelamento). Fora disso, a regra R4 manda para
  a equipe.
- **Como**: pelo mesmo serviço (``customer_orders.cancel``), com o ator
  ``concierge``. Estorno, liberação de estoque, nota e o aviso de cancelamento
  seguem o lifecycle de qualquer cancelamento.
- **De quem**: só pedido do próprio cliente, achado pela identidade da conversa
  (``customer_identity_filter``), nunca pelo número que alguém digitou.
- **Com confirmação**: antes de cancelar, uma pergunta de uma linha ("Cancelo o
  pedido X, com 2 croissants? Responda sim ou não."), guardada em
  ``Conversation.flags["pending_cancel"]``; só o "sim" do turno seguinte cancela.
- **Transparente**: o histórico do pedido ganha o evento ``concierge_cancelled``
  ("Cancelado pela Concierge a pedido do cliente", com a mensagem dele), e a
  conversa ganha uma nota para quem a lê no Admin.
- **Verdade sobre o dinheiro** (R6): a resposta diz o que o sistema de fato fez
  com o pagamento, lido depois do cancelamento.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime

logger = logging.getLogger(__name__)

PENDING_FLAG = "pending_cancel"
#: A pergunta vale por este tempo; depois, o "sim" não cancela nada.
PENDING_TTL = timedelta(minutes=30)
#: O ator gravado no pedido (``cancelled_by``, eventos).
ACTOR = "concierge"

CONFIRM_COPY_KEY = "CONCIERGE_CANCEL_CONFIRM"
DONE_COPY_KEY = "CONCIERGE_CANCEL_DONE"
KEPT_COPY_KEY = "CONCIERGE_CANCEL_KEPT"

_YES = {"sim", "s", "pode", "pode cancelar", "sim pode", "sim, pode", "sim, cancela", "sim cancela",
        "cancela", "pode sim", "confirmo", "isso", "sim por favor", "sim, por favor"}
_NO = {"nao", "n", "nao cancela", "nao precisa", "deixa", "deixa assim", "nao, deixa", "melhor nao",
       "esquece", "nao obrigado", "nao, obrigado", "nao obrigada", "nao, obrigada"}
#: Um número de pedido citado na fala. Segue o ``ORDER_REF`` do Orderman
#: (``contrib/refs/types.py``) e é mais largo de propósito: há número gravado com outro final
#: ("BIV-260813-0", "CONTA-260923-002FORMA"), e o cliente digita solto ("NB 261003 M63",
#: "261003-M63"). O que este padrão não reconhece vira "não citou", e a mudança cairia em
#: outro pedido. Solto, exige letra e dois dígitos no fim: telefone, CEP e data não entram.
_ORDER_NUMBER = re.compile(
    r"(?<![0-9A-Za-z])(?P<ref>[0-9A-Za-z][0-9A-Za-z_-]{1,63}-[0-9]{6}-[0-9A-Za-z]+)"
    r"|(?<![0-9])(?P<day>[0-9]{6})[\W_]{0,3}(?P<code>[A-Za-z][0-9]{2})(?![0-9A-Za-z])"
)
#: Com espaço e outro final ("IFOOD 260919 4994"), só é número se o prefixo existir em algum pedido
#: (``_cited_numbers``), senão "entrega 261227 10h" viraria pedido. É uma espiada, sem consumir a
#: fala: cada palavra antes dos seis dígitos é tentada, e o prefixo pode ter mais de uma ("LOJA 2").
_SPACED_NUMBER = re.compile(
    r"(?<![0-9A-Za-z])(?=(?P<prefix>[0-9A-Za-z]+(?:[\W_]+[0-9A-Za-z]+){0,3})[\W_]+"
    r"(?P<day>[0-9]{6})[\W_]+(?P<code>(?=[A-Za-z]*[0-9])[0-9A-Za-z]+))"
)
#: Os travessões e hífens que o teclado põe no lugar do hífen comum.
_DASHES = dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"), "-")
#: Só o código do fim ("M63").
_ORDER_CODE = re.compile(r"\b[a-z]\d{2,3}\b", re.I)


@dataclass(frozen=True)
class Outcome:
    #: ``asked`` · ``cancelled`` · ``kept`` · ``refused`` (não dá mais: equipe)
    code: str
    text: str = ""
    order_ref: str = ""


def _fold(text: str) -> str:
    from .house_rules import fold

    return " ".join(fold(text).replace("!", " ").replace(".", " ").split())


def _copy(key: str, **values) -> str:
    from .service import copy_message

    text = copy_message(key)
    for name, value in values.items():
        text = text.replace("{" + name + "}", str(value))
    return text.strip()


# ── O pedido ──────────────────────────────────────────────────────────


def own_orders(conversation):
    """Os pedidos DESTE cliente, pela identidade da conversa, o mais novo primeiro."""
    from shopman.orderman.models import Order

    from shopman.shop.services.customer_orders import customer_identity_filter

    identity = customer_identity_filter(
        customer_ref=conversation.customer_ref or None, phone=conversation.phone or None
    )
    if identity is None:
        return Order.objects.none()
    return Order.objects.filter(identity).distinct().order_by("-created_at")


def _own_open_orders(conversation):
    """Os pedidos em andamento DESTE cliente."""
    from shopman.orderman.models import Order

    return own_orders(conversation).exclude(status__in=Order.TERMINAL_STATUSES)


@dataclass(frozen=True)
class Citation:
    """O que o cliente citou pelo número, já conferido contra os pedidos dele."""

    orders: list
    #: Citou um número completo (ou a ref veio pronta): sem pedido dele, a resposta é
    #: "não achei", igual para número inexistente e número de outra pessoa.
    full: bool

    @property
    def decides(self) -> bool:
        """A citação escolhe o pedido. Um código curto que não é de pedido dele não decide:
        pode ser número de casa ("n123")."""
        return self.full or bool(self.orders)


def _cited_numbers(said: str) -> tuple[list[Q], set[str]]:
    """Os números completos citados, como filtro, e os códigos curtos que sobram na fala."""
    from shopman.orderman.models import Order

    numbers = []

    def take(match) -> str:
        # Solto, a palavra antes da data pode não ser prefixo ("meu pedido 261003 M63"): valem a
        # data e o código, que ``generate_order_ref`` não repete entre canais.
        numbers.append(
            Q(ref__iexact=match["ref"]) if match["ref"] else Q(ref__iendswith=f"-{match['day']}-{match['code']}"))
        return " "

    # O fim de um número completo não é um código curto: "NB-261003-B22" não cita o "…-B22" de hoje.
    rest = _ORDER_NUMBER.sub(take, said)
    codes = {code.upper() for code in _ORDER_CODE.findall(rest)}
    spaced = {
        ("[-_]+".join(re.split(r"[\W_]+", match["prefix"])), match["day"], match["code"].upper())
        for match in _SPACED_NUMBER.finditer(rest)
    }
    prefixes = "|".join(sorted({prefix for prefix, _day, _code in spaced}))
    if spaced and Order.objects.filter(ref__iregex=rf"^({prefixes})[-_]+[0-9]{{6}}-").exists():
        numbers += [Q(ref__iregex=rf"^{prefix}[-_]+{day}-{code}$") for prefix, day, code in sorted(spaced)]
        codes -= {code for _prefix, _day, code in spaced}
    return numbers, codes


def citation(conversation, text: str = "", *, order_ref: str = "") -> Citation | None:
    """Os pedidos do cliente citados pelo número; ``None`` quando nenhum número foi citado.

    O número completo é achado por mais antigo que o pedido seja, sempre dentro dos pedidos
    dele. O código curto ("M63") só vale entre os recentes.
    """
    ready = str(order_ref or "").strip()
    said = (ready or str(text or "")).translate(_DASHES)
    numbers, codes = _cited_numbers(said)
    if ready:
        numbers.append(Q(ref__iexact=ready))
        codes = {said.upper()}  # o código que já vem pronto vale com o final que tiver ("4994")
    if not numbers and not codes:
        return None
    own = own_orders(conversation)
    found = {order.pk: order for number in numbers for order in own.filter(number)}
    for order in (*_own_open_orders(conversation)[:10], *own[:10]) if codes else ():
        if order.ref.upper().rsplit("-", 1)[-1] in codes:
            found[order.pk] = order
    return Citation(list(found.values()), full=bool(numbers))


def target_order(conversation, text: str = "", *, order_ref: str = ""):
    """O pedido em andamento de que o cliente fala, se for um só e for dele; senão ``None``.

    Citou um número: só vale se for de um pedido dele em andamento, nunca outro no lugar (R4).
    """
    from shopman.orderman.models import Order

    cited = citation(conversation, text, order_ref=order_ref)
    if cited is None:
        orders = list(_own_open_orders(conversation)[:2])
    else:
        orders = [order for order in cited.orders if order.status not in Order.TERMINAL_STATUSES]
    return orders[0] if len(orders) == 1 else None


def self_cancellable(conversation, text: str = "", *, order_ref: str = ""):
    """O pedido que a Concierge pode cancelar sozinha, pela régua do site; senão ``None``."""
    if not getattr(conversation, "_commercial_authority", False):
        return None
    order = target_order(conversation, text, order_ref=order_ref)
    if order is None:
        return None
    from shopman.shop.services import customer_orders, ifood_cancellation

    try:
        from shopman.storefront.services.orders import resolve_timeouts_if_due

        resolve_timeouts_if_due(order)
        order.refresh_from_db()
    except Exception:
        logger.warning("concierge.cancel: timeout resolution failed order=%s", order.ref, exc_info=True)
        return None
    if ifood_cancellation.requires_remote_decision(order) or not customer_orders.can_cancel(order):
        return None
    return order


def _items_summary(order) -> str:
    parts = []
    for item in order.items.all()[:4]:
        qty = Decimal(str(item.qty))
        qty_text = str(int(qty)) if qty == qty.to_integral_value() else str(qty.normalize()).replace(".", ",")
        parts.append(f"{qty_text} × {item.name or item.sku}")
    if order.items.count() > 4:
        parts.append("e mais itens")
    return ", ".join(parts)


# ── A conversa ────────────────────────────────────────────────────────


def pending(conversation) -> dict | None:
    value = (conversation.flags or {}).get(PENDING_FLAG)
    return value if isinstance(value, dict) and value.get("order_ref") else None


def _set_pending(conversation, value: dict | None) -> None:
    flags = dict(conversation.flags or {})
    if value is None:
        flags.pop(PENDING_FLAG, None)
    else:
        flags[PENDING_FLAG] = value
    conversation.flags = flags
    conversation.save(update_fields=["flags", "updated_at"])


def ask(conversation, order, customer_text: str) -> Outcome:
    """A pergunta de uma linha antes de cancelar."""
    _set_pending(
        conversation,
        {
            "order_ref": order.ref,
            "asked_at": timezone.now().isoformat(),
            # A fala do cliente vai para o histórico do pedido se ele disser "sim".
            "request": " ".join(str(customer_text or "").split())[:300],
        },
    )
    return Outcome("asked", _copy(CONFIRM_COPY_KEY, order_ref=order.ref, items=_items_summary(order)), order.ref)


def answer_kind(text: str) -> str:
    """``yes``, ``no`` ou ``""`` (outra coisa)."""
    folded = _fold(text)
    if folded in _YES:
        return "yes"
    if folded in _NO:
        return "no"
    return ""


def _expired(state: dict) -> bool:
    asked_at = parse_datetime(str(state.get("asked_at") or ""))
    return asked_at is None or timezone.now() - asked_at > PENDING_TTL


def resolve_pending(conversation, customer_text: str) -> Outcome | None:
    """A resposta à pergunta pendente; ``None`` quando a fala é outra coisa.

    Qualquer outra fala desfaz a pergunta: um "sim" de daqui a pouco, sobre outro
    assunto, nunca cancela pedido.
    """
    state = pending(conversation)
    if state is None:
        return None
    kind = answer_kind(customer_text)
    if _expired(state) or not kind:
        _set_pending(conversation, None)
        return None
    _set_pending(conversation, None)
    if kind == "no":
        return Outcome("kept", _copy(KEPT_COPY_KEY, order_ref=state["order_ref"]), state["order_ref"])
    return _execute(conversation, state)


def _execute(conversation, state: dict) -> Outcome:
    from shopman.shop.models import ConversationMessage
    from shopman.shop.services import customer_orders
    from shopman.shop.services import payment as payment_service

    from .effect_authority import lock_turn_authority
    from .service import assert_turn_authority

    # Sem posse, nem a leitura do pedido segue; a conferência que vale é a do bloco abaixo.
    assert_turn_authority(conversation, for_mutation=True)
    order = self_cancellable(conversation, order_ref=state["order_ref"])
    if order is None:
        # Mudou de etapa entre a pergunta e o "sim" (o preparo começou):
        # agora é com a equipe (R4).
        return Outcome("refused", order_ref=state["order_ref"])

    had_intent = bool(((order.data or {}).get("payment") or {}).get("intent_ref"))
    status_before = (payment_service.get_payment_status(order) or "").lower()
    captured_before = int(payment_service.captured_balance_q(order) or 0)

    request = str(state.get("request") or "").strip()
    note = "Cancelado pela Concierge a pedido do cliente"
    # O cancelamento e o registro dele são um gesto só: sem o registro, não cancela.
    # O lifecycle (estorno, estoque, nota, aviso) roda no commit deste bloco.
    with transaction.atomic():
        # Reconferida com a conversa travada, na transação que cancela: se a equipe
        # assumiu depois da conferência acima, o pedido segue como está (#2625).
        lock_turn_authority(conversation)
        if not customer_orders.cancel(order, actor=ACTOR):
            return Outcome("refused", order_ref=order.ref)
        order.emit_event(
            event_type="concierge_cancelled",
            actor=ACTOR,
            payload={
                "note": f"{note}: \"{request}\"" if request else note,
                "conversation_id": conversation.pk,
            },
        )
        ConversationMessage.objects.create(
            conversation=conversation,
            role=ConversationMessage.Role.ASSISTANT,
            kind=ConversationMessage.Kind.NOTE,
            text=f"{note} (pedido {order.ref}).",
            envelope={"version": 3, "order_ref": order.ref, "turn_fence": conversation.turn_fence},
        )
    order.refresh_from_db()
    payment_line = _payment_line(
        order,
        had_intent=had_intent,
        status_before=status_before,
        captured_before=captured_before,
        status_after=(payment_service.get_payment_status(order) or "").lower(),
    )
    text = _copy(DONE_COPY_KEY, order_ref=order.ref)
    if payment_line:
        text = f"{text} {payment_line}"
    return Outcome("cancelled", text, order.ref)


def _payment_line(order, *, had_intent: bool, status_before: str, captured_before: int, status_after: str) -> str:
    """O que aconteceu com o pagamento, lido do sistema (R6: só o que foi feito)."""
    from shopman.utils.monetary import format_money

    if captured_before > 0:
        amount = f"R$ {format_money(captured_before)}"
        if status_after == "refunded":
            return f"O valor pago, {amount}, foi estornado pelo mesmo meio de pagamento."
        return f"O estorno do valor pago, {amount}, foi pedido ao meio de pagamento."
    if not had_intent:
        return ""
    method = str(((order.data or {}).get("payment") or {}).get("method") or "")
    if method == "card" and status_before == "authorized" and status_after == "cancelled":
        return "A reserva no cartão foi desfeita, e nada foi cobrado."
    if status_after == "cancelled":
        return "O pagamento pendente foi cancelado, e nada foi cobrado."
    return "Nada foi cobrado."
