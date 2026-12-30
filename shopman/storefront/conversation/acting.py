"""A loja como o núcleo a muda: ``act``, tudo ou nada.

Quem muda e quem recusa são as portas do site. Aqui se decide a ordem, se guarda o recibo na mesma transação da mudança
e se escreve o que mudou, comparando a sacola de antes com a de depois. Travas: conversa, cliente, sacola. O mapa é
consultado antes delas; com o ponto gravado, a taxa sai sem rede, porque a loja tem o próprio ponto no cadastro.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping

from django.db import transaction
from django.utils import timezone

from shopman.shop import product_options
from shopman.shop.conversational.kernel.contracts import Answer, Block, Call, Party, Receipt
from shopman.shop.models import Conversation
from shopman.shop.policies.checkout_requirements import MISSING, pending
from shopman.shop.policies.order_payment import conversation_payment_methods, sole_payment_method
from shopman.shop.policies.preorder_date import DATE_UNREADABLE
from shopman.shop.projections import catalog_context
from shopman.shop.services import business_calendar as calendar
from shopman.shop.services import cart as carts
from shopman.shop.services import cep_lookup, geocoding, session_transfer, sessions
from shopman.shop.services.order_helpers import json_quantity
from shopman.shop.services.promotions import match_delivery_zone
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
OUTSIDE = "Esse endereço está fora da nossa área de entrega."
CLEARS = {"delivery_time_slot": ("delivery_time_slot", ""), "payment_method": ("payment", {})}


class Refused(Exception):
    def __init__(self, text: str, read: str = ""):
        self.block = Block(text, f"Recusado, nada mudou: {read or text}")


class ShopStore(reading.ShopReading):
    """``Store`` sobre a loja de verdade."""

    def act(self, who: Party, change: tuple[Call, ...] | Answer, *, slot: str) -> Receipt:
        talk = Conversation.objects.get(pk=who.conversation)
        if made := _made(talk, slot):
            return made
        page = reading.open_page(talk, who)
        try:
            asked = _Asked(change, page)
            with transaction.atomic():
                talk = Conversation.objects.select_for_update().get(pk=talk.pk)
                if made := _made(talk, slot):
                    return made
                if (talk.turn_fence, talk.state) != (who.rev, Conversation.State.ACTIVE):
                    raise Refused(*MOVED)
                receipt = _Change(reading.open_page(talk, who), asked).made()
                kept = (talk.flags or {}).get("receipts") or []
                talk.flags = {**(talk.flags or {}), "receipts": [
                    *kept, [slot, receipt.block.text, receipt.block.read, receipt.topic]][-KEPT:]}
                talk.save(update_fields=["flags", "session_key", "updated_at"])
                return receipt
        except (Refused, carts.CartUnavailableError, carts.CartDateRefused, carts.CartDayChangeRefused,
                product_options.OptionSelectionError, session_transfer.TransferRefused) as error:
            return Receipt("refused", _why(page, error).block)
        except Exception:
            logger.exception("conversation.act_failed slot=%s", slot)
            return Receipt("unknown", Block(*UNSURE))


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
    name = product.name if product else error.sku
    if isinstance(error, carts.CartDateMismatchError):
        item, cart = (reading._label(day) for day in (error.item_date, error.cart_date))
        return Refused(f"{name} é para {item}, e a sua sacola é para {cart}. {STAYS}")
    if error.available_qty > 0:
        return Refused(f"{name}: consigo até {reading.units(error.available_qty)}. {STAYS}")
    other = reading._instead(page, error.sku)
    return Refused(f"{name} {reading.UNAVAILABLE}. {STAYS}", f"{name} {reading.UNAVAILABLE}; " + (
        f"no lugar, a casa tem {other['name']}" if other else "a casa não tem outro parecido"))


def _next_days() -> str:
    return "Os próximos dias: " + ", ".join(f"{reading._label(day)}" for day in calendar.available_dates()) + "."


class _Asked:
    """O pedido por assunto, com o endereço já achado no mapa. Roda antes das travas: é o único que sai para a rede."""

    def __init__(self, change: tuple[Call, ...] | Answer, page):
        calls, pin = (change, None) if isinstance(change, tuple) else ((), self._pin(change, page))
        self.puts = [call for call in calls if call.offer.partition(":")[0] == "put"]
        self.notes = [call.args for call in calls if call.offer == "note"]
        self.avoids = [call.args for call in calls if call.offer == "allergy"]
        brings = any(call.offer == "bring" for call in calls)
        self.there = reading.site_cart(page) if brings else None
        if brings and self.there is None:        # fechou ou veio para cá entre a mesa e o pedido
            raise session_transfer.TransferRefused("no_cart")
        args = {call.offer: call.args for call in calls}
        self.receive = {**dict.fromkeys(("mode", "day", "time", "place", "pay"), ""), **args.get("receive", {})}
        self.base = (page.cart.data or {}).get("delivery_address_structured") or {} if page.cart else {}
        self.where, self.saved = None, None
        try:
            if self.receive["mode"] != "pickup":
                self.where = address.compose(current=None, pin=pin, text="", parts={}) if pin else self._place(page, args.get("address"))
            carried = carts.get_open_session(session_key=self.there.session_key, channel_ref=self.there.channel_ref) if self.there else None
            known = [self.base, *([(carried.data or {}).get("delivery_address_structured") or {}] if carried else [])]
            self.known = [(one, one if self.where or self.receive["mode"] == "pickup" else _pointed(one)) for one in known]
        except address.AddressNotLocated:
            raise Refused(*LOST) from None
        except (cep_lookup.CepNotFound, cep_lookup.CepLookupUnavailable) as error:
            raise Refused(str(error)) from error

    @staticmethod
    def _pin(answer: Answer, page) -> tuple[float, float]:
        reading._ask_where(page)
        point = answer.value if isinstance(answer.value, Mapping) else {}
        if page.ask is None or answer.ask != page.ask.id or not {"latitude", "longitude"} <= point.keys():
            raise Refused(*MOVED)
        return float(point["latitude"]), float(point["longitude"])

    def _place(self, page, said: Mapping | None) -> dict | None:
        """O endereço salvo, o escrito, ou o que já está com a parte que a pessoa disse agora."""
        base = self.base
        if self.receive["place"]:
            chosen = reading.places(page)[self.receive["place"]]
            base = address.from_saved(chosen)
            if said is None:
                self.saved = chosen.pk
                return base
        if said is None:
            return None
        text, parts = said["text"].strip(), {"street_number": said["number"], "complement": said["complement"]}
        if cep_lookup.cep_digits(text) and not any(char.isalpha() for char in text.casefold().replace("cep", "")):
            found = cep_lookup.lookup_cep(text)
            base = base if found.route in ("", base.get("route")) else {}        # outra rua: o número era da antiga
            parts |= {"street": found.route, "neighborhood": found.neighborhood, "city": found.city, "state": found.state_code,
                      "postal_code": found.postal_code}
            text = ""
        elif not text and not base:
            raise Refused(*NO_STREET)
        return address.compose(current=base, pin=None, text=text, parts=parts)


def _pointed(where: dict) -> dict:
    """O endereço com o ponto no mapa. A zona cobra sem ponto; fora dela, sem ponto a taxa seria chute."""
    if not where or where.get("latitude") is not None or match_delivery_zone(where.get("postal_code"), where.get("neighborhood")):
        return where
    point = geocoding.forward_geocode(where.get("formatted_address") or address.formatted(where))
    if point is None:
        raise address.AddressNotLocated
    return {**where, "latitude": point[0], "longitude": point[1], "coordinates_source": address.GEOCODED}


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
        asked, before = self.asked, reading.lines_of(self.page.cart)
        self._avoid(asked.avoids)
        if asked.puts or asked.notes or asked.where or asked.there or any(asked.receive.values()):
            self._own()
            now = self.data.get("delivery_address_structured") or {}
            if (found := next((pointed for raw, pointed in asked.known if raw == now), None)) is None:        # o ponto é de outra rua
                raise Refused(*MOVED)
            if found != now:
                self._set(delivery_address_structured=found)
            self._items()
            self._terms()
            for note in asked.notes:
                self._note(**note)
            self._settle()
            self._tell(before)
        read = " ".join(read or text for text, read, _topic in self.told) or "Já estava assim: nada mudou."
        topics = {topic for _text, _read, topic in self.told}
        return Receipt("applied", Block(" ".join(text for text, _read, _topic in self.told), read), topics.pop() if len(topics) == 1 else "")

    def _own(self) -> None:
        """A sacola desta conversa, aberta se preciso. Só quem provou o número a prende à conta e ao telefone: prender
        abandona a outra sacola do mesmo dono."""
        talk, customer = self.talk, self.page.customer
        if there := self.asked.there:
            offer = session_transfer.offer(there.channel_ref, there.session_key, talk.channel_ref, customer_ref=customer.ref, actor="concierge")
            receipt = session_transfer.accept(offer, actor="concierge", dest_context=session_transfer.TransferDestination(
                customer_ref=customer.ref, verified_customer=True, session_key=self.page.cart.session_key if self.page.cart else ""))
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
        puts, day = sorted(self.asked.puts, key=lambda call: call.args["qty"] > 0), self.asked.receive["day"]
        chosen, today = reading._date(day), reading._today()
        if day and chosen is None:
            raise carts.CartDateRefused(DATE_UNREADABLE)
        if not day and (kept := reading._date(self.data.get("delivery_date") or "")) and kept < today:
            self._set(delivery_date="", delivery_time_slot="")
            self.told.append(("O dia combinado já passou.", "", ""))
        for call in puts:
            if call.args["qty"] and chosen:
                self._move(chosen)
                chosen = None
            self._put(call)
        if chosen:
            self._move(chosen)

    def _move(self, day) -> None:
        self.page.cart = carts.change_cart_day(**self.door, chosen=day)
        self._set(delivery_date=day.isoformat())        # hoje também: no site quem o diz é o formulário, no envio

    def _put(self, call: Call) -> None:
        sku, qty = call.args.get("sku") or call.offer.partition(":")[2], call.args["qty"]
        mine = [product_options.selection_of(product_options.line_options(line))
                for line in reading.lines_of(self.page.cart).values() if line["sku"] == sku]
        if call.offer != "put":
            groups = product_options.parse(catalog_context.products_by_sku([sku])[sku])
            mine = [[{"group": group.ref, "ref": option.ref} for group in groups for option in group.options
                     if call.args.get(group.ref) == option.label or call.args.get(f"{group.ref}_{option.ref}") == "sim"]]
        elif len(mine) > 1 and qty:
            raise Refused(*WHICH)
        for options in mine or [[]]:
            self.page.cart, _key = carts.set_item_qty(**self.door, origin_channel="", sku=sku, qty=qty, options=options)

    def _terms(self) -> None:
        receive, where, new = self.asked.receive, self.asked.where, {}
        if receive["mode"] or where:
            carts.set_delivery_draft(**self.door, fulfillment_type=receive["mode"] or "delivery", delivery_address_structured=where)
        if where:
            new = {"delivery_address": where["formatted_address"], "saved_address_id": self.asked.saved}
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

    def _avoid(self, said: list[Mapping]) -> None:
        kept = reading.avoided(self.talk)
        for about, whose, words, has in ((one["about"], one["whose"], one["words"].strip(), one["has"] == "sim") for one in said):
            kept = [one for one in kept if (one["about"], one["whose"]) != (about, whose)]
            if has:        # as palavras só ficam se são mesmo dela: a cozinha as lê, e a IA não escreve para a cozinha
                told = words and self.talk.messages.filter(role="user", text__contains=words).exists()
                kept.append({"about": about, "whose": whose, "words": words if told else "", "at": timezone.now().isoformat()})
            what = f"a restrição: {about}" if reading.AVOIDS[about] else f"a alergia a {about}"
            self.told.append((f"Anotei {what}." if has else f"Tirei {what}.", "", ""))
        if said:
            self.talk.flags = {**(self.talk.flags or {}), "avoids": kept}
            self._warn(reading.lines_of(self.page.cart).values(), [one["about"] for one in said if one["has"] == "sim"])

    def _warn(self, lines, avoids, quiet: tuple[str, ...] = ()) -> None:
        for name, about, answer in (one for one in reading.suits(lines, avoids) if one[2] not in quiet):
            self.told.append((f"{name}: {reading.suited(about, answer)}." + (f" A{reading.CONTACT[1:]}." if answer == "free" else ""), "", ""))

    def _settle(self) -> None:
        """A régua do envio, uma vez, no fim. O que se pediu agora e não vale recusa tudo; o que já estava e deixou de
        valer se limpa, e o recibo diz; o que só falta não é recusa."""
        receive, methods = self.asked.receive, conversation_payment_methods(self.talk.channel_ref)
        now = {"fulfillment_type": receive["mode"] or self.asked.where, "delivery_time_slot": receive["time"], "payment_method": receive["pay"],
               "delivery_date": receive["day"] or any(call.args["qty"] for call in self.asked.puts)}
        for found in pending(self.data, self.page.cart.items, channel_ref=self.talk.channel_ref, payment_methods=methods, session_key=self.talk.session_key):
            if found.code == MISSING:
                continue
            if now.get(found.field):
                served = ", ".join(reading.open_windows(self.page)) if found.field == "delivery_time_slot" else ""
                raise Refused(found.message, f"{found.message} " + (f"Servem: {served}." if served else _next_days()))
            if found.field in CLEARS:
                self._set(**dict([CLEARS[found.field]]))
                self.told.append((found.message, "", ""))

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
            items.append((f"{line['name']}: agora {'é' if qty == 1 else 'são'} {count}." if was else f"Entrou: {count} {line['name']}.")
                         + (f" {when.rstrip('.')}." if when else ""))
            new += [line] if qty > was else []
        where, fee = self.asked.where, cart.delivery_fee_display and f"Taxa: {cart.delivery_fee_display}."
        if where:
            fee = OUTSIDE if cart.delivery_zone_error else fee or ""
            self.told.append((f"Entrega em: {where['formatted_address']}. {fee}".strip(), f"{reading.placed(where)}. {fee}".strip(), ""))
        if where or any(self.asked.receive.values()):
            items.append(f"Fica assim: {', '.join(filter(None, reading.terms(self.data)))}.")
        if items:
            items.append("A sacola ficou vazia." if cart.is_empty else f"Total: {cart.grand_total_display}.")
        self.told += [(text, "", ORDER) for text in items]
        if new:
            self._warn(new, [one["about"] for one in reading.avoided(self.talk)], quiet=("free",))
