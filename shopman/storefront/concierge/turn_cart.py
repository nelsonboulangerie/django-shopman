"""A sacola e o registro do turno: cada ação chama o serviço que a Loja já usa e conta o que ele devolveu."""
from __future__ import annotations

import logging
import re
from contextlib import contextmanager, suppress
from datetime import date

from django.db import transaction
from django.utils import timezone
from shopman.utils.formatting import format_clock

from shopman.shop.conversational.turn import Block, Outcome
from shopman.shop.policies.preorder_date import chosen_day
from shopman.shop.services import cart as cart_service
from shopman.shop.services import cep_lookup as cep
from shopman.shop.services.fulfillment_window import window_start_time
from shopman.storefront.presentation import cart as page

from . import address as places
from . import order_closing, tools
from .effect_authority import lock_turn_authority
from .effect_site import address_clauses
from .service import TurnRevoked
from .turn_screen import MODES, Screen, day_words
from .turn_veil import for_team

logger = logging.getLogger(__name__)
#: Como a casa pergunta antes de registrar.
MAY_REGISTER = "Posso registrar?"
#: O motivo de ``TurnRevoked`` quando falta prova de quem fala; os outros param o turno.
UNPROVEN = "commercial_authority_missing"
#: O que um número ainda não provado pode pedir. O resto mexe em sacola, pedido ou cadastro (ADR-050).
OPEN_TO_ALL = {"look_day", "item_details", "allergy", "ask_team", "call_person"}
#: O que segue valendo com os pedidos desligados no Gestor: informar, e pagar o que já está registrado.
WHILE_OFF = OPEN_TO_ALL | {"pay_order", "send_link"}
OFF = "Não estamos recebendo pedidos por aqui agora."
WHOLE_ADDRESS = "Para eu não errar o endereço: qual é o da entrega? Pode escrever inteiro, com rua, número, bairro e complemento."
ASKED = "endereço perguntado"  # em ``Veil.known``: a casa já perguntou, e a resposta ainda não veio
WHICH_NUMBER = "É o número da casa ou o complemento?"
WITH_A_PERSON = "Chamei uma pessoa da equipe, que continua com você por aqui."


_CEP = re.compile(r"\b\d{5}-?\d{3}\b")
#: O número da casa, no começo da resposta a quem pediu o número, ou dito com o nome ("o número é 98"); o resto é o complemento, como ele escreveu.
_HOUSE = re.compile(r"\s*(?:[ée]\s+)?(?:o\s+)?(?:(?:n[uú]mero|n[º°o]?)\.?\s*)?(\d{1,6}[a-z]?(?![\w/-])|s/?n\b|sem n[uú]mero\b)[\s,;.-]*(.*)", re.I | re.S)
_NAMED = re.compile(r"\bn(?:[uú]mero|[º°])\D{0,12}?(\d{1,6}[a-z]?)(?![\w/-])[\s,;.-]*(.*)", re.I | re.S)
#: O complemento no meio de outro assunto: "apto 3 quero 4 croissants".
_UNIT = re.compile(r"\b(?:(?:ap(?:to?|artamento)?|bl(?:oco)?|sala|casa|torre|lote|quadra)\.?\s*\d+\w?|(?:bl(?:oco)?|torre|quadra)\.?\s*[a-z])\b", re.I)
_TYPE = r"\b(?:rua|r\.|av(?:enida)?\.?|alameda|travessa|rodovia|estrada|pra[çc]a|largo)\s+"
_STREET = re.compile(_TYPE + r"[^,;.!?\n]+(?:,\s*(?:n\S{0,6}\s*)?\d{1,6}[a-z]?(?![\w:/-]))?", re.I)


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", places._fold(text))


def _own(text: str, known: str = "") -> str:
    """O que há de endereço no trecho, como ele escreveu: sem o CEP, a hora, o telefone, o que o mapa já sabe (``known``) e o que é de outro assunto."""
    out, between, known = "", "", {*_words(known), "bairro", "numero"}
    for piece, is_address in address_clauses(_CEP.sub("", re.sub(r"(?i)\bcep\b:?", "", text))):
        if is_address is None:
            between = piece
            continue
        place = set(_words(piece)) - known and not order_closing._TIME_RE.fullmatch(places._fold(piece)) and for_team(piece) == " ".join(piece.split())
        piece = piece * bool(place) if is_address else ", ".join(unit[0] for unit in _UNIT.finditer(piece))
        out += f"{between if out else ''}{piece}" if piece else ""
    return out


def _on_map(text: str, typed: bool = False) -> dict:
    """O lugar que o mapa acha no que ele escreveu. Sem "rua" escrito, só vale com o nome dela dito por ele: o que o mapa adivinha não conta."""
    found, words = places._from_text(text), _words(text)
    return found if typed or {word for word in _words(found.get("route") or "")[1:] if len(word) > 2} & set(words) else {}


def _places(text: str) -> list[dict] | None:
    """Cada rua que ele escreveu, pelo mapa: ``at`` é o que o mapa leu, e ``rest`` o complemento que vem depois. ``None``: ele escreveu uma rua, e o mapa não a acha."""
    code, own, found = " ".join(_CEP.findall(text)[:1]), _own(text), {}
    typed = [(street[0], piece) for piece in re.split(rf"(?i)(?={_TYPE})", text) if (street := _STREET.match(piece))]
    loose = [(each, each) for each in dict.fromkeys([*re.split(r"[;!?]|\se\s", own), own]) if re.search(r"\d", each) and re.search(r"[^\W\d]{4}", each)]
    for at, piece in typed or loose:
        there = _on_map(at := f"{at}, {code}".strip(" ,"), bool(typed))
        if not (route := there.get("route")) and typed:
            return None
        said = [word for word in re.findall(r"\d+[a-z]?\b|\bs/n\b", places._fold(_CEP.sub("", at))) if word not in _words(route or "")]
        number = next((word for word in said if word == str(there.get("street_number") or "").lower()), said[0] if typed and said else "")
        if route and (typed or number):
            after = re.split(rf"(?i)\b{re.escape(number)}(?!\w)", piece, maxsplit=1)[-1] if number else ""
            rest = _own(after, " ".join(str(there.get(part) or "") for part in ("neighborhood", "city", "state_code")))
            found.setdefault((route, number), {"route": route, "street_number": number.upper(), "at": at, "rest": rest})
    return list(found.values())


class Refused(Exception):
    """A loja recusou; a mensagem é a dela."""


def minutes(said: str) -> int | None:
    """A hora dita, em minutos: 15:30, 15h30 ou 15h; ou a referência de um horário da loja."""
    found = re.match(r"\s*(\d{1,2})(?:\s*[:h]\s*(\d{2})?)?", str(window_start_time(said) or said or ""))
    return int(found[1]) * 60 + int(found[2] or 0) if found else None


class CartActions(Screen):
    asked = False  # nesta mensagem, a casa perguntou o endereço
    def run(self, name: str, args: dict) -> Outcome:
        """Uma ação. Perder a vez no meio (mensagem nova, equipe assumiu) atravessa como ``TurnRevoked``, mesmo que um serviço a tenha
        engolido: nunca vira recusa ao cliente. O que já foi feito volta como feito."""
        outcome = self._attempt(name, args)
        if not outcome.ok:
            tools._assert_authority(self.ctx, for_mutation=False)
        return outcome

    def _attempt(self, name: str, args: dict) -> Outcome:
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

    def still_open(self, awaiting: set[str]) -> str:
        return MAY_REGISTER if "place_order" in awaiting and self._bag() else ""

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
            return Outcome(True, says=f"{name}: {quantity} na sacola.", blocks=self._cart_block())
        facts, chosen = {"name": name, "asked": str(quantity)}, chosen or tools.cart_day(self.ctx)
        available = self._stock_on(item, chosen) if result.get("available_qty") is None or chosen else result.get("available_qty")
        if available is not None:
            facts[f"quantity@{chosen or timezone.localdate()}"] = str(available)
        if result.get("substitutes"):
            facts["similar"] = ", ".join(s["sku"] for s in result["substitutes"][:2])
        # Sem nada nesse dia, o rótulo da loja ("Lista de espera") fala de outro dia: aqui se diz o do dia pedido.
        why = "não está disponível nesse dia." if available == 0 else str(result.get("message") or "")
        return Outcome(False, facts=facts, says=why if name in why else f"{name}: {why}")

    def _which_address(self, session, text: str = WHOLE_ADDRESS, **data) -> Outcome:
        """Não se sabe para onde vai: a sacola fica sem endereço, o resumo espera, e a casa pergunta. Na segunda vez, uma pessoa."""
        with self._ours():  # o destino antigo não sobrevive
            cart_service.set_delivery_draft(session_key=session.session_key, channel_ref=self.ctx.channel_ref, fulfillment_type="pickup")
        self._save(session, data | {"fulfillment_type": "delivery", "saved_address_id": None})
        if self.veil.known.pop(ASKED, "") and not self.asked:
            return Outcome(False, says="A casa não entendeu o endereço duas vezes.", internal=True, verbatim=WITH_A_PERSON,
                           handoff="O cliente respondeu duas vezes o endereço da entrega, e a Concierge não entendeu. Combine o endereço com ele.")
        self.asked, self.veil.known[ASKED] = True, "sim"
        return self._asks(text)

    @staticmethod
    def _asks(text: str) -> Outcome:
        return Outcome(False, says="A casa perguntou a ele do endereço: não refaça.", internal=True, blocks=(Block("asks", text, asks=True, read="(a casa faz uma pergunta sobre o endereço da entrega)"),))

    def _heard(self, kept: dict, street: str, parts: dict) -> dict | str:
        """O que a fala dele muda no endereço, ou a pergunta da casa. Escreveu uma rua: é ela, em qualquer campo da IA. Senão, vai inteira para o campo que falta, ou é o complemento novo."""
        text, fields = self.said[-1], {}
        loose, given = (", ".join(dict.fromkeys(filter(None, (*first, *map(parts.get, ("number", "complement", "postal_code")))))) for first in ((), (street,)))
        mine = any(places._fold(value) in places._fold(text) for value in (street, *parts.values()) if value)
        if (found := _places(text)) == [] and given and not mine:
            text, found = given, _places(given)
        if found is None or len(found) > 1:
            return WHOLE_ADDRESS
        for there in found:
            number, fields = there["street_number"], {"complement": there["rest"]}
            again = there["route"] == kept.get("route") and number in ("", str(kept.get("street_number") or "").upper())
            return fields if again else fields | {"address": there["at"], "street_number": number}
        code = re.sub(r"\D", "", " ".join(_CEP.findall(text)[:1]))
        if code and code != re.sub(r"\D", "", str(kept.get("postal_code") or "")):
            try:  # outro CEP: a rua vem dele, como na Loja
                there = cep.lookup_cep(code)
            except cep.CepNotFound:  # silêncio-deliberado: não é falha, e o cliente recebe a pergunta
                return "Não achei esse CEP. Pode conferir os números ou escrever o endereço: rua, número e bairro?"
            except cep.CepLookupUnavailable:  # a falha é nossa: nada de pedir que ele confira
                logger.warning("concierge.turn.cep_unavailable conversation=%s", self.ctx.conversation.pk)
                return "A consulta de CEP não respondeu agora. Pode escrever o endereço: rua, número e bairro?"
            if not there.route:
                return f"Esse CEP vale para {there.city} inteira. Pode escrever o endereço: rua, número e bairro?"
            kept, fields = (kept, {"postal_code": code}) if there.route == kept.get("route") else ({"route": there.route}, {"address": f"{there.formatted_address}, {there.postal_code}"})
        rest = "" if mine else _CEP.sub("", loose if kept.get("route") else given).strip(" ,")  # texto que não é dele não vira complemento
        if not (own := given and (_own(text if mine else rest) or rest)):
            return fields
        if not kept.get("route"):
            return {"address": own} if _on_map(own) else WHOLE_ADDRESS
        number, named = _HOUSE.match(own), _NAMED.search(own)
        if named and not re.search(r"(?i)\b(?:ap\w*|bl\w*|sala|casa|torre)\b", own[:named.start()]):
            number = named
        elif number and kept.get("street_number") and (mine or not parts.get("number")):  # número solto, e o da casa já está anotado
            return {"complement": own} if number[2] or "complement" not in kept else WHICH_NUMBER
        return fields | ({"street_number": number[1], "complement": number[2]} if number else {"complement": own})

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
            chosen = {"use_shared_location": True} if address == "location" else {"saved_address_pk": int(address.split(":")[1])} if address.startswith("address:") else {}
            wrote = _places(self.said[-1]) != [] or _CEP.search(self.said[-1])  # a rua escrita agora vence
            said = chosen if chosen and not wrote else self._heard(kept, "" if chosen else street or address, parts)
            if said == WHICH_NUMBER:  # sem a resposta, o complemento de antes não vale: o resumo espera
                self._save(session, {"delivery_address_structured": {part: value for part, value in kept.items() if part != "complement"}})
                return self._asks(said)
            if isinstance(said, str):
                return self._which_address(session, said, delivery_time_slot=slot)
            self.veil.known.pop(ASKED if said else "", None)  # ele respondeu, e a casa entendeu
            said = {part: value for part, value in said.items() if value} | ({"neighborhood": parts["neighborhood"]} if parts.get("neighborhood") else {})
        with suppress(places.AddressNotLocated):  # o mapa responde antes da trava, e a gravação o lê do cache
            places.compose(current=kept, pin=None, text=said.get("address", ""), parts={**said, "address": ""}) if said else None
        with self._ours():
            result = tools.set_fulfillment(self.ctx, fulfillment_type=mode, delivery_date=when, slot_ref=slot, **said)
        nowhere = not result.get("ok") and set(result.get("errors") or {}) == {"delivery_address"}
        if nowhere or result.get("code") in {"saved_address_offer", "saved_addresses"}:
            self._save(session, {"fulfillment_type": mode, "delivery_time_slot": slot})
            return Outcome(not late, says=late or "Entrega anotada. " + ("Falta o endereço." if nowhere else "Falta dizer se é no endereço do cadastro ou em outro."))
        if not result.get("ok"):
            return Outcome(False, says=str(result.get("message") or ""))
        if result.get("delivery_out_of_zone"):
            return Outcome(False, says="Esse endereço está fora da área de entrega.")
        facts = {"mode": MODES[mode], "slot": result["fulfillment"]["slot_label"], "fee": result.get("delivery_fee") or ""}
        return Outcome(not late, facts={k: v for k, v in facts.items() if v},
                       says=late or f"Anotado: {', '.join(v for v in (facts['mode'], facts['slot'][:1].lower() + facts['slot'][1:]) if v)}."
                       + (f" No endereço falta: {', '.join(result['address_missing'])}." if result.get("address_missing") else ""),
                       blocks=self._cart_block() if facts["fee"] else ())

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
