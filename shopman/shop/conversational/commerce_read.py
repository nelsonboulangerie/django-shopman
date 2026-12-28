"""``CommerceReadPort`` sobre o Shopman: catálogo, promessa, cotação, pedido, cliente, política (N4).

Garantias da porta (v2 5.4, ``spec/03-ports.md`` do framework), e como o Shopman as cumpre:

- **fato com fonte e validade**: todo valor sai como ``Known`` com ``source`` (Offerman,
  Stockman, Orderman, Shop) e ``valid_until`` (a validade do turno, P14 do perfil);
- **fonte que falha vira ``Unknown``**, nunca o valor velho (K04): erro de leitura é
  ``Unknown(source_failed)``, item que não existe é ``Unknown(not_found)``;
- **autorização por objeto**: carrinho, cliente e pedido só do sujeito do contexto
  confiável, pela ``Ownership`` que o chamador injeta; o resto é ``object_forbidden``;
- **consulta não é reserva**, e **"pode prometer" não é "há unidade separada"** (K27): a
  promessa devolve as quatro leituras do Stockman separadas (o pronto agora, o esperado, o
  planejado e o que se pode prometer), sem reduzir a "disponível".

Só leitura: nada aqui escreve no comércio (a execução é o N6).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Protocol

from conversational_commerce.contracts import Known, Money, Quantity, TermsDocument, Unknown, seal
from conversational_commerce.contracts.common import Unavailable
from conversational_commerce.ports import (
    Capabilities,
    CartLine,
    ItemSummary,
    PortError,
    PromiseReading,
    ReferenceReading,
    TrustedContext,
)
from conversational_commerce.ports.commerce_read import OPERATIONS

from shopman.shop.policies.order_payment import conversation_payment_methods, sole_payment_method
from shopman.shop.services import order_composition

logger = logging.getLogger(__name__)

PORT = "commerce_read"
CURRENCY = "BRL"
FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"
# P14 do perfil da Nice: o fato vale para o turno. O turno da Concierge tem posse por 120 s.
FACT_VALIDITY_SECONDS = 120
PRODUCER_NAME = "shopman-commerce-read"
# Operações declaradas que o Shopman ainda não responde: ``scarcity`` (nenhuma previsão no D1);
# ``knowledge`` quando a superfície não dá a fonte das perguntas frequentes (``Knowledge``); ``safety`` quando
# ela não dá a língua dos alérgenos (``SafetyLanguage``); ``quote_change`` sem a fonte das mudanças em pedido
# (``OrderChanges``); ``cart_elsewhere`` sem a fonte da
# sacola no outro canal (``CartsElsewhere``). Devolvem vazio, ``Unknown`` e ``Unavailable``, nunca um
# valor inventado.
UNSUPPORTED = ("knowledge", "safety", "scarcity", "quote_change", "cart_elsewhere")
#: Quantas respostas a porta devolve por pergunta, em ordem de relevância. O motor cita só a primeira.
KNOWLEDGE_LIMIT = 3


def instant(moment: datetime | None = None) -> str:
    moment = moment or datetime.now(UTC)
    return moment.astimezone(UTC).strftime(FORMAT)


class Ownership(Protocol):
    """Quem diz o que é do sujeito do contexto confiável. Mora com a superfície (a Concierge)."""

    def cart(self, ctx: TrustedContext) -> str | None: ...

    def new_cart(self, ctx: TrustedContext) -> str | None:
        """A sacola que o sujeito ainda vai ter (sem nenhuma aberta), ou ``None``. Ela nasce no efeito."""
        ...

    def customer(self, ctx: TrustedContext) -> str | None: ...

    def owns_order(self, ctx: TrustedContext, order_ref: str) -> bool: ...

    def order_owner(self, ctx: TrustedContext) -> OrderOwner | None:
        """Por quem os pedidos do sujeito se acham (o cliente e o telefone transportado), ou ``None``: ninguém.
        A regra de titularidade é a do Shopman (``customer_identity_filter``), nunca da superfície."""
        ...


@dataclass(frozen=True)
class OrderOwner:
    customer_ref: str | None = None
    phone: str | None = None
    # A conversa do sujeito, para o que ela já recebeu do pedido (o código Pix, OC-10). Sem ela, nada se afirma.
    conversation_id: int | None = None


#: A frase do momento do pedido, como a página do pedido a diz (``title``, ``message``) e o endereço dela
#: (``order_url``). É apresentação da superfície (a loja); sem ela, a projeção de conversa do Shopman.
OrderPresenter = Callable[[Any], dict]
#: Os estados de saída em que a resposta chegou ao fornecedor (``ConversationMessage.transport_state``).
PIX_SENT_STATES = ("accepted", "delivered", "read")
#: A casa vende o item e não o entrega mais hoje (depois do último horário, ou dia fechado).
NOT_TODAY = "not_today"
#: Quantos pedidos a situação mostra: os mesmos três da consulta de hoje (``order_status`` da Concierge).
ORDERS_SHOWN = 3


class Knowledge(Protocol):
    """As perguntas frequentes que a casa publicou, achadas pelo assunto. Mora com a superfície que as publica.

    ``answers`` devolve ``(ref, texto)`` em ordem de relevância, só do que está publicado, e nunca o horário:
    horário e feriado são do relógio da casa (``ClockPort.business_hours``), nunca de texto guardado (#3709).
    """

    def answers(self, query: str, *, channel_ref: str, limit: int) -> tuple[tuple[str, str], ...]: ...


class SafetyLanguage(Protocol):
    """Se a preocupação dita pelo cliente ("castanha", "lactose") é nomeada pelas fontes da casa (o aviso, os
    alérgenos declarados do item). É língua, e mora com a superfície; preocupação que ela não reconhece não é
    coberta."""

    def covers(self, concern: str, sources: tuple[str, ...]) -> bool: ...

    def join(self, names: tuple[str, ...]) -> str:
        """Os alérgenos declarados do item, como a casa os diz ("glúten, leite e ovos")."""
        ...

    def declare(self, declared: tuple[str, ...], may_contain: tuple[str, ...]) -> str:
        """O que o item declara e o que pode conter pelo contato na produção ("glúten; pode conter soja")."""
        ...


@dataclass(frozen=True)
class OrderChange:
    """O que o domínio diz da mudança que o sujeito pede num pedido: qual pedido, e ele como a mudança o deixa.

    ``lines``: ``[{"sku", "qty", "unit_price_q", "line_total_q"}]`` do pedido depois da mudança; ``added``: as que a
    mudança acrescenta (``[{"sku", "qty"}]``, vazio no cancelamento); ``total_q`` e ``balance_q`` (o que falta pagar
    depois dela, ``None`` quando o domínio não sabe); ``mode``, o recebimento do pedido."""

    order_ref: str
    lines: tuple[dict, ...]
    total_q: int
    mode: str
    version: int
    added: tuple[dict, ...] = ()
    balance_q: int | None = None
    # O total antes da mudança, quando ela muda o total sem mudar as linhas (o desconto na sacola).
    previous_total_q: int | None = None


@dataclass(frozen=True)
class OrderRefusal:
    """A recusa da mudança com o motivo que o domínio dá ao cliente (vira ``ChangeRefusal`` na porta)."""

    reason: str


class OrderChanges(Protocol):
    """A mudança num pedido já feito do sujeito, pela régua da casa. Mora com a superfície que a executa.

    ``find`` devolve a mudança, ou o código da recusa: ``not_found`` (nenhum pedido do sujeito aceita a mudança) ou
    ``forbidden`` (há o pedido, e a regra da casa não deixa); ou ``OrderRefusal``, a recusa com o motivo dito ao
    cliente."""

    def find(self, ctx: TrustedContext, action: str, parameters: dict) -> OrderChange | OrderRefusal | str: ...


def _merged_lines(lines) -> list[tuple[str, Decimal, int, int]]:
    """As linhas do mesmo SKU somadas, na ordem em que aparecem: o termo tem um item por referência.

    "Acrescenta mais 1 croissant" num pedido com croissant traz a linha que já estava e a nova; somadas, o total
    não muda. O preço unitário é o comum; com preços diferentes (a linha nova pelo preço de agora), é o médio da
    linha somada, arredondado, e o total da linha é a soma exata.
    """
    merged: dict[str, list] = {}
    for line in lines:
        sku = str(line["sku"])
        qty = Decimal(str(line["qty"]))
        unit_q, total_q = int(line.get("unit_price_q") or 0), int(line.get("line_total_q") or 0)
        if sku not in merged:
            merged[sku] = [qty, {unit_q}, total_q]
        else:
            merged[sku][0] += qty
            merged[sku][1].add(unit_q)
            merged[sku][2] += total_q
    out = []
    for sku, (qty, units, total_q) in merged.items():
        unit_q = next(iter(units)) if len(units) == 1 else (int(round(total_q / qty)) if qty else 0)
        out.append((sku, qty, unit_q, total_q))
    return out


def order_version(order) -> int:
    """A versão do pedido que os termos da mudança citam e que o efeito confere: o estado dele (situação, linhas,
    total) num número. O pedido não tem revisão; qualquer mudança nele, entre a pergunta e o "sim", muda a versão."""
    import hashlib

    items = sorted((str(item.sku), str(item.qty), int(item.line_total_q or 0))
                   for item in order_composition.effective_items(order))
    digest = hashlib.sha256(repr((order.status, items, order_composition.effective_total_q(order))).encode()).hexdigest()
    return int(digest[:8], 16) % 2_000_000_000 + 1


class CartsElsewhere(Protocol):
    """A sacola do sujeito em outro canal da casa (OC-18). Mora com a superfície que faz a passagem (a Concierge).

    ``cart_elsewhere`` devolve ``None`` sem sacola aberta lá, ou o dicionário do contrato da porta
    (``ref``, ``channel``, ``count``, ``subtotal``, ``can_bring``, ``moved_from_here``), só do sujeito.
    """

    def cart_elsewhere(self, ctx: TrustedContext) -> dict | None: ...


class DenyAll:
    """Sem superfície que resolva o sujeito: nada pessoal se lê (o padrão seguro)."""

    def cart(self, ctx: TrustedContext) -> str | None:
        return None

    def new_cart(self, ctx: TrustedContext) -> str | None:
        return None

    def customer(self, ctx: TrustedContext) -> str | None:
        return None

    def owns_order(self, ctx: TrustedContext, order_ref: str) -> bool:
        return False

    def order_owner(self, ctx: TrustedContext) -> OrderOwner | None:
        return None


@dataclass
class ShopmanCommerceRead:
    """A porta de leitura do comércio, no canal de venda ``channel_ref``."""

    channel_ref: str
    ownership: Ownership = None  # type: ignore[assignment]
    # Sem fonte, ``knowledge`` é declarada e não suportada: o motor verifica com a equipe.
    knowledge_source: Knowledge | None = None
    order_presenter: OrderPresenter | None = None
    # Sem língua dos alérgenos, ``safety`` é declarada e não suportada: a alergia vai a uma pessoa.
    safety_language: SafetyLanguage | None = None
    # Sem fonte, ``quote_change`` é declarada e não suportada: o motor diz a limitação, com a equipe.
    order_changes: OrderChanges | None = None
    # Sem fonte, ``cart_elsewhere`` não é suportada: a casa sem passagem entre canais.
    elsewhere_source: CartsElsewhere | None = None
    now: Callable[[], datetime] = lambda: datetime.now(UTC)
    fact_validity_seconds: int = FACT_VALIDITY_SECONDS
    new_id: Callable[[str], str] | None = None

    PORT = PORT

    def __post_init__(self) -> None:
        if self.ownership is None:
            self.ownership = DenyAll()
        self._sequence = 0

    # ── comum ────────────────────────────────────────────────────────────────
    def capabilities(self) -> Capabilities:
        given = {"knowledge": self.knowledge_source, "safety": self.safety_language,
                 "quote_change": self.order_changes, "cart_elsewhere": self.elsewhere_source}
        unsupported = tuple(o for o in UNSUPPORTED if given.get(o) is None)
        return Capabilities(port=PORT, operations=OPERATIONS, unsupported=unsupported, guarantees={
            "fact_validity_seconds": self.fact_validity_seconds, "object_authorization": True,
            "promise_is_not_reservation": True, "source_failure_is_unknown": True})

    def _id(self, prefix: str) -> str:
        if self.new_id is not None:
            return self.new_id(prefix)
        self._sequence += 1
        return f"{prefix}-{int(self.now().timestamp() * 1_000_000)}-{self._sequence}"

    def _known(self, value: Any, source: str, *, version: str | None = None) -> Known:
        now = self.now()
        return Known(value=value, source=source, observed_at=instant(now),
                     valid_until=instant(now + timedelta(seconds=self.fact_validity_seconds)), source_version=version)

    def _channel(self):
        from shopman.shop.models import Channel

        return Channel.objects.filter(ref=self.channel_ref).first()

    def _price_q(self, product) -> int:
        from shopman.shop.services.display_prices import resolve_prices

        channel = self._channel()
        if channel is None:
            raise LookupError(f"canal {self.channel_ref} não existe")
        return int(resolve_prices(channel, [product])[product.sku])

    # ── catálogo ─────────────────────────────────────────────────────────────
    def search_catalog(self, ctx: TrustedContext, query: str) -> tuple[ItemSummary, ...]:
        """Os itens publicados e vendáveis cujo nome ou SKU contém ``query``, com o preço do canal."""
        from django.db.models import Q
        from shopman.offerman.models import Product

        try:
            needle = (query or "").strip()
            products = Product.objects.filter(is_published=True, is_sellable=True)
            if needle:
                products = products.filter(Q(name__icontains=needle) | Q(sku__icontains=needle))
            return tuple(ItemSummary(ref=p.sku, name=p.name, unit=p.unit or "unit",
                                     price={"amount_minor": self._price_q(p), "currency": CURRENCY})
                         for p in products.order_by("sku")[:50])
        except Exception as error:  # noqa: BLE001 - a fonte falhou: a porta diz, não inventa
            logger.warning("conversational.search_catalog: fonte falhou", exc_info=True)
            raise PortError("provider_unavailable", f"catálogo fora: {type(error).__name__}") from error

    def resolve_reference(self, ctx: TrustedContext, mention: str, cart_ref: str | None) -> ReferenceReading:
        """O que o trecho dito pode ser no catálogo (``conversational.reference``) e a sacola do sujeito.

        Qual item o cliente quis, o motor decide; aqui só se lê. A sacola é só a do sujeito (a aberta ou a que
        ainda vai nascer, vazia); de outro sujeito, ``object_forbidden``. A linha de taxa de entrega não é item.
        """
        from shopman.orderman.models import Session

        from shopman.shop.modifiers import _is_non_merchandise_line

        from . import reference

        if cart_ref and cart_ref not in {self.ownership.cart(ctx), self.ownership.new_cart(ctx)}:
            raise PortError("object_forbidden", "sacola inexistente ou de outro sujeito")
        try:
            entries = reference.catalog_entries() if mention.strip() else []
            found = reference.candidates(mention, entries) if mention.strip() else ()
            session = (Session.objects.filter(session_key=cart_ref, channel_ref=self.channel_ref).first()
                       if cart_ref else None)
            lines = [line for line in (session.items or []) if not _is_non_merchandise_line(line)
                     and Decimal(str(line.get("qty") or 0)) > 0] if session is not None else []
        except Exception as error:  # noqa: BLE001 - a fonte falhou: a porta diz, não inventa
            logger.warning("conversational.resolve_reference: fonte falhou", exc_info=True)
            raise PortError("provider_unavailable", f"catálogo fora: {type(error).__name__}") from error
        key = reference.mention_key(mention)
        near = reference.corrected(mention, entries) if mention.strip() and not found else None
        if near is not None and len(near[1]) > 1:
            # A palavra quase certa que é de vários itens ("bagete"): o mesmo caminho da palavra certa.
            key, found = near
        suggested = reference.suggestion(mention, entries) if mention.strip() and not found else None
        return ReferenceReading(mention=mention.strip() or None, key=key or None, candidates=found,
                                cart=tuple(CartLine(ref=str(line.get("sku")), quantity=_text(line.get("qty")))
                                           for line in lines),
                                suggestion=suggested[1] if suggested else None,
                                suggestion_kind=suggested[0] if suggested else None)

    def substitutes(self, ctx: TrustedContext, ref: str) -> tuple[ItemSummary, ...]:
        """O que a casa oferece no lugar de ``ref``: o motor de substitutos da loja (``services.substitutes.find``).

        A relevância é a regra da casa ``suggestion.substitute`` (a fronteira de ``must_match``: sabor e natureza,
        pão por pão, nunca bebida por pão), e só sai o que cabe agora (``can_order``) e não se parece
        só pelo tamanho (``reference.alike_only_in_size``: a geleia "mini" não é alternativa ao croissant mini). Vazio quando não há.
        """
        from shopman.offerman.models import Product

        from shopman.shop.services import substitutes

        from . import reference

        try:
            found = [row for row in substitutes.find(ref, channel=self.channel_ref) if row.get("can_order")]
            entries = {entry.ref: entry for entry in reference.catalog_entries([ref, *(row["sku"] for row in found)])}
            if ref in entries:
                found = [row for row in found if row["sku"] in entries
                         and not reference.alike_only_in_size(entries[ref], entries[row["sku"]])]
            units = dict(Product.objects.filter(sku__in=[row["sku"] for row in found]).values_list("sku", "unit"))
        except Exception as error:  # noqa: BLE001 - a fonte falhou: a porta diz, não inventa
            logger.warning("conversational.substitutes: fonte falhou", exc_info=True)
            raise PortError("provider_unavailable", f"substitutos fora: {type(error).__name__}") from error
        return tuple(ItemSummary(ref=row["sku"], name=row["name"], unit=units.get(row["sku"]) or "unit",
                                 price={"amount_minor": int(row["price_q"] or 0), "currency": CURRENCY})
                     for row in found if row.get("price_q"))

    def read_item(self, ctx: TrustedContext, ref: str):
        from shopman.offerman.models import Product

        try:
            product = Product.objects.active().filter(sku=ref).first()
            if product is None:
                return Unknown(reason="not_found")
            # Oculto ou pausado é o item da casa fora de venda agora: "não está disponível agora", sem o motivo.
            value = {"ref": product.sku, "name": product.name, "unit": product.unit or "unit",
                     "price_minor": self._price_q(product), "currency": CURRENCY,
                     "sellable": bool(product.is_published and product.is_sellable)}
            # O preço e quantos cabem num campo só: a casa que diz os dois na mesma frase os lê do mesmo fato.
            value["offer"] = {"price_minor": value["price_minor"],
                              "left": self._left(ctx, ref) if value["sellable"] else None}
        except Exception:  # noqa: BLE001 - K04: a fonte que falha vira Unknown, nunca o valor velho
            logger.warning("conversational.read_item: fonte falhou", exc_info=True)
            return Unknown(reason="source_failed")
        return self._known(value, f"offerman:{self.channel_ref}")

    def _left(self, ctx: TrustedContext, ref: str) -> int | None:
        """Quantas unidades a sacola do sujeito ainda aceita agora: a conta que a aceita ou recusa, já sem o reservado.

        ``None``, e a casa não diz número: sem estoque contado ou feito na hora (não há teto), parte ou tudo de uma
        fornada que ainda não saiu, sacola de outro dia, ou leitura que falhou. É uma foto: nada fica reservado.
        """
        from django.utils import timezone

        from shopman.shop.services import availability
        from shopman.shop.services.cart import _cart_date, get_open_session

        try:
            today = timezone.localdate(self.now())
            cart = self.ownership.cart(ctx)
            session = get_open_session(session_key=cart, channel_ref=self.channel_ref) if cart else None
            if _cart_date(session) not in (None, today):
                return None
            decision = availability.decide(ref, Decimal("1"), channel_ref=self.channel_ref, target_date=today)
            ceiling, ready = decision.get("orderable_ceiling"), decision.get("ready_qty")
            if not decision.get("approved") or ceiling is None or ready is None or ready < ceiling:
                return None
            return int(ceiling)
        except Exception:  # noqa: BLE001 - sem a conta, a frase sai sem o número, e o item segue
            logger.warning("conversational.read_item: quantos cabem não se leu", exc_info=True)
            return None

    # ── promessa ─────────────────────────────────────────────────────────────
    def promise(self, ctx: TrustedContext, ref: str, quantity: Quantity, when: str) -> PromiseReading:
        """As quatro leituras do Stockman, separadas. ``promisable`` é a decisão do orquestrador."""
        from shopman.shop.services import availability

        target = _date_of(when)
        failed = Unknown(reason="source_failed")
        try:
            decision = availability.decide(ref, Decimal(quantity.value), channel_ref=self.channel_ref,
                                           target_date=target)
        except Exception:  # noqa: BLE001
            logger.warning("conversational.promise: fonte falhou", exc_info=True)
            return PromiseReading(ref=ref, quantity=quantity, factual=failed, expected=failed, planned=failed,
                                  promisable=failed)
        source = f"stockman:{decision.get('source', 'promise')}"
        promisable = self._known(bool(decision.get("approved")), source)
        factual = expected = planned = Unknown(reason="not_supported")
        if decision.get("source") == "stock.promise_decision":
            reading = self._stock_reading(ref, quantity, decision.get("target_date") or target)
            if reading is None:
                factual = expected = planned = failed
            elif reading.available_qty is None:
                # Sem ledger no Stockman: "não se sabe", nunca "ilimitado" (PromiseDecision).
                factual = expected = planned = Unknown(reason="not_supported")
            else:
                factual = self._known(_text(reading.available), "stockman:ready")
                expected = self._known(_text(reading.expected), "stockman:expected")
                planned = self._known(_text(reading.planned), "stockman:planned")
        available_from = self._available_from(ref, when, source) if decision.get("approved") else Unknown(
            reason="not_supported")
        if available_from is NOT_TODAY:
            # A casa vende, mas não entrega mais hoje (depois do último horário, ou dia fechado). Com o item em mãos
            # quem responde é o pronto; sem ele, hoje não cabe: "não está disponível agora", e não uma pergunta à
            # equipe (o feito na hora, #3943).
            available_from = Unknown(reason="not_supported")
            if factual is not failed and not _in_hand(factual, quantity):
                promisable = self._known(False, source)
        return PromiseReading(ref=ref, quantity=quantity, factual=factual, expected=expected, planned=planned,
                              promisable=promisable, available_from=available_from)

    def _available_from(self, ref: str, when: str, source: str) -> Any:
        """Em mãos agora (``None``) ou a hora de hoje a partir da qual sai (``"HH:MM"``): a régua da Loja.

        A mesma ``ready_window`` que escreve "Disponível agora" e "Disponível a partir das 15h" na Loja
        (``storefront/presentation/promise.promise_for``): a Concierge e a Loja nunca divergem. Sem horário
        hoje (a primeira janela cai noutro dia), ``NOT_TODAY``; sem leitura, não se sabe: ``Unknown``.
        """
        from django.utils import timezone

        from shopman.shop.projections.ready_promise import read_promise_facts, ready_window

        try:
            moment = datetime.strptime(when, FORMAT).replace(tzinfo=UTC)
        except (TypeError, ValueError):
            return Unknown(reason="not_supported")
        try:
            facts = read_promise_facts([ref], channel_ref=self.channel_ref, now=moment)
            window = ready_window(ref, facts, orderable=True)
        except Exception:  # noqa: BLE001
            logger.warning("conversational.promise: hora de pronto falhou", exc_info=True)
            return Unknown(reason="source_failed")
        if window is None:
            return Unknown(reason="not_supported")
        if window.day != facts.today:
            return NOT_TODAY
        now_clock = timezone.localtime(moment).time()
        if window.target == facts.today and (window.ready_at is None or window.ready_at <= now_clock):
            return self._known(None, source)
        return self._known(window.start.strftime("%H:%M"), source)  # hora-ok: contrato HH:MM da porta

    def _stock_reading(self, ref: str, quantity: Quantity, target):
        """A ``PromiseDecision`` inteira, com o esperado e o planejado que o dict de ``decide`` não leva."""
        try:
            from shopman.stockman.services.availability import decision_from_availability

            from shopman.shop.adapters import get_adapter
            from shopman.shop.services.availability import availability_kwargs

            adapter = get_adapter("stock")
            scope = adapter.get_channel_scope(self.channel_ref)
            info = adapter.get_availability(ref, target_date=target, **availability_kwargs(scope, target))
            return decision_from_availability(ref, Decimal(quantity.value), info, target_date=target)
        except Exception:  # noqa: BLE001
            logger.warning("conversational.promise: leitura do estoque falhou", exc_info=True)
            return None

    # ── cotação ──────────────────────────────────────────────────────────────
    def quote(self, ctx: TrustedContext, cart_ref: str) -> TermsDocument:
        """Os termos da sacola do sujeito, selados. Só a sacola dele (autorização por objeto)."""
        from shopman.orderman.models import Session

        if not cart_ref or self.ownership.cart(ctx) != cart_ref:
            raise PortError("object_forbidden", "sacola inexistente ou de outro sujeito")
        session = Session.objects.filter(session_key=cart_ref, channel_ref=self.channel_ref).first()
        if session is None:
            raise PortError("object_forbidden", "sacola inexistente ou de outro sujeito")
        from shopman.shop.modifiers import _is_non_merchandise_line

        items = []
        for line in session.items or []:
            if _is_non_merchandise_line(line):
                # A linha da taxa de entrega é cobrança, não item: a taxa entra uma vez, pelo ajuste (como o
                # carrinho, ``projections.cart``). Com ela nos itens, o resumo dizia "1 × DELIVERY_FEE" e somava a
                # taxa duas vezes (ensaio no ar, 24/11).
                continue
            items.append({"ref": str(line.get("sku")), "quantity": {"value": _text(line.get("qty")), "unit": "unit"},
                          "unit_price": {"amount_minor": int(line.get("unit_price_q") or 0), "currency": CURRENCY},
                          "line_total": {"amount_minor": int(line.get("line_total_q") or 0), "currency": CURRENCY}})
        if not items:
            raise PortError("fact_unavailable", "sacola vazia: não há termos a cotar")
        data = session.data or {}
        adjustments = []
        fee = int(data.get("delivery_fee_q") or 0)
        if fee:
            adjustments.append({"code": "delivery_fee", "amount": {"amount_minor": fee, "currency": CURRENCY}})
        total = terms_total(session)
        now = self.now()
        return seal(TermsDocument(
            id=self._id("terms"), tenant=ctx.tenant, environment=ctx.environment, trace_id=self._id("trace"),
            occurred_at=instant(now), producer={"name": PRODUCER_NAME, "version": "1"},
            terms_id=f"{cart_ref}-r{session.rev}", version=max(1, int(session.rev or 0)), items=items,
            adjustments=adjustments, total={"amount_minor": total, "currency": CURRENCY},
            recipient={"subject_ref": ctx.subject or "unknown-subject"},
            fulfillment=_fulfillment(data, cart_ref), conditions=_fulfillment_conditions(data, self.channel_ref, cart_ref),
            valid_until=instant(now + timedelta(minutes=self._hold_minutes())),
        ))

    def quote_change(self, ctx: TrustedContext, action: str, subject_ref: str, parameters: dict):
        """A mudança num pedido do sujeito, cotada e selada (v2 4.7): o pedido que a casa escolhe e ele como a
        mudança o deixa. A recusa da casa é ``Unknown`` (``not_found``, ``forbidden``); a fonte que falha, também."""
        from conversational_commerce.ports import CartLine, ChangeQuote, ChangeRefusal

        if self.order_changes is None:
            raise PortError("capability_missing", "sem fonte de mudança em pedido")
        if ctx.subject is not None and subject_ref != ctx.subject:
            raise PortError("object_forbidden", "pedido de outro sujeito")
        try:
            found = self.order_changes.find(ctx, action, dict(parameters))
        except Exception:  # noqa: BLE001 - K04: a fonte que falha vira Unknown, nunca o valor velho
            logger.warning("conversational.quote_change: fonte falhou", exc_info=True)
            return Unknown(reason="source_failed")
        if isinstance(found, OrderRefusal):
            return ChangeRefusal(action=action, reason=found.reason)
        if isinstance(found, str):
            return Unknown(reason="forbidden" if found == "forbidden" else "not_found")
        items = [{"ref": sku, "quantity": {"value": _text(qty), "unit": "unit"},
                  "unit_price": {"amount_minor": unit_q, "currency": CURRENCY},
                  "line_total": {"amount_minor": total_q, "currency": CURRENCY}}
                 for sku, qty, unit_q, total_q in _merged_lines(found.lines)]
        lines_total = sum(item["line_total"]["amount_minor"] for item in items)
        adjustments = ([{"code": "order_adjustments", "amount": {"amount_minor": found.total_q - lines_total,
                                                                 "currency": CURRENCY}}]
                       if found.total_q != lines_total else [])
        now = self.now()
        terms = seal(TermsDocument(
            id=self._id("terms"), tenant=ctx.tenant, environment=ctx.environment, trace_id=self._id("trace"),
            occurred_at=instant(now), producer={"name": PRODUCER_NAME, "version": "1"},
            terms_id=f"{found.order_ref}-{action}-v{found.version}", version=found.version, items=items,
            adjustments=adjustments, total={"amount_minor": found.total_q, "currency": CURRENCY},
            recipient={"subject_ref": subject_ref}, fulfillment={"mode": found.mode or "pickup"},
            valid_until=instant(now + timedelta(minutes=self._hold_minutes()))))
        balance = (Money(amount_minor=found.balance_q, currency=CURRENCY) if found.balance_q is not None else None)
        previous = (Money(amount_minor=found.previous_total_q, currency=CURRENCY)
                    if found.previous_total_q is not None else None)
        return ChangeQuote(action=action, target=found.order_ref, terms=terms, balance=balance, previous_total=previous,
                           added=tuple(CartLine(ref=str(line["sku"]), quantity=_text(line["qty"]))
                                       for line in found.added))

    def requirements(self, ctx: TrustedContext, cart_ref: str):
        """O que os termos da sacola ainda exigem do cliente, e as opções do canal para cada condição.

        Hoje, a forma de pagamento: falta quando o canal oferece mais de uma e a sacola não tem
        nenhuma escolhida (a MESMA regra do ``review_order`` da casa, que grava o pedido). As opções
        são as do canal sem dinheiro (D-003, a mesma lista do fechamento de hoje). Vale também para
        a sacola que o sujeito ainda vai ter: "2 croissants, pago no pix" no primeiro pedido.
        """
        from shopman.orderman.models import Session

        if not cart_ref or cart_ref not in {self.ownership.cart(ctx), self.ownership.new_cart(ctx)}:
            raise PortError("object_forbidden", "sacola inexistente ou de outro sujeito")
        try:
            methods = conversation_payment_methods(self.channel_ref)
            session = Session.objects.filter(session_key=cart_ref, channel_ref=self.channel_ref).first()
            data = (session.data if session is not None else None) or {}
            delivery = data.get("fulfillment_type") == "delivery"
            # O cadastro do cliente também é fonte: se não se lê, não se sabe se ele tem endereço salvo.
            saved = self._saved_address_refs(ctx, cart_ref) if delivery else []
        except Exception:  # noqa: BLE001 - K04: a fonte que falha vira Unknown, nunca o valor velho
            logger.warning("conversational.requirements: fonte falhou", exc_info=True)
            return Unknown(reason="source_failed")
        value: dict = {"missing": []}
        value.update(_fulfillment_requirements(data, self.channel_ref))
        value["missing"] = [code for code in FULFILLMENT_CODES if code in value]
        if delivery:
            # A ordem do fechamento: o endereço (e o que falta nele) antes do pagamento.
            value.update(_address_requirements(data, saved=saved))
            value["missing"] += [code for code in ADDRESS_CODES if code in value]
            if data.get("delivery_date") and not any(code in value for code in ADDRESS_CODES) \
                    and not data.get("delivery_time_slot"):
                # A janela, depois do endereço completo: a loja on-line exige a janela na entrega (coordenação,
                # 24/11). As opções, a casa diz no envio (a grade do dia); o fato leva o dia.
                value["delivery_window"] = {"date": str(data["delivery_date"])}
                value["missing"].append("delivery_window")
        chosen = str((data.get("payment") or {}).get("method") or "")
        if chosen not in methods and len(methods) > 1:
            value["missing"].append("payment_method")
        value["payment_method"] = methods
        return self._known(value, "shop:channel_config")

    def _saved_address_refs(self, ctx: TrustedContext, cart_ref: str) -> list[str]:
        """Os endereços do cadastro do cliente do sujeito (só o dele: a posse diz quem é), por referência opaca.

        ``saved-address:<sacola>:<id>``, na ordem em que o fechamento oferece (o padrão primeiro, depois o
        mais recente, ``address.saved_addresses``). O texto nunca sai daqui (P17): quem o diz é o formatador
        de referência da casa, no envio.
        """
        customer = self.ownership.customer(ctx)
        if not customer:
            return []
        from shopman.guestman.services import address as address_service

        found = sorted(address_service.addresses(customer),
                       key=lambda saved: (not saved.is_default, -saved.updated_at.timestamp(), saved.pk))
        return [saved_address_ref(cart_ref, saved) for saved in found]

    def _hold_minutes(self) -> int:
        """Os termos valem enquanto valem as reservas da sacola (``stock.hold_ttl_minutes`` do canal).

        É a mesma conta que as reservas fazem (``availability.channel_hold_ttl_minutes``,
        com o padrão seguro que o ``ChannelConfig`` declara para ``None``). Sem substituto
        aqui: configuração do canal que não se lê levanta, e a cotação falha fechada
        (trava ``test_instance_runtime_config``).
        """
        from shopman.shop.services.availability import channel_hold_ttl_minutes

        return max(1, channel_hold_ttl_minutes(self.channel_ref))

    # ── pedido, cliente, política ────────────────────────────────────────────
    def read_order(self, ctx: TrustedContext, ref: str):
        from shopman.orderman.models import Order

        if not self.ownership.owns_order(ctx, ref):
            raise PortError("object_forbidden", "pedido de outro sujeito")
        try:
            order = Order.objects.filter(ref=ref).first()
        except Exception:  # noqa: BLE001 - K04: a fonte que falha vira Unknown, nunca o valor velho
            logger.warning("conversational.read_order: fonte falhou", exc_info=True)
            return Unknown(reason="source_failed")
        if order is None:
            return Unknown(reason="not_found")
        try:
            moment = self._order_moment(self._due(order))
            moment.update(self._order_conduct(ctx, order))
        except Exception:  # noqa: BLE001 - K04: a frase do momento que não se lê vira Unknown, nunca outra
            logger.warning("conversational.read_order: frase do momento falhou order=%s", order.ref, exc_info=True)
            return Unknown(reason="source_failed")
        return self._known({"ref": order.ref, "status": order.status,
                            "total": {"price_minor": order_composition.effective_total_q(order),
                                      "currency": CURRENCY},
                            "created_at": instant(order.created_at), **moment}, "orderman")

    @staticmethod
    def _due(order):
        """O pedido no estado que o prazo já decidiu, como a página do pedido o mostra ao abrir.

        O Pix vencido sai cancelado, a confirmação otimista vencida sai confirmada e a entrega vencida sai concluída
        (``customer_orders.resolve_*_if_due``, as MESMAS transições, idempotentes, que a página e a consulta de hoje
        fazem). Sem isso, "falta pagar?" diria "falta" de um pedido que o prazo já cancelou (#3878)."""
        from shopman.shop.services import customer_orders

        customer_orders.resolve_confirmation_timeout_if_due(order)
        customer_orders.resolve_payment_timeout_if_due(order)
        customer_orders.resolve_delivery_auto_complete_if_due(order)
        order.refresh_from_db()
        return order

    def _order_moment(self, order) -> dict:
        """A frase do momento do pedido (``title``, ``message``) e o endereço da página dele (``order_url``)."""
        if self.order_presenter is not None:
            found = self.order_presenter(order)
        else:
            from shopman.shop.services.conversation import build_order_conversation

            projection = build_order_conversation(order, channel_ref=self.channel_ref)
            # Sem apresentador injetado (a camada de loja é quem apresenta), a
            # projeção de conversa só dá o dado e o endereço: sem texto inventado.
            found = {"order_url": projection.tracking_url}
        return {key: str(found.get(key) or "") for key in ("title", "message", "order_url")}

    def _order_conduct(self, ctx: TrustedContext, order) -> dict:
        """O que o cliente faz com o pedido agora, como a projeção de conversa do Shopman o oferece.

        ``pix_code``: o copia e cola do Pix vigente (ação ``copy`` habilitada), ou ``None``. ``actions``: as demais
        ações habilitadas (``ref``, ``kind``, ``label``, ``href``, ``method``), na ordem da projeção; quem diz cada
        uma é a casa. ``pix_sent_at``: quando esta conversa recebeu o código vigente (o aviso do pedido gravado
        nela, ou uma resposta que saiu), ou ``None`` (OC-10)."""
        from shopman.shop.services.conversation import build_order_conversation

        projection = build_order_conversation(order, channel_ref=self.channel_ref)
        enabled = [action for action in projection.actions if action.enabled]
        pix_code = next((str(action.value).strip() for action in enabled
                         if action.kind == "copy" and str(action.value or "").strip()), None)
        actions = [{"ref": action.ref, "kind": action.kind, "label": action.label, "href": action.href,
                    "method": action.method} for action in enabled if action.kind != "copy"]
        return {"pix_code": pix_code, "actions": actions,
                "pix_sent_at": self._pix_sent_at(ctx, order, pix_code) if pix_code else None}

    def _pix_sent_at(self, ctx: TrustedContext, order, code: str) -> str | None:
        """O instante em que esta conversa recebeu o código Pix vigente do pedido (código regenerado não conta)."""
        from django.db.models import Q

        from shopman.shop.models import ConversationMessage
        from shopman.shop.services.notification import ORDER_NOTICE_NOTE

        owner = self.ownership.order_owner(ctx)
        if owner is None or not owner.conversation_id:
            return None
        sent = (ConversationMessage.objects.filter(conversation_id=owner.conversation_id, text__contains=code)
                .filter(Q(kind=ConversationMessage.Kind.NOTE, envelope__kind=ORDER_NOTICE_NOTE,
                          envelope__order_ref=order.ref)
                        | Q(kind=ConversationMessage.Kind.REPLY, transport_state__in=PIX_SENT_STATES))
                .order_by("-pk").values_list("created_at", flat=True).first())
        return instant(sent) if sent is not None else None

    def subject_orders(self, ctx: TrustedContext) -> tuple[str, ...]:
        """Os pedidos do sujeito, o mais novo primeiro, os mesmos três da consulta de hoje.

        A titularidade é a regra única do Shopman (``customer_identity_filter``: pedido com dono só pelo cliente;
        pelo telefone, só o de convidado), pelo dono que a superfície diz (``Ownership.order_owner``)."""
        from shopman.orderman.models import Order

        from shopman.shop.services.customer_orders import customer_identity_filter

        owner = self.ownership.order_owner(ctx)
        if owner is None:
            return ()
        identity = customer_identity_filter(customer_ref=owner.customer_ref or None, phone=owner.phone or None)
        if identity is None:
            return ()
        try:
            refs = Order.objects.filter(identity).distinct().order_by("-created_at").values_list("ref", flat=True)
            return tuple(refs[:ORDERS_SHOWN])
        except Exception as error:  # noqa: BLE001 - a fonte falhou: a porta diz, não inventa
            logger.warning("conversational.subject_orders: fonte falhou", exc_info=True)
            raise PortError("provider_unavailable", f"pedidos fora: {type(error).__name__}") from error

    def read_customer(self, ctx: TrustedContext, ref: str):
        """Só a referência do próprio cliente. Nome, telefone e endereço não saem (P17)."""
        if not ref or self.ownership.customer(ctx) != ref:
            raise PortError("object_forbidden", "cliente que não é o sujeito do contexto")
        return self._known({"ref": ref}, "guestman")

    def read_policy(self, ctx: TrustedContext, policy_id: str):
        """A política da casa que o Shopman sabe dizer: o horário (``hours``) e com quem o cliente fala
        (``identity``: a automação da casa, pelo nome da ``Shop``)."""
        if policy_id == "identity":
            return self._identity()
        if policy_id != "hours":
            return Unknown(reason="not_found")
        try:
            from shopman.shop.services.business_calendar import current_business_state

            state = current_business_state()
            value = {"open": bool(state.is_open), "opens": state.opens_at, "closes": state.closes_at}
        except Exception:  # noqa: BLE001 - K04: a fonte que falha vira Unknown, nunca o valor velho
            logger.warning("conversational.read_policy: fonte falhou", exc_info=True)
            return Unknown(reason="source_failed")
        return self._known(value, "shop:business_calendar")

    def _identity(self):
        from shopman.shop.models import Shop

        try:
            name = (Shop.load().name or "").strip()
        except Exception:  # noqa: BLE001 - K04: a fonte que falha vira Unknown, nunca o valor velho
            logger.warning("conversational.read_policy: identidade falhou", exc_info=True)
            return Unknown(reason="source_failed")
        return self._known({"shop_name": name}, "shop:identity") if name else Unknown(reason="not_found")

    def safety(self, ctx: TrustedContext, ref: str | None, concern: str | None):
        """O aviso de saúde da casa (``Shop.food_safety_notice``), os alérgenos declarados do item ``ref`` (o
        atributo ``alergenos``, o mesmo da página do produto) e se eles nomeiam a ``concern`` dita.

        Lista vazia é ``item_allergens`` ``None``: sem lista cadastrada, nunca "sem alérgeno". O que o item PODE
        conter pelo contato na produção vai junto e também cobre a preocupação. A casa sem aviso
        devolve o aviso vazio, e o motor manda a pergunta a uma pessoa.
        """
        if self.safety_language is None:
            return Unknown(reason="not_supported")
        from shopman.offerman.models import Product

        from shopman.shop.models import Shop
        from shopman.shop.services import attributes

        try:
            notice = (Shop.load().food_safety_notice or "").strip()
            item_name, declared, may_contain = None, (), ()
            if ref:
                product = Product.objects.filter(sku=ref).first()
                if product is None or not product.is_published:
                    return Unknown(reason="not_found")
                item_name = product.name
                declared = tuple(str(a) for a in (attributes.get_many([product], "alergenos").get(ref) or []) if a)
                may_contain = attributes.may_contain(product, declared)
            covered = not str(concern or "").strip() or self.safety_language.covers(str(concern), (notice, *declared, *may_contain))
        except Exception:  # noqa: BLE001 - K04: a fonte que falha vira Unknown, nunca o valor velho
            logger.warning("conversational.safety: fonte falhou", exc_info=True)
            return Unknown(reason="source_failed")
        value = {"notice": notice, "covered": bool(covered), "item_name": item_name,
                 "item_allergens": self.safety_language.declare(declared, may_contain) if may_contain
                 else self.safety_language.join(declared) if declared else None}
        return self._known(value, "shop:food_safety")

    def knowledge(self, ctx: TrustedContext, query: str) -> tuple:
        """As respostas aprovadas para o assunto, em ordem de relevância: ``Known({"topic", "text"})``.

        O texto é o que a casa publicou, inteiro; quem responde cita, não redige. A fonte que falha é
        ``(Unknown(source_failed),)`` (K04), e assunto sem resposta publicada é vazio.
        """
        if self.knowledge_source is None or not str(query or "").strip():
            return ()
        try:
            found = self.knowledge_source.answers(query, channel_ref=self.channel_ref, limit=KNOWLEDGE_LIMIT)
        except Exception:  # noqa: BLE001 - K04: a fonte que falha vira Unknown, nunca o valor velho
            logger.warning("conversational.knowledge: fonte falhou", exc_info=True)
            return (Unknown(reason="source_failed"),)
        return tuple(self._known({"topic": ref, "text": text}, f"shop:faq:{ref}") for ref, text in found if text)

    def cart_elsewhere(self, ctx: TrustedContext, cart_ref: str | None):
        """A sacola do sujeito no outro canal da casa (OC-18), ``Known(None)`` sem sacola lá.

        Quem lê é a superfície que faz a passagem (``elsewhere_source``); a fonte que falha levanta ``PortError``
        (nunca vira "não há sacola").
        """
        if self.elsewhere_source is None:
            raise PortError("capability_missing", "sem passagem entre canais")
        try:
            found = self.elsewhere_source.cart_elsewhere(ctx)
        except Exception as error:  # noqa: BLE001 - K04: a fonte que falha vira erro tipado, nunca "não há"
            logger.warning("conversational.cart_elsewhere: fonte falhou", exc_info=True)
            raise PortError("provider_unavailable", "a sacola do outro canal não se lê") from error
        return self._known(found, "shop:cart_elsewhere")

    def scarcity(self, ctx: TrustedContext, ref: str):
        return Unavailable(reason="not_supported")


#: Os códigos do endereço da entrega no ``requirements``, na ordem em que o fechamento pergunta.
ADDRESS_CODES = ("delivery_address_saved", "delivery_address", "delivery_address_details", "delivery_complement")
#: O quando, na ordem do fechamento de hoje (``order_closing.advance``): o dia, retirar ou entregar, e o horário
#: da retirada (o ``review_order`` da casa não grava retirada sem ele).
FULFILLMENT_CODES = ("fulfillment_date", "fulfillment_type", "delivery_time_slot")


def _in_hand(factual, quantity: Quantity) -> bool:
    """O pronto de agora cobre a quantidade. Sem ledger no Stockman, não se sabe: não cobre."""
    return isinstance(factual, Known) and factual.value is not None and (
        Decimal(str(factual.value)) >= Decimal(quantity.value))


def _fulfillment_requirements(data: dict, channel_ref: str) -> dict:
    """O que falta do quando. O horário vai só com o dia (os horários de retirada são do dia), e as opções
    dele, a casa diz no envio (o formatador lê a grade do dia): o fato leva o dia."""
    from shopman.shop.services.channel_policy import resolve_channel_policy

    types = [t for t in resolve_channel_policy(channel_ref).fulfillment_types if t in ("pickup", "delivery")]
    day = str(data.get("delivery_date") or "")
    kind = str(data.get("fulfillment_type") or "")
    found: dict = {}
    if not day:
        found["fulfillment_date"] = []
    if kind not in types and len(types) > 1:
        found["fulfillment_type"] = types  # com um modo só, o dia dito já o grava (o sítio do recebimento)
    if kind == "pickup" and day and not data.get("delivery_time_slot"):
        found["delivery_time_slot"] = {"date": day}
    return found


#: As chaves da sacola que dizem QUAL é o endereço da entrega: mudou uma, a referência é outra.
_ADDRESS_KEYS = ("delivery_address", "delivery_address_structured", "delivery_complement")


def address_ref(cart_ref: str, data: dict) -> str:
    """A referência opaca do endereço da sacola: o carrinho e um resumo do endereço gravado.

    P17: o texto nunca vai a contrato; vai um resumo de mão única, salgado pelo carrinho. A referência
    muda quando o endereço muda, por isso o recibo e o resumo reenviados dizem o endereço CONFIRMADO, e
    não o que estiver na sacola no momento do envio (o resolvedor recusa a referência velha e segura).
    """
    import hashlib
    import json

    said = {key: data.get(key) for key in _ADDRESS_KEYS}
    digest = hashlib.sha256(f"{cart_ref}|{json.dumps(said, sort_keys=True, default=str)}".encode()).hexdigest()
    return f"address:{cart_ref}:{digest[:16]}"


#: Os campos que dizem QUAL é o endereço do cadastro: mudou um, a referência oferecida não vale mais.
_SAVED_ADDRESS_FIELDS = ("formatted_address", "route", "street_number", "complement", "neighborhood", "city",
                         "state_code", "postal_code")


def saved_address_ref(cart_ref: str, saved) -> str:
    """A referência opaca de um endereço do cadastro: a sacola, o id e um resumo do endereço.

    P17: o texto nunca vai a contrato; vai um resumo de mão única, salgado pela sacola. O "sim" aceita a
    referência OFERECIDA; se o endereço foi editado depois da oferta, o resumo não casa e nada se grava com
    um endereço que o cliente não viu (``parse_saved_address_ref`` + ``saved_address_digest``).
    """
    return f"saved-address:{cart_ref}:{saved.pk}:{saved_address_digest(cart_ref, saved)}"


def saved_address_digest(cart_ref: str, saved) -> str:
    import hashlib
    import json

    said = {field: str(getattr(saved, field, "") or "") for field in _SAVED_ADDRESS_FIELDS}
    return hashlib.sha256(f"{cart_ref}|{json.dumps(said, sort_keys=True)}".encode()).hexdigest()[:16]


def parse_saved_address_ref(ref: str, cart_ref: str) -> tuple[str, str] | None:
    """O id e o resumo de uma referência do cadastro desta sacola, ou ``None``."""
    prefix = f"saved-address:{cart_ref}:"
    if not cart_ref or not str(ref).startswith(prefix):
        return None
    pk, _, digest = str(ref)[len(prefix):].partition(":")
    return (pk, digest) if pk and digest else None


def _address_requirements(data: dict, *, saved=()) -> dict:
    """O que falta no endereço da entrega, pela régua da nota (a MESMA da pergunta de hoje, ``address.question``).

    Sem endereço, quem tem endereço cadastrado ouve PRIMEIRO esse endereço (decisão do dono, 25/09/2026):
    é outra condição (``delivery_address_saved``), com os endereços do cadastro por referência opaca. Ela se
    responde com sim ou não: o "sim" aceita o primeiro (o padrão), o "não" pede outro endereço.
    """
    from shopman.shop.services import delivery_fiscal_identity as identity

    structured = data.get("delivery_address_structured")
    if not isinstance(structured, dict) or not structured.get("formatted_address"):
        return {"delivery_address_saved": list(saved)} if saved else {"delivery_address": []}
    gaps = [gap for gap in identity.recipient_gaps(tax_id="", address=structured)
            if gap.field == identity.ADDRESS_FIELD]
    if gaps:
        return {"delivery_address_details": identity.address_gap_words(gaps)}
    if "complement" not in structured:
        return {"delivery_complement": []}  # ausente = ainda não perguntado; "" = "sem complemento"
    return {}


def terms_total(session) -> int:
    """O total dos termos da sacola, em centavos: as linhas de mercadoria mais a taxa de entrega UMA vez (a linha
    ``__DELIVERY_FEE__`` é cobrança, não item; como ``projections.cart``). A cotação e o registro pelo motor contam
    do mesmo jeito: total diferente é termo diferente."""
    from shopman.shop.modifiers import _is_non_merchandise_line

    lines = sum(int(line.get("line_total_q") or 0) for line in session.items or []
                if not _is_non_merchandise_line(line))
    return lines + int((session.data or {}).get("delivery_fee_q") or 0)


def _fulfillment(data: dict, cart_ref: str = "") -> dict:
    """O recebimento da sacola: o modo e, quando há janela combinada, o começo (e o fim) dela.

    Na entrega com endereço, ``address_ref``: só a referência opaca (o texto é da casa, no envio).
    """
    from django.utils import timezone

    from shopman.shop.services.fulfillment_window import hour_pair, slot_start

    found: dict = {"mode": str(data.get("fulfillment_type") or "pickup")}
    if found["mode"] == "delivery" and cart_ref and data.get("delivery_address"):
        found["address_ref"] = address_ref(cart_ref, data)
    day, slot = _date_or_none(data.get("delivery_date")), str(data.get("delivery_time_slot") or "")
    start = slot_start({"ref": slot}) if day and slot else None
    if start is not None:
        zone = timezone.get_current_timezone()
        found["window_start"] = instant(datetime.combine(day, start, tzinfo=zone))
        pair = hour_pair(slot)
        if pair is not None and pair[1] > start:
            found["window_end"] = instant(datetime.combine(day, pair[1], tzinfo=zone))
    return found


def _fulfillment_conditions(data: dict, channel_ref: str = "", cart_ref: str = "") -> list[dict]:
    """O dia e a janela como a casa os guarda (a resposta mostra o rótulo da janela, não a hora crua).

    Na entrega, o endereço (pela referência) e a taxa, como as linhas do resumo de hoje.
    """
    found = []
    day = _date_or_none(data.get("delivery_date"))
    if day:
        found.append({"code": "fulfillment_date", "value": day.isoformat()})
        slot = str(data.get("delivery_time_slot") or "")
        if slot:
            found.append({"code": "fulfillment_window", "value": slot})
            said = data.get("delivery_time_said")
            # A hora que o cliente disse, enquanto o dia e a janela forem os mesmos de quando ele a disse: o
            # resumo a ecoa ("às 16h"). Janela trocada depois (pelo site, pelo PDV) deixa a hora para trás.
            if isinstance(said, dict) and said.get("time") and said.get("slot") == slot \
                    and said.get("date") == day.isoformat():
                found.append({"code": "fulfillment_time", "value": str(said["time"])})
    if data.get("fulfillment_type") == "delivery":
        if cart_ref and data.get("delivery_address"):
            found.append({"code": "delivery_address", "value": address_ref(cart_ref, data)})
        fee = int(data.get("delivery_fee_q") or 0)
        if fee:
            found.append({"code": "delivery_fee", "value": fee})
    method = str(((data.get("payment") or {}).get("method")) or "")
    if not method and channel_ref:
        # Sem escolha, vale a única forma que a conversa oferece: a MESMA régua do ``requirements``
        # (``conversation_payment_methods``), para que "não falta" e "esta é a forma" nunca discordem.
        method = sole_payment_method(conversation_payment_methods(channel_ref))
    if method:
        # A forma de pagamento escolhida é condição dos termos: o cliente vê como paga antes do "sim".
        found.append({"code": "payment_method", "value": method})
    return found


def _date_or_none(value: Any):
    from datetime import date

    try:
        return date.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def _text(value: Any) -> str | None:
    if value is None:
        return None
    number = Decimal(str(value))
    return format(number.normalize(), "f") if number != number.to_integral_value() else str(int(number))


def _date_of(when: str):
    try:
        return datetime.strptime(when, FORMAT).replace(tzinfo=UTC).date()
    except (TypeError, ValueError):
        return None
