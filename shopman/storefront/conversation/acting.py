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

from shopman.shop import product_options
from shopman.shop.conversational.kernel.contracts import Answer, Block, Call, Party, Receipt
from shopman.shop.models import Conversation
from shopman.shop.modifiers import DeliveryFeeModifier
from shopman.shop.policies import checkout_requirements as requirements
from shopman.shop.policies.order_payment import conversation_payment_methods, sole_payment_method
from shopman.shop.policies.preorder_date import DATE_UNREADABLE
from shopman.shop.projections import catalog_context
from shopman.shop.services import business_calendar as calendar
from shopman.shop.services import cart as carts
from shopman.shop.services import cep_lookup, geocoding, session_transfer, sessions
from shopman.shop.services.account import AccountUnavailable, lock_active_customer
from shopman.shop.services.order_helpers import json_quantity
from shopman.storefront.concierge import address
from shopman.storefront.conversation import reading
from shopman.storefront.presentation.cart import build_cart, transfer_difference_lines

logger = logging.getLogger(__name__)

KEPT = 20               # os recibos guardados; a casca consome os do lote, e o do sim (etapa 5) dura mais
ORDER = "order"         # o assunto que o resumo do pedido já conta
STAYS = "Deixei a sua sacola como estava."
MOVED = ("A conversa andou enquanto eu preparava isso. Vou olhar de novo com o que chegou.", "a conversa mudou depois da leitura")
UNSURE = ("Não consegui confirmar se isso foi feito. Vou conferir antes de seguir.", "Sem confirmação: não se sabe se foi aplicado.")
LOST = ("Não consegui localizar esse endereço para calcular a entrega. Confira a rua, o número e o bairro, ou envie sua "
        "localização pelo WhatsApp.", "o mapa não achou o endereço")
NO_STREET = ("Para a entrega, preciso também da rua. Pode escrever o endereço ou enviar sua localização pelo WhatsApp.", "falta a rua")
NOT_IN_CART = ("Esse item não está na sua sacola.", "o item não está na sacola")
WHICH = ("Esse item está na sua sacola com escolhas diferentes. Deixei como estava.", "há mais de uma linha deste item, cada uma com a sua escolha")
ELSEWHERE = ("A sacola do site mudou enquanto eu preparava isso. Vou olhar de novo.", "a sacola do site mudou ou fechou depois da leitura")
OUTSIDE = "Esse endereço está fora da nossa área de entrega."
CLASH = ("Entendi duas respostas para a mesma coisa. Deixei a sua sacola como estava.",
         "o pedido traz dois valores para o mesmo campo, ou retirada com endereço de entrega")


class Refused(Exception):
    def __init__(self, text: str, read: str = ""):
        self.text, self.read = text, read or text


REFUSALS = (Refused, carts.CartUnavailableError, carts.CartDateRefused, carts.CartDayChangeRefused, product_options.OptionSelectionError,
            session_transfer.TransferRefused)


class ShopStore(reading.ShopReading):
    """``Store`` sobre a loja de verdade."""

    def act(self, who: Party, change: tuple[Call, ...] | Answer, *, slot: str) -> Receipt:
        before, asked, refused = reading.open_page(Conversation.objects.get(pk=who.conversation), who), _Asked(change), None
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
                return _refusal(_why(before, error), noted)
        return self._settled(who, slot, do, before=before, owner=before.customer)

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
    told = [text for text, _read, _topic in noted]
    return Receipt("refused", Block(" ".join([*told, why.text]), " ".join([*told, f"Recusado, a sacola não mudou: {why.read}"])))


def _made(talk: Conversation, slot: str) -> Receipt | None:
    return next((Receipt("applied", Block(text, read), topic) for made, text, read, topic in (talk.flags or {}).get("receipts") or []
                 if made == slot), None)


def _why(page, error: Exception) -> Refused:
    """A recusa da loja, com o que dá para fazer. Item que não há é sempre "não está disponível agora", sem motivo."""
    if isinstance(error, Refused):
        return error
    if isinstance(error, carts.CartDayChangeRefused):
        return Refused(f"{error.title}. {error.detail}", f"{error.title}; " + ", ".join(
            f"de {item['name']} dá até {reading.units(item['available_qty'])}" for item in error.items))
    if isinstance(error, carts.CartDateRefused):
        return Refused(error.message, f"{error.message} {_next_days()}")
    if not isinstance(error, carts.CartUnavailableError):
        return Refused(error.message)
    product = catalog_context.products_by_sku([error.sku], only_published=False).get(error.sku)
    name = product.name if product else "Esse item"
    if isinstance(error, carts.CartDateMismatchError):
        item, cart = (reading._label(day) for day in (error.item_date, error.cart_date))
        return Refused(f"{name} é para {item}, e a sua sacola é para {cart}. {STAYS}")
    if error.available_qty > 0:
        return Refused(f"{name}: consigo até {reading.units(error.available_qty)}. {STAYS}")
    other = reading._instead(page, error.sku)
    return Refused(f"{name} {reading.UNAVAILABLE}. {STAYS}", f"{name} {reading.UNAVAILABLE}; " + (
        f"no lugar, a casa tem {other['name']}" if other else "a casa não tem outro parecido"))


def _next_days() -> str:
    return "Os próximos dias: " + ", ".join(reading._label(day) for day in calendar.available_dates()) + "."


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
        self.puts = [call for call in calls if call.offer.partition(":")[0] == "put"]
        self.of = {kind: [call.args for call in calls if call.offer == kind] for kind in ("receive", "address", "note", "allergy", "bring")}
        self.where, self.there, self.saved, self.shown, self.partly = None, None, None, "", False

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
            raise Refused(*LOST) from None
        except (cep_lookup.CepNotFound, cep_lookup.CepLookupUnavailable) as error:
            raise Refused(str(error)) from error
        for one in () if self.receive["mode"] == "pickup" else [self.where] if self.where else self.known:
            DeliveryFeeModifier.base_fee(one)        # o mapa guarda a resposta, e a taxa sai dela com a sacola trancada

    def _pin(self, page) -> tuple[float, float]:
        reading._ask_where(page)
        point = self.answer.value if isinstance(self.answer.value, Mapping) else {}
        if page.ask is None or self.answer.ask != page.ask.id or not {"latitude", "longitude"} <= point.keys():
            raise Refused(*MOVED)
        return float(point["latitude"]), float(point["longitude"])

    def _place(self, page, said: Mapping, base: dict) -> dict:
        """O endereço salvo, o escrito, ou o que já está com a parte que a pessoa disse agora. ``shown`` é o que o recibo
        repete: só o que ela disse, porque a rua do cadastro não se guarda fora dele."""
        parts = {"street_number": said.get("number", ""), "complement": said.get("complement", "")}
        told = [f"número {parts['street_number']}" if parts["street_number"] else "", parts["complement"]]
        text, place = said.get("text", "").strip(), self.receive["place"]
        if place:
            chosen = reading.places(page)[place]
            base = address.from_saved(chosen, need_point=False)
            if not said:
                self.saved, self.shown = chosen.pk, place
                return base
        if cep_lookup.cep_digits(text) and not any(char.isalpha() for char in text.casefold().replace("cep", "")):
            found, told = cep_lookup.lookup_cep(text), [f"CEP {text}", *told]
            base = base if found.route in ("", base.get("route")) else {}        # outra rua: o número era da antiga
            parts |= {"street": found.route, "neighborhood": found.neighborhood, "city": found.city, "state": found.state_code,
                      "postal_code": found.postal_code}
            text = ""
        elif not text and not base:
            raise Refused(*NO_STREET)
        where = address.compose(current=base, pin=None, text=text, parts=parts, need_point=False)
        self.shown = where["formatted_address"] if text or not base else ", ".join(filter(None, [place, *told]))
        self.partly = bool(base) and not text
        return where


class _Change:
    """A mudança, com a conversa trancada. Cada porta tranca a sacola; o recibo é a diferença entre antes e depois."""

    def __init__(self, page, asked: _Asked):
        self.page, self.talk, self.asked = page, page.talk, asked
        self.told: list[tuple[str, str, str]] = []        # (o que o cliente lê, o que a IA lê ou "", o assunto)

    @property
    def door(self) -> dict:
        return {"session_key": self.talk.session_key, "channel_ref": self.talk.channel_ref}

    @property
    def data(self) -> dict:
        return self.page.cart.data or {}

    def _set(self, **values) -> None:
        """As chaves do rascunho, pela mesma operação do envio do site."""
        self.page.cart = sessions.modify_session(**self.door, ops=[
            {"op": "set_data", "path": key, "value": value} for key, value in values.items()])

    def made(self) -> Receipt:
        self._make()
        read = " ".join(read or text for text, read, _topic in self.told) or "Já estava assim: nada mudou."
        topics = {topic for _text, _read, topic in self.told}
        return Receipt("applied", Block(" ".join(text for text, _read, _topic in self.told), read), topics.pop() if len(topics) == 1 else "")

    def _make(self) -> None:
        asked, before = self.asked, reading.lines_of(self.page.cart)
        if not (asked.puts or asked.of["note"] or asked.there or any(asked.receive.values())):
            return
        self._own()
        if not asked.where and asked.receive["mode"] != "pickup" and (self.data.get("delivery_address_structured") or {}) not in asked.known:
            raise Refused(*MOVED)        # está em endereço com que não se contava: a conversa andou
        if asked.receive["mode"]:        # antes dos itens: a entrega que sai não se calcula de novo
            carts.set_delivery_draft(**self.door, fulfillment_type=asked.receive["mode"], delivery_address_structured=asked.where, settle=False)
        if asked.where:
            self._set(delivery_address=asked.where["formatted_address"], saved_address_id=asked.saved)
        self._items()
        self._terms()
        for note in asked.of["note"]:
            self._note(**note)
        self._settle()
        self._tell(before)

    def _own(self) -> None:
        """A sacola desta conversa, aberta se preciso. Só quem provou o número a prende à conta e ao telefone: prender
        abandona a outra sacola do mesmo dono."""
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
        """Tirar, trocar o dia, pôr: nesta ordem "amanhã, sem o bolo" e "troca A por B" cabem num pedido só."""
        day = self.asked.receive["day"]
        if day and reading._date(day) is None:
            raise carts.CartDateRefused(DATE_UNREADABLE)
        if not day and (lapsed := requirements.lapsed_day(self.data)):
            self._set(**lapsed)
            self.told.append(("O dia combinado já passou.", "", ""))
        for call in (call for call in self.asked.puts if not call.args["qty"]):
            self._put(call)
        if day:
            self.page.cart = carts.change_cart_day(**self.door, chosen=reading._date(day), settle=False)
            self._set(delivery_date=day)        # hoje também: no site quem o diz é o formulário, no envio
        for call in (call for call in self.asked.puts if call.args["qty"]):
            self._put(call)

    def _put(self, call: Call) -> None:
        sku, qty = call.args.get("sku") or call.offer.partition(":")[2], call.args["qty"]
        mine = [product_options.selection_of(product_options.line_options(line))
                for line in reading.lines_of(self.page.cart).values() if line["sku"] == sku]
        if call.offer != "put":
            groups = product_options.parse(catalog_context.products_by_sku([sku])[sku])
            mine = [[{"group": group.ref, "ref": ref} for group in groups
                     for value, ref in reading.choices((option.ref, option.label) for option in group.options).items()
                     if call.args.get(group.ref) == value or call.args.get(f"{group.ref}_{ref}") == "sim"]]
        elif len(mine) > 1 and qty:
            raise Refused(*WHICH)
        for options in mine or [[]]:
            self.page.cart, _key = carts.set_item_qty(**self.door, origin_channel="", sku=sku, qty=qty, options=options)

    def _terms(self) -> None:
        receive, new = self.asked.receive, {}
        if receive["time"]:
            new["delivery_time_slot"] = reading.windows()[receive["time"]]
        chosen = (self.data.get("payment") or {}).get("method") or ""
        method = receive["pay"] or chosen or sole_payment_method(conversation_payment_methods(self.talk.channel_ref))
        self._set(**new, **({"payment": {"method": method}} if method != chosen else {}))

    def _note(self, about: str, text: str) -> None:
        if about == "pedido":
            self._set(order_notes=text)
        elif about == "entrega":
            if not (where := self.data.get("delivery_address_structured")):
                raise Refused(*reading.WHERE)
            self._set(delivery_address_structured={**where, "delivery_instructions": text})
        elif line := reading.lines_of(self.page.cart).get(about):
            self.page.cart = carts.set_line_notes(**self.door, line_id=line["line_id"], notes=text)
            about = line["name"]
        else:
            raise Refused(*(WHICH if any(line["sku"] == about for line in reading.lines_of(self.page.cart).values()) else NOT_IN_CART))
        self.told.append((f"Anotado ({about}): {text}." if text else f"Tirei a observação ({about}).", "", ""))

    def avoid(self) -> None:
        said, kept = self.asked.of["allergy"], reading.avoided(self.talk)
        for about, whose, words, has in ((one["about"], one["whose"].strip(), one["words"].strip(), one["has"] == "sim") for one in said):
            rest = [one for one in kept if (one["about"], one["whose"]) != (about, whose)]
            what = (f"a restrição: {about}" if reading.AVOIDS[about] else f"a alergia a {about}") + (f" ({whose})" if whose else "")
            self.told.append((f"Anotei {what}." if has else f"Tirei {what}." if rest != kept else f"Não encontrei esse aviso: {what}.", "", ""))
            if has:        # as palavras só ficam se são mesmo dela, e de agora: a cozinha as lê, e a IA não escreve para a cozinha
                hers = words and self.talk.messages.filter(
                    role="user", text__contains=words, created_at__gte=reading.heard_since(self.talk)).exists()
                rest.append({"about": about, "whose": whose, "words": words if hers else "", "at": timezone.now().isoformat()})
            kept = rest
        if said:
            self.talk.flags = {**(self.talk.flags or {}), "avoids": kept}
            self._warn(reading.lines_of(self.page.cart).values(), [one["about"] for one in said if one["has"] == "sim"])

    def _warn(self, lines, avoids, quiet: tuple[str, ...] = ()) -> None:
        for name, about, answer in (one for one in reading.suits(lines, avoids) if one[2] not in quiet):
            self.told.append((f"{name}: {reading.suited(about, answer)}." + (f" A{reading.CONTACT[1:]}." if answer == "free" else ""), "", ""))

    def _settle(self) -> None:
        """A régua do envio, uma vez, no fim. Quem decide o que recusa e o que se limpa é a loja."""
        receive, channel = self.asked.receive, self.talk.channel_ref
        now = {"fulfillment_type": receive["mode"], "delivery_time_slot": receive["time"], "payment_method": receive["pay"],
               "delivery_date": receive["day"] or any(call.args["qty"] for call in self.asked.puts)}
        refusal, drops, told = requirements.settle(
            self.data, self.page.cart.items, asked={field for field, said in now.items() if said}, channel_ref=channel,
            payment_methods=conversation_payment_methods(channel), session_key=self.talk.session_key)
        if refusal:
            served = {"delivery_date": _next_days, "delivery_time_slot": lambda: f"Servem: {', '.join(reading.open_windows(self.page))}."}
            raise Refused(refusal.message, f"{refusal.message} {served.get(refusal.field, str)()}".strip())
        self._set(**drops)
        self.told += [(text, "", "") for text in told]

    def _tell(self, before: Mapping[str, dict]) -> None:
        """O que mudou na sacola, e como ela fica: o total é o da tela do site."""
        cart = build_cart(channel_ref=self.talk.channel_ref, session=self.page.cart)
        old, shown, new = {line["line_id"]: line for line in before.values()}, {line.line_id: line for line in cart.items}, []
        now = {line["line_id"]: line for line in reading.lines_of(self.page.cart).values()}
        items = [f"Saiu: {line['name']}." for key, line in old.items() if key not in now]
        for key, line in now.items():
            was, qty = (old[key]["qty"] if key in old else 0), line["qty"]
            if was == qty:
                continue
            count, when = json_quantity(qty), shown[key].promise.text if shown[key].promise else shown[key].planned_for_notice
            items.append((f"{line['name']}: agora {'é' if qty == 1 else 'são'} {reading.units(count)}." if was else f"Entrou: {count} {line['name']}.")
                         + (f" {when.rstrip('.')}." if when else ""))
            new += [line] if qty > was else []
        where, fee = self.asked.where, cart.delivery_fee_display and f"Taxa: {cart.delivery_fee_display}."
        if where:
            fee = OUTSIDE if cart.delivery_zone_error else fee or ""
            said = f"{'No endereço da entrega' if self.asked.partly else 'Entrega em'}: {self.asked.shown}."
            self.told.append((f"{said} {fee}".strip(), f"{reading.placed(where)}. {fee}".strip(), ""))
        if any(self.asked.receive.values()):
            items.append(f"Fica assim: {', '.join(filter(None, reading.terms(self.data)))}.")
        if items:
            items.append("A sacola ficou vazia." if cart.is_empty else f"Total: {cart.grand_total_display}.")
        self.told += [(text, "", ORDER) for text in items]
        if new:
            self._warn(new, [one["about"] for one in reading.avoided(self.talk)], quiet=("free",))
