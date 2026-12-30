"""O fechamento: a loja mostra o resumo, a pessoa diz sim, e o pedido nasce na transação que guarda o recibo.

Nenhuma regra de pedido mora aqui. O que falta, o envio, o cancelamento e a mudança da observação são os do site. A pergunta
se refaz com as travas na mão, na ordem cliente, conversa, sacola, pedido: se o ``id`` não é mais o que a pessoa leu, nada
se faz, e ela lê a pergunta nova. A IA só pede que a loja pergunte. O CPF ela nunca lê: a casca o troca na fala
(``document.py``) e o traz como ``Answer(TAX_ID, dígitos)``, ou com o id da pergunta, se ela estava de pé.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta
from functools import cached_property

from django.db import transaction
from django.utils import timezone
from shopman.guestman.services.customer import get_by_phone
from shopman.orderman.models import Order
from shopman.utils.documents import is_valid_tax_id

from shopman.shop.adapters import alert
from shopman.shop.conversational.kernel.contracts import Answer, Ask, Block, Call, Json, Offer, Party, Receipt, View
from shopman.shop.models import Conversation
from shopman.shop.policies import checkout_requirements as requirements
from shopman.shop.policies.order_payment import conversation_payment_methods
from shopman.shop.projections import catalog_context
from shopman.shop.projections.delivery_fiscal import FROM_DOCUMENT, delivery_tax_id_prefill
from shopman.shop.services import (
    checkout,
    customer_contact,
    customer_orders,
    geocoding,
    order_edit,
    order_view_link,
    payment,
)
from shopman.shop.services import ifood_cancellation as ifood
from shopman.shop.services.account import AccountUnavailable, lock_active_customer
from shopman.shop.services.delivery_fiscal_identity import TAX_ID_INVALID_MESSAGE
from shopman.shop.services.order_helpers import json_quantity
from shopman.storefront.concierge.service import copy_message
from shopman.storefront.conversation import acting, reading
from shopman.storefront.conversation.acting import MOVED, ORDER, OUTSIDE, UNSURE, Refused
from shopman.storefront.presentation.cart import build_cart
from shopman.storefront.presentation.legal import order_legal_snapshot
from shopman.storefront.presentation.status import payment_method_label

logger = logging.getLogger(__name__)

TAX_ID = "tax_id"
MINE = {"close", "cancel", "document", "no_document"}
STANDS = timedelta(minutes=30)        # a pergunta que a pessoa pediu e não respondeu
JUST_ENDED = timedelta(hours=1)        # o pedido que acabou de acabar ainda se conta
YES_NO = (("yes", "Sim"), ("no", "Agora não"))
NO_PHONE = "O pedido precisa de identificação pelo acesso seguro do site."
CHANGED = ("Alguma coisa mudou desde a minha pergunta, e eu não fiz nada. Confira como ficou.", "o que a pessoa leu não é mais o que há")
NOT_YET = "O seu pedido ainda não foi registrado."
WAITS = f"{NOT_YET} Quando quiser fechar, é só dizer."
WHICH_DOCUMENT = "Qual é o CPF ou CNPJ para a nota?"
LOOSE_DOCUMENT = "Esse número é o CPF ou CNPJ para a nota? Se for, mande de novo."

Question = tuple[Ask, Callable[[], Receipt], Callable[[], Receipt]]        # a pergunta, o que o sim faz, o que o não diz


class ClosingStore(acting.ShopStore):
    """``Store`` inteiro: ler, mudar a sacola e fechar."""

    def look(self, who: Party, ref: str, args) -> View:
        desk = _Desk(reading.open_page(Conversation.objects.get(pk=who.conversation), who))
        order = next((order for order in desk.orders if ref == "order" and order.ref == args["order"]), None)
        if order:        # o pedido feito aqui abre inteiro a quem está nesta conversa, como ao navegador que o fez
            page = replace(desk.page, verified=True, orders=[order])
            reading._order(page, order.ref)
            return View("\n".join(page.lines), (*page.blocks, *_pix(order)), (), None, "")
        view = super().look(who, ref, args)
        if ref:
            return view
        ask = next((found for found in (desk.opened(), view.ask, desk.summary()) if found), None)
        ask = ask[0] if isinstance(ask, tuple) else ask
        lines, blocks = desk.told(view.read)
        return replace(view, read="\n".join([view.read, *lines]), blocks=(*view.blocks, *blocks), ask=ask, missing=desk.missing(ask),
                       offers=desk.offers(view.offers, ask))

    def act(self, who: Party, change: tuple[Call, ...] | Answer, *, slot: str) -> Receipt:
        if isinstance(change, Answer):
            place = change.ask.startswith("location:")
            return super().act(who, change, slot=slot) if place else self._settled(who, slot, lambda desk: desk.answer(change))
        live = any(call.offer == "allergy" for call in change) and _Desk(
            reading.open_page(Conversation.objects.get(pk=who.conversation), who)).live
        mine = tuple(call for call in change if call.offer in MINE or (live and call.offer == "allergy"))
        rest, done = tuple(call for call in change if call not in mine), []
        if rest:
            done.append(super().act(who, rest, slot=slot))
            if done[0].state != "applied":        # tudo ou nada, menos o aviso de alergia, que é um fato sobre a pessoa
                mine = tuple(call for call in mine if call.offer == "allergy")
        if mine:
            done.append(self._settled(who, f"{slot}/{_digest(mine)}" if rest else slot, lambda desk: desk.asked(mine)))
        state = next((receipt.state for receipt in done if receipt.state != "applied"), "applied")
        return done[0] if len(done) == 1 else Receipt(state, Block(*(" ".join(filter(None, told)) for told in zip(
            *((receipt.block.text, receipt.block.read) for receipt in done), strict=True))))

    def _settled(self, who: Party, slot: str, do: Callable[[_Desk], Receipt]) -> Receipt:
        """Uma transação só: as travas, o que se pediu e o recibo. A recusa fica com o que a loja recalculou (o preço novo)."""
        try:
            talk = Conversation.objects.get(pk=who.conversation)
            customer = reading.open_page(talk, who).customer
            owner = customer or (get_by_phone(talk.phone) if talk.phone else None)        # o envio tranca a conta deste telefone
            with transaction.atomic(), geocoding.from_memory():
                if owner:
                    lock_active_customer(customer_uuid=owner.uuid)
                talk = Conversation.objects.select_for_update().get(pk=talk.pk)
                if made := acting._made(talk, slot):
                    return made
                page = reading.open_page(talk, who)
                if (talk.turn_fence, talk.state, page.customer) != (who.rev, Conversation.State.ACTIVE, customer):
                    raise Refused(*MOVED)
                desk = _Desk(page)
                try:
                    receipt = do(desk)
                except Refused as error:
                    receipt = Receipt("refused", Block(error.text, f"Recusado, nada mudou: {error.read}"))
                _keep(desk, slot, receipt)
                return receipt
        except (Refused, AccountUnavailable, Conversation.DoesNotExist):
            return Receipt("refused", Block(*MOVED))
        except Exception:
            logger.exception("conversation.closing_failed slot=%s", slot)
            return Receipt("unknown", Block(*UNSURE))


def _keep(desk: _Desk, slot: str, receipt: Receipt) -> None:
    kept = (desk.talk.flags or {}).get("receipts") or []
    if receipt.state == "applied":
        kept = [*kept, [slot, receipt.block.text, receipt.block.read, receipt.topic]][-acting.KEPT:]
    desk.talk.flags = {**(desk.talk.flags or {}), "receipts": kept, "asks": desk.asks}
    desk.talk.save(update_fields=["flags", "session_key", "last_order_ref", "updated_at"])


def _digest(*state) -> str:
    return hashlib.sha256(json.dumps(state, default=str, sort_keys=True).encode()).hexdigest()[:16]


def _done(text: str, read: str = "") -> Receipt:
    return Receipt("applied", Block(text, read or text or "A casa fez a pergunta."))


def _pix(order: Order) -> list[Block]:
    code = reading._sentence(order)[2].promise.pix_copy_paste
    return [Block(code, f"[o código Pix do pedido {order.ref}, sozinho nesta parte]")] if code else []


def _final(tax_id: str) -> str:
    return f"{'CPF' if len(tax_id) == 11 else 'CNPJ'} na nota: final {tax_id[-2:]}"


def _warned(avoids: list[dict]) -> str:
    """O aviso como a cozinha o lê. As palavras são as da pessoa, conferidas quando ela avisou; a IA não escreve aqui."""
    told = []
    for kind, diet in (("Alergia", False), ("Restrição", True)):
        names = [one["about"] + (f" ({one['whose']})" if one["whose"] else "") for one in avoids if bool(reading.AVOIDS[one["about"]]) == diet]
        told += [f"{kind} avisada pelo cliente: {', '.join(names)}."] if names else []
    words = "; ".join(dict.fromkeys(f'"{one["words"]}"' for one in avoids if one["words"]))
    return " ".join([*told, *([f"Nas palavras do cliente: {words}."] if words and len(words) < 250 else [])])


def _noted(notes: str, had: list[dict], now: list[dict]) -> str:
    """A observação com o aviso na frente, no lugar do que já estava."""
    return f"{_warned(now)} {(notes or '').removeprefix(_warned(had)).strip()}".strip()


def _why(error: Exception) -> str:
    """A recusa do envio com a frase do site. O que não é recusa sobe."""
    if getattr(error, "code", "") == "insufficient_supply":
        found = catalog_context.products_by_sku([(error.context or {}).get("sku")], only_published=False)
        return f"{next((product.name for product in found.values()), 'Um item')} {reading.UNAVAILABLE}, e o pedido não foi registrado."
    known, fields = checkout.map_order_error(error), checkout.map_checkout_error(error)
    if not (known or fields):
        raise error
    return CHANGED[0] if known and known.error_code in ("total_changed", "revision_changed") else next(iter(fields.values())) if fields else known.detail


class _Desk:
    """A conversa na hora de perguntar. ``asks`` (``flags["asks"]``): ``n``, quantas perguntas já tiveram resposta; ``open``, a
    que a pessoa pediu; ``later``, o resumo que ela deixou para depois; ``told``, o aviso escrito em cada sacola e pedido."""

    def __init__(self, page):
        self.page, self.talk, self.data = page, page.talk, (page.cart.data or {}) if page.cart else {}
        self.asks = {"n": 0, "open": None, "later": "", "told": {}, **((self.talk.flags or {}).get("asks") or {})}
        cart = build_cart(channel_ref=page.channel, session=page.cart) if page.cart else None
        self.cart = None if cart is None or cart.is_empty else cart

    @cached_property
    def born(self) -> list[Order]:
        """Os pedidos feitos nesta conversa, enquanto o link deles abre. O envio sela a conversa no pedido."""
        found = Order.objects.filter(channel_ref=self.page.channel, created_at__gte=self.talk.created_at,
                                     snapshot__data__concierge__conversation_id=self.talk.pk).order_by("-created_at")[:reading.ORDERS]
        return [order for order in found if order_view_link.is_within_validity(order)]

    @cached_property
    def orders(self) -> list[Order]:
        theirs = reading._orders_of(self.talk, True) if self.page.verified else []
        return list({order.ref: order for order in (*self.born, *theirs)}.values())

    @property
    def live(self) -> list[Order]:
        return [order for order in self.orders if order.status in customer_orders.ACTIVE_STATUSES]

    # ── o que a loja mostra ──────────────────────────────────────────────────

    def told(self, read: str) -> tuple[list[str], list[Block]]:
        lines, blocks = [], []
        for order in self.orders:
            ended = order_view_link.closed_at(order)
            if (ended and timezone.now() - ended > JUST_ENDED) or not (ended or order in self.born):
                continue
            text, known, shown = reading._sentence(order)
            text = " ".join(filter(None, [text, shown.cancellation_money_line]))
            lines += [f"Pedido desta conversa {order.ref}: {known}"] if f"{order.ref}: " not in read else []
            blocks += [Block(f"Pedido {order.ref}: {text}\n{reading.FOLLOW.format(url=order_view_link.url_for(order))}",
                             f"[como está o pedido {order.ref}, com o link]"), *_pix(order)]
        return lines, blocks

    def missing(self, ask: Ask | None) -> str:
        if ask and not ask.id.startswith("order:"):
            return "O pedido segue como está."
        return "" if self.cart is None else NOT_YET if ask else self.lacking or WAITS

    def offers(self, offers: tuple[Offer, ...], ask: Ask | None) -> tuple[Offer, ...]:
        refs, wants = [order.ref for order in self.orders], bool(self.asks["open"] and self.asks["open"][0] == "document")
        look = [offer for offer in offers if offer.ref == "order"] or [reading._look("order", "Onde está um pedido desta pessoa.", {})]
        seen = dict.fromkeys([*refs, *(look[0].args.get("order") or {"enum": []})["enum"]])
        leaves = [order.ref for order in self.live if self._way_out(order)]
        return (
            *(offer for offer in offers if offer.ref != "order"),
            *([replace(look[0], args={"order": {"enum": list(seen)}})] if seen else []),
            *([Offer("close", "act", "A pessoa quer fechar o pedido: a casa mostra o resumo e pergunta.", {}, not self.lacking, self.lacking, True)]
              if self.cart and not ask else []),
            *([Offer("cancel", "act", "A pessoa quer cancelar um pedido feito: a casa pergunta antes.", {"order": {"enum": leaves}}, True, "", True)]
              if leaves else []),
            *([Offer("document", "act", "Só se a pessoa pedir CPF ou CNPJ na nota: a casa pergunta o número, e você não o lê.", {}, True, "", True)]
              if (self.cart or self.live) and not wants else []),
            *([reading._act("no_document", "A nota sai sem CPF nem CNPJ.")] if wants or (self.data.get("fiscal") or {}).get("tax_id") else []),
        )

    @cached_property
    def lacking(self) -> str:
        """Por que o pedido ainda não fecha, na frase da loja; "" se não falta nada."""
        cart, lines = self.cart, reading.lines_of(self.page.cart).values()
        if cart.has_unavailable_items:
            return f"{next(line.name for line in cart.items if not line.is_available)} {reading.UNAVAILABLE}."
        for name, about, answer in reading.suits(lines, (one["about"] for one in reading.avoided(self.talk))):
            if answer == "contains":
                return f"{name}: {reading.suited(about, answer)}, e você avisou. Para fechar o pedido, tire o item ou fale com a equipe."
        wants = requirements.pending(self.data, self.page.cart.items, channel_ref=self.page.channel, session_key=self.page.cart.session_key,
                                     payment_methods=conversation_payment_methods(self.page.channel))
        delivery = self.data.get("fulfillment_type") == "delivery"
        short = cart.minimum_order_progress or (delivery and cart.delivery_minimum_progress)
        return (wants[0].message if wants else OUTSIDE if delivery and cart.delivery_zone_error
                else f"Faltam {short.remaining_display} para o pedido mínimo." if short else "" if self.talk.phone else NO_PHONE)

    # ── as perguntas ─────────────────────────────────────────────────────────

    def _ask(self, of: str, kind: str, told: list, *state, topic: str = "") -> Ask:
        """O id diz o que a pessoa leu, o estado por trás e quantas perguntas já tiveram resposta: nunca se repete."""
        text, read = ("\n".join(filter(None, said)) for said in zip(*(line if isinstance(line, tuple) else (line, line) for line in told), strict=True))
        return Ask(f"{of}:{_digest(text, state)}:{self.asks['n']}", kind, Block(text, read), YES_NO if kind == "consent" else (), topic)

    def summary(self) -> Question | None:
        """Tudo o que o pedido sela, como a pessoa o lê. A IA não lê a rua, a observação nem o documento."""
        if self.cart is None or self.lacking:
            return None
        cart, data, where = self.cart, self.data, self.data.get("delivery_address_structured") or {}
        delivery, tax_id = data["fulfillment_type"] == "delivery", (data.get("fiscal") or {}).get("tax_id") or ""
        avoids = reading.avoided(self.talk)
        note = _noted(data.get("order_notes"), self.asks["told"].get(self.page.cart.session_key) or [], avoids)
        mode, day, time, _pay = reading.terms(data)
        items = [(" ".join(filter(None, [f"{json_quantity(line.qty)} × {line.name}", line.options_summary and f"({line.options_summary})"]))
                  + f": {line.line_total_display}", line.notes) for line in cart.items]
        ask = self._ask(f"order:{self.page.cart.session_key}", "consent", [
            ("Seu pedido:", "Resumo do pedido:"),
            *((f"{said} (observação: {notes})", f"{said} (com observação)") if notes else said for said, notes in items),
            *((f"{row.label}: menos {row.amount_display}", f"Desconto: {row.amount_display}") for row in cart.order_discount_lines),
            *([f"Taxa de entrega: {cart.delivery_fee_display}"] if delivery and cart.delivery_fee_display else []),
            f"Total: {cart.grand_total_display}", f"{mode.capitalize()}: {day}, {time}",
            *([("Endereço: " + ", ".join(dict.fromkeys(filter(None, [data["delivery_address"], where.get("complement"),
                where.get("delivery_instructions")]))), reading.placed(where))] if delivery else []),
            *([(f"Presente para {(data.get('recipient') or {}).get('name') or 'outra pessoa'}", "É presente")] if data.get("is_gift") else []),
            f"Pagamento: {payment_method_label(data['payment']['method'])}",
            *([(f"Observação para a cozinha: {note}", "Com observação para a cozinha")] if note else []),
            *(f"{name}: {reading.suited(about, answer)}" for name, about, answer in reading.suits(
                reading.lines_of(self.page.cart).values(), (one["about"] for one in avoids)) if answer != "free"),
            *([(_final(tax_id), "CPF informado")] if tax_id else []), "Posso registrar?",
        ], [(line["sku"], line["qty"], line["unit_price_q"]) for line in self.page.cart.items], where, topic=ORDER)
        mark = ask.id.split(":")[-2]
        if self.asks["later"] == mark:
            return None

        def later() -> Receipt:
            self.asks["later"] = mark
            return _done("Tudo bem, não registrei. A sacola continua como está.")
        return ask, lambda: self._register(ask, note, avoids), later

    def _register(self, ask: Ask, note: str, avoids: list[dict]) -> Receipt:
        cart, talk = self.page.cart, self.talk
        told = {**self.asks["told"], cart.session_key: avoids}
        who = {"name": talk.customer_name, "phone": talk.phone}
        try:
            made = checkout.process_ops(
                session_key=cart.session_key, channel_ref=talk.channel_ref, idempotency_key=ask.id, ctx={"actor": "concierge", "conversation_id": talk.pk},
                expected_revision=cart.rev, expected_total_q=sum(int(line["line_total_q"]) for line in cart.items),
                expected_grand_total_q=self.cart.grand_total_q, ops=[{"op": "set_data", "path": path, "value": value} for path, value in {
                    "customer": {**(self.data.get("customer") or {}), **who}, "order_notes": note, "legal": order_legal_snapshot(),
                    "concierge": {"conversation_id": talk.pk}, "save_as_default": False}.items()])
        except Exception as error:
            self.asks["told"] = told        # a sacola recalculada ficou, com o aviso escrito nela
            raise Refused(_why(error)) from error
        del told[cart.session_key]
        self.asks |= {"told": dict([*told.items(), (made.order_ref, avoids)][-reading.ORDERS:]), "later": "", "open": None}
        talk.session_key, talk.last_order_ref, talk.flags = "", made.order_ref, {**(talk.flags or {}), "avoids": []}
        return self._registered(Order.objects.get(ref=made.order_ref))

    @staticmethod
    def _registered(order: Order) -> Receipt:
        return _done(f"Pedido {order.ref} registrado. Total: {reading._money(order.total_q)}.")

    def opened(self) -> Question | None:
        """A pergunta que a pessoa pediu. Deixa de estar de pé se a sacola muda ou se a resposta não vem."""
        kind, of, more, at, rev = self.asks["open"] or ("", "", "", "", 0)
        if not kind or timezone.now() - datetime.fromisoformat(at) > STANDS or rev != self._rev:
            return None
        return self._which(of) if kind == "document" else next(
            (getattr(self, f"_{kind}")(order, more) for order in self.live if order.ref == of), None)

    @property
    def _rev(self) -> int:
        return self.page.cart.rev if self.page.cart else 0

    def _open(self, kind: str, of: str = "", more: str = "") -> None:
        self.asks["open"] = [kind, of, more, timezone.now().isoformat(), self._rev]

    def _way_out(self, order: Order) -> str:
        """Antes do preparo, cancelar; depois, falar com o responsável, uma vez. A régua é a do site."""
        if ifood.requires_remote_decision(order):
            return ""
        return "cancel" if customer_orders.can_cancel(order) else "contact" if customer_contact.cancellation_contact_offered(order) else ""

    def _cancel(self, order: Order, words: str) -> Question | None:
        way, shown = self._way_out(order), reading._sentence(order)[2]
        items = ", ".join(f"{line.qty} × {line.name}" for line in shown.items)
        said = {"cancel": [shown.cancel_dialog_money_line, copy_message("CONCIERGE_CANCEL_CONFIRM").format(order_ref=order.ref, items=items)],
                "contact": [copy_message("TRACKING_CANCELLATION_CONTACT_MESSAGE"), "Quer que o responsável fale com você?"]}.get(way)

        def cancel() -> Receipt:
            note = "Cancelado pela Concierge a pedido do cliente"
            if not customer_orders.cancel(order, actor="concierge"):
                raise Refused(*CHANGED)
            order.emit_event(event_type="concierge_cancelled", actor="concierge", payload={
                "note": f'{note}: "{words}"' if words else note, "conversation_id": self.talk.pk})
            self.talk.messages.create(role="assistant", kind="note", text=f"{note} (pedido {order.ref}).", envelope={
                "version": 3, "order_ref": order.ref, "turn_fence": self.talk.turn_fence})
            return _done(copy_message("CONCIERGE_CANCEL_DONE").format(order_ref=order.ref))

        def contact() -> Receipt:
            customer_contact.request_contact(order, origin=customer_contact.ORIGIN_CANCELLATION)
            return _done(copy_message("TRACKING_RATING_CONTACT_DONE"))
        return said and (self._ask(f"cancel:{order.ref}", "consent", said, order.status), {"cancel": cancel, "contact": contact}[way],
                         lambda: _done(copy_message("CONCIERGE_CANCEL_KEPT").format(order_ref=order.ref)))

    def _untell(self, order: Order, which: str) -> Question:
        had = self.asks["told"].get(order.ref) or []
        rest = [one for one in had if [one["about"], one["whose"]] != json.loads(which)]
        what = _warned([{**one, "words": ""} for one in had if one not in rest])

        def untell() -> Receipt:
            self._write(order, had, rest)
            return _done(f"Tirei o aviso do pedido {order.ref}.")
        return (self._ask(f"untell:{order.ref}", "consent", [f"Tiro este aviso do pedido {order.ref}? {what}"], order.status), untell,
                lambda: _done(f"O aviso continua no pedido {order.ref}."))

    def _which(self, of: str) -> Question:
        known = delivery_tax_id_prefill(self.page.customer.uuid) if self.page.customer and not of else None
        if not (known and known.tax_id):
            return self._ask("document", "sealed:tax_id", [LOOSE_DOCUMENT if of == "loose" else WHICH_DOCUMENT]), str, str
        kind, final = _final(known.tax_id).split(" na nota: ")
        whose = "seu cadastro" if known.source == FROM_DOCUMENT else "seu último pedido"

        def other() -> Receipt:
            self._open("document", "other")
            return _done("")
        return (self._ask("document", "consent", [(f"Uso o {kind} do {whose}, {final}?", "A casa pergunta se usa o CPF que já tem.")]),
                lambda: self._document(known.tax_id), other)

    # ── o que se fez ─────────────────────────────────────────────────────────

    def answer(self, change: Answer) -> Receipt:
        if change.ask == TAX_ID:
            return self._document(change.value)
        of, _sep, rest = change.ask.partition(":")
        if of == "cancel":        # o Pix que cai agora espera, e o que a pergunta diz do dinheiro continua verdade
            payment.lock_order_payment(Order.objects.select_for_update().get(ref=rest.partition(":")[0]))
        born = next((order for order in self.born if of == "order" and order.session_key == rest.partition(":")[0]), None)
        yes = change.value in (True, "yes")
        if born:        # outro sim já fechou esta sacola
            return self._registered(born) if yes else _done(f"O pedido {born.ref} já foi registrado. Se quiser cancelar, é só dizer.")
        question = self.opened() or self.summary()
        self.asks["n"] += 1
        if question is None or question[0].id != change.ask:
            raise Refused(*CHANGED)
        if question[0].kind != "consent":
            return self._document(change.value)
        self.asks["open"] = self.asks["open"] if of == "order" else None
        return question[1]() if yes else question[2]()

    def asked(self, calls: tuple[Call, ...]) -> Receipt:
        done = [self._allergy(tuple(call for call in calls if call.offer == "allergy"))] if any(call.offer == "allergy" for call in calls) else []
        for call in calls:
            if call.offer == "close":
                self.asks["later"] = ""
            elif call.offer == "cancel":
                said = self.talk.messages.filter(role="user").order_by("-pk").values_list("text", flat=True).first() or ""
                self._open("cancel", call.args["order"], " ".join(said.split())[:300])
                if self.opened() is None:
                    raise Refused("Não encontrei esse pedido entre os seus.")
            elif call.offer == "document":
                done += [self._to_team("pediu CPF ou CNPJ na nota", "CPF ou CNPJ na nota")] if self.cart is None else []
                self._open("document") if self.cart else None
            elif call.offer == "no_document":
                self.asks["open"] = None
                self._set(fiscal={})
                done.append(_done("A nota sai sem CPF nem CNPJ."))
        return _done(" ".join(filter(None, (receipt.block.text for receipt in done))))

    def _set(self, **values: Json) -> None:
        """Na sacola desta conversa, aberta se preciso, pela mesma porta das outras mudanças."""
        change = acting._Change(self.page, acting._Asked(()))
        change._own()
        change._set(**values)

    def _document(self, value: Json) -> Receipt:
        digits = "".join(filter(str.isdecimal, str(value or "")))
        if self.cart is None and self.live:
            return self._to_team("pediu CPF ou CNPJ na nota", "CPF ou CNPJ na nota")
        if not digits:
            self._open("document", "loose")
            return _done("")
        if not is_valid_tax_id(digits):
            raise Refused(TAX_ID_INVALID_MESSAGE)
        self._set(fiscal={"tax_id": digits})
        self.asks |= {"open": None, "n": self.asks["n"] + 1}
        return _done(f"{_final(digits)}.", "CPF informado.")

    def _to_team(self, said: str, what: str, orders: list[Order] | None = None) -> Receipt:
        """O que o pedido feito já não aceita: a equipe fica sabendo antes de a pessoa ouvir que ela sabe."""
        orders = orders or self.live[:1]
        for order in orders:
            alert.create(customer_contact.ALERT_TYPE, "warning", f"O cliente do pedido {order.ref} {said}, e o pedido já não muda sozinho. "
                         "Resolva e chame no WhatsApp.", order_ref=order.ref, audience="orders")
        return _done(f"O pedido {', '.join(order.ref for order in orders)} já não muda por aqui. Avisei a equipe: {what}.")

    def _write(self, order: Order, had: list[dict], now: list[dict]) -> None:
        try:
            order_edit.edit(order, notes=_noted((order.data or {}).get("order_notes"), had, now), actor="concierge",
                            source=order_edit.CONCIERGE_AMEND_SOURCE, notify_customer=False)
        except order_edit.EditRefused as error:
            raise Refused(error.message) from error
        self.asks["told"] = {**self.asks["told"], order.ref: now}

    def _allergy(self, calls: tuple[Call, ...]) -> Receipt:
        """O aviso que chega com o pedido já feito: entra nele na hora. Tirar pergunta; o que já está pronto vai à equipe."""
        change, told = acting._Change(self.page, acting._Asked(calls)), []
        change.avoid()
        said = {(call.args["about"], call.args["whose"].strip()): call.args["has"] == "sim" for call in calls}
        new = [one for one in reading.avoided(self.talk) if said.get((one["about"], one["whose"]))]
        for order in self.live:
            had = self.asks["told"].get(order.ref) or []
            kept = [one for one in had if (one["about"], one["whose"]) not in {(one["about"], one["whose"]) for one in new}]
            if new:
                try:
                    self._write(order, had, [*kept, *new])
                    told.append(f"Avisei a cozinha no pedido {order.ref}. {_warned([{**one, 'words': ''} for one in new])}")
                except Refused:
                    names = ", ".join(one["about"] for one in new)
                    told.append(self._to_team(f"avisou agora que evita: {names}", names, [order]).block.text)
            for one in had:
                if said.get((one["about"], one["whose"])) is False:
                    self._open("untell", order.ref, json.dumps([one["about"], one["whose"]]))
        asks = (self.asks["open"] or [""])[0] == "untell"
        return _done(" ".join([*(text for text, _read, _topic in change.told if self.cart or not (told or asks)), *told]))
