"""A sacola e o registro do turno: cada ação chama o serviço que a Loja já usa e conta o que ele devolveu."""
from __future__ import annotations

import logging
import re
from contextlib import contextmanager, suppress
from dataclasses import replace
from datetime import date, timedelta

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from shopman.orderman.models import Order
from shopman.utils.formatting import format_clock

from shopman.shop.adapters import alert
from shopman.shop.config import ChannelConfig
from shopman.shop.conversational.turn import Block, Outcome
from shopman.shop.models import ConversationMessage as Message
from shopman.shop.policies.preorder_date import chosen_day
from shopman.shop.policies.waitlist_charge import charge_waits_for_the_queue
from shopman.shop.projections.order_tracking import build_tracking
from shopman.shop.services import business_calendar as calendar
from shopman.shop.services import cart as cart_service
from shopman.shop.services import cep_lookup as cep
from shopman.shop.services import payment as payment_service
from shopman.shop.services import promotions
from shopman.shop.services.fulfillment_window import window_start_time
from shopman.storefront.presentation import cart as page
from shopman.storefront.presentation.order_tracking import build_order_tracking
from shopman.storefront.presentation.status import payment_method_label

from . import address as places
from . import order_closing, tools
from .effect_authority import lock_turn_authority
from .effect_site import _NEW_ADDRESS, address_clauses, address_parts
from .service import TurnRevoked, _alert, copy_message
from .turn_screen import ALLERGY, MISSING, MODES, RESTRICTION, Screen, day_words, packs
from .turn_veil import _GONE, ADDRESS, MARK, for_team

logger = logging.getLogger(__name__)
CODE = "(código Pix para copiar)"
#: Como a casa pergunta antes de registrar.
MAY_REGISTER = "Posso registrar?"
NOT_YET, OUTSIDE = "O seu pedido ainda não foi registrado.", "Esse endereço está fora da área de entrega."
#: O pedido leva a reserva com ele: depois destas, o cardápio desta conversa é outro.
MOVES_STOCK = {"place_order", "cancel_order", "confirm_change"}
#: O motivo de ``TurnRevoked`` quando falta prova de quem fala; os outros param o turno.
UNPROVEN = "commercial_authority_missing"
#: O que se grava como ele escreveu: aqui, trecho que a loja não reconhece vira pergunta a ele.
EXACT = {"receive", "note", "change_order"}
#: O que um número ainda não provado pode pedir. O resto mexe em sacola, pedido ou cadastro (ADR-050).
OPEN_TO_ALL = {"look_day", "item_details", "allergy", "ask_team", "call_person"}
#: O que segue valendo com os pedidos desligados no Gestor: informar, e pagar o que já está registrado.
WHILE_OFF = OPEN_TO_ALL | {"pay_order", "send_link"}
OFF = "Não estamos recebendo pedidos por aqui agora."
WHOLE_ADDRESS = "Para eu não errar o endereço: qual é o da entrega? Pode escrever inteiro, com rua, número, bairro e complemento."
ASKED = "endereço perguntado"  # em ``Veil.known``: a casa já perguntou, e a resposta ainda não veio
OTHER = "endereço proposto"  # em ``Veil.known``, que é da loja: o lugar da pergunta "Gostaria de trocar?"; a oferta leva só esta palavra
SWITCH = "Gostaria de trocar a entrega para {}?"
WITH_A_PERSON = "Chamei uma pessoa da equipe, que continua com você por aqui."


#: O número da casa, no começo da resposta a quem pediu o número; o resto é o complemento, como ele escreveu.
_HOUSE = re.compile(r"\s*(?:[ée]\s+)?(?:o\s+)?(?:(?:n[uú]mero|n[º°o]?)\.?\s*)?(\d{1,6}[a-z]?(?![\w/-])|s/?n\b|sem n[uú]mero\b)[\s,;.-]*(.*)", re.I | re.S)
_UNIT = re.compile(r"\W*(?:ap(?:to?|artamento)?|bl(?:oco)?|sala|casa|torre|lote|quadra|fundos)\b")
_WAY = {"r", "rua", "av", "avenida", "n", "no", "numero", "cep", "bairro"}


def _said(text: str) -> set[str]:
    return set(re.findall(r"\w+", places._fold(text)))


def _found_in(text: str) -> dict:
    """O lugar que o mapa acha no que ele escreveu, só com rua e número, e os dois ditos por ele: o que o mapa adivinha não conta."""
    found, words = places._from_text(text), _said(text)
    return found if str(found.get("street_number") or "-").lower() in words and (_said(found.get("route") or "") - _WAY) & words else {}


def _after(text: str, place: dict) -> str:
    """O que vem depois do número da casa, menos o que o mapa já sabe (bairro, cidade, CEP) e a hora: é o complemento, como ele escreveu."""
    known, rest = _said(" ".join(map(str, place.values()))) | _WAY, re.split(rf"\b{re.escape(str(place.get('street_number') or '-'))}\b", text, maxsplit=1, flags=re.I)
    return ", ".join(piece for each in rest[1:] for piece in map(str.strip, each.split(",")) if _said(piece) - known and not order_closing._TIME_RE.fullmatch(places._fold(piece)))


class Refused(Exception):
    """A loja recusou; a mensagem é a dela."""


def minutes(said: str) -> int | None:
    """A hora dita, em minutos: 15:30, 15h30 ou 15h; ou a referência de um horário da loja."""
    found = re.match(r"\s*(\d{1,2})(?:\s*[:h]\s*(\d{2})?)?", str(window_start_time(said) or said or ""))
    return int(found[1]) * 60 + int(found[2] or 0) if found else None


class CartActions(Screen):
    asked = placed = False  # nesta mensagem: a casa perguntou o endereço; o endereço entrou
    def run(self, name: str, args: dict) -> Outcome:
        """Uma ação. Perder a vez no meio (mensagem nova, equipe assumiu) atravessa como ``TurnRevoked``, mesmo que um serviço a tenha
        engolido: nunca vira recusa ao cliente. O que já foi feito volta como feito."""
        outcome = self._attempt(name, args)
        self.limited += [] if outcome.ok or outcome.internal else [outcome.says]
        if not outcome.ok:
            tools._assert_authority(self.ctx, for_mutation=False)
        return outcome

    def _attempt(self, name: str, args: dict, again: bool = False) -> Outcome:
        if name in MOVES_STOCK:
            self._shelf = None  # o pedido leva a reserva com ele: o cardápio desta conversa mudou
        before = self._bag()
        try:
            self._allowed(name)
            outcome = getattr(self, f"_do_{name}")(**args)
            if not outcome.blocks and self._bag() not in ({}, before):
                outcome.blocks = self._cart_block()  # mexeu na sacola: o cliente vê como ficou
            return outcome
        except Refused as refusal:
            return Outcome(False, says=str(refusal))
        except TurnRevoked as revoked:
            if str(revoked) != UNPROVEN:
                raise  # a conversa mudou no meio (fala nova, equipe assumiu): quem decide é o ``run_turn``
            return Outcome(False, says="Isso não se faz por aqui; quem resolve é a equipe.")
        except Exception as failure:  # noqa: BLE001 - ação que cai vira fato, nunca silêncio
            logger.warning("ação %s falhou", name, exc_info=True)
            if name == "place_order" and not again:  # a mesma revisão devolve o mesmo pedido e o mesmo Pix
                return self._attempt(name, args, again=True)
            if name in MOVES_STOCK:  # pode ter registrado, cancelado ou mudado antes de cair: não se diz que não
                return self._stopped(f"{name} parou no meio: conferir no pedido se ficou feito")
            return Outcome(False, says="A ação não funcionou agora.", facts={"error": type(failure).__name__})

    def _allowed(self, name: str) -> None:
        """Antes de cada ação o canal ligado e a posse do turno; e, nas que mexem em algo desta pessoa, a prova de quem fala, com a recusa dita."""
        if self.off and name not in WHILE_OFF:
            raise Refused(OFF)
        try:
            tools._assert_authority(self.ctx, for_mutation=False if name in OPEN_TO_ALL else tools.CART_LEVEL)
        except TurnRevoked as revoked:
            if str(revoked) != UNPROVEN:
                raise
            raise Refused(OFF if self.proven else "O número desta conversa ainda não foi confirmado, e por isso sacola, pedido e cadastro não abrem por aqui. "
                          f"Dá para pedir pelo site: {tools.public_site_url()}") from None

    def due(self) -> dict | None:
        session = self._session()
        ready = session is not None and session.items and not self.off and not self._missing(session, dict(session.data or {}), tools._cart_payload(self.ctx, session))
        return {"do": "review"} if ready else None

    def still_open(self, name: str) -> str:
        return (MAY_REGISTER if name == "place_order" else NOT_YET if not name else "") if self._bag() else ""

    def _stopped(self, what: str) -> Outcome:
        """Caiu depois de talvez ter feito. A conferência só se promete com o aviso da equipe criado."""
        if _alert(self.ctx.conversation, "concierge_effect_unconfirmed", f"A Concierge parou no meio de uma ação ({what})."):
            return Outcome(False, says="Isto parou no meio, e a equipe vai conferir se ficou feito.", handoff=what, verbatim=WITH_A_PERSON)
        return Outcome(False, handoff=what, says=f"Isto parou no meio, e ainda não sei se ficou feito. Dá para conferir pelo site: {tools.public_site_url()}")

    @contextmanager
    def _ours(self, level=tools.CART_LEVEL):
        """Toda gravação passa por aqui: a posse do turno, reconferida com a conversa travada, na transação que grava."""
        with transaction.atomic():
            lock_turn_authority(self.ctx.conversation, channel_ref=self.ctx.channel_ref, level=level)
            yield

    def _cart(self):
        with self._ours():
            return tools._ensure_session(self.ctx)

    def _save(self, session, data: dict) -> None:
        with self._ours():
            tools._set_session_data(self.ctx, session.session_key, data)

    def _moved(self) -> list[str]:
        """O que mudou nesta fala sem que ela tratasse disso: quem conta é o recibo."""
        now, today = self._bag(), timezone.localdate()
        old, new = (day_words(bag.get("day") or today, today) for bag in (self._was, now))
        rows = [f"Mudou o dia de toda a sacola: era {old}, agora é {new}."] if self._was and now and old != new else []
        return rows + [f"Mudou {was[0]}: era {was[1]} por {was[2]}, agora " + (f"é {now[sku][1]} por {now[sku][2]}." if sku in now else "saiu da sacola.")
                       for sku, was in self._was.items() if sku not in self._cited | {"day"} and now.get(sku) != was]

    def _cart_block(self) -> tuple[Block, ...]:
        session = self._session()
        if session is None or not session.items:
            return (Block("cart", "Sua sacola está vazia."),)
        view, day = self._cart_view(session), cart_service.cart_date(session)
        rows = ["Na sua sacola" + (f", para {day_words(day, timezone.localdate())}:" if day else ":"),
                *(f"{qty} {name}: {total}" for _, name, qty, total, _ in view["lines"]), *view["order"],
                f"Total: {view['total']}", *self._where(session), *self._moved()]
        return (Block("cart", "\n".join(rows), read=self._rows_read(rows)),)

    @staticmethod
    def _open_day(day: str) -> date:
        chosen, refusal = chosen_day(day)
        if refusal:
            raise Refused(refusal)
        return chosen or timezone.localdate()

    def _day_first(self, day: str) -> None:
        """Põe a sacola no dia dito antes do item, para a loja medir a fornada desse dia."""
        chosen, session = self._open_day(day), self._cart()
        if str((session.data or {}).get("delivery_date") or "") == chosen.isoformat():
            return
        if session.items:
            try:
                with self._ours():
                    cart_service.change_cart_day(session_key=session.session_key, channel_ref=self.ctx.channel_ref, chosen=chosen)
            except (cart_service.CartDateRefused, cart_service.CartDayChangeRefused) as refused:
                items = "; ".join(f"{i['name']}: pediu {i['requested_qty']}, há {i['available_qty']}" for i in getattr(refused, "items", []))
                raise Refused(f"{refused} {items}".strip()) from None
        self._save(session, {"delivery_date": chosen.isoformat(), "delivery_time_slot": ""})

    def _do_set_item(self, item: str, quantity: int, day: str = "") -> Outcome:
        bag, chosen, name = self._bag(), tools._parse_date(day), self.items.get(item, {}).get("name", item)
        held = bag.get("day") or timezone.localdate()
        if quantity and chosen and set(bag) - {"day", item} and chosen != held:  # uma data por pedido, com a recusa da Loja
            raise Refused(page.present_cart_date_mismatch(name=name, cart_date=held, item_date=chosen)["detail"])
        if day and quantity:
            self._day_first(day)
        self._cited.add(item)
        result = tools.execute("set_item", {"sku": item, "qty": quantity}, self.ctx)
        if result.get("ok"):
            return Outcome(True, says=f"{name}: {quantity} na sacola{packs(name, quantity)}.", blocks=self._cart_block())
        facts, chosen = {"name": name, "asked": str(quantity)}, chosen or tools.cart_day(self.ctx)
        available = self._stock_on(item, chosen) if result.get("available_qty") is None or chosen else result.get("available_qty")
        if available is not None:
            facts[f"quantity@{chosen or timezone.localdate()}"] = str(available)
        if result.get("substitutes"):
            facts["similar"] = ", ".join(s["sku"] for s in result["substitutes"][:2])
        # Sem nada nesse dia, o rótulo da loja ("Lista de espera") fala de outro dia: aqui se diz o do dia pedido.
        why = "não está disponível nesse dia." if available == 0 else str(result.get("message") or "")
        return Outcome(False, facts=facts, says=why if name in why else f"{name}: {why}")

    def _which_address(self, session, kept: dict, **data) -> Outcome:
        """A resposta não coube no campo que a casa perguntou: nada dela se grava, o resumo espera, e a casa pergunta. Na segunda vez, uma pessoa."""
        at = {part: said for part, said in kept.items() if part != "complement"}
        if not at and (session.data or {}).get("delivery_address"):
            with self._ours():  # ele disse outra rua, e o mapa não a achou: o destino antigo não sobrevive
                cart_service.set_delivery_draft(session_key=session.session_key, channel_ref=self.ctx.channel_ref, fulfillment_type="pickup")
        self._save(session, data | ({"delivery_address_structured": at} if at else {"saved_address_id": None}))
        if self.veil.known.pop(ASKED, "") and not self.asked:
            return Outcome(False, says="A casa não entendeu o endereço duas vezes.", internal=True, verbatim=WITH_A_PERSON,
                           handoff="O cliente respondeu duas vezes o endereço da entrega, e a Concierge não entendeu. Combine o endereço com ele.")
        self.asked, self.veil.known[ASKED] = True, "sim"
        there = " ".join(str(at[part]) for part in ("route", "street_number") if at.get(part))
        text = WHOLE_ADDRESS if not at else places.question(at, from_pin=False) if places.missing_words(at) else (
            f"A entrega é em {there}? Se for, me diga só o complemento, como \"apto 12, bloco b\"; se for em outro lugar, me mande o endereço completo.")
        asks = Block("asks", text, asks=True, read="(a casa pergunta qual é o endereço da entrega)")
        return Outcome(False, says="A casa perguntou a ele qual é o endereço: não refaça.", internal=True, blocks=(asks,))

    def _saved_by_name(self, text: str, kept: dict) -> str:
        """"No trabalho": sem endereço na sacola, a etiqueta de UM endereço do cadastro, dita sem número, escolhe ele (``effect_site``)."""
        named = [saved.pk for saved in places.saved_addresses(self.ctx.conversation.customer_ref or "") if _said(places.saved_tag(saved)) and _said(places.saved_tag(saved)) <= _said(text)]
        return f"address:{named[0]}" if len(named) == 1 and not kept.get("formatted_address") and not re.search(r"\d", text) else ""

    def _other_place(self, place: dict, asks: str) -> str | Outcome:
        """Um lugar que ele não escreveu inteiro vai para a entrega só com o sim dele, ou quando ele repete: devolve o lugar, ou a pergunta."""
        city = " - ".join(filter(None, (place.get("city"), place.get("state_code"))))
        text = ", ".join(filter(None, (*(place.get(part) for part in ("route", "street_number", "complement", "neighborhood")), city, place.get("postal_code"))))
        if self.veil.known.get(OTHER) == text and not self.asked:
            return text
        self.asked, self.veil.known[OTHER] = True, text
        there = ", ".join(filter(None, (place.get(part) for part in ("route", "street_number", "complement"))))
        return Outcome(False, says="A casa perguntou a ele se a entrega é nesse endereço: não refaça.", internal=True, offer={"do": "receive", "mode": "delivery", "address": OTHER},
                       blocks=(Block("asks", asks.format(there), asks=True, read="(a casa pergunta se a entrega é no endereço que ele acabou de dizer)"),))

    def _edited(self, place: dict, number: str, complement: str) -> str | Outcome | None:
        """Número ou complemento novo num endereço do cadastro: é outro lugar, e a casa pergunta. ``None``: nada mudou."""
        if number and _said(number) != _said(place.get("street_number") or ""):
            return self._other_place({**place, "street_number": number, "complement": complement}, "A entrega seria em {}?")
        if complement and _said(complement) - _said(place.get("complement") or "") and places._fold(complement) not in places._NO_COMPLEMENT:
            return self._other_place({**place, "complement": complement}, "A entrega seria em {}?")
        return None

    def _just_read(self, words: str) -> bool:
        """A última resposta da casa trazia ``words``: ele leu, e a fala de agora responde a ela."""
        for message in Message.objects.filter(conversation=self.ctx.conversation).order_by("-pk")[:12]:
            if message.kind != Message.Kind.INBOUND:
                return places._fold(words) in places._fold(message.text)
        return False

    def _as_he_said(self, address: str, parts: dict, bag: dict) -> str | Outcome:
        """O endereço do cadastro que a IA escolheu só vale se ele o apontou e nada do que escreveu nesta fala diz outro lugar.

        ``""``: vale. Texto: o lugar que ele escreveu, e a entrega é lá. ``Outcome``: a casa pergunta. A IA não lê endereço, então a escolha dela não prova nada.
        """
        saved = next((each for each in places.saved_addresses(self.ctx.conversation.customer_ref or "") if f"address:{each.pk}" == address), None)
        if saved is None:
            return ""  # quem recusa é a loja
        place = {part: str(getattr(saved, part) or "") for part in ("route", "street_number", "complement", "neighborhood", "city", "state_code", "postal_code")}
        tag, line = _said(places.saved_tag(saved)), ", ".join(filter(None, (place["route"], place["street_number"], place["complement"])))
        clauses = [piece for piece, is_address in address_clauses(self.said[-1]) if is_address and not order_closing._TIME_RE.fullmatch(places._fold(piece))
                   and (_NEW_ADDRESS.search(places._fold(piece)) or for_team(piece) == " ".join(piece.split()))]  # telefone e documento não são lugar
        wrote = list(dict.fromkeys([*(said for mark, said in (self.veil.marks or [[]])[-1] if mark == ADDRESS and said), *clauses]))
        ours = _said(f"{saved.formatted_address} {' '.join(place.values())}") | tag | _WAY
        strange = [piece for piece in wrote if any(len(word) > 2 or word.isdigit() for word in _said(piece) - ours)]
        named, read = bool(tag) and tag <= _said(self.said[-1]), self._just_read(f"{place['route']}, {place['street_number']}")
        if any(_NEW_ADDRESS.search(places._fold(piece)) or re.search(r"[^\W\d]{3}.*\d", piece) and not _HOUSE.match(piece) and not _UNIT.match(places._fold(piece)) for piece in strange) and (read or not named):
            return ", ".join(wrote)
        number = next(filter(None, map(_HOUSE.match, [parts.get("number", ""), *strange])), None)
        if (edited := self._edited(place, number[1] if number else "", parts.get("complement", "") or (number[2] if number else ""))) is not None:
            return edited
        found = places._from_text(f"{', '.join(strange)}, {place['city']} - {place['state_code']}") if strange and not named else {}
        if (_said(found.get("route") or "") - ours) & _said(" ".join(strange)):
            return ", ".join(filter(None, (found["route"], found.get("neighborhood"), place["city"])))
        if str(bag.get("saved_address_id") or "") == str(saved.pk) or not strange and (named or read or wrote):
            return ""
        if strange and read:
            return ", ".join(wrote)  # a casa já perguntou deste, e ele disse outra coisa
        self.asked = True
        return Outcome(False, says="A casa perguntou a ele se é no endereço do cadastro: não refaça.", internal=True, offer={"do": "receive", "mode": "delivery", "address": address},
                       blocks=(Block("asks", f"A entrega seria em {line}?", asks=True, read=f"(a casa pergunta se a entrega é no endereço {address} do cadastro)"),))

    def _answer(self, text: str, parts: dict, kept: dict) -> dict | Outcome | bool | None:
        """Como o formulário da Loja: cada pergunta é um campo, e o que ele responde vai inteiro para ele, em ``parts``. Devolve o endereço novo, se é um; ``None``, se a casa precisa perguntar; ``False``, se ele disse outra rua, que o mapa não achou."""
        more = "" if parts.get("complement") == text else parts.get("complement", "")  # a mesma marca nos dois campos é uma resposta só
        parts.pop("complement", None)
        if number := _HOUSE.match(parts.get("number", "")):  # "numero 455": o campo guarda 455
            parts["number"], more = number[1], more or number[2]
        lacks = bool(kept) and not kept.get("street_number") and not parts.get("number")
        if not text and (_NEW_ADDRESS.search(places._fold(more)) or lacks and not self.placed):
            text, more = more, ""
        typed, there, said = _NEW_ADDRESS.search(places._fold(text)), {**kept, "street_number": parts.get("number") or kept.get("street_number") or ""}, {}
        if kept and not _said(text) - _said(places.formatted(kept if typed else {**kept, "complement": ""})) - _WAY:  # a rua já anotada não recomeça o endereço
            if text and lacks and not self.placed and more in ("", kept.get("complement")):
                return None
            text = ""
        elif lacks and not typed and (number := _HOUSE.match(text)):
            text, parts["number"], more = "", number[1], more or number[2]
        elif kept and not typed and not lacks:
            field = address_parts(text, kept)
            field = {"complement": text} if "address" in field and not places.missing_words(kept) else field  # corrigindo o que já estava completo
            if not {"address"} & set(field) and not (more and "complement" in field):
                text, more = "", more or field.pop("complement", "")
                parts |= {{"street_number": "number"}.get(name, name): value for name, value in field.items() if name != "street_number"}
        if text:
            there = places._from_text(text) if typed or not kept else _found_in(text)
            if not there.get("route"):
                return False if typed else None
            same = not places.missing_words(kept) and (there["route"], there.get("street_number")) == (kept.get("route"), kept.get("street_number"))
            if not same and not typed and kept and there["route"] != kept.get("route"):
                text = self._other_place(there, SWITCH)
                if isinstance(text, Outcome):
                    return text
            said = {} if same else {"address": text}
            self.placed = True
            more = more or _after(text, there)
        if more and places._fold(more) not in places._NO_COMPLEMENT and (found := _found_in(more)):
            if (found["route"], found["street_number"]) != (there.get("route"), there.get("street_number")):
                other = self._other_place(found, SWITCH)
                return {"address": other} if isinstance(other, str) else other
            more = _after(more, found)
        parts |= {"complement": more} if more else {}
        return said

    def _do_receive(self, mode: str = "", day: str = "", time: str = "", address: str = "", street: str = "", **parts: str) -> Outcome:
        """Os mesmos campos do formulário da Loja, que se somam ao que já está anotado."""
        if day:
            self._day_first(day)
        session = self._cart()
        data = dict(session.data or {})
        mode = mode or ("delivery" if address or street or parts else str(data.get("fulfillment_type") or ""))
        if not mode:
            # Só o dia: a loja o guarda e segue sem modo.
            return Outcome(True, says="Dia anotado. Falta saber se seria para entrega ou retirada.") if day and not time else Outcome(
                False, says="Falta saber se seria para entrega ou retirada.")
        same = mode == data.get("fulfillment_type")
        slot, late = str(data.get("delivery_time_slot") or "") if same else "", ""
        if time and session.items:  # a mesma leitura de hora da mudança de pedido
            on = tools._parse_date(str(data.get("delivery_date") or "")) or timezone.localdate()
            there = self._slots(on, mode)
            found = order_closing._match_slot(there, minutes(time)) if minutes(time) is not None else None
            slot = str(found["ref"]) if found else slot
            late = "" if found else (f"Às {format_clock(time.replace('h', ':')) or time} não há {MODES[mode].lower()} {day_words(on, timezone.localdate())}. "
                                     + (f"Os horários são: {'; '.join(s['label'][:1].lower() + s['label'][1:] for s in there)}." if there else "Não há mais horário nesse dia."))
            if not found and not (address or street or parts) and same:
                return Outcome(False, says=late)
        if not session.items:
            # A loja só combina entrega com item na sacola; aqui o que ele disse fica guardado para quando houver.
            self._save(session, {"fulfillment_type": mode})
            return Outcome(True, says=f"Anotado: {MODES[mode]}. A sacola ainda está vazia" + ("; a hora e o endereço, só depois do primeiro item." if time or address or street or parts else "."))
        when = str(data.get("delivery_date") or "")
        if not when:  # sem dia dito, a loja supõe hoje; aqui o modo fica e o dia segue faltando
            if mode == "delivery":
                with self._ours():
                    cart_service.set_delivery_draft(session_key=session.session_key, channel_ref=self.ctx.channel_ref, fulfillment_type="delivery")
            if not (slot or address or street or parts):
                self._save(session, {"fulfillment_type": mode, "delivery_time_slot": ""})
                return Outcome(not late, says=late or "Anotado. Falta o dia.", facts={"mode": MODES[mode]})
        said, kept = {}, dict(data.get("delivery_address_structured") or {}) if same else {}
        if mode == "delivery":
            address = self._saved_by_name(address or street, kept) or address  # a IA leu uma marca: quem escolhe é a loja
            if address.startswith("address:"):
                there = self._as_he_said(address, parts, data if same else {})
                if isinstance(there, Outcome):
                    self._save(session, {"fulfillment_type": mode, "delivery_time_slot": slot})
                    return there
                address, street, parts = ("", there, {}) if there else (address, street, {})
            if address.startswith("address:"):
                said = {"saved_address_pk": int(address.split(":")[1])}
            elif address == "location":
                said = {"use_shared_location": True}
            else:
                street = self.veil.known.get(OTHER, "") if address == OTHER else street or address
                code = re.sub(r"\D", "", parts.get("postal_code", ""))
                if code and not street and code != re.sub(r"\D", "", str(kept.get("postal_code") or "")):
                    try:  # outro CEP: a rua vem dele, como na Loja
                        found = cep.lookup_cep(code)
                        if not found.route and not kept:
                            return Outcome(False, says=f"Esse CEP vale para {found.city} inteira. Falta o endereço escrito: rua, número e bairro.")
                        if places._fold(found.route) not in ("", places._fold(kept.get("route") or "")):
                            street = f"{found.formatted_address}, {found.postal_code}"
                    except cep.CepNotFound:
                        return Outcome(False, says="Não achei esse CEP. Falta conferir os números ou escrever o endereço: rua, número e bairro.")
                    except cep.CepLookupUnavailable:
                        if not kept:  # a falha é nossa: nada de pedir que ele confira
                            return Outcome(False, says="A consulta de CEP não respondeu agora. Falta o endereço escrito: rua, número e bairro.")
                said = self._answer(street, parts, kept)
                if said == {} and parts.get("number") and not kept.get("route"):
                    said = None  # número sem rua não é endereço
                if not isinstance(said, dict):
                    return said or self._which_address(session, {} if said is False else kept, fulfillment_type=mode, delivery_time_slot=slot)
                if not said and data.get("saved_address_id") and same and address != OTHER and (edited := self._edited(kept, parts.get("number", ""), parts.get("complement", ""))):
                    if isinstance(edited, Outcome):
                        return edited
                    said = self._answer(edited, parts := {}, kept)  # ele repetiu em vez do sim
            for name in (ASKED, OTHER) if said or parts else ():
                self.veil.known.pop(name, None)  # ele respondeu, e a casa entendeu
            said |= {{"number": "street_number"}.get(name, name): value for name, value in parts.items()}
        with suppress(places.AddressNotLocated):  # o mapa responde antes da trava, e a gravação o lê do cache
            places.compose(current=kept, pin=None, text=said.get("address", ""), parts={**said, "address": ""}) if said else None
        with self._ours():
            result = tools.set_fulfillment(self.ctx, fulfillment_type=mode, delivery_date=when, slot_ref=slot, **said)
        nowhere = not result.get("ok") and set(result.get("errors") or {}) == {"delivery_address"}
        if nowhere or result.get("code") in {"saved_address_offer", "saved_addresses"}:
            self._save(session, {"fulfillment_type": mode, "delivery_time_slot": slot})
            return Outcome(not late, says=late or "Entrega anotada. " + ("Falta o endereço." if nowhere else "Falta dizer se é no endereço do cadastro ou em outro."))
        zone = promotions.match_delivery_zone(re.sub(r"\D", "", parts.get("postal_code", "")), parts.get("neighborhood", "")) if not result.get("ok") else None
        if not result.get("ok") and getattr(zone, "mode", "") != "exclude":
            return Outcome(False, says=str(result.get("message") or ""))
        if zone or result.get("delivery_out_of_zone"):
            return Outcome(False, says=OUTSIDE)
        asks = (Block("asks", result["address_question"], asks=True, read="(a casa mostra a rua que a localização deu e pergunta o que falta do endereço)"),) if said.get("use_shared_location") and result.get("address_question") else ()
        facts = {"mode": MODES[mode], "slot": result["fulfillment"]["slot_label"], "fee": result.get("delivery_fee") or ""}
        return Outcome(not late, facts={k: v for k, v in facts.items() if v},
                       says=late or f"Anotado: {', '.join(v for v in (facts['mode'], facts['slot'][:1].lower() + facts['slot'][1:]) if v)}."
                       + (f" No endereço falta: {', '.join(result['address_missing'])}." if result.get("address_missing") else ""),
                       blocks=(*(self._cart_block() if facts["fee"] else ()), *asks))

    def _payment(self, method: str) -> str:
        """O nome da forma de pagamento que ele escolheu, se a Loja a oferece agora; senão, a recusa com as que há."""
        offered = self.payments()
        if method not in offered:
            raise Refused("Essa forma de pagamento não está disponível por aqui." + (f" Dá para pagar com {' ou '.join(offered.values())}." if offered else ""))
        return offered[method]

    def _do_pay(self, method: str) -> Outcome:
        name = self._payment(method)
        self._save(self._cart(), {"payment": {"method": method}})
        return Outcome(True, says=f"Pagamento: {name}.")

    def _do_note(self, text: str = "", item: str = "") -> Outcome:
        session = self._cart()
        text = " ".join(text.split())[:200]
        line = tools._line_for_sku(session, item) if item else None
        if item and line is None:
            return Outcome(False, says="Esse item não está na sacola.")
        if line:
            with self._ours():
                cart_service.set_line_notes(session_key=session.session_key, channel_ref=self.ctx.channel_ref, line_id=line["line_id"], notes=text)
        else:
            self._save(session, {"order_notes": self._with_allergy(dict(session.data or {}), text)})
        return Outcome(True, says="Observação anotada." if text else "Observação tirada. A alergia ou restrição contada continua no pedido.")

    def unclear(self, name: str, args: dict) -> Outcome | None:
        """Sobrou marca que a loja não sabe a qual trecho se refere: quem diz é ele, e a IA não tenta adivinhar. Nas palavras para a equipe, não atrapalha."""
        if name not in EXACT:
            return None
        codes = {said for marks in self.veil.marks for _, said in marks if re.fullmatch(r"\d{5}-?\d{3}", said or "")}
        if MARK.fullmatch(args.get("postal_code") or "") and len(codes) == 1:  # a redação dá ao CEP a marca de telefone: o CEP se conhece pela forma
            args = {**args, "postal_code": codes.pop()}
        if MARK.sub("", args.get("complement") or "").strip(" ,;") and ADDRESS not in dict((self.veil.marks or [[]])[-1]):  # a marca de antes, com a parte nova, é o complemento já anotado
            noted = str(((self._session().data or {}).get("delivery_address_structured") or {}).get("complement") or "") if self._session() else ""
            args = {**args, "complement": MARK.sub(lambda m: noted, args["complement"]).strip(" ,;")}
        lost = [mark for value in args.values() if isinstance(value, str) for mark in re.findall(r"\[[^\[\]]*\]", value)]
        return self._attempt("unclear", {"action": name, "lost": lost}) if lost else self.run(name, args)

    def _do_unclear(self, action: str, lost: list[str]) -> Outcome:
        said = {mark for marks in self.veil.marks for mark, _ in marks}
        if not (lost := [mark for mark in lost if mark in said - set(_GONE)]):
            return Outcome(False, says="Este trecho a loja não anota nem reconhece: refaça sem ele. Alergia ou restrição é `allergy`.", internal=True)
        if action != "receive" and ADDRESS not in lost:
            what = kind[1] if (kind := re.fullmatch(r"\[(nome|telefone|e-mail|documento|pedido|link) omitido\]", lost[0])) else "dado"
            return Outcome(False, says="A casa perguntou a ele qual é: não refaça.", internal=True, blocks=(Block("which", f"Fiquei em dúvida sobre qual {what} usar. Pode escrever de novo só esse?", asks=True),))
        session = self._cart()
        delivery = (session.data or {}).get("fulfillment_type") == "delivery"  # sem saber qual vale, não fica nenhum: o resumo só volta a pedir o sim com o que ele escrever
        return self._which_address(session, {}, **({"fulfillment_type": "delivery"} if delivery else {}))

    def _restrict(self, said: str) -> None:
        """A restrição que ele contou fica com a conversa (``Veil.known``), mesmo dita em resposta a outra pergunta."""
        if said not in (kept for ref, kept in self.veil.known.items() if ref.startswith(RESTRICTION)):
            self.veil.known[f"{RESTRICTION} {len(self.veil.known) + 1}"] = said

    def _with_allergy(self, data: dict, text: str | None = None) -> str:
        """A observação com todas as restrições que o cliente contou na conversa, em cada pedido dela; ``text`` troca o que ele pediu.

        A frase é montada do que a conversa guarda, que só cresce. A que já está na sacola nunca se relê: sai quando é, letra por letra, uma destas;
        se a conversa não a sabe mais, fica como está."""
        facts = list(dict.fromkeys(each for ref, v in self.veil.known.items() if ref.startswith(RESTRICTION) for each in re.sub(r'[."]', "", v).split("; ")))
        told = [f'{ALLERGY}"{"; ".join(facts[:n])}".' for n in range(len(facts), 0, -1)]
        noted = str(data.get("order_notes") or "")
        noted = noted.removeprefix(next(filter(noted.startswith, told), "")).strip()
        rest = noted if text is None else f"{noted if noted.startswith(ALLERGY) else ''} {text}".strip()
        return " ".join(filter(None, (*told[:1], rest)))

    def _do_review(self, again: bool = True) -> Outcome:
        session = self._session()
        if session is None or not session.items:
            line = next((o["line"] for o in self.orders()), "")  # o "sim" repetido: o que há é o pedido que já nasceu
            return Outcome(False, says=line or "A sacola está vazia.", blocks=(Block("state", line),) if line else ())
        data = dict(session.data or {})
        notes = self._with_allergy(data)  # a restrição dita antes vale para este pedido também
        if notes != str(data.get("order_notes") or ""):
            self._save(session, {"order_notes": notes})
        missing = self._missing(session, data, tools._cart_payload(self.ctx, session))
        if missing:
            return Outcome(False, says=f"Ainda falta: {', '.join(missing)}.")
        result = tools.review_order(self.ctx)
        if not result.get("ready"):
            words = [MISSING.get(m, m) for m in result.get("missing") or []]
            return Outcome(False, says=f"Ainda falta: {', '.join(words)}. {result.get('date_error') or result.get('message') or ''}".strip())
        session = self._session()
        notes = {str(i.get("sku")): str((i.get("meta") or {}).get("notes") or "") for i in session.items}
        ful, today = result["fulfillment"], timezone.localdate()
        view = self._cart_view(session)
        rows = [f"{qty} {name}: {total}" + (f" ({notes[sku]})" if notes.get(sku) else "") for sku, name, qty, total, _ in view["lines"]]
        rows += [*view["order"], f"Total: {result['total']}"]
        when = day_words(tools._parse_date(ful["date"]), today)
        rows.append(f"{'Retirada' if ful['type'] == 'pickup' else 'Entrega'}: {when}, {ful['slot_label'][:1].lower()}{ful['slot_label'][1:]}")
        rows += [*self._where(session), f"Pagamento: {payment_method_label(result['payment_method'])}"]
        if result["order_notes"]:
            rows.append(f"Observação: {result['order_notes']}")
        rows, told = ["Seu pedido:", *rows, "", MAY_REGISTER], (*notes.values(), result["order_notes"])
        # Linhas, total e prova são de uma leitura só: a revisão da sacola sobe a cada mudança, e no fim ainda tem de ser a de ``review_order``.
        last = self._session()
        if again and last is not None and tools._quote_token(last) != result["quote_token"]:
            return self._do_review(again=False)  # a própria leitura mudou a sacola (a taxa de entrega de agora): lê-se outra vez, já com ela
        if last is None or tools._quote_token(last) != result["quote_token"]:
            return Outcome(False, says="A sacola mudou enquanto o resumo era montado, e nada foi registrado. Falta conferir o resumo de novo.")
        return Outcome(True, says="Resumo mostrado.", offer={"do": "place_order", "proof": result["quote_token"]},
                       blocks=(Block("review", "\n".join(rows), asks=True, read=self._rows_read(rows, told)),))

    def _review_again(self) -> Outcome:
        """O que ele viu não é mais o que há: em vez de registrar, o resumo de agora, com a prova dele."""
        now = self._do_review()
        return replace(now, ok=False, says="A sacola mudou, e nada foi registrado ainda. Falta conferir o resumo de novo.") if now.offer else now

    def _do_place_order(self, proof: str = "") -> Outcome:
        """O registro do resumo mostrado, e só dele. ``proof`` é a prova que esse resumo levou na proposta (a IA não a lê); a última da conversa não serve,
        porque pode ser de um resumo que não saiu, ou de um pedido já registrado de outra sacola."""
        quote, session = self.ctx.conversation.quote or {}, self._session()
        if not proof or proof != quote.get("token") or session is not None and session.session_key != quote.get("session_key"):
            return self._review_again()
        method, pk = str(quote.get("payment_method") or ""), getattr(self.ctx.conversation, "_inbound_max_id", None)
        with tools.engine_confirmed(tools.EngineConfirmation(pk=pk, grant_id=proof, quote_token=proof)):
            result = tools.place_order(self.ctx, proof, method)
        if result.get("error") in {"quote_stale", "revision_conflict"}:
            return self._review_again()
        if not result.get("ok"):
            return Outcome(False, says=str(result.get("message") or "Não consegui registrar."))
        self.sent, self._was, copy = not result["payment"]["pending_setup"], {}, tuple(Block("payment_code", code, alone=True, read=CODE) for code in self.ctx.extra_replies[:1])
        paying = "O código Pix vai na próxima mensagem." if copy else (
            f"Para pagar: {result['payment']['checkout_url']}" if result["payment"]["checkout_url"] else "")
        until, pays, offer = self._until(result["order_ref"]), "e como pagar e acompanhar", None
        if result["payment"]["pending_setup"]:  # sem código nem link, não há prazo de pagamento a dizer
            (paying, offer), until = self._no_charge(result["order_ref"], method), ""
            pays = "e que a cobrança falhou; perguntei se ele paga por Pix" if offer else "e que o pagamento ainda não ficou pronto, e como acompanhar"
        text = "\n".join(part for part in (f"Pedido {result['order_ref']} registrado. Total: {result['total']}.", paying, until,
                                           f"Acompanhe por aqui: {result['tracking_url']}", "\nGostaria de pagar por Pix?" if offer else "") if part)
        return Outcome(True, says="Pedido registrado.", facts={"order": result["order_ref"], "total": result["total"]}, offer=offer,
                       blocks=(Block("order", text, asks=bool(offer), read=f"Pedido {result['order_ref']} registrado. Total: {result['total']}. ({pays})"), *copy))

    @staticmethod
    def _no_charge(order_ref: str, method: str) -> tuple[str, dict | None]:
        """O pedido nasceu sem código nem link: o que dizer, e o que propor. Se a cobrança é para depois (a fila da fornada, o aceite da loja),
        vale a frase da página dele; senão ela falhou: o cliente sabe agora, a equipe tem o aviso, e do cartão se sai por Pix."""
        order = Order.objects.get(ref=order_ref)
        later = charge_waits_for_the_queue(order) or ChannelConfig.for_channel(order.channel_ref).payment.timing != "at_commit"
        if later and not (order.data.get("payment") or {}).get("error"):
            return build_order_tracking(order).promise.message, None
        if not alert.recent_exists("payment_failed", timezone.now() - timedelta(minutes=15), order_ref=order.ref):
            alert.create("payment_failed", "error", f"O pedido {order.ref} foi registrado na conversa sem cobrança ({payment_method_label(method)}). "
                         "O cliente já foi avisado: gere a cobrança de novo ou combine o pagamento com ele.", order_ref=order.ref)
        if not payment_service.pix_switch_blocker(order):
            return f"{'O cartão' if method == 'card' else 'Essa forma de pagamento'} não está disponível agora, e nada foi cobrado.", {"do": "pay_order", "order": order.ref, "method": "pix"}
        return ("O pagamento ainda não ficou pronto, e nada foi cobrado. A equipe já recebeu o aviso. "
                "Para eu tentar de novo, é só pedir por aqui."), None

    @staticmethod
    def _until(order: str) -> str:
        """O prazo para pagar, o da página do pedido e com a frase dela; vazio quando não há."""
        promise = build_tracking(Order.objects.get(ref=order)).promise
        until = calendar.format_deadline(parse_datetime(promise.deadline_at)) if promise.deadline_kind == "payment" and promise.deadline_at else ""
        return copy_message("TRACKING_PROMISE_CARD_DEADLINE_FOOTNOTE").replace("{deadline}", until) if until else ""
