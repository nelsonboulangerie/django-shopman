"""Comércio falso, leitura e execução sobre o mesmo estado sintético.

Leitura: fonte fora, fato vencido, preço que muda entre a cotação e a
confirmação. Execução: queda antes e depois do efeito, resposta perdida,
efeito pendente; idempotência por (escopo, chave) com conferência do
``content_hash``; a guarda chamada dentro da "transação" do efeito.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Mapping
from datetime import date as calendar_date
from decimal import ROUND_HALF_EVEN, Decimal

from conversational_commerce.contracts import (
    ActionCommand,
    ActionReceipt,
    Known,
    Money,
    Quantity,
    TermsDocument,
    Unknown,
    seal,
)
from conversational_commerce.contracts.common import Fact, Prediction
from conversational_commerce.contracts.errors import ErrorCode
from conversational_commerce.ports import (
    Capabilities,
    CartLine,
    ChangeQuote,
    EffectGuard,
    EffectState,
    ItemSummary,
    PortError,
    PromiseReading,
    ReferenceReading,
    TrustedContext,
)
from conversational_commerce.ports import commerce_execute as execute_port
from conversational_commerce.ports import commerce_read as read_port

from .base import FakeBase
from .faults import Fault
from .synthetic_domain import CLOSING, CURRENCY, CUSTOMERS, DAY_WINDOW, KNOWLEDGE, OPENING, POLICIES, SyntheticState

FACT_VALIDITY_SECONDS = 300
TERMS_VALIDITY_SECONDS = 1800
RECONCILIATION_SECONDS = 900

# O comando ``set_fulfillment``: os campos que ele aceita e a forma de cada um.
FULFILLMENT_FIELDS = ("date", "mode", "time")
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
CLOCK_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def fulfillment_problem(parameters, *, today: str, modes) -> ErrorCode | None:
    """Por que o recebimento pedido não se aplica; ``None`` quando se aplica.

    ``invalid_content``: campo desconhecido, nenhum campo, data que não é ISO
    real, hora fora de ``HH:MM``, modo fora de ``pickup``/``delivery``.
    ``fulfillment_unavailable``: bem formado, mas a casa não atende (modo que ela
    não oferece, dia que já passou, hora fora do expediente).
    """
    fields = dict(parameters)
    if not fields or set(fields) - set(FULFILLMENT_FIELDS) or not all(isinstance(v, str) for v in fields.values()):
        return ErrorCode.INVALID_CONTENT
    if "date" in fields:
        if not ISO_DATE.match(fields["date"]):
            return ErrorCode.INVALID_CONTENT
        try:
            calendar_date.fromisoformat(fields["date"])
        except ValueError:
            return ErrorCode.INVALID_CONTENT
    if "time" in fields and not CLOCK_TIME.match(fields["time"]):
        return ErrorCode.INVALID_CONTENT
    if "mode" in fields and fields["mode"] not in ("pickup", "delivery"):
        return ErrorCode.INVALID_CONTENT
    if "mode" in fields and fields["mode"] not in modes:
        return ErrorCode.FULFILLMENT_UNAVAILABLE
    if "date" in fields and fields["date"] < today:
        return ErrorCode.FULFILLMENT_UNAVAILABLE
    if "time" in fields and not OPENING <= fields["time"] < CLOSING:
        return ErrorCode.FULFILLMENT_UNAVAILABLE
    return None


class FakeCommerceRead(FakeBase):
    PORT = "commerce_read"

    def __init__(self, clock, faults=None, state: SyntheticState | None = None) -> None:
        super().__init__(clock, faults)
        self.state = state if state is not None else SyntheticState()
        self.quotes: dict[str, TermsDocument] = {}

    def capabilities(self) -> Capabilities:
        return Capabilities(port="commerce_read", operations=read_port.OPERATIONS,
                            guarantees={"fact_validity_seconds": FACT_VALIDITY_SECONDS, "object_authorization": True,
                                        "promise_is_not_reservation": True},
                            unsupported=("scarcity",) if self.state.passage else ("scarcity", "cart_elsewhere"))

    def _fact(self, operation: str, value, source: str) -> Fact:
        fault = self._fault(operation)
        if fault is Fault.SOURCE_FAILED:
            return Unknown(reason="source_failed")
        if fault is Fault.STALE_FACT:
            return Unknown(reason="stale")
        if value is None:
            return Unknown(reason="not_found")
        return Known(value=value, source=source, observed_at=self.clock.now(),
                     valid_until=self.clock.at(FACT_VALIDITY_SECONDS), source_version=f"v{len(self.calls)}")

    def search_catalog(self, ctx: TrustedContext, query: str) -> tuple[ItemSummary, ...]:
        if self._fault("search_catalog") is Fault.SOURCE_FAILED:
            raise PortError("provider_unavailable", "catálogo fora")
        needle = query.lower()
        return tuple(
            ItemSummary(ref=item.ref, name=item.name, unit=item.unit, price=item.price)
            for item in self.state.items.values()
            if needle in item.name.lower() or needle in item.ref.lower()
        )

    def resolve_reference(self, ctx: TrustedContext, mention: str, cart_ref: str | None) -> ReferenceReading:
        """O trecho contra os nomes do catálogo sintético: cada palavra dita está no nome; o nome dito por inteiro
        deixa só ele. A sacola, só a do sujeito."""
        if self._fault("resolve_reference") is Fault.SOURCE_FAILED:
            raise PortError("provider_unavailable", "catálogo fora")
        key = " ".join(mention.lower().split())
        words = key.split()
        found = [item for item in self.state.items.values() if words and all(w in item.name.lower().split()
                                                                               for w in words)]
        exact = [item for item in found if item.name.lower() == key]
        cart = self.state.carts.get(cart_ref or "") or {}
        if cart_ref and ctx.subject is not None and self.state.cart_owner.get(cart_ref) != ctx.subject:
            cart = {}
        kind, suggested = (self.state.suggestions.get(key) or (None, None)) if not found else (None, None)
        return ReferenceReading(mention=mention or None, key=key or None,
                                candidates=tuple(item.ref for item in exact or found),
                                cart=tuple(CartLine(ref=ref, quantity=qty) for ref, qty in sorted(cart.items())
                                           if Decimal(qty) > 0),
                                suggestion=suggested, suggestion_kind=kind)

    def read_item(self, ctx: TrustedContext, ref: str) -> Fact:
        item = self.state.items.get(ref)
        value = None if item is None else {"ref": item.ref, "name": item.name, "unit": item.unit,
                                           "price_minor": item.price_minor, "currency": item.price.currency,
                                           "sellable": item.sellable}
        return self._fact("read_item", value, "fake-catalog")

    def promise(self, ctx: TrustedContext, ref: str, quantity: Quantity, when: str) -> PromiseReading:
        fault = self._fault("promise")
        item = self.state.items.get(ref)
        if item is None or fault is Fault.SOURCE_FAILED:
            gone = Unknown(reason="not_found" if item is None else "source_failed")
            return PromiseReading(ref=ref, quantity=quantity, factual=gone, expected=gone, planned=gone,
                                  promisable=gone)

        def known(value):
            return Known(value=value, source="fake-inventory", observed_at=self.clock.now(),
                         valid_until=self.clock.at(FACT_VALIDITY_SECONDS))

        wanted = Decimal(quantity.value)
        can = Decimal(item.on_hand) + Decimal(item.expected) >= wanted
        # Em mãos, ou a hora do esperado de hoje; sem hora cadastrada, a porta não sabe (o motor lê o pronto).
        if Decimal(item.on_hand) >= wanted:
            ready = known(None)
        else:
            ready = known(item.ready_at) if item.ready_at else Unknown(reason="not_supported")
        return PromiseReading(ref=ref, quantity=quantity, factual=known(item.on_hand), expected=known(item.expected),
                              planned=known(item.planned), promisable=known(can), available_from=ready)

    def quote(self, ctx: TrustedContext, cart_ref: str) -> TermsDocument:
        fault = self._fault("quote")
        if fault is Fault.PROVIDER_DOWN:
            raise PortError("provider_unavailable", "cotação fora")
        cart = self.state.carts.get(cart_ref)
        if cart is None:
            raise PortError("object_forbidden", "carrinho inexistente ou de outro sujeito")
        owner = self.state.cart_owner.get(cart_ref)
        if ctx.subject is not None and owner != ctx.subject:
            raise PortError("object_forbidden", "carrinho de outro sujeito")
        if not cart:
            # Carrinho vazio não tem termos: fato indisponível, como no sistema de registro (nunca um erro cru).
            raise PortError("fact_unavailable", "carrinho vazio: não há termos a cotar")
        items, total = [], 0
        for ref, qty in sorted(cart.items()):
            item = self.state.items[ref]
            line = int((Decimal(qty) * item.price_minor).quantize(Decimal(1), rounding=ROUND_HALF_EVEN))
            total += line
            items.append({"ref": ref, "quantity": {"value": qty, "unit": item.unit}, "unit_price": item.price,
                          "line_total": {"amount_minor": line, "currency": item.price.currency}})
        version = self.state.versions.get(cart_ref, 1)
        terms = seal(TermsDocument(
            **self.envelope(ctx, "terms"),
            terms_id=f"{cart_ref}-v{version}",
            version=version,
            items=items,
            total={"amount_minor": total, "currency": items[0]["unit_price"].currency},
            recipient={"subject_ref": owner or "unknown-subject"},
            fulfillment={"mode": self.state.fulfillment.get(cart_ref, {}).get("mode", "pickup"),
                         **({"address_ref": self.state.address[cart_ref]["ref"]}
                            if cart_ref in self.state.address else {})},
            conditions=self._conditions(cart_ref),
            valid_until=self.clock.at(TERMS_VALIDITY_SECONDS),
        ))
        self.quotes[terms.hash] = terms
        self.state.current_terms[cart_ref] = terms.hash
        if fault is Fault.PRICE_CHANGES_AFTER_QUOTE:
            # O preço muda depois da cotação: os termos apresentados deixam de ser os vigentes.
            self.state.current_terms.pop(cart_ref, None)
            ref = items[0]["ref"]
            self.state.items[ref] = dataclasses.replace(self.state.items[ref],
                                                        price_minor=self.state.items[ref].price_minor + 50)
            self.state.versions[cart_ref] = version + 1
        return terms

    def quote_change(self, ctx: TrustedContext, action: str, subject_ref: str, parameters: dict):
        """A mudança num pedido do sujeito, cotada: o pedido mais recente ainda aberto (``placed``), e os termos dele
        como a mudança o deixa. Pedido que o mundo marca fora do autoatendimento (``self_service=False``) é
        ``forbidden``; nenhum pedido aberto, ``not_found``."""
        if self._fault("quote_change") is Fault.PROVIDER_DOWN:
            raise PortError("provider_unavailable", "cotação fora")
        if ctx.subject is not None and subject_ref != ctx.subject:
            raise PortError("object_forbidden", "pedido de outro sujeito")
        if action == "grant_discount":
            return self._quote_discount(ctx, subject_ref)
        open_orders = [order for order in self.state.orders.values()
                       if order.get("subject") == subject_ref and order.get("state") == "placed"]
        if not open_orders:
            return Unknown(reason="not_found")
        order = open_orders[-1]
        if order.get("self_service") is False:
            return Unknown(reason="forbidden")
        base = self.quotes[order["terms_hash"]]
        items: list = list(base.items)
        added, extra = [], 0
        if action == "amend_order":
            ref, qty = parameters.get("item"), str(parameters.get("quantity") or "")
            if ref not in self.state.items or not qty:
                return Unknown(reason="not_found")
            item = self.state.items[ref]
            extra = int((Decimal(qty) * item.price_minor).quantize(Decimal(1), rounding=ROUND_HALF_EVEN))
            items.append({"ref": ref, "quantity": {"value": qty, "unit": item.unit}, "unit_price": item.price,
                          "line_total": {"amount_minor": extra, "currency": item.price.currency}})
            added = [CartLine(ref=ref, quantity=qty)]
        version = self.state.versions.setdefault(order["ref"], 1)  # a versão cotada é a que o efeito confere
        total = base.total.amount_minor + extra
        terms = seal(TermsDocument(
            **self.envelope(ctx, "terms"), terms_id=f"{order['ref']}-{action}-v{version}", version=version,
            items=items, total={"amount_minor": total, "currency": base.total.currency},
            recipient={"subject_ref": subject_ref}, fulfillment=base.fulfillment, conditions=list(base.conditions),
            valid_until=self.clock.at(TERMS_VALIDITY_SECONDS)))
        self.quotes[terms.hash] = terms
        self.state.current_terms[order["ref"]] = terms.hash
        self.state.change_totals[terms.hash] = (terms.total.amount_minor, terms.total.currency)
        balance = Money(amount_minor=extra, currency=base.total.currency) if action == "amend_order" else None
        return ChangeQuote(action=action, target=order["ref"], terms=terms, balance=balance, added=tuple(added))

    def _quote_discount(self, ctx: TrustedContext, subject_ref: str):
        """O arredondamento do mundo: 5% do total, um por sacola. Sacola vazia é ``not_found``; já concedido,
        ``forbidden``."""
        cart_ref = next((cart for cart, owner in self.state.cart_owner.items() if owner == subject_ref), None)
        if cart_ref is None or not self.state.carts.get(cart_ref):
            return Unknown(reason="not_found")
        if cart_ref in self.state.discounted:
            return Unknown(reason="forbidden")
        base = self.quote(ctx, cart_ref)
        discount = base.total.amount_minor // 20
        terms = seal(TermsDocument(
            **self.envelope(ctx, "terms"), terms_id=f"{cart_ref}-discount-v{base.version}", version=base.version,
            items=list(base.items), adjustments=[{"code": "discount", "amount": {
                "amount_minor": -discount, "currency": base.total.currency}}],
            total={"amount_minor": base.total.amount_minor - discount, "currency": base.total.currency},
            recipient={"subject_ref": subject_ref}, fulfillment=base.fulfillment, conditions=list(base.conditions),
            valid_until=self.clock.at(TERMS_VALIDITY_SECONDS)))
        self.quotes[terms.hash] = terms
        self.state.current_terms[cart_ref] = terms.hash
        self.state.versions.setdefault(cart_ref, base.version)
        return ChangeQuote(action="grant_discount", target=cart_ref, terms=terms, previous_total=base.total)

    def _conditions(self, cart_ref: str) -> list[dict]:
        """O dia, a janela e a hora combinados e a forma de pagamento, como o sistema de registro os declara.

        A janela é a da grade da casa quando o mundo a conhece (``window``); sem ela, a hora dita. A hora dita
        vai também à parte (``fulfillment_time``): o resumo a ecoa. Sem o dia e a janela, o resumo dizia só
        "Retirada", e o do sistema de registro diz o quando (ensaio, 24/11).
        """
        chosen = self.state.fulfillment.get(cart_ref, {})
        found = []
        if chosen.get("date"):
            found.append({"code": "fulfillment_date", "value": chosen["date"]})
            window = chosen.get("window") or chosen.get("time")
            if window:
                found.append({"code": "fulfillment_window", "value": window})
            if chosen.get("time"):
                found.append({"code": "fulfillment_time", "value": chosen["time"]})
        if chosen.get("mode") == "delivery" and cart_ref in self.state.address:
            # O endereço da entrega, pela referência (o texto é da casa, no envio), como o sistema de registro.
            found.append({"code": "delivery_address", "value": self.state.address[cart_ref]["ref"]})
        if cart_ref in self.state.payment:
            found.append({"code": "payment_method", "value": self.state.payment[cart_ref]})
        return found

    def read_order(self, ctx: TrustedContext, ref: str) -> Fact:
        order = self.state.orders.get(ref)
        if order is not None and ctx.subject is not None and order["subject"] != ctx.subject:
            raise PortError("object_forbidden", "pedido de outro sujeito")
        terms = self.quotes.get(order.get("terms_hash")) if order is not None else None
        if terms is not None:
            # O total do pedido é o dos termos confirmados (o executor grava o pedido por eles).
            order = {**order, "total": {"price_minor": terms.total.amount_minor, "currency": terms.total.currency}}
        return self._fact("read_order", order, "fake-orders")

    def subject_orders(self, ctx: TrustedContext) -> tuple[str, ...]:
        if self._fault("subject_orders") is Fault.SOURCE_FAILED:
            raise PortError("provider_unavailable", "pedidos indisponíveis")
        mine = [ref for ref, order in self.state.orders.items() if order.get("subject") == ctx.subject]
        return tuple(reversed(mine))  # o mais novo primeiro: o dicionário guarda a ordem em que nasceram

    def read_customer(self, ctx: TrustedContext, ref: str) -> Fact:
        if ctx.subject is not None and ref != ctx.subject:
            raise PortError("object_forbidden", "cliente lê só o próprio cadastro")
        return self._fact("read_customer", CUSTOMERS.get(ref), "fake-customers")

    def requirements(self, ctx: TrustedContext, cart_ref: str) -> Fact:
        """O que os termos ainda exigem: a forma de pagamento, quando há mais de uma e nenhuma escolhida."""
        owner = self.state.cart_owner.get(cart_ref)
        if cart_ref not in self.state.carts or (ctx.subject is not None and owner != ctx.subject):
            raise PortError("object_forbidden", "carrinho inexistente ou de outro sujeito")
        methods = list(self.state.payment_methods)
        value: dict = {"missing": []}
        if self.state.pickup_slots:
            # O quando, na ordem do fechamento: o dia, retirar ou entregar, e o horário da retirada.
            chosen = self.state.fulfillment.get(cart_ref, {})
            if not chosen.get("date"):
                value["missing"].append("fulfillment_date")
            if chosen.get("mode") not in self.state.fulfillment_modes:
                value["missing"].append("fulfillment_type")
                value["fulfillment_type"] = list(self.state.fulfillment_modes)
            if chosen.get("mode") == "pickup" and chosen.get("date") and not chosen.get("time"):
                value["missing"].append("delivery_time_slot")
                value["delivery_time_slot"] = list(self.state.pickup_slots)
        if self.state.fulfillment.get(cart_ref, {}).get("mode") == "delivery":
            # A ordem do fechamento: o endereço (e o que falta nele) antes do pagamento.
            address = self.state.address.get(cart_ref)
            saved = self.state.saved_addresses.get(cart_ref) or []
            if address is None and saved:
                # Quem tem cadastro ouve primeiro o endereço do cadastro (sim ou não), por referência opaca.
                value["missing"].append("delivery_address_saved")
                # A referência leva um resumo do endereço (a loja usa um hash): o cadastro mudado não casa mais.
                value["delivery_address_saved"] = [f"saved:{cart_ref}:{n}:{_digest(text)}"
                                                   for n, text in enumerate(saved)]
            elif address is None:
                value["missing"].append("delivery_address")
                value["delivery_address"] = []
            elif address["missing"]:
                value["missing"].append("delivery_address_details")
                value["delivery_address_details"] = list(address["missing"])
            elif self.state.delivery_windows and not self.state.fulfillment.get(cart_ref, {}).get("time"):
                value["missing"].append("delivery_window")  # a janela, depois do endereço completo
                value["delivery_window"] = list(self.state.delivery_windows)
        if not self.state.payment.get(cart_ref) and len(methods) > 1:
            value["missing"].append("payment_method")
        value["payment_method"] = methods
        return self._fact("requirements", value, "fake-channel")

    def read_policy(self, ctx: TrustedContext, policy_id: str) -> Fact:
        return self._fact("read_policy", POLICIES.get(policy_id), "fake-policies")

    def knowledge(self, ctx: TrustedContext, query: str) -> tuple[Fact, ...]:
        # A fonte que falha é um fato desconhecido, nunca a lista vazia ("não há resposta"): contrato da porta.
        if self._fault("knowledge") is Fault.SOURCE_FAILED:
            return (Unknown(reason="source_failed"),)
        return tuple(
            Known(value={"topic": key, "text": text}, source="fake-knowledge", observed_at=self.clock.now())
            for key, text in KNOWLEDGE.items()
            if query.lower() in key or query.lower() in text.lower()
        )

    def safety(self, ctx: TrustedContext, ref: str | None, concern: str | None) -> Fact:
        item = self.state.items.get(ref) if ref else None
        if ref and item is None:
            return self._fact("safety", None, "fake-safety")
        named = " ".join(text for text in (self.state.safety_notice, item.allergens if item else None) if text)
        value = {"notice": self.state.safety_notice, "covered": not concern or concern.lower() in named.lower(),
                 "item_name": item.name if item else None, "item_allergens": item.allergens if item else None}
        return self._fact("safety", value, "fake-safety")

    def substitutes(self, ctx: TrustedContext, ref: str) -> tuple[ItemSummary, ...]:
        """Os itens da mesma função, à venda e com o que prometer hoje, na ordem do catálogo."""
        if self._fault("substitutes") is Fault.SOURCE_FAILED:
            raise PortError("provider_unavailable", "substitutos fora")
        wanted = self.state.items.get(ref)
        if wanted is None or wanted.function is None:
            return ()
        return tuple(ItemSummary(ref=item.ref, name=item.name, unit=item.unit, price=item.price)
                     for item in self.state.items.values()
                     if item.ref != ref and item.function == wanted.function and item.sellable
                     and Decimal(item.on_hand) + Decimal(item.expected) > 0)

    def cart_elsewhere(self, ctx: TrustedContext, cart_ref: str | None) -> Fact:
        """A sacola do sujeito no outro canal (``state.elsewhere``), só a dele; ``Known(None)`` sem sacola lá."""
        if self._fault("cart_elsewhere") is Fault.SOURCE_FAILED:
            raise PortError("provider_unavailable", "o outro canal está fora")
        there = self.state.elsewhere.get(ctx.subject)
        if not there or not there.get("items"):
            return Known(value=None, source="fake-elsewhere", observed_at=self.clock.now())
        items = there["items"]
        subtotal = sum(self.state.items[ref].price.amount_minor * int(qty) for ref, qty in items.items())
        return Known(value={"ref": there["ref"], "channel": there["channel"],
                            "count": {"items": sum(int(qty) for qty in items.values()), "lines": len(items)},
                            "subtotal": {"price_minor": subtotal, "currency": CURRENCY},
                            "can_bring": bool(there.get("can_bring")),
                            "moved_from_here": bool(there.get("moved_from_here"))},
                     source="fake-elsewhere", observed_at=self.clock.now())

    def scarcity(self, ctx: TrustedContext, ref: str) -> Prediction:
        from conversational_commerce.contracts import Unavailable

        return Unavailable(reason="not_supported")


class FakeCommerceExecute(FakeBase):
    PORT = "commerce_execute"

    def __init__(self, clock, faults=None, state: SyntheticState | None = None, epochs: dict | None = None) -> None:
        super().__init__(clock, faults)
        self.state = state if state is not None else SyntheticState()
        # (escopo, chave) → (content_hash, recibo)
        self.by_key: dict[tuple[str, str], tuple[str, ActionReceipt]] = {}
        # comando → efeito aplicado (para reconciliar depois de queda ou resposta perdida)
        self.applied: dict[str, str] = {}
        # comando → o que o recibo de sucesso aponta além do efeito (o recebimento depois do efeito)
        self.applied_refs: dict[str, dict[str, str]] = {}
        # Época de posse vigente por episódio (o teste muda quando a pessoa assume).
        self.epochs = epochs if epochs is not None else {}
        self.effects = 0
        # Aceitos e ainda em execução no provedor (``EFFECT_PENDING``): ``complete_pending`` os conclui.
        self.pending: dict[str, ActionCommand] = {}

    def capabilities(self) -> Capabilities:
        return Capabilities(port="commerce_execute", operations=execute_port.OPERATIONS,
                            guarantees={"atomic_effect_guard": True, "idempotency_retention_seconds": 7 * 24 * 3600,
                                        "reconciliation": True})

    def _receipt(self, ctx, command: ActionCommand, **fields) -> ActionReceipt:
        return ActionReceipt(**self.envelope(ctx, "rcp", cause_id=command.id, episode_id=command.episode_id),
                             command_id=command.command_id, **fields)

    def _pending(self, ctx, command, status: str) -> ActionReceipt:
        return self._receipt(ctx, command, status=status, effect="unknown",
                             reconciliation={"deadline": self.clock.at(RECONCILIATION_SECONDS), "owner": "core"})

    def _apply(self, command: ActionCommand) -> str:
        """O efeito no sistema de registro. Devolve a referência de domínio."""
        self.effects += 1
        if command.action == "commit_order":
            order_ref = self.clock.new_id("order")
            subject = self.state.cart_owner.get(command.targets[0], "unknown-subject")
            self.state.orders[order_ref] = {"ref": order_ref, "subject": subject, "terms_hash": command.terms_hash,
                                            "state": "placed"}
            return order_ref
        if command.action == "grant_discount":
            self.state.discounted.add(command.targets[0])
            return command.targets[0]
        if command.action == "cancel_order":
            order = self.state.orders[command.targets[0]]
            order["state"] = "cancelled"
            self.state.current_terms.pop(order["ref"], None)
            return order["ref"]
        if command.action == "amend_order":
            order = self.state.orders[command.targets[0]]
            order["terms_hash"] = command.terms_hash  # o pedido é o dos termos confirmados, com o acréscimo
            amount, currency = self.state.change_totals[command.terms_hash]
            self.applied_refs[command.command_id] = {"money": f"total={amount},currency={currency}"}
            self.state.versions[order["ref"]] = self.state.versions.get(order["ref"], 1) + 1
            self.state.current_terms.pop(order["ref"], None)
            return order["ref"]
        if command.action == "change_cart":
            cart = self.state.carts.setdefault(command.targets[0], {})
            for line in command.parameters["lines"]:
                cart[line["item"]] = line["quantity"]
        if command.action == "repay_order":
            # O pedido do sujeito que espera pagamento: a cobrança refeita. O que venceu sem pagamento não renasce, e
            # o recibo oferece remontá-lo (``offers``).
            order = self._due_order(command.targets[0])
            if order["state"] == "payment_expired":
                self.applied_refs[command.command_id] = {"order": order["ref"], "outcome": "expired_cancelled",
                                                         "offers": "repeat_order"}
            else:
                order["payment"] = order.get("payment", 0) + 1
                self.applied_refs[command.command_id] = {"order": order["ref"], "outcome": "retried",
                                                         "settles": "complain"}
            return order["ref"]
        if command.action == "repeat_order":
            # O pedido vencido do dono do carrinho, de novo no carrinho, com as quantidades dele.
            order = self._due_order(self.state.cart_owner.get(command.targets[0], "unknown-subject"))
            self.state.carts.setdefault(command.targets[0], {}).update(order.get("items") or {})
            self.applied_refs[command.command_id] = {"order": order["ref"], "outcome": "repeated"}
        if command.action == "set_payment":
            self.state.payment[command.targets[0]] = command.parameters["method"]
            self.applied_refs[command.command_id] = {"method": command.parameters["method"]}
        if command.action == "set_delivery_address":
            # O sistema de registro lê o texto pela referência; um número na fala é o endereço inteiro,
            # sem número falta o número (a régua sintética do que falta). O recibo leva só a referência.
            cart = command.targets[0]
            text = self._address_text(cart, command.parameters["source"])
            ref = f"addr-{cart}"
            self.state.address[cart] = {"text": text, "ref": ref,
                                        "missing": [] if any(ch.isdigit() for ch in text) else ["number"]}
            self.applied_refs[command.command_id] = {"address_ref": ref}
        if command.action == "send_link":
            # O convite: o link e o que acontece com a sacola. Oferecer não tira a sacola daqui.
            cart = self.state.carts.get(command.targets[0]) or {}
            subject = self.state.cart_owner.get(command.targets[0], "")
            there = "there" if (self.state.elsewhere.get(subject) or {}).get("items") else "none"
            self.applied_refs[command.command_id] = {"url": f"https://shop.example/l/{self.effects:04d}",
                                                     "cart": "carried" if cart else there}
        if command.action == "bring_cart":
            # A sacola de lá entra na daqui (o mesmo item soma) e se fecha lá; trazer de novo não traz nada.
            subject = self.state.cart_owner.get(command.targets[0], "")
            there = self.state.elsewhere.pop(subject, None) or {}
            cart = self.state.carts.setdefault(command.targets[0], {})
            for item, qty in (there.get("items") or {}).items():
                cart[item] = str(int(cart.get(item, "0")) + int(qty))
            self.applied_refs[command.command_id] = {"arrived": "1"}
        if command.action == "set_fulfillment":
            current = self.state.fulfillment.setdefault(command.targets[0], {})
            current.update(command.parameters)
            refs = dict(current)
            if "date" in refs and "time" not in refs:
                refs["window"] = DAY_WINDOW  # o dia sem hora: a casa diz a janela dela
            self.applied_refs[command.command_id] = refs
        for target in command.targets:
            self.state.versions[target] = self.state.versions.get(target, 0) + 1
            self.state.current_terms.pop(target, None)  # mudou o alvo: termos velhos não valem
        return f"effect-{self.effects:04d}"

    def execute(self, ctx: TrustedContext, command: ActionCommand, guard: EffectGuard) -> ActionReceipt:
        key = (command.idempotency.scope, command.idempotency.key)
        if key in self.by_key:
            stored_hash, receipt = self.by_key[key]
            if stored_hash != command.content_hash:
                raise PortError(ErrorCode.IDEMPOTENCY_CONFLICT, "mesma chave com outro conteúdo; recibo mantido")
            return receipt
        fault = self._fault("execute")
        if fault is Fault.CRASH_BEFORE_EFFECT:
            raise PortError(ErrorCode.EFFECT_UNKNOWN, "caiu antes do efeito; reconcilie com a mesma chave")
        # ── unidade atômica do efeito: guarda + efeito + recibo ──
        state = EffectState(
            now=self.clock.now(),
            terms_hash=self.state.current_terms.get(command.targets[0]) if command.terms_hash else None,
            versions={target: self.state.versions.get(target, 0) for target in command.expected_versions},
            ownership_epoch=self.epochs.get(command.episode_id, command.expected_ownership_epoch),
        )
        try:
            guard.verify(state)
        except PortError as refused:
            receipt = self._receipt(ctx, command, status="failure", effect="not_applied",
                                    error={"code": refused.code.value, "retry": "never"})
            self.by_key[key] = (command.content_hash, receipt)
            return receipt
        problem = self._refusal(command)
        if problem is not None:
            receipt = self._receipt(ctx, command, status="failure", effect="not_applied",
                                    error={"code": problem.value, "retry": "never"})
            self.by_key[key] = (command.content_hash, receipt)
            return receipt
        if fault is Fault.EFFECT_PENDING:
            receipt = self._pending(ctx, command, "pending")
            self.by_key[key] = (command.content_hash, receipt)
            self.pending[command.command_id] = command
            return receipt
        ref = self._apply(command)
        self.applied[command.command_id] = ref
        receipt = self._receipt(ctx, command, status="success", effect="applied", domain_refs=self._refs(command, ref),
                                observed_versions={t: self.state.versions.get(t, 0) for t in command.targets})
        # Efeito, chave e recibo na mesma unidade atômica do provedor.
        self.by_key[key] = (command.content_hash, receipt)
        if fault is Fault.CRASH_AFTER_EFFECT:
            # O efeito existe; a resposta se perdeu. A mesma chave acha o recibo.
            raise PortError(ErrorCode.EFFECT_UNKNOWN, "caiu depois do efeito; reconcilie com a mesma chave")
        return receipt

    def _address_text(self, cart: str, source) -> str:
        """O endereço pela fonte: o texto da fala, ou o do cadastro (``saved:<carrinho>:<n>``) só deste carrinho."""
        source = str(source or "")
        if source.startswith(f"saved:{cart}:"):
            saved = self.state.saved_addresses.get(cart) or []
            index, _, digest = source[len(f"saved:{cart}:"):].partition(":")
            if not index.isdigit() or int(index) >= len(saved):
                return ""
            text = saved[int(index)]
            return text if _digest(text) == digest else ""  # o endereço mudou desde a oferta: não vale
        return _content(source)

    def _due_order(self, subject: str) -> dict:
        """O pedido mais recente do sujeito que espera pagamento ou venceu sem pagamento (``{}`` sem nenhum)."""
        due = [order for order in self.state.orders.values()
               if order.get("subject") == subject and order.get("state") in ("awaiting_payment", "payment_expired")]
        return due[-1] if due else {}

    def _refusal(self, command: ActionCommand) -> ErrorCode | None:
        """O conteúdo do comando que o sistema de registro recusa, antes de qualquer efeito."""
        if command.action == "repay_order":
            return None if self._due_order(command.targets[0]) else ErrorCode.FACT_UNAVAILABLE
        if command.action == "repeat_order":
            order = self._due_order(self.state.cart_owner.get(command.targets[0], "unknown-subject"))
            return None if order.get("state") == "payment_expired" else ErrorCode.FACT_UNAVAILABLE
        if command.action == "set_payment":
            method = command.parameters.get("method")
            return None if method in self.state.payment_methods else ErrorCode.INVALID_CONTENT
        if command.action == "set_delivery_address":
            if set(command.parameters) != {"source"} or \
                    not self._address_text(command.targets[0], command.parameters.get("source")):
                return ErrorCode.INVALID_CONTENT
            mode = self.state.fulfillment.get(command.targets[0], {}).get("mode")
            if mode != "delivery":
                return ErrorCode.FACT_UNAVAILABLE  # sem entrega combinada, o endereço não tem onde cair
            text = self._address_text(command.targets[0], command.parameters["source"])
            if "nowhere" in text:
                return ErrorCode.INVALID_CONTENT  # não se localiza (sintético)
            return ErrorCode.FULFILLMENT_UNAVAILABLE if "far away" in text else None  # fora da área (sintético)
        if command.action == "bring_cart":
            subject = self.state.cart_owner.get(command.targets[0], "")
            there = self.state.elsewhere.get(subject) or {}
            if there.get("ref") != command.parameters.get("from"):
                return ErrorCode.REVISION_CONFLICT  # a sacola de lá mudou ou já veio
            return None if there.get("can_bring") else ErrorCode.IDENTITY_INSUFFICIENT
        if command.action == "change_cart":
            lines = command.parameters.get("lines")
            good = isinstance(lines, (list, tuple)) and lines and all(
                isinstance(line, Mapping) and line.get("item") and str(line.get("quantity", "")).isdigit()
                for line in lines)
            return None if good else ErrorCode.INVALID_CONTENT
        if command.action != "set_fulfillment":
            return None
        return fulfillment_problem(command.parameters, today=self.clock.now()[:10],
                                   modes=self.state.fulfillment_modes)

    def _refs(self, command: ActionCommand, ref: str) -> dict[str, str]:
        return {"effect": ref, **self.applied_refs.get(command.command_id, {})}

    def complete_pending(self, command_id: str) -> str:
        """O provedor conclui um efeito que tinha aceitado (``EFFECT_PENDING``). A guarda já foi chamada."""
        command = self.pending.pop(command_id)
        ref = self._apply(command)
        self.applied[command_id] = ref
        return ref

    def locate(self, ctx: TrustedContext, scope: str, key: str) -> ActionReceipt | None:
        self._fault("locate")
        found = self.by_key.get((scope, key))
        return None if found is None else found[1]

    def reconcile(self, ctx: TrustedContext, command: ActionCommand) -> ActionReceipt:
        self._fault("reconcile")
        key = (command.idempotency.scope, command.idempotency.key)
        stored = self.by_key.get(key)
        if command.command_id in self.applied:
            ref = self.applied[command.command_id]
            receipt = self._receipt(ctx, command, status="success", effect="applied",
                                    domain_refs=self._refs(command, ref),
                                    supersedes=stored[1].id if stored else None)
        elif stored is not None and stored[1].status in ("pending", "unknown"):
            receipt = self._pending(ctx, command, "pending")
        elif stored is not None:
            return stored[1]
        else:
            receipt = self._receipt(ctx, command, status="failure", effect="not_applied",
                                    error={"code": "provider_unavailable", "retry": "never"})
        self.by_key[key] = (command.content_hash, receipt)
        return receipt


def _digest(text: str) -> str:
    """Um resumo do texto do endereço (no mundo falso, as letras e números; a loja usa um hash)."""
    return "".join(ch for ch in text.lower() if ch.isalnum())


def _content(source) -> str:
    """O texto da fala pela referência protegida (no mundo falso, ``text:<fala>``)."""
    return source[len("text:"):].strip() if isinstance(source, str) and source.startswith("text:") else ""
