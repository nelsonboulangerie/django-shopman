"""O fechamento: a loja mostra o resumo, a pessoa diz sim, e o pedido nasce na transação que guarda o recibo.

Nenhuma regra de pedido mora aqui. O que falta, o envio, o cancelamento e a mudança da observação são os do site. A pergunta
se refaz com as travas na mão, na ordem cliente, conversa, sacola, pedido: se o ``id`` não é mais o que a pessoa leu, nada
se faz, e ela lê a pergunta nova. A IA só pede que a loja pergunte. O CPF ela nunca lê: a casca o troca na fala
(``document.py``) e o traz como ``Answer(TAX_ID, dígitos)``, ou com o id da pergunta, se ela estava de pé.
"""

from __future__ import annotations

import hashlib
import json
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
from shopman.shop.projections.delivery_fiscal import FROM_DOCUMENT, delivery_tax_id_prefill
from shopman.shop.services import cart as carts
from shopman.shop.services import checkout, customer_contact, customer_orders, order_edit, order_view_link, payment
from shopman.shop.services import ifood_cancellation as ifood
from shopman.shop.services.delivery_fiscal_identity import TAX_ID_INVALID_MESSAGE, join_words
from shopman.shop.services.order_composition import effective_total_q
from shopman.shop.services.order_helpers import json_quantity
from shopman.storefront.concierge import address
from shopman.storefront.concierge.service import copy_message
from shopman.storefront.conversation import acting, reading
from shopman.storefront.conversation.acting import ORDER, Refused
from shopman.storefront.presentation.legal import order_legal_snapshot
from shopman.storefront.presentation.status import payment_method_label

TAX_ID = "tax_id"
MINE = {"close", "cancel", "document", "no_document"}
WARNS = {"allergy", "forget_allergy"}
STANDS = timedelta(minutes=30)        # a pergunta que a pessoa pediu e não respondeu
JUST_ENDED = timedelta(hours=1)        # o pedido que acabou de acabar ainda se conta
WANTED = "E o que você gostaria de pedir?"        # o "E" a separa da saudação: igual à da última mensagem, ela não sairia
YES_NO = (("yes", "Sim"), ("no", "Agora não"))
NO_PHONE = "Para registrar o seu pedido, preciso que você entre na sua conta pelo nosso site. A sua sacola continua aqui, como está."
CHANGED = ("Algo mudou desde a minha pergunta, então ainda não fiz nada.", "o que a pessoa leu não é mais o que há")
NOT_YET = "O seu pedido ainda não foi registrado."
WAITS = "Quando quiser fechar o pedido, é só dizer."
WHICH_DOCUMENT = "Qual CPF ou CNPJ você gostaria na nota?"
LOOSE_DOCUMENT = "Esse número é o CPF ou CNPJ que você gostaria na nota? Se for, me mande de novo, por favor."
SWAP = "Gostaria de trocar por outro item ou tirar da sacola?"        # o que a conversa sabe fazer com o item
LESS = "Gostaria de diminuir a quantidade, trocar por outro item ou tirar da sacola?"        # quando ainda há algum
TEAM = "Se preferir, chamo alguém da equipe para ajudar."

Question = tuple[Ask, Callable[[], Receipt], Callable[[], Receipt]]        # a pergunta, o que o sim faz, o que o não diz


class ClosingStore(acting.ShopStore):
    """``Store`` inteiro: ler, mudar a sacola e fechar. Vale por um turno: ``said`` é o último recibo, que a vista não repete,
    e ``wanted``, o que se pediu nele: o que entrou, e o item mesmo que não tenha entrado."""

    said = ""
    asking: frozenset[str] = frozenset()
    wanted: frozenset[str] = frozenset()

    def _view(self, page, ref: str, args) -> View:
        view = super()._view(page, ref, args)
        if ref:
            return view
        desk = _Desk(page, self.said, self.wanted)
        ask = next((found for found in (desk.opened(), view.ask, desk.summary()) if found), None)
        ask = ask[0] if isinstance(ask, tuple) else ask
        lines, blocks = desk.told()
        offers = desk.offers(view.offers, ask)
        return replace(view, read="\n".join([view.read, *lines]), blocks=(*view.blocks, *blocks), ask=ask, missing=desk.missing(ask),
                       offers=offers, whole=any(offer.ref == "forget_allergy" for offer in offers))        # há aviso de alergia de pé

    def act(self, who: Party, change: tuple[Call, ...] | Answer, *, slot: str) -> Receipt:
        """Uma fala, uma transação e um recibo: ou tudo, ou só o aviso de alergia, que é um fato sobre a pessoa."""
        before = reading.open_page(Conversation.objects.get(pk=who.conversation), who)
        if isinstance(change, Answer) and not change.ask.startswith("location:"):
            return self._closed(who, slot, before, _at_desk(lambda desk: desk.answer(change)))
        self.asking = frozenset({"address"} if isinstance(change, Answer) else (call.offer.partition(":")[0] for call in change))
        if isinstance(change, Answer):
            return super().act(who, change, slot=slot)
        told, mine = (tuple(call for call in change if call.offer in kinds) for kinds in (WARNS, MINE))
        rest = tuple(call for call in change if call not in told + mine)
        live = bool(told and _Desk(before).live)        # com pedido feito, o aviso vai também à cozinha
        if not (mine or live):
            return super().act(who, change, slot=slot)
        steps = [*([self._shop(before, rest)] if rest else []), *([_at_desk(lambda desk: desk.asked(mine))] if mine else [])]
        noted = self._shop(before, told) if told and not live else None

        def do(page) -> Receipt:
            done = [noted(page)] if noted else []        # antes: o item que entra agora já se confere com ele
            done += _all_or_none(page, steps)
            if live:        # depois: a sacola se tranca antes do pedido
                done.append(_at_desk(lambda desk: desk.asked(told))(page))
            return _joined(done)
        return self._closed(who, slot, before, do)

    def _settled(self, *args, **more) -> Receipt:
        receipt = super()._settled(*args, **more)
        self.said = receipt.block.text
        self.wanted |= self.asking if receipt.state == "applied" else self.asking & {"put"}
        return receipt

    def _closed(self, who: Party, slot: str, before, do: Callable[..., Receipt]) -> Receipt:
        phone = before.talk.phone        # o envio tranca a conta deste telefone, provado ou não: aqui ela vem antes da conversa
        return self._settled(who, slot, do, before=before, owner=before.customer or (get_by_phone(phone) if phone else None))


class _Undone(Exception):
    """Um passo da fala recusou: os outros voltam."""


def _all_or_none(page, steps: list[Callable[..., Receipt]]) -> list[Receipt]:
    """Os recibos dos passos; se um recusa, só o dele, e a loja e a página voltam ao que eram."""
    was, done = (page.cart, page.talk.session_key, page.talk.flags), []
    try:
        with transaction.atomic():
            for step in steps:
                done.append(step(page))
                if done[-1].state != "applied":
                    raise _Undone
    except _Undone:
        page.cart, page.talk.session_key, page.talk.flags = was
        return done[-1:]
    return done


def _at_desk(do: Callable[[_Desk], Receipt]) -> Callable[..., Receipt]:
    """A recusa daqui fica com o que a loja recalculou (o preço novo) e com a pergunta contada como respondida."""
    def settle(page) -> Receipt:
        desk = _Desk(page)
        try:
            receipt = do(desk)
        except Refused as error:
            receipt = Receipt("refused", Block(error.text, f"Recusado, nada mudou: {error.read}"))
        desk.talk.flags = {**(desk.talk.flags or {}), "asks": desk.asks}
        return receipt
    return settle


def _joined(done: list[Receipt]) -> Receipt:
    if len(done) == 1:
        return done[0]
    texts, reads = zip(*((receipt.block.text, receipt.block.read) for receipt in done), strict=True)
    state = next((receipt.state for receipt in done if receipt.state != "applied"), "applied")
    return Receipt(state, Block(" ".join(filter(None, texts)), " ".join(filter(None, reads))), moved=any(receipt.moved for receipt in done))


def _digest(*state) -> str:
    return hashlib.sha256(json.dumps(state, default=str, sort_keys=True).encode()).hexdigest()[:16]


def _done(text: str, read: str = "") -> Receipt:
    return Receipt("applied", Block(text, read or text or "A casa fez a pergunta."))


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


def _why(error: Exception, page) -> Refused:
    """A recusa do envio com a frase do site. O que não é recusa sobe."""
    if getattr(error, "code", "") == "insufficient_supply":
        page.cart = carts.get_open_session(session_key=page.cart.session_key, channel_ref=page.channel)        # como ficou
        lines = [line for line in page.shown.items if line.sku == error.context["sku"]] if page.cart else []
        if not lines:
            return Refused(CHANGED[0])
        line = min(lines, key=lambda line: line.is_available)
        return Refused(f"Ainda não registrei o seu pedido. {page.short(line)}. {SWAP if line.is_available or not line.available_qty else LESS}")
    known, fields = checkout.map_order_error(error), checkout.map_checkout_error(error)
    if not (known or fields):
        raise error
    if known and known.error_code in ("total_changed", "revision_changed"):
        return Refused(CHANGED[0])
    return next(Refused(text, field=field) for field, text in (fields or {"": known.detail}).items())


class _Desk:
    """A conversa na hora de perguntar. ``asks`` (``flags["asks"]``): ``n``, quantas perguntas já tiveram resposta; ``open``, a
    que a pessoa pediu; ``later``, o resumo que ela deixou para depois; ``told``, o aviso escrito em cada sacola e pedido."""

    def __init__(self, page, said: str = "", wanted: frozenset[str] = frozenset()):
        self.page, self.talk, self.data, self.said, self.wanted = page, page.talk, page.data, said, wanted
        self.asks = {"n": 0, "open": None, "later": "", "told": {}, "hour": "", **((self.talk.flags or {}).get("asks") or {})}
        self.cart = None if page.shown is None or page.shown.is_empty else page.shown
        self.orders = [order for order in page.orders if page.opens(order)]

    def _held(self, ref: str) -> Order:
        """O pedido com a trava na mão. O que se leu antes dela já podia ter mudado."""
        held = Order.objects.select_for_update().get(ref=ref)
        self.orders = [held if order.pk == held.pk else order for order in self.orders]
        return held

    @property
    def live(self) -> list[Order]:
        return [order for order in self.orders if order.status in customer_orders.ACTIVE_STATUSES]

    # ── o que a loja mostra ──────────────────────────────────────────────────

    def told(self) -> tuple[list[str], list[Block]]:
        """Os pedidos feitos aqui, como estão, com o link e o Pix; e o de qualquer lugar que acabou há pouco."""
        lines, blocks, heard = [], [], [order.ref for order in self.orders if order.ref in self.said]
        for order in sorted(self.orders, key=lambda order: order.ref not in heard):        # o do recibo vem logo depois dele
            ended = order_view_link.closed_at(order)
            if timezone.now() - ended > JUST_ENDED if ended else not reading.born_here(self.talk, order):
                continue
            text, known, shown = reading._sentence(order, sends=True)
            text = f"Pedido {order.ref}: {text}" if heard != [order.ref] else "" if ended else text.removeprefix("Pedido recebido. ")
            text = " ".join(filter(None, [text, shown.cancellation_money_line]))
            lines += [f"Pedido encerrado {order.ref}: {known}"] if ended else []
            line, how = reading.follow(shown, order)
            blocks += [Block("\n".join(filter(None, [text, line])), f"[como está o pedido {order.ref}] {how}"), *reading.pix_code(shown, order.ref)]
        return lines, blocks

    def missing(self, ask: Ask | None) -> str:
        """O que falta, com a sacola como o turno a deixou. O que o recibo acabou de contar não volta. Com ela vazia, só falta o item
        a quem escolheu agora como recebe ou paga, e não mexeu em item nenhum: quem tirou tudo pode estar desistindo."""
        empty = WANTED if self.wanted & {"receive", "address"} and "put" not in self.wanted else ""
        text = "O pedido segue como está." if ask and not ask.id.startswith("order:") else (
            empty if self.cart is None else NOT_YET if ask else self.lacking or WAITS)
        if not (text and self.said):
            return text
        fact, phrase = self.harm if self.cart else ("", "")
        return "" if (fact if text == phrase else text).lower() in self.said.lower() else text

    def offers(self, offers: tuple[Offer, ...], ask: Ask | None) -> tuple[Offer, ...]:
        asked = bool(self.asks["open"] and self.asks["open"][0] == "document")
        leaves = [order.ref for order in self.live if self._way_out(order)]
        mine = []
        if self.cart and not ask:
            mine.append(Offer("close", "act", "A pessoa quer fechar o pedido: a casa mostra o resumo e pergunta.",
                              {}, not self.lacking, self.lacking, True))
        if leaves:
            mine.append(Offer("cancel", "act", "A pessoa quer cancelar um pedido feito: a casa pergunta antes.",
                              {"order": {"enum": leaves}}, True, "", True))
        if (self.cart or self.live) and not asked:
            mine.append(Offer("document", "act", "Só se a pessoa pedir CPF ou CNPJ na nota: a casa pergunta o número, e você não o lê.",
                              {}, True, "", True))
        if asked or (self.data.get("fiscal") or {}).get("tax_id"):
            mine.append(reading._act("no_document", "A nota sai sem CPF nem CNPJ."))
        noted = [reading.named(one) for one in reading.avoided(self.talk)]
        noted += [name for order in self.live for name in self._notices(order)]        # o aviso que só o pedido guarda também se desfaz
        return (*(offer for offer in offers if offer.ref != "forget_allergy"), *reading.forgets(list(dict.fromkeys(noted))), *mine)

    def _notices(self, order: Order) -> dict[str, dict]:
        """O que está avisado neste pedido, pelo nome inteiro ("alergia a ovos (meu filho)")."""
        return {reading.named(one): one for one in self.asks["told"].get(order.ref) or []}

    @cached_property
    def harm(self) -> tuple[str, str]:
        """O item da sacola que leva o que a pessoa avisou: o fato, como o recibo o conta, e a frase que segura o pedido."""
        lines, avoids = reading.lines_of(self.page.cart).values(), (one["about"] for one in reading.avoided(self.talk))
        found = ((f"{name} {reading.suited(about, answer)}", "restrição" if reading.AVOIDS[about] else "alergia")
                 for name, about, answer in reading.suits(lines, avoids) if answer == "contains")
        return next(((fact, f"{fact}, e você comentou da {kind}. {SWAP} {TEAM}") for fact, kind in found), ("", ""))

    @property
    def hour(self) -> str:
        """A hora exata que a pessoa disse, na frase com que a cozinha a lê; "" se o horário da casa já a diz."""
        said = reading.exact(self.data)
        return said and f"O cliente {'disse que ' if said.startswith('vem') else ''}{said}."

    @cached_property
    def lacking(self) -> str:
        """Por que o pedido ainda não fecha, na frase da loja; "" se não falta nada."""
        cart = self.cart
        if cart.has_unavailable_items:
            return f"{self.page.short(next(line for line in cart.items if not line.is_available))}."
        if self.harm[1]:
            return self.harm[1]
        delivery = self.data.get("fulfillment_type") == "delivery"
        if delivery and cart.delivery_zone_error:        # antes do dia e da hora: sem onde entregar, eles não são o que falta
            return acting.NOWHERE
        where = (self.data.get("delivery_address_structured") or {}) if delivery else {}
        if gaps := where and address.missing_words(where):        # o formulário do site não segue sem eles, com ou sem nota
            return f"Para a entrega, falta {join_words(gaps)}. Pode me dizer?"
        wants = requirements.pending(
            self.data, self.page.cart.items, channel_ref=self.page.channel, session_key=self.page.cart.session_key,
            payment_methods=conversation_payment_methods(self.page.channel))
        if wants:
            return acting.spoken(wants[0], self.data)
        short = cart.minimum_order_progress or (delivery and cart.delivery_minimum_progress)
        if short:
            return f"Faltam {short.remaining_display} para o pedido mínimo."
        return "" if self.talk.phone else NO_PHONE

    # ── as perguntas ─────────────────────────────────────────────────────────

    def _ask(self, of: str, kind: str, told: list, *state, topic: str = "") -> Ask:
        """O id diz o que a pessoa leu, o estado por trás e quantas perguntas já tiveram resposta: nunca se repete."""
        pairs = [line if isinstance(line, tuple) else (line, line) for line in told]        # (o que a pessoa lê, o que a IA lê)
        text, read = ("\n".join(filter(None, said)) for said in zip(*pairs, strict=True))
        return Ask(f"{of}:{_digest(text, state)}:{self.asks['n']}", kind, Block(text, read), YES_NO if kind == "consent" else (), topic)

    def summary(self) -> Question | None:
        """Tudo o que o pedido sela, como a pessoa o lê. A IA não lê a rua, a observação nem o documento."""
        if self.cart is None or self.lacking:
            return None
        cart, data, where = self.cart, self.data, self.data.get("delivery_address_structured") or {}
        delivery, tax_id = data["fulfillment_type"] == "delivery", (data.get("fiscal") or {}).get("tax_id") or ""
        avoids = reading.avoided(self.talk)
        kept = _noted(data.get("order_notes"), self.asks["told"].get(self.page.cart.session_key) or [], [])
        note = " ".join(filter(None, [_warned(avoids), self.hour, kept.removeprefix(self.asks["hour"]).strip()]))
        mode, day, time, _pay = reading.terms(data)
        address = data.get("delivery_address") or ""        # quase sempre já traz o complemento, entre as outras partes
        extra = [part for part in (where.get("complement"), where.get("delivery_instructions"))
                 if part and f", {part}, ".replace(" - ", ", ") not in f", {address}, ".replace(" - ", ", ")]
        items = [(f"{json_quantity(line.qty)} × {line.name}: {line.line_total_display}", line.notes) for line in cart.items]
        ask = self._ask(f"order:{self.page.cart.session_key}", "consent", [
            ("Seu pedido:", "Resumo do pedido:"),
            *((f"{said} (observação: {notes})", f"{said} (com observação)") if notes else said for said, notes in items),
            *((f"{row.label}: menos {row.amount_display}", f"Desconto: {row.amount_display}") for row in cart.order_discount_lines),
            *([f"Taxa de entrega: {cart.delivery_fee_display}"] if delivery and cart.delivery_fee_display else []),
            f"{mode.capitalize()}: {day}, {time}" + (f". {reading.PROMISE}" if data["delivery_time_slot"] == reading.NO_SLOT else ""),
            *([(f"Endereço: {', '.join([address, *extra])}", reading.placed(where))] if delivery else []),
            *([(f"Presente para {(data.get('recipient') or {}).get('name') or 'outra pessoa'}", "É presente")] if data.get("is_gift") else []),
            f"Pagamento: {payment_method_label(data['payment']['method'])}",
            *([(f"Observação para a cozinha: {note}", "Com observação para a cozinha")] if note else []),
            *(f"{name}: {reading.suited(about, answer)}" for name, about, answer in reading.suits(
                reading.lines_of(self.page.cart).values(), (one["about"] for one in avoids)) if answer != "free"),
            *([(_final(tax_id), "CPF informado")] if tax_id else []),
            f"Total: {cart.grand_total_display}. Posso registrar?",
        ], [(line["sku"], line["qty"], line["unit_price_q"]) for line in self.page.cart.items], where, topic=ORDER)
        mark = ask.id.split(":")[-2]
        if self.asks["later"] == mark:
            return None

        def later() -> Receipt:
            self.asks["later"] = mark
            return _done("Tudo bem, não registrei nada. A sua sacola continua como está.")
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
                    "delivery_time_slot": self.data["delivery_time_slot"], "concierge": {"conversation_id": talk.pk}, "save_as_default": False}.items()])
        except Exception as error:
            self.asks |= {"told": told, "hour": self.hour}        # a sacola recalculada ficou, com o aviso e a hora escritos nela
            raise _why(error, self.page) from error
        del told[cart.session_key]
        self.asks |= {"told": dict([*told.items(), (made.order_ref, avoids)][-reading.ORDERS:]), "later": "", "open": None, "hour": ""}
        talk.session_key, talk.last_order_ref, talk.flags = "", made.order_ref, {**(talk.flags or {}), "avoids": []}
        return self._registered(Order.objects.get(ref=made.order_ref))

    @staticmethod
    def _registered(order: Order) -> Receipt:
        return _done(f"Pedido {order.ref} registrado. Total: {reading._money(effective_total_q(order))}.")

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
        said = {
            "cancel": [shown.cancel_dialog_money_line, copy_message("CONCIERGE_CANCEL_CONFIRM").format(order_ref=order.ref, items=items)],
            "contact": ["O preparo já começou, e o pedido não pode mais ser cancelado. Quer que o responsável fale com você?"],
        }.get(way)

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
        rest = [one for one in had if reading.named(one) != which]
        what = _warned([{**one, "words": ""} for one in had if one not in rest])

        def untell() -> Receipt:
            self._write(order, had, rest)
            return _done(f"Tirei o aviso do pedido {order.ref}.")
        return (self._ask(f"untell:{order.ref}", "consent", [f"Posso tirar este aviso do pedido {order.ref}? {what}"], order.status, had), untell,
                lambda: _done(f"Combinado, o aviso continua no pedido {order.ref}."))

    def _which(self, of: str) -> Question:
        known = delivery_tax_id_prefill(self.page.customer.uuid) if self.page.customer and not of else None
        if not (known and known.tax_id):
            return self._ask("document", "sealed:tax_id", [LOOSE_DOCUMENT if of == "loose" else WHICH_DOCUMENT]), str, str
        kind, final = _final(known.tax_id).split(" na nota: ")
        whose = "seu cadastro" if known.source == FROM_DOCUMENT else "seu último pedido"

        def other() -> Receipt:
            self._open("document", "other")
            return _done("")
        return (self._ask("document", "consent", [(f"Posso usar o {kind} do {whose}, {final}?", "A casa pergunta se usa o CPF que já tem.")]),
                lambda: self._document(known.tax_id), other)

    # ── o que se fez ─────────────────────────────────────────────────────────

    def answer(self, change: Answer) -> Receipt:
        if change.ask == TAX_ID:
            return self._document(change.value)
        of, _sep, rest = change.ask.partition(":")
        if of == "cancel":        # o Pix que cai agora espera, e o que a pergunta diz do dinheiro continua verdade
            payment.lock_order_payment(self._held(rest.partition(":")[0]))
        born = next((order for order in self.orders if of == "order" and order.session_key == rest.partition(":")[0]), None)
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
        told, done = tuple(call for call in calls if call.offer in WARNS), []
        if told:
            done.append(self._allergy(told))
        for call in calls:
            if call.offer == "close":
                self.asks["later"] = ""
            elif call.offer == "cancel":
                said = self.talk.messages.filter(role="user").order_by("-pk").values_list("text", flat=True).first() or ""
                self._open("cancel", call.args["order"], " ".join(said.split())[:300])
                if self.opened() is None:
                    raise Refused("Não encontrei esse pedido entre os seus. Pode me dizer qual é?")
            elif call.offer == "document":
                if self.cart:
                    self._open("document")
                elif self.live:
                    done.append(self._to_team(self.live[0], "pediu CPF ou CNPJ na nota", "do CPF ou CNPJ na nota"))
            elif call.offer == "no_document":
                self.asks["open"] = None
                self._set(fiscal={})
                done.append(_done("Combinado, a nota sai sem CPF nem CNPJ."))
        return _joined(done or [_done("")])

    def _set(self, **values: Json) -> None:
        """Na sacola desta conversa, aberta se preciso, pela mesma porta das outras mudanças."""
        change = acting._Change(self.page, acting._Asked(()))
        change._own()
        change._set(**values)

    def _document(self, value: Json) -> Receipt:
        digits = "".join(filter(str.isdecimal, str(value or "")))
        if self.cart is None and self.live:
            return self._to_team(self.live[0], "pediu CPF ou CNPJ na nota", "do CPF ou CNPJ na nota")
        several = len(str(value or "").split()) > 1        # dois números na fala: a pessoa diz qual
        if several or not digits:
            self._open("document", "other" if several else "loose")
            return _done("")
        if not is_valid_tax_id(digits):
            raise Refused(TAX_ID_INVALID_MESSAGE)
        self._set(fiscal={"tax_id": digits})
        self.asks |= {"open": None, "n": self.asks["n"] + 1}
        return _done(f"{_final(digits)}.", "CPF informado.")

    def _to_team(self, order: Order, said: str, what: str) -> Receipt:
        """O que o pedido feito já não aceita: a equipe fica sabendo antes de a pessoa ouvir que ela sabe."""
        alert.create(
            "customer_contact_requested", "warning", f"O cliente do pedido {order.ref} {said}, e o pedido já não muda sozinho. "
            "Resolva e chame no WhatsApp.", order_ref=order.ref, audience="orders")
        return _done(f"O pedido {order.ref} já não muda por aqui. Avisei a equipe {what}, e ela fala com você.")

    def _write(self, order: Order, had: list[dict], now: list[dict]) -> None:
        order = self._held(order.ref)        # o que a equipe escreveu até aqui fica na observação
        try:
            order_edit.edit(order, notes=_noted((order.data or {}).get("order_notes"), had, now), actor="concierge",
                            source=order_edit.CONCIERGE_AMEND_SOURCE, notify_customer=False)
        except order_edit.EditRefused as error:
            raise Refused(error.message) from error
        self.asks["told"] = {**self.asks["told"], order.ref: now}

    def _allergy(self, calls: tuple[Call, ...]) -> Receipt:
        """O aviso que chega com o pedido já feito: entra nele na hora. Tirar pergunta; o que já está pronto vai à equipe."""
        warned = {reading.named({**call.args, "whose": call.args["whose"].strip()}) for call in calls if call.offer == "allergy"}
        gone = {call.args["noted"] for call in calls if call.offer == "forget_allergy"} - warned
        here = {reading.named(one) for one in reading.avoided(self.talk)}
        inside = {name for order in self.live for name in self._notices(order)} - here        # só o pedido guarda: a pergunta cuida
        change = acting._Change(self.page, acting._Asked(tuple(call for call in calls if call.args.get("noted") not in inside)))
        change.avoid()
        new = [one for one in reading.avoided(self.talk) if reading.named(one) in warned]
        kind, _of, which = (self.asks["open"] or ["", "", ""])[:3]
        if kind == "untell" and which in warned:        # reafirmou: já respondeu
            self.asks["open"] = None
        told, asks = [], False
        for order in self.live:
            had = self._notices(order)
            if new:
                try:
                    self._write(order, list(had.values()), [*(one for name, one in had.items() if name not in warned), *new])
                    told.append(f"Avisei a cozinha no pedido {order.ref}. {_warned([{**one, 'words': ''} for one in new])}")
                except Refused:
                    told.append(self._to_team(order, f"avisou agora que evita: {', '.join(one['about'] for one in new)}",
                                              join_words([f"da {reading.named(one)}" for one in new])).block.text)
            for name in gone & had.keys():
                self._open("untell", order.ref, name)
                asks = True
        said = [_done(text, read) for text, read, _topic in change.told]
        told = [_done(text) for text in told]
        if (told or asks) and not self.cart:        # sem sacola, o pedido já diz o que se anotou; falta a frase da cozinha
            return _joined([*told, *(one for one in said if one.block.read.startswith(reading.SAYS))] or [_done("")])
        return _joined([*said, *told] or [_done("")])
