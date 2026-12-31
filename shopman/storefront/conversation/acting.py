"""A loja como o núcleo a muda: ``act``, tudo ou nada.

Quem muda e quem recusa são as portas do site. Aqui se decide a ordem, se guarda o recibo na mesma transação da mudança
e se escreve o que mudou, comparando a sacola de antes com a de depois. Travas: cliente, conversa, sacola, a ordem da
exclusão da conta. O mapa é consultado antes delas; com elas, a taxa só usa o que ele já respondeu.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Callable, Mapping

from django.db import transaction
from django.utils import timezone
from shopman.orderman.models import Session

from shopman.shop import product_options
from shopman.shop.conversational.kernel.contracts import Answer, Block, Call, Party, Receipt
from shopman.shop.models import Conversation
from shopman.shop.modifiers import DeliveryFeeModifier
from shopman.shop.policies import checkout_requirements as requirements
from shopman.shop.policies import slot_choice
from shopman.shop.policies.order_payment import conversation_payment_methods, sole_payment_method
from shopman.shop.policies.preorder_date import cart_day_refusal
from shopman.shop.projections import catalog_context
from shopman.shop.services import business_calendar as calendar
from shopman.shop.services import cart as carts
from shopman.shop.services import cep_lookup, geocoding, session_transfer, sessions
from shopman.shop.services.account import AccountUnavailable, lock_active_customer
from shopman.shop.services.delivery_fiscal_identity import join_words
from shopman.shop.services.fulfillment_window import delivery_windows_for
from shopman.shop.services.order_helpers import json_quantity
from shopman.shop.services.product_readiness import parse_clock
from shopman.storefront.concierge import address
from shopman.storefront.conversation import reading
from shopman.storefront.presentation.cart import build_cart, transfer_difference_lines

logger = logging.getLogger(__name__)

KEPT = 20               # os recibos guardados; a casca consome os do lote, e o do sim (etapa 5) dura mais
DAYS = 3                # os dias que se oferecem no lugar do recusado
OTHER_DAY = "Escolha outra data."
ORDER = "order"         # o assunto que o resumo do pedido já conta
MOVED = ("Algo mudou enquanto eu preparava isso. Vou olhar tudo de novo.", "a conversa mudou depois da leitura")
UNSURE = ("Não consegui confirmar se isso foi feito. Vou conferir antes de seguir.", "Sem confirmação: não se sabe se foi aplicado.")
LOST = ("Não encontrei esse endereço no mapa.", "o mapa não achou o endereço escrito agora")
NO_STREET = ("Para a entrega, preciso também da rua.", "número, bairro e complemento só se anotam com a rua")
NO_PLACE = ("Para anotar isso, preciso antes do endereço da entrega.", "a observação da entrega só se anota depois do endereço")
NOT_IN_CART = ("Esse item não está na sua sacola.", "o item não está na sacola")
LONG = ("As observações desses itens não cabem juntas. Qual delas você gostaria de encurtar?", "iguais, os dois viram uma linha só, "
        f"e as observações somadas passam de {carts.LINE_NOTES_MAX_LENGTH} letras")
WHICH = ("Esse item está na sua sacola com escolhas diferentes. Qual deles você gostaria de mudar?", "há mais de uma linha deste item")
ELSEWHERE = ("A sacola do site mudou enquanto eu preparava isso. Vou olhar de novo.", "a sacola do site mudou ou fechou depois da leitura")
#: O que falta, perguntado por quem conversa, pelo campo que a loja devolve. O site manda escolher na tela, e lá a ordem fica.
ASKS = {
    "fulfillment_type": "Seria para entrega ou retirada?",
    "delivery_date": "Para quando você gostaria?",
    "delivery_time_slot": "Qual horário você prefere?",
    "payment_method": "Como você prefere pagar?",
}
SAME = "O endereço já estava assim"
OUTSIDE = "Esse endereço está fora da nossa área de entrega."
WAY_IN = "Gostaria de mandar outro endereço ou prefere a retirada?"
NOWHERE = f"{OUTSIDE} {WAY_IN}"
CLASH = ("Entendi duas respostas diferentes. Pode me dizer de novo como você gostaria?", "dois valores para o mesmo campo, ou retirada com endereço")


class Refused(Exception):
    """``day`` é o dia que a pessoa pediu e se recusou; ``but``, o da sacola, que também não serve."""

    def __init__(self, text: str, read: str = "", *, field: str = "", day=None, but=None):
        if OTHER_DAY in text:        # o site manda escolher na tela, que só mostra o dia que a casa ainda aceita
            days = [one for one in calendar.available_dates(max_count=DAYS + 2) if one not in (day, but) and not cart_day_refusal(one)]
            days = join_words([reading._label(one) for one in days[:DAYS]]) or "a conferir"
            text = text.replace(OTHER_DAY, f"Os próximos dias em que abrimos são {days}. Qual você prefere?")
        text = text.replace(
            slot_choice.LARGE_ORDER_NO_SET_TIME, reading.HOURLESS).replace(
            requirements.PICKUP_NOT_OFFERED, "Por aqui não fazemos retirada.")
        for order in ("Escolha ", "Selecione ") if field in ASKS else ():        # a ordem da tela fecha a frase; o motivo vem antes
            text = text.partition(order)[0] + ASKS[field] if order in text else text
        self.text, self.read = text, (read or text) + reading.received(day)
        if day and day < calendar.today():        # quase sempre é a IA que errou o ano; a pessoa não lê o erro que não é dela
            self.text, self.read = "", self.read + reading.UNREAD


def spoken(want: requirements.Requirement, data: Mapping) -> str:
    """A pendência da sacola dita na conversa. O que só falta é a pergunta do campo, qualquer que seja a frase do site."""
    return ASKS.get(want.code == requirements.MISSING and want.field) or Refused(
        want.message, field=want.field, but=reading._date(data.get("delivery_date") or "")).text


class Unplaced(Refused):
    """Recusa que acaba na pergunta do endereço, a menos que ela já esteja de pé: a casa pergunta uma vez por mensagem."""


REFUSALS = (Refused, carts.CartUnavailableError, carts.CartDateRefused, carts.CartDayChangeRefused, product_options.OptionSelectionError,
            session_transfer.TransferRefused)


class ShopStore(reading.ShopReading):
    """``Store`` sobre a loja de verdade."""

    def act(self, who: Party, change: tuple[Call, ...] | Answer, *, slot: str) -> Receipt:
        before = reading.open_page(Conversation.objects.get(pk=who.conversation), who)
        return self._settled(who, slot, self._shop(before, change), before=before, owner=before.customer)

    def _shop(self, before, change: tuple[Call, ...] | Answer) -> Callable[..., Receipt]:
        """A mudança da sacola, pronta para rodar com as travas na mão. O que sai para a rede já saiu aqui."""
        asked, refused = _Asked(change), None
        try:
            asked.locate(before)
        except REFUSALS as error:
            refused = error

        def do(page) -> Receipt:
            done = _Change(page, asked)
            done.avoid()        # o aviso é um fato sobre a pessoa: fica, mesmo que o resto se recuse
            noted = list(done.told)
            try:
                if refused:
                    raise refused
                with transaction.atomic():        # recusado, a sacola volta ao que era
                    return done.made()
            except REFUSALS as error:
                return _refusal(_why(before, error, asked.receive["day"]), noted)
        return do

    def _settled(self, who: Party, slot: str, do: Callable[..., Receipt], *, before, owner) -> Receipt:
        """A transação de toda mudança, uma vez só: as travas, o recibo da vaga, a conversa que não andou, o que se pede
        (``do``) e o recibo. ``owner`` é a conta a trancar. Recusa grava só ``flags``, sem ocupar a vaga."""
        try:
            with transaction.atomic(), geocoding.from_memory():
                if owner:
                    lock_active_customer(customer_uuid=owner.uuid)
                talk = Conversation.objects.select_for_update().get(pk=before.talk.pk)
                if made := _made(talk, slot):
                    return made
                page = reading.open_page(talk, who)
                if (talk.turn_fence, talk.state, page.customer) != (who.rev, Conversation.State.ACTIVE, before.customer):
                    raise Refused(*MOVED)
                receipt = do(page)
                _keep(talk, slot, receipt)
                return receipt
        except (Refused, AccountUnavailable, Conversation.DoesNotExist):        # chegou mensagem, ou a conta foi apagada, no meio
            return _refusal(Refused(*MOVED), [])
        except Exception:
            logger.exception("conversation.act_failed slot=%s", slot)
            return Receipt("unknown", Block(*UNSURE))


def _keep(talk: Conversation, slot: str, receipt: Receipt) -> None:
    fields = ["flags", "updated_at"]
    if receipt.state == "applied":
        fields += ["session_key", "last_order_ref"]
        talk.flags = {**(talk.flags or {}), "receipts": [
            *((talk.flags or {}).get("receipts") or []), [slot, receipt.block.text, receipt.block.read, receipt.topic]][-KEPT:]}
    talk.save(update_fields=fields)


def _refusal(why: Refused, noted: list[tuple[str, str, str]]) -> Receipt:
    told, read = ([one[at] or one[0] for one in noted] for at in (0, 1))
    return Receipt("refused", Block(" ".join(filter(None, [*told, why.text])), " ".join([*read, f"Recusado, a sacola não mudou: {why.read}"])))


def _when(line, data: Mapping) -> str:
    """Quando o item fica disponível, com a frase da loja. O dia que a sacola já tem não se repete."""
    promise, day = line.promise, data.get("delivery_date")
    return reading._inside(line.planned_for_notice if not promise else promise.text_without_day if promise.date == day else promise.text)


def _spot(data: Mapping) -> tuple:
    """Se é entrega, e onde. "Sem complemento" é uma resposta: não ter e não saber são lugares diferentes."""
    where = data.get("delivery_address_structured") or {}
    return data.get("fulfillment_type"), address.formatted(where), "complement" in where


def _on_map(data: Mapping) -> tuple:
    """O lugar no mapa: o complemento não o muda, e a área e a taxa também não."""
    where = data.get("delivery_address_structured") or {}
    return data.get("fulfillment_type"), *(where.get(part) for part in ("route", "street_number", "neighborhood", "city", "postal_code"))


def _made(talk: Conversation, slot: str) -> Receipt | None:
    return next((Receipt("applied", Block(text, read), topic) for made, text, read, topic in (talk.flags or {}).get("receipts") or []
                 if made == slot), None)


def _why(page, error: Exception, day: str = "") -> Refused:
    """A recusa da loja, com o que dá para fazer. Item que não há "não está disponível", agora ou no dia pedido, sem motivo."""
    if isinstance(error, Unplaced):
        reading._ask_where(page)
        return error if page.ask else Refused(f"{error.text} {reading.WHERE_AGAIN}", error.read)
    if isinstance(error, Refused):
        return error
    if isinstance(error, carts.CartDayChangeRefused):        # o site lista os nomes na tela; aqui eles vão na frase
        ways = error.detail.replace("Você pode", "Gostaria de").replace(" sem esse", ", sem esse").replace(
            ", ou manter o dia que tinha.", " ou deixar a sacola como está?")        # ela pode não ter dia
        return Refused(f"{error.title.replace('Estes itens', join_words([item['name'] for item in error.items]))}. {ways}")
    if not isinstance(error, carts.CartUnavailableError):
        return Refused(error.message)
    name = getattr(catalog_context.products_by_sku([error.sku], only_published=False).get(error.sku), "name", "Esse item")
    if isinstance(error, carts.CartDateMismatchError):
        return Refused(f"{name} é para {reading._label(error.item_date)}, e a sua sacola é para {reading._label(error.cart_date)}. "
                       "Gostaria de mudar o dia da sacola?")
    if error.available_qty > 0:
        return Refused(f"De {name}, consigo até {reading.units(error.available_qty, catalog_context.pack_sizes([error.sku]).get(error.sku))}.")
    when = reading._date(day or ((page.cart.data or {}).get("delivery_date") or "" if page.cart else ""))
    other, said = reading._instead(page, error.sku, when), f"{name} {reading.unavailable(when)}"
    return Refused(f"{said}.", f"{said}; " + (
        f"no lugar, a casa tem {other['name']}" if other else "a casa não tem outro parecido"))


def _joined(calls: list[Mapping]) -> dict:
    """Várias chamadas do mesmo tipo são um pedido só. Dois valores para a mesma coisa, a loja não escolhe."""
    whole: dict = defaultdict(str)
    for name, value in (pair for args in calls for pair in args.items()):
        if value and whole[name] not in ("", value):
            raise Refused(*CLASH)
        whole[name] = value or whole[name]
    return whole


class _Asked:
    """O pedido por assunto. ``locate`` acha o endereço no mapa antes das travas: é o único que sai para a rede."""

    def __init__(self, change: tuple[Call, ...] | Answer):
        self.answer, calls = (change, ()) if isinstance(change, Answer) else (None, change)
        self.puts, self.swaps = ([call for call in calls if call.offer.partition(":")[0] == kind] for kind in ("put", "change"))
        self.of = {kind: [call.args for call in calls if call.offer == kind]
                   for kind in ("receive", "address", "note", "forget_note", "allergy", "forget_allergy", "bring")}
        self.of["note"] = [args for args in self.of["note"] if args["text"].strip()]        # o vazio não muda nada
        self.where, self.there, self.saved, self.shown, self.receive = None, None, None, "", defaultdict(str)

    def locate(self, page) -> None:
        said, sent = _joined(self.of["address"]), self.answer or self.of["address"] or any(args["place"] for args in self.of["receive"])
        self.receive = _joined([*self.of["receive"], *([{"mode": "delivery"}] if sent else [])])        # dizer onde é escolher entrega
        if self.of["bring"]:
            self.there = reading.site_cart(page)
            if self.there is None or {self.there.offer_id} != {args["cart"] for args in self.of["bring"]}:
                raise Refused(*ELSEWHERE)
        site = self.there and carts.get_open_session(session_key=self.there.source_key, channel_ref=self.there.source_channel)
        self.known = [(cart.data or {}).get("delivery_address_structured") or {} if cart else {} for cart in (page.cart, site)]
        try:
            if self.answer:
                self.where = address.compose(current=None, pin=self._pin(page), text="", parts={})
                self.shown = self.where["formatted_address"]
            elif sent:
                self.where = self._place(page, said, self.known[0])
        except address.AddressNotLocated:
            raise Unplaced(*LOST) from None
        except (cep_lookup.CepNotFound, cep_lookup.CepLookupUnavailable) as error:
            raise Unplaced(str(error)) from error
        for one in () if self.receive["mode"] == "pickup" else [self.where] if self.where else self.known:
            DeliveryFeeModifier.base_fee(one)        # o mapa guarda a resposta, e a taxa sai dela com a sacola trancada

    def _pin(self, page) -> tuple[float, float]:
        reading._ask_where(page)
        point = self.answer.value if isinstance(self.answer.value, Mapping) else {}
        if page.ask is None or self.answer.ask != page.ask.id or not {"latitude", "longitude"} <= point.keys():
            raise Refused(*MOVED)
        return float(point["latitude"]), float(point["longitude"])

    def _place(self, page, said: Mapping, base: dict) -> dict:
        """O endereço salvo, o escrito, ou o que já está com a parte dita agora. ``shown``: só o que ela disse, nunca a rua do cadastro."""
        parts = {"street_number": said.get("number", "")} | {name: said.get(name, "") for name in ("neighborhood", "complement")}
        told = [f"{name} {value}".strip() for name, value in zip(("número", "bairro", ""), parts.values(), strict=True) if value]
        text, place = said.get("text", "").strip(), self.receive["place"]
        if place:
            chosen = reading.places(page)[place]
            base = address.from_saved(chosen, need_point=False)
            if not said:
                self.saved, self.shown = chosen.pk, place
                return base
        if postal_code := address.only_postal_code(text):
            found, told = cep_lookup.lookup_cep(postal_code), [f"CEP {postal_code}", *told]
            base, text = base if found.route in ("", base.get("route")) else {}, ""        # outra rua: o número era da antiga
            parts |= {"street": found.route, "neighborhood": found.neighborhood or parts["neighborhood"], "city": found.city,
                      "state": found.state_code, "postal_code": found.postal_code}
        elif not text and not base:
            raise Unplaced(*NO_STREET)
        where = address.compose(current=base, pin=None, text=text, parts=parts, need_point=False)
        self.shown = where["formatted_address"] if text or not base else ", ".join(filter(None, [place, *told]))
        return where


class _Change:
    """A mudança, com a conversa trancada. Cada porta tranca a sacola; o recibo é a diferença entre antes e depois."""

    def __init__(self, page, asked: _Asked):
        self.page, self.talk, self.asked, self.noted = page, page.talk, asked, 0
        self.last = ""        # o que fecha o recibo
        self.said = reading.said_hour(self.data)        # a hora dita antes, que se confere de novo no dia novo
        self.ours = reading.by_house(self.data)        # se a hora da sacola foi a casa que pôs
        self.put = False        # se a casa a pôs agora
        self.hour: Refused | None = None        # a hora que não serviu, se o resto do pedido entrou
        self.listed: list[str] = []        # os horários que servem, se já se disseram no lugar dela
        self.told: list[tuple[str, str, str]] = []        # (o que o cliente lê, o que a IA lê ou "", o assunto)

    @property
    def door(self) -> dict:
        return {"session_key": self.talk.session_key, "channel_ref": self.talk.channel_ref}

    @property
    def data(self) -> dict:
        return (self.page.cart.data or {}) if self.page.cart else {}

    def _set(self, **values) -> None:
        """As chaves do rascunho, pela mesma operação do envio do site."""
        self.page.cart = sessions.modify_session(**self.door, ops=[
            {"op": "set_data", "path": key, "value": value} for key, value in values.items()])

    def made(self) -> Receipt:
        was, asked = self._seen(), self.asked
        del self.told[self.noted:]        # o que o item leva se diz da sacola como ela fica
        if asked.puts or asked.swaps or asked.of["note"] or asked.of["forget_note"] or asked.there or any(asked.receive.values()):
            self._own()
            if not asked.where and asked.receive["mode"] != "pickup" and (self.data.get("delivery_address_structured") or {}) not in asked.known:
                raise Refused(*MOVED)        # está em endereço com que não se contava: a conversa andou
            if asked.receive["mode"]:        # antes dos itens: a entrega que sai não se calcula de novo
                carts.set_delivery_draft(**self.door, fulfillment_type=asked.receive["mode"], delivery_address_structured=asked.where, settle=False)
            if asked.where:
                self._set(delivery_address=asked.where["formatted_address"], saved_address_id=asked.saved)
            for noted in (args["noted"] for args in asked.of["forget_note"]):        # antes dos itens: o que sai leva a dele
                about = reading.notes(self.page.cart).get(noted)
                if about:
                    self._note(about, "")
                self.told.append((f"Tirei a {noted}." if about else f"Não encontrei a {noted}.", "", ""))
            self._items()
            for note in asked.of["note"]:
                self._note(**note)
            self._settle()
        self._tell(*was, *self._seen())
        if self.hour:
            if asked.receive["time"] and {text for text, _read, _topic in self.told[self.noted:]} <= {"", f"{SAME}: nada mudou."}:
                raise self.hour        # nada mais mudou: é uma recusa, e a sacola fica com a hora que tinha
            self.told.append((self.hour.text, f"A hora não entrou, e a sacola está sem hora: {self.hour.read}", ""))
        if asked.receive["time"] and self.told and self.told[0][0] == reading.HOURLESS:        # insistiu na hora, e nada mudou: a casa responde
            raise Refused(reading.HOURLESS)        # e segue para o que falta, que o recibo de uma mudança não repete
        self.told += [(self.last, "", "")] if self.last else []
        read = " ".join(read or text for text, read, _topic in self.told) or "Já estava assim: nada mudou."
        topics = {topic for _text, _read, topic in self.told}
        return Receipt("applied", Block(" ".join(text for text, _read, _topic in self.told), read), topics.pop() if len(topics) == 1 else "",
                       moved=not {text for text, _read, _topic in self.told} <= {f"{SAME}: nada mudou."})

    def _own(self) -> None:
        """A sacola desta conversa, aberta se preciso. Só quem provou o número a prende à conta: prender abandona a outra dele."""
        talk, customer = self.talk, self.page.customer
        if self.asked.there:
            receipt = session_transfer.accept(self.asked.there, actor="concierge", dest_context=session_transfer.TransferDestination(
                customer_ref=customer.ref, verified_customer=True, only_this=True, session_key=self.page.cart.session_key if self.page.cart else ""))
            talk.session_key = receipt.dest_session_key
            self._set(concierge={"conversation_id": talk.pk})
            self.told += [(line, "", "") for line in transfer_difference_lines(receipt.differences)]
        elif self.page.cart is None:
            bound = talk.transport_bindings.order_by("-pk").first()
            _cart, talk.session_key = carts.get_or_create_session(
                session_key=None, channel_ref=talk.channel_ref, origin_channel=bound.transport_channel if bound else talk.channel_ref)
            self._set(concierge={"conversation_id": talk.pk}, **(
                {"customer": {"name": talk.customer_name, "phone": talk.phone, "ref": customer.ref}} if customer else {}))
            if customer:
                sessions.assign_phone_handle(**self.door, phone=talk.phone)
        if customer and sessions.assign_customer(**self.door, customer_uuid=customer.uuid):
            carts.reprice(**self.door)
        self.page.cart = carts.get_open_session(**self.door)

    def _items(self) -> None:
        """O que diminui, o dia, o que aumenta, a troca da escolha, em qualquer ordem que se peça: assim o dia novo se confere com o
        que a sacola vai ter ("hoje, só dois"), e nunca com o que ela tinha. A linha a trocar é a que a IA leu, antes de tudo."""
        day, lines = self.asked.receive["day"], reading.lines_of(self.page.cart)
        swaps = [(call, lines.get(call.args.get("which") or call.offer.partition(":")[2])) for call in self.asked.swaps]
        if day and reading._date(day) is None:
            raise Refused("Não entendi o dia. Escolha outra data.")
        if not day and (lapsed := requirements.lapsed_day(self.data)):
            self._set(**lapsed)
            self.last = f"O dia combinado já passou. {ASKS['delivery_date']}"
        wants = {(call.offer, frozenset(call.args.items())) for call in self.asked.puts}
        aims = {(call.offer, frozenset({**call.args, "total_in_cart": 0}.items())) for call in self.asked.puts}
        if len(aims) < len(wants):        # dois totais para o mesmo item: valeria o último
            raise Refused(*CLASH)
        grows = [call for call in self.asked.puts if not self._put(call, less=True)]
        if day:
            try:
                self.page.cart = carts.change_cart_day(**self.door, chosen=reading._date(day), settle=False)
            except carts.CartDateRefused as error:
                raise Refused(error.message, day=reading._date(day)) from error
            self._set(delivery_date=day)        # hoje também: no site quem o diz é o formulário, no envio
        for call in grows:
            self._put(call)
        for call, line in swaps:
            self._swap(call, line and line["line_id"])

    def _picked(self, sku: str, args: Mapping) -> list[dict]:
        """As escolhas que a IA mandou, pelo rótulo com que as leu."""
        return [{"group": group.ref, "ref": ref} for group in product_options.parse(catalog_context.products_by_sku([sku]).get(sku))
                for value, ref in reading.choices((option.ref, option.label) for option in group.options).items()
                if args.get(group.ref) == value or args.get(f"{group.ref}_{ref}") == f"com {reading._inside(value)}"]

    def _rows(self, sku: str) -> dict[str, tuple[str, dict]]:
        """As linhas do item, pela escolha: o nome com que se aponta e a linha."""
        return {product_options.signature(product_options.line_options(line)): (about, line)
                for about, line in reading.lines_of(self.page.cart).items() if line["sku"] == sku}

    def _swap(self, call: Call, line_id: str | None) -> None:
        """Troca as escolhas de tantos: solta antes de pôr, soma se já há linha igual, e a observação vai junto."""
        sku, how_many = call.offer.partition(":")[2], call.args["how_many"]
        rows, wanted = self._rows(sku), self._picked(sku, call.args)
        line = next((line for _about, line in rows.values() if line["line_id"] == line_id), None)
        if line is None:
            raise Refused(*(WHICH if rows else NOT_IN_CART))
        had, held = product_options.selection_of(product_options.line_options(line)), int(line["qty"])
        if how_many > held:
            raise Refused(f"Na sua sacola há {held} × {line['name']}. Quantos você gostaria de mudar?")
        new = product_options.signature(wanted)
        if new == product_options.signature(had):
            return
        there = rows[new][1] if new in rows else {}
        for options, qty in ((had, held - how_many), (wanted, how_many + int(there.get("qty", 0)))):
            self.page.cart, _key = carts.set_item_qty(**self.door, origin_channel="", sku=sku, qty=qty, options=options)
        kept, brought = ((one.get("meta") or {}).get("notes") or "" for one in (there, line))
        text = "; ".join(dict.fromkeys(part for note in (kept, brought) for part in note.split("; ") if part))
        about, line = self._rows(sku)[new]
        if len(text) > carts.LINE_NOTES_MAX_LENGTH:
            raise Refused(*LONG)
        if kept and text != kept:
            self._note(about, text)
        elif text != kept:
            self.page.cart = carts.set_line_notes(**self.door, line_id=line["line_id"], notes=text)

    def _put(self, call: Call, *, less: bool = False) -> bool:
        """Se fez: com ``less``, só o que tira da sacola, que não depende do dia."""
        sku, qty = call.args.get("sku") or call.offer.partition(":")[2], call.args["total_in_cart"]
        rows = self._rows(sku)
        mine = [self._picked(sku, call.args)] if call.offer != "put" else [
            product_options.selection_of(product_options.line_options(line)) for _about, line in rows.values()] or [[]]
        if len(mine) > 1 and qty:
            raise Refused(*WHICH)
        if less and qty >= sum(int(rows[key][1]["qty"]) for key in map(product_options.signature, mine) if key in rows) and qty:
            return False
        if call.offer == "put" and qty > sum(int(line["qty"]) for _about, line in rows.values()) and product_options.parse(
                catalog_context.products_by_sku([sku]).get(sku)):
            raise Refused("", f"put não diz as escolhas deste item. Peça put:{sku}, que as diz.")
        if not qty and not rows:
            return True        # já não está na sacola: nada muda, e nada se diz que saiu
        if not qty and product_options.signature(mine[0]) not in rows:
            raise Refused(f"Na sua sacola, esse item está assim: {join_words([line['name'] for _about, line in rows.values()])}. "
                          "Qual você gostaria de tirar?")
        for options in mine:
            self.page.cart, _key = carts.set_item_qty(**self.door, origin_channel="", sku=sku, qty=qty, options=options)
        return True

    def _note(self, about: str, text: str) -> None:
        if about == "pedido":
            self._set(order_notes=text)
        elif about == "entrega":
            if not (where := self.data.get("delivery_address_structured")):
                raise Unplaced(*NO_PLACE)
            self._set(delivery_address_structured={**where, "delivery_instructions": text})
        elif line := reading.lines_of(self.page.cart).get(about):
            self.page.cart = carts.set_line_notes(**self.door, line_id=line["line_id"], notes=text)
            about = line["name"]
        else:
            raise Refused(*(WHICH if any(line["sku"] == about for line in reading.lines_of(self.page.cart).values()) else NOT_IN_CART))
        about = {"pedido": "no pedido", "entrega": "na entrega"}.get(about, f"em {about}")
        self.told += [(f"Anotei {about}: {text.rstrip('.')}.", "", "")] if text else []

    def avoid(self) -> None:
        kept, asked = {reading.named(one): one for one in reading.avoided(self.talk)}, self.asked.of
        for noted in (args["noted"] for args in asked["forget_allergy"]):
            self.told.append((f"Tirei a {noted}." if kept.pop(noted, None) else f"Não havia aviso de {noted}.", "", ""))
        for about, whose, words in ((args["about"], args["whose"].strip(), args["words"].strip()) for args in asked["allergy"]):
            # as palavras só ficam se são mesmo dela, e de agora: a cozinha as lê, e a IA não escreve para a cozinha
            hers = words and self.talk.messages.filter(role="user", text__contains=words, created_at__gte=reading.heard_since(self.talk)).exists()
            one = {"about": about, "whose": whose, "words": words if hers else "", "at": timezone.now().isoformat()}
            kept[reading.named(one)] = one
            self.told.append((f"Anotei a {reading.named(one)}.", "", ""))
        self.told += [(reading._joined(reading.CONTACT), f"{reading.SAYS}: {reading.CONTACT}.", "")] if asked["allergy"] else []
        self.noted = len(self.told)
        if self.noted:
            self.talk.flags = {**(self.talk.flags or {}), "avoids": list(kept.values())}
            self._warn(())

    def _warn(self, old) -> None:
        """O que o item leva do que a pessoa evita: todos, do que ela avisou agora; o que não estava em ``old``, do resto. E uma saída."""
        lines, now = reading.lines_of(self.page.cart).values(), [one["about"] for one in self.asked.of["allergy"]]
        found = reading.suits(lines, now) + reading.suits([line for line in lines if line["line_id"] not in old], [
            one["about"] for one in reading.avoided(self.talk) if one["about"] not in now])
        said = [f"{name} {reading.suited(about, answer)}" for name, about, answer in found]
        for opening, joint in ((" não sei dizer se ", ""), (" a receita ", "de ")):        # a frase abre com o que a casa sabe
            said = [f"{opening[1:]}{joint}{' '.join(one.split(opening))}" if opening in one else one for one in said]
        said += [reading.CONTACT] if not now and any(answer == "free" for *_, answer in found) else []        # o aviso já a disse
        said += ["se preferir, eu troco, tiro da sacola ou chamo alguém da equipe para ajudar"] if any(answer != "free" for *_, answer in found) else []
        self.told += [(reading._joined(one), "", "") for one in said]

    def _settle(self) -> None:
        """O horário e o pagamento, e a régua do envio, uma vez, no fim. Quem decide o que recusa e o que se limpa é a loja.
        A hora que não serve mais: a que a pessoa escolheu, a casa conta e pergunta; a que a casa pôs, a casa refaz (``_only``)."""
        receive, methods = self.asked.receive, conversation_payment_methods(self.talk.channel_ref)
        chosen = (self.data.get("payment") or {}).get("method") or ""
        method = receive["pay"] or chosen or sole_payment_method(methods)
        self._set(**({"payment": {"method": method}} if method != chosen else {}))
        wrong = self._hour()
        draft = self.page.data        # com a hora que vale para a sacola como ela ficou
        now = {"fulfillment_type": receive["mode"], "delivery_time_slot": receive["time"], "payment_method": receive["pay"],
               "delivery_date": receive["day"] or any(call.args["total_in_cart"] for call in self.asked.puts)}
        said = {field for field, value in now.items() if value}
        refusal, drops, told = requirements.settle(draft, self.page.cart.items, asked=said, payment_methods=methods, **self.door)
        fallen = next((want for want in (refusal, *told) if want and want.field == "delivery_time_slot" and not (self.ours and want in told)), None)
        if fallen:
            wrong = spoken(fallen, draft).removesuffix(ASKS["delivery_time_slot"]).strip()        # a pergunta vem depois dos horários
        if wrong and draft.get("delivery_time_slot") != reading.NO_SLOT:        # só a hora cai, e a de antes também: ela acabou de pedir outra
            fits = [reading._inside(one.partition(" (até")[0]) for one in reading.open_windows(self.page) if one != reading.NO_HOUR]
            self.listed, few = fits, len(fits) == 1
            wrong += f" Para {reading.terms(draft)[1]}, com estes itens, {'só temos' if few else 'temos:'} {join_words(fits)}." if fits else ""
            wrong += " Gostaria desse horário?" if few else ""
            wrong += "" if "?" in wrong else f" {ASKS['delivery_time_slot']}"        # se nada serve no dia, já se perguntou outro
            self.hour = Refused(wrong)
            self._set(delivery_time_slot="")
            draft = self.page.data
            refusal, drops, told = requirements.settle(
                draft, self.page.cart.items, asked=said - {"delivery_time_slot"}, payment_methods=methods, **self.door)
        if refusal:
            raise Refused(spoken(refusal, draft))
        self._set(**{"delivery_time_slot": draft.get("delivery_time_slot") or "", **drops})
        self._only()
        self.told += [(spoken(want, draft).removesuffix(ASKS["delivery_time_slot"] if self.put else "").strip(), "", "") for want in told]

    def _only(self) -> None:
        """Um horário só não é escolha: a casa o põe, como a forma de pagamento única, e o recibo e o resumo o dizem. O que ela pôs se
        refaz ou sai quando algo muda; o que a pessoa escolheu, não."""
        data = self.page.data
        slot, day = data.get("delivery_time_slot") or "", data.get("delivery_date")
        if self.hour or self.asked.receive["time"] or slot and not self.ours or not (day and data.get("fulfillment_type") and self.page.cart.items):
            return
        fits = reading.open_windows(self.page)
        only = "" if len(fits) != 1 or reading.NO_HOUR in fits else next(iter(fits.values()))
        mark = {"time": "", "date": day, "slot": only} if only else {}
        if (only or slot) and mark != self.data.get("delivery_time_said"):
            self._set(delivery_time_slot=only, delivery_time_said=mark)
            self.put = bool(only)

    def _hour(self) -> str:
        """A hora dita agora, ou a de antes no dia novo, vira o horário da casa. Devolve por que não serve. Sem dia, ela espera por ele."""
        hour, day, said = self.said, reading._date(self.data.get("delivery_date") or ""), self.asked.receive["time"]
        if said == reading.SOON:        # se nada serve, vai o primeiro do dia, e a régua da loja diz por quê
            slots = [*reading.open_windows(self.page).values(), *(one["ref"] for one in delivery_windows_for(day))] if day else []
            self._set(delivery_time_slot=slots[0] if slots else "", delivery_time_said={})
            return ""
        if said and (hour := parse_clock(said)) is None:
            raise Refused("", "A hora não foi entendida: a loja lê HH:MM, ou \"já\"")
        if not hour or not (said or self.asked.receive["day"]):
            return ""
        slot, wrong = reading.window_for(day, hour) if day else ("", "")
        self._set(delivery_time_slot=slot, delivery_time_said={} if wrong else {
            "time": f"{hour:%H:%M}", "date": day.isoformat() if slot else "", "slot": slot})
        return wrong

    def _seen(self) -> tuple:
        return build_cart(channel_ref=self.talk.channel_ref, session=self.page.cart or Session()), self.data

    def _tell(self, before, had: Mapping, cart, data: Mapping) -> None:
        """A diferença entre a sacola de antes e a de agora, uma vez, em frase inteira. O que não mudou não se diz."""
        where, old, new = self.asked.where, *({line.line_id: line for line in seen.items} for seen in (before, cart))
        steps = (("tirei", [old[key] for key in old if key not in new]), ("coloquei", [new[key] for key in new if key not in old]),
                 ("agora são", [new[key] for key in new if key in old and new[key].qty != old[key].qty]))
        items = ", ".join(f"{verb} {join_words([f'{json_quantity(line.qty)} × {line.name}' for line in lines])}" for verb, lines in steps if lines)
        items = items.replace("agora são 1 ×", "agora é 1 ×")
        hourless = data.get("delivery_time_slot") == reading.NO_SLOT
        was = had.get("delivery_time_slot") == reading.NO_SLOT
        old_terms = reading.terms({**had, "delivery_time_slot": ""} if self.put else had)        # a que a casa pôs agora se diz sempre
        mode, day, slot, pay = (term if term != past else "" for term, past in zip(reading.terms(data), old_terms, strict=True))
        slot = f"das {slot}" if slot and reading.hour_pair(data["delivery_time_slot"]) else slot        # "a partir das" já traz a preposição
        slot = f"{slot}, o mais cedo que conseguimos" if slot and self.asked.receive["time"] == reading.SOON else slot
        exact = reading.exact(data) if slot or reading.exact(data) != reading.exact(had) else ""
        exact = exact and f"anotei que você {exact}"
        chosen = [(to := ", ".join(filter(None, ["" if where else mode, day]))) and f"para {to}", not hourless and slot, pay and f"com {pay}"]
        same = where and _spot(had) == _spot(data)
        outside = where and data.get("delivery_zone_error")        # a conta do site, que a sacola vazia já tem e a tela dela não mostra
        there = where and not outside and where.get("street_number") and data.get("delivery_fee_q") is not None and _on_map(had) != _on_map(data)
        fee = (there or cart.delivery_fee_display != before.delivery_fee_display) and cart.delivery_fee_display
        if there and not new and not reading.free_delivery(self.page):        # grátis a partir de um valor, a taxa depende da sacola
            fee = reading._money(data["delivery_fee_q"]) if data["delivery_fee_q"] else "Grátis"
        said = list(filter(None, [
            same and not outside and SAME,
            items and items + ("" if old else " na sua sacola"), where and not same and not outside and f"anotei o endereço da entrega: {self.asked.shown}",
            there and "entregamos nesse endereço",
            ", e ".join(filter(None, [any(chosen) and f"fica {', '.join(filter(None, chosen))}", exact])), fee and f"a taxa de entrega é {fee.replace('G', 'g')}"]))
        if (said or not outside) and (old or new) and cart.grand_total_display != before.grand_total_display:
            said.append(f"o total é {cart.grand_total_display}" if new else "a sua sacola ficou vazia")
            said[-2:] = said[-2:] if exact else [", e ".join(said[-2:])]        # com a hora, já há um "e" na frase
        said += [OUTSIDE, WAY_IN] if outside else []
        past = {} if was else {key: _when(line, had) for key, line in old.items()}
        now = {} if hourless else {key: _when(line, data) for key, line in new.items()}
        several = len({*now.values()}) > 1
        if data.get("delivery_time_slot"):        # com a hora escolhida, isso já não decide nada; a que a casa pôs diz qual item a pede
            now = {key: when for key, when in now.items() if self.put and several and when == f"disponível {reading.terms(data)[2]}"}
        fresh = defaultdict(list)        # o que entrou sempre diz quando; o que já estava, só se o dia novo mudou a hora
        for key, when in now.items():
            if when and when != past.get(key):
                fresh["também " * (key not in old and when in past.values()) + when].append(new[key].name)
        if all(when.rpartition("disponível ")[2] in self.listed for when in fresh):        # os horários ditos já o contam
            fresh = {}
        once = all("disponível a partir" in when for when in fresh)        # a primeira já disse "disponível"
        lost = hourless and (self.asked.receive["time"] or not was and had.get("delivery_time_slot"))        # a hora pedida, ou a que havia: o resumo não basta
        said += [join_words([(when.replace("disponível ", "") if at and once else when)
                                + (f" ({join_words(names)})" if several else "") for at, (when, names) in enumerate(fresh.items())])]
        if hourless and (lost or not was):
            said.append(reading.HOURLESS)
        said = [*filter(None, said)]
        said = [f"{SAME}: nada mudou"] if said == [SAME] and not self.told else said        # ao lado de uma mudança, "nada mudou" a desmentiria
        for one in map(reading._joined, said):
            self.told.append((one, one.replace(f": {self.asked.shown}", "") if where else "", "" if where or lost else ORDER))
        self._warn(old)
