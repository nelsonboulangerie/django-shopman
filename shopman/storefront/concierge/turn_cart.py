"""A sacola e o registro do turno: cada ação chama o serviço que a Loja já usa e conta o que ele devolveu."""
from __future__ import annotations

import logging
import re
from contextlib import contextmanager, suppress
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from shopman.orderman.models import Order
from shopman.utils.formatting import format_clock

from shopman.shop import telemetry_redaction as telemetry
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
from shopman.shop.services.delivery_fiscal_identity import TAX_ID_INVALID_MESSAGE
from shopman.shop.services.fulfillment_window import window_start_time
from shopman.storefront.presentation import cart as page
from shopman.storefront.presentation.order_tracking import build_order_tracking
from shopman.storefront.presentation.status import payment_method_label

from . import address as places
from . import answer_reading, cancellation, order_closing, tools, turn_address
from .effect_authority import lock_turn_authority
from .service import TurnRevoked, _alert, copy_message
from .turn_screen import ALLERGY, MISSING, MODES, RESTRICTION, Screen, day_words, packs, tax_id_line
from .turn_veil import _GONE, ADDRESS, KNOWN, MARK, documents

logger = logging.getLogger(__name__)
CODE = "(código Pix para copiar)"
#: Como a casa pergunta antes de registrar.
MAY_REGISTER = "Posso registrar?"
NOT_YET, OUTSIDE = "O seu pedido ainda não foi registrado.", "Esse endereço está fora da área de entrega."
#: O pedido que já acabou: nada nele está em andamento.
OVER = {"cancelado", "entregue", "devolvido"}
#: O pedido leva a reserva com ele: depois destas, o cardápio desta conversa é outro.
MOVES_STOCK = {"place_order", "cancel_order", "confirm_change"}
#: O motivo de ``TurnRevoked`` quando falta prova de quem fala; os outros param o turno.
UNPROVEN = "commercial_authority_missing"
#: O que se grava como ele escreveu: aqui, trecho que a loja não reconhece vira pergunta a ele.
EXACT = {"receive", "note", "tax_id", "change_order"}
#: O que um número ainda não provado pode pedir. O resto mexe em sacola, pedido ou cadastro (ADR-050).
OPEN_TO_ALL = {"look_day", "item_details", "allergy", "ask_team", "call_person"}
#: O que segue valendo com os pedidos desligados no Gestor: informar, e pagar o que já está registrado.
WHILE_OFF = OPEN_TO_ALL | {"pay_order", "send_link"}
OFF = "Não estamos recebendo pedidos por aqui agora."
WHOLE_ADDRESS = "Para eu não errar o endereço: qual é o da entrega? Pode escrever inteiro, com rua, número, bairro e complemento."
#: Cada coisa que falta, como a casa a pergunta; o que falta do endereço, quem pergunta é ``address.question``.
NEXT = {MISSING["fulfillment_type"]: "Seria para entrega ou retirada?", MISSING["delivery_date"]: "Para que dia seria?", MISSING["delivery_time_slot"]: "Que horário fica melhor?",
        MISSING["delivery_address"]: "Qual é o endereço da entrega?", MISSING["delivery_out_of_zone"]: "Gostaria de informar outro endereço ou prefere retirar?",
        MISSING["payment_method"]: "Qual seria a forma de pagamento?"}
ASKED = "endereço perguntado"  # em ``Veil.known``: a casa já perguntou, e a resposta ainda não veio
WHICH_NUMBER = "É o número da casa ou o complemento?"
THE_NUMBER = "Pode escrever o número da casa com algarismos? Por exemplo: 340."
THE_UNIT = "Qual é o complemento da entrega? Por exemplo: apto 12, bloco B. Se não tiver, é só dizer \"sem complemento\"."
WITH_A_PERSON = "Chamei uma pessoa da equipe, que continua com você por aqui."


_CEP = re.compile(r"\b\d{5}-?\d{3}\b")
#: O número da casa, no começo da resposta a quem pediu o número, ou dito com o nome ("o número é 98"); o resto é o complemento, como ele escreveu.
_HOUSE = re.compile(r"\s*(?:[ée]\s+)?(?:o\s+)?(?:(?:n[uú]mero|n[º°o]?)\.?\s*)?(\d{1,6}[a-z]?(?![\w/-])|s/?n\b|sem n[uú]mero\b)[\s,;.-]*(.*)", re.I | re.S)
_NAMED = re.compile(r"\bn(?:[uú]mero|[º°])\D{0,12}?(\d{1,6}[a-z]?)(?![\w/-])[\s,;.-]*(.*)", re.I | re.S)
#: O complemento no meio de outro assunto: "apto 3 quero 4 croissants".
_UNIT = re.compile(r"\b(?:(?:ap(?:to?|artamento)?|bl(?:oco)?|sala|casa|torre|lote|quadra)\.?\s*\d+\w?|(?:bl(?:oco)?|torre|quadra)\.?\s*[a-z])\b", re.I)
#: "O endereço ficou errado", "ainda está repetido o bairro", "falta o complemento": o que ele diz de um resumo cujo endereço não serve.
_OF_PLACE = re.compile(r"\b(?:endereco|complemento|bairro|rua|numero|cep|ap(?:to?|artamento)?|bloco|torre)\b")
_IS_WRONG = re.compile(r"\b(?:errad\w*|erro|incorret\w*|falt\w*|repet\w*|duplicad\w*|duas vezes|sumiu|entrou|nao (?:e|eh)|corrig\w*|corrij\w*|(?:certo|correto) (?:e|eh)|tir[ae]r?|ainda|troc\w*|mud\w*)\b")
_TYPE = r"\b(?:rua|r\.|av(?:enida)?\.?|alameda|travessa|rodovia|estrada|pra[çc]a|largo)\s+"
_STREET = re.compile(_TYPE + r"[^,;.!?\n]+(?:,\s*(?:n\S{0,6}\s*)?\d{1,6}[a-z]?(?![\w:/-]))?", re.I)


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", places._fold(text))


def _own(text: str, known: str = "", doubt: bool | None = None) -> str:
    """O que há de endereço no trecho, como ele escreveu: sem o CEP, a hora, o telefone, o que o mapa já sabe (``known``) e o que é de outro assunto."""
    own, known = turn_address.told(_CEP.sub("", re.sub(r"(?i)\bcep\b:?", "", text)), doubt), {*_words(known), "bairro", "numero"}
    return "".join(piece for piece in re.split(r"(?<=[,;])", own) if set(_words(piece)) - known).strip(" ,;")


def _on_map(text: str, typed: bool = False) -> dict:
    """O lugar que o mapa acha no que ele escreveu. Sem "rua" escrito, só vale com o nome dela dito por ele: o que o mapa adivinha não conta."""
    found, words = places._from_text(text), _words(text)
    return found if typed or {word for word in _words(found.get("route") or "")[1:] if len(word) > 2} & set(words) else {}


def _street_name(text: str) -> str:
    """"É na pernambuco": a rua dita sem o tipo, no meio de outra conversa. A IA marcou que ali há endereço, e o mapa confirma qual."""
    own = _own(text, doubt=True)
    return own if re.match(r"(?i)n[ao]s?\s", own) and _on_map(own) else ""


def _places(text: str) -> list[dict] | None:
    """Cada rua que ele escreveu, pelo mapa: ``at`` é o que o mapa leu, e ``rest`` o complemento que vem depois. ``None``: ele escreveu uma rua, e o mapa não a acha."""
    code, own, found = " ".join(_CEP.findall(text)[:1]), _own(text, doubt=True), {}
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


#: A casa diz como informar o documento da nota.
ASK_TAX_ID = "Sim! É só informar seu CPF antes de fechar o pedido."


def _without_document(text: str) -> str:
    """A cozinha não lê documento: o trecho que fala de CPF ou CNPJ, ou que traz um, sai da observação."""
    pieces = re.split(r"(?<=[,;!?\n])\s*|(?<=\.)\s+", text)
    return " ".join(piece for piece in pieces if piece and not documents(piece) and not re.search(r"\bc(?:pf|npj)\b", piece, re.I)).strip(" ,;")


def _what_moved(shown: dict, quote: dict) -> str:
    """Por que o total mudou entre dois resumos da mesma sacola, pelo retrato de cada um; vazio, se foi ele quem a mudou ou se é o mesmo."""
    was, now, old, new = shown.get("snapshot") or {}, quote["snapshot"], shown.get("pricing"), quote["pricing"]
    lines = {line["sku"]: line for line in now["lines"]}
    # O desconto que não divide por igual parte a linha em duas: a quantidade do item é a soma.
    count = [{sku: sum(Decimal(str(line["qty"])) for line in side if line["sku"] == sku) for sku in {line["sku"] for line in side}} for side in (was.get("lines") or [], now["lines"])]
    if was.get("total_q") in (None, now["total_q"]) or count[0] != count[1]:
        return ""
    why = []
    if old and old["coupon"] != new["coupon"]:  # o cupom toma o lugar da promoção, e a devolve: nenhuma das duas começou nem acabou
        gone, came = ("" if not side["coupon"] else "desconto" if side["given"] else "cupom" for side in (old, new))
        why = [f"entrou o {came}" if came else f"saiu o {gone}"]
    elif old:
        ended, began = (any(a["promotion"][sku] and not b["promotion"][sku] for sku in lines) for a, b in ((old, new), (new, old)))
        why = ["a promoção terminou"] * ended + ["entrou uma promoção"] * began
    why += [f"o preço de {line['name']} mudou" for sku, line in lines.items() if old["list_q"][sku] != new["list_q"][sku]] if old else []
    why += [f"a taxa de entrega agora é {now['delivery_fee']}" if now["delivery_fee"] else "não há mais taxa de entrega"] if was.get("delivery_fee") != now["delivery_fee"] else []
    why += ["o desconto do pedido mudou"] if not why and was.get("discount_total") != now["discount_total"] else []
    return f"O total mudou de {was['total']} para {now['total']}" + (f": {', e '.join(why)}." if why else ".")


def minutes(said: str) -> int | None:
    """A hora dita, em minutos: 15:30, 15h30 ou 15h; ou a referência de um horário da loja."""
    found = re.search(r"(?<!\d)(\d{1,2})(?!\d)(?:\s*[:h]\s*(\d{2})?)?", str(window_start_time(said) or said or ""))
    return int(found[1]) * 60 + int(found[2] or 0) if found else None


class CartActions(Screen):
    asked = False  # nesta mensagem, a casa perguntou o endereço
    gave = False  # nesta mensagem, a casa deu o desconto, e disse de quanto para quanto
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
        return (self._may_register() if name == "place_order" else " ".join(filter(None, (self.not_yet(), self._next_question()))) if not name else "") if self._bag() else ""

    def not_yet(self) -> str:
        return "O pedido da sacola ainda não foi registrado." if any(order["stage"] not in OVER for order in self.orders()) else NOT_YET

    def _may_register(self) -> str:
        """A pergunta do registro. Pedido em andamento com os mesmos itens para o mesmo dia já é este: o sim só vale para mais um."""
        session = self._session()
        day, wanted = str((session.data or {}).get("delivery_date") or ""), sorted((str(i["sku"]), Decimal(str(i["qty"]))) for i in session.items)
        twin = next((o["order_ref"] for o in self.orders() if o["stage"] not in OVER and o["day"] == day
                     and sorted((i.sku, i.qty) for i in Order.objects.get(ref=o["order_ref"]).items.all()) == wanted), "")
        return f"Você já tem o pedido {twin}, com estes mesmos itens e para o mesmo dia. Gostaria de fazer mais um?" if twin else MAY_REGISTER

    def _next_question(self) -> str:
        """O primeiro que falta para fechar, perguntado: quem sabe o que falta é a loja, e nenhuma resposta dela termina sem saída."""
        session = self._session()
        data = dict(session.data or {})
        missing = self._missing(session, data, tools._cart_payload(self.ctx, session))
        first, parts = missing[0] if missing else "", data.get("delivery_address_structured") or {}
        if first.startswith("outro horário"):
            first = MISSING["delivery_time_slot"]
        return NEXT.get(first) or (places.question(parts, from_pin=False) if first and parts and data.get("fulfillment_type") == "delivery" else "")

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

    def _cart_block(self, dated: bool = True) -> tuple[Block, ...]:
        session = self._session()
        if session is None or not session.items:
            return (Block("cart", "Sua sacola está vazia."),)
        view, day = self._cart_view(session), cart_service.cart_date(session)
        rows = ["Na sua sacola" + (f", para {day_words(day, timezone.localdate())}:" if day and dated else ":"),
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
        first = not set(bag) - {"day"}
        result = tools.execute("set_item", {"sku": item, "qty": quantity}, self.ctx)
        if result.get("ok"):
            return Outcome(True, says=f"{name}: {quantity} na sacola{packs(name, quantity)}.", blocks=(*self._cart_block(), *(self._elsewhere() if first and quantity else ())))
        facts, chosen = {"name": name, "asked": str(quantity)}, chosen or tools.cart_day(self.ctx)
        available = self._stock_on(item, chosen) if result.get("available_qty") is None or chosen else result.get("available_qty")
        if available is not None:
            facts[f"quantity@{chosen or timezone.localdate()}"] = str(available)
        if result.get("substitutes"):
            facts["similar"] = ", ".join(s["sku"] for s in result["substitutes"][:2])
        # Sem nada nesse dia, o rótulo da loja ("Lista de espera") fala de outro dia: aqui se diz o do dia pedido.
        why = "não está disponível nesse dia." if available == 0 else str(result.get("message") or "")
        return Outcome(False, facts=facts, says=why if name in why else f"{name}: {why}")

    def _elsewhere(self) -> tuple[Block, ...]:
        """Nasceu uma sacola aqui, e a que ele já tinha está no site: a casa diz, para ele não achar que uma tomou o lugar da outra."""
        there = tools.site_cart(self.ctx) if self.proven else None
        if there is None:
            return ()
        kind, found = "CONCIERGE_ENGINE_CART_ELSEWHERE" + "_OFFER" * tools._transfer_enabled(), tools.cart_elsewhere_summary(there)
        text = copy_message(kind).replace("{elsewhere}", "no site").replace("{count}", found["items"]).replace("{subtotal}", found["subtotal"])
        return (Block("elsewhere", text),)

    def _which_address(self, session, text: str = WHOLE_ADDRESS, **data) -> Outcome:
        """Não se sabe para onde vai: a sacola fica sem endereço, o resumo espera, e a casa pergunta. Na segunda vez, uma pessoa."""
        with self._ours():  # o destino antigo não sobrevive
            cart_service.set_delivery_draft(session_key=session.session_key, channel_ref=self.ctx.channel_ref, fulfillment_type="pickup")
        self._save(session, data | {"fulfillment_type": "delivery", "saved_address_id": None})
        return self._asks_or_calls(text)

    def _asks_or_calls(self, text: str) -> Outcome:
        if self.veil.known.pop(ASKED, "") and not self.asked:
            return Outcome(False, says="A casa não entendeu o endereço duas vezes.", internal=True, verbatim=WITH_A_PERSON,
                           handoff="O cliente respondeu duas vezes o endereço da entrega, e a Concierge não entendeu. Combine o endereço com ele.")
        self.asked, self.veil.known[ASKED] = True, "sim"
        return self._asks(text)

    def _unit(self, said: dict, kept: dict, parts: dict) -> str:
        """O complemento guarda só o que sobra do endereço resolvido e se reconhece (``turn_address.complement``). Sem sobra que se reconheça e sem mais nada na fala, a pergunta."""
        text = said.get("complement")
        if not text:
            return ""
        place = dict(places._from_text(said["address"]) if said.get("address") else kept)
        if parts.get("neighborhood") and not re.search(r"\d", parts["neighborhood"]):  # o campo que a IA encheu com a fala inteira não diz o bairro
            place["neighborhood"] = parts["neighborhood"]
        place["street_number"] = said.get("street_number") or place.get("street_number")
        lacks = not place["street_number"]
        said["complement"] = turn_address.complement(text, place, not lacks and turn_address.only_doubt(self.said[-1]) and self._just_read("complemento"))
        if said["complement"] or any(value for part, value in said.items() if part != "complement") or set(_words(text)) <= {*_words(" ".join(map(str, filter(None, place.values())))), "bairro"}:
            return ""
        return THE_NUMBER if lacks else THE_UNIT

    def _refused_address(self) -> bool:
        """Pela segunda vez nesta sacola ele leu o resumo e disse que o endereço está errado, a última agora: quem acerta é uma pessoa."""
        session, read, refused = self._session(), False, []
        if session is None or (session.data or {}).get("fulfillment_type") != "delivery":
            return False
        for message in reversed(list(Message.objects.filter(conversation=self.ctx.conversation, created_at__gte=session.opened_at).order_by("-pk")[:60])):
            if message.kind != Message.Kind.INBOUND:
                read = read or "Endereço: " in message.text and MAY_REGISTER in message.text
                continue
            said = places._fold(message.text)
            refused, read = [*refused, read and bool(_OF_PLACE.search(said) and _IS_WRONG.search(said))], False
        return sum(refused) > 1 and refused[-1]

    def _saved_by_name(self, text: str, kept: dict) -> str:
        """"No trabalho": a etiqueta de UM endereço do cadastro, dita sem número, escolhe ele (``effect_site``)."""
        words, named = set(_words(text)), []
        for saved in places.saved_addresses(self.ctx.conversation.customer_ref or "") if words else ():
            tag = set(_words(places.saved_tag(saved)))
            named += [f"address:{saved.pk}"] if tag and tag <= words and (not kept or all(len(word) < 4 for word in words - tag)) else []
        return named[0] if len(named) == 1 and not re.search(r"\d", text) else ""

    @staticmethod
    def _asks(text: str, **offer) -> Outcome:
        return Outcome(False, says="A casa perguntou a ele do endereço: não refaça.", internal=True, blocks=(Block("asks", text, asks=True, read="(a casa faz uma pergunta sobre o endereço da entrega)"),),
                       offer={"do": "receive", "mode": "delivery", **offer} if offer else None)

    def _just_read(self, line: str) -> bool:
        """A última resposta da casa trazia ``line``: ele a leu, e a fala de agora responde a ela."""
        house: list[str] = []  # uma resposta pode ter saído em mais de uma mensagem
        for message in Message.objects.filter(conversation=self.ctx.conversation, kind__in=[Message.Kind.INBOUND, Message.Kind.REPLY]).order_by("-pk")[:12]:
            if message.kind != Message.Kind.INBOUND:
                house.append(places._fold(message.text))
            elif house:
                break
        return any(re.search(rf"(?<!\w){re.escape(places._fold(line))}(?!\w)", text) for text in house)

    def answer(self, text: str) -> str:
        """As duas leituras que a casa já tem, quando concordam: a de frases exatas tem "cancela" como sim, e a de palavras lê "quero ver" como sim."""
        exact, words = cancellation.answer_kind(text), answer_reading.answer_kind(answer_reading.words(text))
        return exact if exact == words else ""

    def _of_theirs(self, saved, noted: bool, parts: dict, kept: dict) -> dict | str | Outcome:
        """O endereço do cadastro (``noted``: já está na sacola) vale quando ele diz a etiqueta ou responde à casa, que o mostrou.
        Rua que ele escreveu vence; número ou complemento novo sobre ele, só com o sim. O endereço que ele já vinha dizendo (``kept``) fica, e o texto o completa."""
        own, tag = _own(self.said[-1], places.saved_tag(saved)), set(_words(places.saved_tag(saved)))
        if (street := own if own and _on_map(own) else _street_name(self.said[-1])):
            return {"address": street}
        clean = lambda text: text if text == saved.complement else turn_address.complement(text or "", {part: getattr(saved, part, "") for part in places.PART_KEYS.values()})  # noqa: E731
        number, more = _NAMED.search(own) or _HOUSE.match(own or parts.get("number", "")), parts.get("complement", "")
        place = {"street_number": saved.street_number, "complement": own if own and (more or _UNIT.search(own)) else more or saved.complement}
        if number:  # outra casa: o complemento da de antes não vai junto
            place = {"street_number": number[1], "complement": number[2] or more}
        place["complement"] = clean(place["complement"]) or ("" if number else saved.complement)
        new = any(places._fold(place[part] or "") != places._fold(getattr(saved, part) or "") for part in place)
        if noted and not new:
            return {}
        line, tagged = ", ".join(filter(None, (saved.route, *place.values()))), tag and tag <= set(_words(self.said[-1]))
        refused = _words(self.said[-1])[:1] == ["nao"]
        yes = not refused and not new and self.answer(self.said[-1]) == "yes" and self._just_read(line)  # a IA perguntou com as palavras dela, e ele disse sim
        if tagged and not new or yes or not refused and self._just_read(f"seria em {line}?") and (new or not own):
            return {"address": f"{saved.route}, {place['street_number']}, {saved.neighborhood}, {saved.city}", **place} if new else {"saved_address_pk": saved.pk}
        if kept and not tagged and (number or parts or _UNIT.search(own)):
            return self._heard(kept, own, parts)
        if (own or refused) and not new and self._just_read(line):
            return {} if kept else WHOLE_ADDRESS
        return self._asks(f"A entrega seria em {line}?", address=f"address:{saved.pk}", **({"number": self.veil.hide(place["street_number"]), "complement": self.veil.hide(place["complement"])} if new else {}))

    def _heard(self, kept: dict, street: str, parts: dict) -> dict | str:
        """O que a fala dele muda no endereço, ou a pergunta da casa. Escreveu uma rua: é ela, em qualquer campo da IA. Senão, vai inteira para o campo que falta, ou é o complemento novo."""
        text, fields = self.said[-1], {}
        loose, given = (", ".join(dict.fromkeys(filter(None, (*first, *map(parts.get, ("number", "complement", "postal_code")))))) for first in ((), (street,)))
        said = _NAMED.search(text) or _UNIT.search(text) or re.fullmatch(r"\W*\d{1,6}[a-z]?\W*", text, re.I)  # número ou complemento na fala: vale ela, e não o que a IA passou
        mine = said or any(places._fold(value) in places._fold(text) for value in (street, *parts.values()) if value)
        if (found := _places(text)) == [] and given and (named := _street_name(text)) and _on_map(named)["route"] != kept.get("route"):
            return {"address": named}
        if found == [] and given and not mine:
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
            return fields if fields or kept.get("route") or not street else WHOLE_ADDRESS
        if not kept.get("route"):
            return {"address": own} if _on_map(own) else WHOLE_ADDRESS
        both = parts.get("complement", "")
        if kept.get("complement") and both == f"{kept['complement']}, {own}":  # o de antes e o de agora
            return fields | {"complement": both}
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
            address = self._saved_by_name(address or street, kept) or address  # a IA leu uma marca: quem escolhe é a loja
            noted = f"address:{data.get('saved_address_id')}" if same and data.get("saved_address_id") else ""
            ref = address if address.startswith("address:") else "" if street or address else noted
            saved = next((each for each in places.saved_addresses(self.ctx.conversation.customer_ref or "") if f"address:{each.pk}" == ref), None)
            wrote = _places(self.said[-1]) != [] or _CEP.search(self.said[-1])  # a rua escrita agora vence
            if address == "location" and not wrote:
                said = {"use_shared_location": True}
            else:
                said = self._of_theirs(saved, ref == noted, parts, kept if kept.get("route") and not noted else {}) if saved and not wrote else self._heard(kept, "" if address.startswith("address:") else street or address, parts)
            if isinstance(said, Outcome):
                self._save(session, {"fulfillment_type": mode, "delivery_time_slot": slot})
                return said
            if said == WHICH_NUMBER:  # sem a resposta, o complemento de antes não vale: o resumo espera
                self._save(session, {"delivery_address_structured": {part: value for part, value in kept.items() if part != "complement"}})
                return self._asks(said)
            if isinstance(said, str):
                return self._which_address(session, said, delivery_time_slot=slot)
            if text := self._unit(said, kept, parts):  # o que já se sabe do endereço fica, e a casa pergunta só o que não entendeu
                self._save(session, {"delivery_time_slot": slot})
                return self._asks_or_calls(text)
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
        if data.get("fiscal") and result.get("ok"):  # a retirada zera o documento que ele já pediu na nota
            self._save(session, {"fiscal": data["fiscal"]})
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

    def _do_tax_id(self, number: str = "", remove: str = "") -> Outcome:
        """O CPF ou CNPJ na nota, na entrega e na retirada, como na Loja. Quem lê o documento é a loja, na mensagem dele; o cadastro não muda."""
        session, said = self._cart(), re.sub(r"\D", "", " ".join(self.said))
        noted = tax_id_line(session.data or {})
        if remove:
            self._save(session, {"fiscal": {}})
            return Outcome(True, says="A nota segue sem CPF ou CNPJ.")
        tried = telemetry._DOCUMENT_RE.search(self.said[-1]) or re.search(r"\d", number)
        found = documents(self.said[-1]) or [each for each in documents(number) if each in said]
        if len(found) > 1:
            return Outcome(False, says="A casa perguntou qual é: não refaça.", internal=True, blocks=(Block("which", "Qual destes documentos vai na nota? Pode escrever de novo só ele?", asks=True),))
        if not found:
            if tried:
                raise Refused(TAX_ID_INVALID_MESSAGE)
            return Outcome(True, says=f"{noted[0].partition(':')[0]}: já anotado.", blocks=self._cart_block()) if noted else Outcome(True, says="A casa disse como informar.", verbatim=ASK_TAX_ID)
        self._save(session, {"fiscal": {"tax_id": found[0]}})
        return Outcome(True, says=f"{'CPF' if len(found[0]) == 11 else 'CNPJ'} na nota: anotado.", blocks=self._cart_block())

    def _do_note(self, text: str = "", item: str = "") -> Outcome:
        session = self._cart()
        asked, text = text, " ".join(_without_document(text).split())[:200]
        if asked.strip() and not text:
            return Outcome(False, says="Documento não vai em observação: o CPF ou CNPJ da nota é `tax_id`.", internal=True)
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
        if name == "receive":
            args = self._given_now(args)
        lost = [mark for value in args.values() if isinstance(value, str) for mark in re.findall(r"\[[^\[\]]*\]", value)]
        return self._attempt("unclear", {"action": name, "lost": lost, "mode": args.get("mode") or ""}) if lost else self.run(name, args)

    def _given_now(self, args: dict) -> dict:
        """Toda marca num campo do endereço diz o mesmo, seja qual for: ele o deu nesta fala, e a loja lê o que ele escreveu. A fala não traz
        nenhum: o campo cai, e fica o que já havia. Só a de um endereço que ele deu antes, e que ainda não vale, continua sendo pergunta."""
        there, marked = turn_address.told(self.said[-1], doubt=True), lambda value: isinstance(value, str) and (MARK.search(value) or KNOWN in value)
        noted = ((getattr(self._session(), "data", None) or {}).get("delivery_address_structured") or {}).get("complement") or ""
        more = str(args.get("complement") or "")
        if there and noted and marked(more) and places._fold(there) in places._fold(more):  # a marca e, ao lado, o que ele disse agora: os dois valem
            args = {**args, "complement": f"{noted}, {there}"}
        if there:
            return {field: MARK.sub(there, value.replace(KNOWN, ADDRESS)) if marked(value) else value for field, value in args.items()}
        streets = {places._fold(said or "") for marks in self.veil.marks for mark, said in marks if mark == ADDRESS and re.search(rf"(?i){_TYPE}", said or "")}
        back = _words(self.said[-1])[:1] == ["nao"] and len(streets) > 1  # deu dois endereços e recusou o último: a loja não adivinha qual vale
        kept = self._settled() and not back
        return {field: value for field, value in args.items() if not marked(value) or KNOWN not in value and not (ADDRESS in value and kept)}

    def _settled(self) -> bool:
        """A sacola tem endereço, e nada do que ele escreveu desde a última resposta da casa fala de outro."""
        kinds = list(Message.objects.filter(conversation=self.ctx.conversation).order_by("-pk").values_list("kind", flat=True)[:12])
        new = next((n for n, kind in enumerate(kinds) if kind != Message.Kind.INBOUND), len(kinds)) or 1
        kept = (getattr(self._session(), "data", None) or {}).get("delivery_address_structured") or {}
        return bool(kept.get("route")) and not any(ADDRESS in dict(marks) for marks in self.veil.marks[-new:])

    def _do_unclear(self, action: str, lost: list[str], mode: str) -> Outcome:
        said = {mark for marks in self.veil.marks for mark, _ in marks}
        if not (lost := [mark for mark in lost if mark in said - set(_GONE)]):
            return Outcome(False, says="Este trecho a loja não anota nem reconhece: refaça sem ele. Alergia ou restrição é `allergy`.", internal=True)
        session = self._cart()
        if ADDRESS in lost and "delivery" in (mode, not mode and (session.data or {}).get("fulfillment_type")):
            return self._which_address(session)  # sem saber qual vale, não fica nenhum: o resumo só volta a pedir o sim com o que ele escrever
        what = kind[1] if (kind := re.fullmatch(r"\[(nome|telefone|e-mail|documento|pedido|link|endereço) omitido\]", lost[0])) else "dado"
        return Outcome(False, says="A casa perguntou a ele qual é: não refaça.", internal=True, blocks=(Block("which", f"Fiquei em dúvida sobre qual {what} usar. Pode escrever de novo só esse?", asks=True),))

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

    def _do_review(self, before: dict | None = None) -> Outcome:
        session, shown = self._session(), before if before is not None else dict(self.ctx.conversation.quote or {})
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
        moved = _what_moved(shown, self.ctx.conversation.quote) if shown.get("session_key") == session.session_key else ""
        moved = "" if self.gave and moved.endswith(": entrou o desconto.") else moved
        rows, told = ["Seu pedido:", *rows, "", self._may_register()], (*notes.values(), result["order_notes"])
        # Linhas, total e prova são de uma leitura só: a revisão da sacola sobe a cada mudança, e no fim ainda tem de ser a de ``review_order``.
        last = self._session()
        if before is None and last is not None and tools._quote_token(last) != result["quote_token"]:
            return self._do_review(shown)  # a própria leitura mudou a sacola (a taxa de entrega de agora): lê-se outra vez, já com ela
        if last is None or tools._quote_token(last) != result["quote_token"]:
            return Outcome(False, says="A sacola mudou enquanto o resumo era montado, e nada foi registrado. Falta conferir o resumo de novo.")
        return Outcome(True, says="Resumo mostrado.", offer={"do": "place_order", "proof": result["quote_token"]},
                       # O que mudou é recado, fora do texto que recebe o sim: na releitura ele já não está lá.
                       blocks=(*((Block("moved", moved),) if moved else ()), Block("review", "\n".join(rows), asks=True, read=self._rows_read(rows, told))))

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
        billed = "".join(tax_id_line(Order.objects.get(ref=result["order_ref"]).data or {}))
        text = "\n".join(part for part in (f"Pedido {result['order_ref']} registrado. Total: {result['total']}.", paying, until, billed and f"{billed}.",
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
