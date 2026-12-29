"""A loja inteira para o turno: as ações que a IA pode pedir, os pedidos já feitos, os links e a equipe."""
from __future__ import annotations

import re
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from unicodedata import normalize

from django.utils import timezone
from shopman.orderman.models import Order

from shopman.shop.conversational.commerce_read import ShopmanCommerceRead
from shopman.shop.conversational.turn import Action, Arg, Block, Outcome, Scene, check
from shopman.shop.projections.cart import build_cart
from shopman.shop.services import cart as cart_service
from shopman.shop.services.auth import customer_by_ref
from shopman.storefront.presentation import allergen_language as allergens
from shopman.storefront.presentation.product_detail import build_product_detail

from . import address as places
from . import (
    answer_reading,
    cancellation,
    discount,
    house_rules,
    order_amendment,
    tools,
    turn_address,
    turn_receipts,
    turn_truth,
    verification,
)
from .effect_site import _other_clause, _product_words
from .handoff import classify_handoff_request
from .service import copy_message
from .turn_cart import CODE, MAY_REGISTER, MOVES_STOCK, OFF, WHILE_OFF, WITH_A_PERSON, CartActions, Refused, minutes
from .turn_screen import RESTRICTION, day_name, day_words, weekday
from .turn_veil import for_team

#: O que muda a sacola e o resumo dela.
CART = ("set_item", "receive", "pay", "note", "tax_id", "allergy", "discount", "bring_site_cart", "repeat_order")


#: O que limita o que ele come, mesmo sem alimento que a casa reconheça ("sem kiwi"): fica no pedido.
#: Os dois jeitos de falar de um alimento que nenhum pedido usa ("não pode comer amendoim") e a pergunta do que um item leva ("esse pão tem soja?").
_CANNOT = re.compile(r"\b(?:sem|evit\w*|proib\w*|passa\w* mal|faz\w* mal|n[aã]o (?:pode\w*|posso|deve\w*|come\w*|consom\w*|consum\w*|ingere\w*|tolera\w*))\b", re.I)
_LEVA = re.compile(r"\b(?:tem|t[eê]m|leva\w*|cont[eé]m|vai|usa\w*)\b[^?]*\?", re.I)
_LIMIT = re.compile(r"\b(?:sem|n[aã]o|nem|nunca|evit\w*|proib\w*|passa\w* mal)\b", re.I)
#: A gravidade dita com as palavras da própria oferta; o resto, quem lê é a leitura do sim ("não sei se é grave" fica com quem chama).
_NOT_GRAVE = re.compile(r"\b(?:nao|nem|nunca|nada|sem)\b(?! sei).*\b(?:grav|sever|anafila|hospital)\w*")
_GRAVE = re.compile(r"\b(?:grav|sever|anafila|hospital)\w*")
#: O que a regra do pedido de pessoa também pega e não é pedido: a recusa, a pessoa da casa dele e a equipe dele.
_NOT_OUR_PERSON = re.compile(r"\bnao (?:quer\w*|precis\w*|e para|e pra)\b|\b(?:vou|vamos|deixa eu|deixe eu|antes de) (?:falar|conversar)\b|\b(?:minha|nossa) equipe\b|"
                             r"\bque a equipe\b|\b(?:alguem|pessoa) (?:aqui|daqui|em casa|de casa|la|da minha|do meu|da familia|do trabalho)\b")
#: Falar com a equipe, e não um pedido para ela ("quero 10 pães para a equipe").
_REACHES = re.compile(r"\b(?:fal|convers|cham|pass|transfer|encaminh|avis|atend)\w*")
_REGISTER = re.compile(r"\b(?:registr|fech|finaliz)\w*")
#: Quem come e passa mal: aí o nome do item também é queixa ("incha com baguete de gergelim").
_HARM = re.compile(r"\b(?:mal|inch\w*|coceira|cocando|urticaria|reacao|choque|falta de ar|crise|vomit\w*|empol\w*)\b")
DENIED = "Ele disse que não é caso de alergia: siga com o pedido, sem o aviso e sem chamar a equipe."
#: Fecha a mensagem que ninguém pôde conferir: o cliente nunca fica sem saída.
LATE = "A equipe ainda não me respondeu sobre a sua pergunta."
A_PERSON = "Se preferir falar com uma pessoa da equipe, é só pedir."


class ShopmanShop(CartActions):
    topics = turn_truth.TOPICS
    CHANGES = {*CART, "confirm_change"}

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._confirming: dict[str, str] = {}  # de cada confirmação, o pedido da pergunta feita nesta mensagem
        self._moving: list[order_amendment.Request] = []  # o que ele pediu para mudar nesse pedido, nesta mensagem
        self._warned = self.restricted()  # ele já leu o aviso de alergia inteiro
        self._stood = self._stands()  # a entrega e o endereço no começo desta fala

    def actions(self) -> tuple[Action, ...]:
        self.methods = tuple(self.payments())  # as que a Loja oferece agora
        item, day = Arg("item", "REF"), Arg("day", "AAAA-MM-DD", required=False)
        return (
            Action("set_item", "deixa o item na sacola com essa quantidade no total (0 tira). `day` se é para outro dia; cada pedido tem uma data só, "
                   "e item de outra data fica para outro pedido, depois deste",
                   {"item": item, "quantity": Arg("quantity", "número"), "day": day}),
            Action("receive", "entrega ou retirada, dia (passa a sacola inteira para ele), hora e endereço. "
                   "Só o que o cliente disse; o que já estava fica", {
                       "mode": Arg("choice", required=False, values=("pickup", "delivery")), "day": day,
                       "time": Arg("text", "a hora que o cliente disse, HH:MM de 00 a 23, ou a referência do horário que ele escolheu na lista; a loja acha o horário que a cobre", required=False),
                       "address": Arg("text", "um endereço do cadastro, pela referência da lista, ou a resposta dele ao endereço que veio como `[endereço omitido]`", required=False),
                       "street": Arg("text", "o logradouro e o número que ele escreveu, com a marca como aparece (`[endereço omitido]`)", required=False),
                       "number": Arg("text", 'o número, ou "s/n"', required=False),
                       "complement": Arg("text", 'apartamento, sala, bloco, ou "sem complemento"', required=False),
                       "neighborhood": Arg("text", "o bairro", required=False),
                       "postal_code": Arg("text", "o CEP, com a marca que estiver no lugar dele", required=False)}),
            Action("pay", "forma de pagamento", {"method": Arg("choice", values=self.methods)}),
            Action("note", 'o que a loja precisa saber e não tem campo próprio ("sem fatiar", para quem é, o combinado); com `item`, é daquele item '
                   'da sacola. Escreva a observação inteira: ela substitui a que havia; sem `text`, tira',
                   {"text": Arg("text", "a observação", required=False), "item": Arg("item", "REF", required=False)}),
            Action("review", "confere a sacola e mostra o resumo ao cliente, com a pergunta se pode registrar", after=CART),
            Action("tax_id", "o CPF ou CNPJ na nota, para entrega e para retirada. Sem `number`, a casa diz a ele como informar", {
                "number": Arg("text", "o documento, com a marca como aparece", required=False),
                "remove": Arg("choice", "só se ele desistiu do documento na nota", required=False, values=("yes",))}),
            Action("place_order", "registra o pedido do resumo que o cliente viu", confirm=True, preview="review", after=CART),
            Action("look_day", "o que há num dia: todos os itens, ou só os citados",
                   {"day": Arg("day", "AAAA-MM-DD"), "items": Arg("items", "[REF, ...]", required=False)}, reads=True),
            Action("item_details", "ficha do item: ingredientes, conservação, tamanho", {"item": item}, reads=True),
            Action("allergy", "a resposta da casa sobre a alergia ou restrição que o cliente contou, com os alérgenos declarados de cada item citado", {
                "items": Arg("items", "[REF, ...] os itens de que ele falou", required=False),
                "foods": Arg("text", "os alimentos que ele citou nesta mensagem, separados por vírgula, como ele escreveu", required=False),
                "undone": Arg("text", "só se ele desfez o que tinha dito: as palavras dele, copiadas", required=False)}),
            Action("discount", "o desconto que a casa dá a quem pede, sobre a sacola como está; com `code`, o cupom que ele disse ter, ou `nenhum`, se ele não quer o desconto que a casa deu", {"code": Arg("text", "o código do cupom, como ele escreveu, ou `nenhum`", required=False)}),
            Action("ask_cancel", "mostra que pedido seria cancelado, com a pergunta se cancela", {"order": Arg("order", "número do pedido")}),
            Action("cancel_order", "cancela o pedido da pergunta que o cliente viu", confirm=True, preview="ask_cancel"),
            Action("change_order", "prepara uma mudança num pedido já registrado e mostra a prévia, com a pergunta se pode mudar", {
                "order": Arg("order", "número do pedido"),
                "what": Arg("choice", values=("schedule", "add_item", "remove_item", "address")),
                "day": Arg("day", "AAAA-MM-DD", required=False), "time": Arg("text", "HH:MM, ou a referência do horário", required=False),
                "item": Arg("item", "REF", required=False), "quantity": Arg("quantity", "quantos entram ou saem", required=False),
                "address": Arg("text", "o endereço novo, com as marcas como aparecem", required=False)}, after=("confirm_change",)),
            Action("confirm_change", "faz a mudança da prévia que o cliente viu", confirm=True, preview="change_order"),
            Action("pay_order", "pagar de novo, ou de outra forma, um pedido já registrado: refaz o código ou o link", {
                "order": Arg("order", "número do pedido"), "method": Arg("choice", required=False, values=self.methods)}),
            Action("repeat_order", "monta de novo na sacola um pedido que venceu sem pagamento", {"order": Arg("order", "número do pedido")}),
            Action("send_link", "manda o link da página do site, para quem quer seguir por lá", {
                "page": Arg("choice", values=("menu", "checkout", "account", "order")), "order": Arg("order", required=False)}),
            Action("bring_site_cart", "traz para cá a sacola que ele deixou aberta no site"),
            Action("ask_team", "leva à equipe uma pergunta ou queixa dele que você não resolve, e a conversa segue; a resposta chega depois por aqui. "
                   "Só da loja e do que é dele: dado de outra pessoa a loja não passa, não pergunta nem promete",
                   {"words": Arg("text", "as palavras dele, copiadas da conversa, com tudo o que a pergunta precisa; nunca um resumo seu")}),
            Action("call_person", "passa a conversa para uma pessoa da equipe, e você sai dela: nada mais se faz nem se pergunta por aqui", {"reason": Arg("text", "o motivo")}),
        )

    did: frozenset[str] = frozenset()  # os recibos desta fala (``turn_receipts``)
    _wrote = False  # nesta fala, a IA passou alguma parte do endereço

    def run(self, name: str, args: dict) -> Outcome:
        outcome = Outcome(False, says=DENIED, internal=True) if name == "call_person" and self._needless(str(args.get("reason") or "")) else super().run(name, args)
        self._wrote |= name == "receive" and bool(set(args) - {"mode", "day", "time"})
        self.did = self.did | turn_receipts.given(name, args, outcome) - (set() if self.proven else {turn_receipts.NOTED})  # sem o número provado nada se anota
        return outcome

    def _stands(self) -> dict:
        """Como e para onde vai a sacola agora."""
        data = getattr(self._session(), "data", None) or {}
        place = data.get("delivery_address_structured") or {}
        return {part: data.get(part) for part in ("fulfillment_type", "delivery_date", "delivery_time_slot", "saved_address_id")} | {part: place.get(part) or "" for part in (
            "route", "street_number", "neighborhood", "postal_code", "complement")}

    def receipts(self, done: set[str]) -> set[str]:
        """O que é verdade agora, na língua da tabela de hoje (``house_rules``): o que está na tela e o que se fez nesta fala."""
        bag = self._bag()
        receipts = {house_rules.CART} if bag or done else set()
        if done & MOVES_STOCK or not bag and any(o["stage"] != "cancelado" for o in self.orders()):  # com sacola aberta, "está registrado" seria dela
            receipts |= {house_rules.CART, house_rules.ORDER}
        if turn_receipts.TEAM in self.did or "call_person" in done:
            receipts |= {house_rules.VERIFY, house_rules.TEAM_NOTIFIED, house_rules.HANDOFF}
        return receipts

    def edited(self, text: str, done: set[str]) -> tuple[str, list[str]]:
        """A frase da IA pela tabela de saída da casa (``house_rules``) e pela dos recibos (``turn_receipts``): esta é a que lê o que se diz que foi
        feito, e por isso a da casa fica só com a equipe."""
        shown, over = bool(self._bag()), {order.get("status") == "cancelled" for order in self.orders()}
        found = house_rules.review([text], house_rules.ReplyContext(receipts=frozenset(self.receipts(done) | {house_rules.CART, house_rules.ORDER}),
                                                                    customer_text=self.said[-1], house_contacts=house_rules.house_contacts()))
        seen = (turn_receipts.OF_THE_CART if shown or over else set()) | ({turn_receipts.ORDER} if False in over and not shown else set()) | (
            {turn_receipts.CANCEL} if True in over else set())  # o que a tela mostra
        place = (getattr(self._session(), "data", None) or {}).get("delivery_address_structured") or {}  # o endereço não tem recibo: vale o que está na sacola
        where = ({turn_receipts.WHERE} if place.get("route") or place.get("latitude") else set()) | ({turn_receipts.UNIT} if place.get("complement") else set())
        seen |= {turn_receipts.WHERE, turn_receipts.UNIT} if over and not shown else where  # do pedido, a página mostra
        now, did = self._stands(), self.did
        if now == self._stood and self._wrote:  # "corrigi o endereço" só com o endereço mudado nesta fala
            did -= {turn_receipts.WHEN}
        elif any(now[part] != self._stood[part] for part in ("route", "street_number", "neighborhood", "postal_code", "complement")):
            did |= where if now["complement"] != self._stood["complement"] else where - {turn_receipts.UNIT}
        return found.texts[0], [f"\"{v.found}\" não pode sair ({house_rules.RULES_BY_ID[v.rule].title})" for v in found.held] + [
            f"\"{said}\" não pode sair: não foi feito agora nem está na tela" for said in turn_receipts.unbacked(text, did, seen, lambda said, stock: self._has(said, text if stock else ""))]

    def _has(self, said: str, sells: str = "") -> bool | None:
        """O estado que a loja lê agora tem o que o trecho nomeia, na quantidade que ele diz? É a sacola (item, taxa, cupom, desconto) ou, com ``sells``, a frase
        inteira, que diz o dia, o estoque. ``None``: o trecho não nomeia nada disso, ou não diz quanto há."""
        plain = {sku: normalize("NFKD", item["name"]).encode("ascii", "ignore").decode() for sku, item in self.items.items()}  # o trecho vem sem acento
        counted = [(int(n), items) for n, what in re.findall(r"(?<![\w.,:/$])(\d+)(?![\d.,:/h%]\S*)\s*x?\s+([^\d]+)", said) if (items := check.nearest(what, plain, first=True))]
        if sells:
            today = timezone.localdate()
            week = {str(day): {"day": day_name(day, today), "weekday": weekday(day), "date": f"{day:%d/%m}"} for day in (today + timedelta(days=n) for n in range(8))}
            days = check.subjects(sells, self.said[-1], week)[1] or self.near  # sem dia, vale o de qualquer dia da tela, como em ``turn_truth``
            most = {sku: [self.items[sku].get(f"quantity@{day}", "") if day in self.near else self._stock_on(sku, date.fromisoformat(day)) for day in days] for _, items in counted for sku in items}
            return all(any(there in ("", None) or int(there) >= n for sku in items for there in most[sku]) for n, items in counted) if counted else None
        session = self._session()
        if session is None or not session.items:
            return None
        view = self._cart_view(session)
        rows, bag = house_rules.fold("\n".join(view["order"])), {}
        for line in view["lines"]:
            bag[line[0]] = bag.get(line[0], 0) + Decimal(str(line[2]))
        there = {"taxa|frete": "taxa" in rows, "cupom": "cupom" in rows, "desconto": "desconto" in rows or "cupom" in rows or bool(view["promoted"])}
        found = [is_there for words, is_there in there.items() if re.search(rf"\b(?:{words})\b", said)]
        items = check.nearest(said, plain, first=True)
        enough = all(any(bag.get(sku, 0) >= n for sku in some) for n, some in counted)
        return all(found) and enough and (not items or bool(items & bag.keys())) if found or items else None

    def truth(self, done: set[str], items: set[str], days: set[str], text: str) -> dict[str, turn_truth.Truth]:
        self._load()
        return turn_truth.truth(self, done, items, days, text)

    def unread(self, truth: dict[str, turn_truth.Truth]) -> list[str]:
        """O que há dos itens de que se falava, e como está o pedido: fatos da loja, sem uma palavra da IA."""
        return [fact for fact in (truth["estoque"][1], truth["pedido"][1], A_PERSON) if fact]

    def unheard(self, asked: set[str]) -> str:
        """Alimento que causa alergia, citado sem que ninguém o tenha tratado: pode ser nome de item, pode ser restrição dita de outro jeito."""
        plain, products = re.sub(allergens.PRODUCT_NAMES_RE, " ", allergens.words(self.said[-1])), _product_words()
        if not self.restricted() and not _HARM.search(plain):  # "2 baguetes de gergelim" é o nome do item
            plain = re.sub(r"\b(\w+) (?:de|com) (\w+)", lambda m: " " if all({word, word.rstrip("s")} & products for word in m.groups()) else m[0], plain)
        foods = [name for name, _ in allergens.named_allergens(plain)[0]]
        if self.restricted():  # quem já contou uma restrição pergunta dela: vale também o alimento que a casa não conhece, e não o que já foi respondido
            told = allergens.words(" ".join(text for ref, text in self.veil.known.items() if ref.startswith(RESTRICTION)))
            foods = [name for name in foods if name not in dict(allergens.named_allergens(told)[0])] + allergens.unknown_foods(self.said[-1], products)
        if not foods or "allergy" in asked:
            return self._address_unheard(asked)
        return f"ele citou {', '.join(foods)}. Se é algo que alguém não pode comer ou que faz mal a alguém, use `allergy`; se é só o item que ele quer, responda igual"

    def _address_unheard(self, asked: set[str]) -> str:
        """Ele escreveu um pedaço do endereço que a sacola espera, e a IA respondeu sem anotá-lo."""
        data = dict(getattr(self._session(), "data", None) or {})
        if asked & {"receive", "change_order", "ask_team", "call_person"} or data.get("fulfillment_type") != "delivery":
            return ""
        parts = data.get("delivery_address_structured") or {}
        there, noted = allergens.words(turn_address.told(self.said[-1])), allergens.words(" ".join(str(parts.get(name) or "") for name in ("route", "street_number", "complement", "neighborhood", "postal_code")))
        waits = not parts or places.missing_words(parts) or "complement" not in parts
        return "ele escreveu um pedaço do endereço da entrega, e ninguém o anotou: use `receive` com a marca no campo dele" if waits and there and there not in noted else ""

    def restricted(self) -> bool:
        return any(ref.startswith(RESTRICTION) for ref in self.veil.known)

    def refuses(self, name: str, args: dict, scene: Scene) -> str:
        if self.off and name not in WHILE_OFF:
            return OFF
        if name == "set_item":
            day = tools._parse_date(str(args.get("day") or "")) or tools.cart_day(self.ctx)
            there = self._stock_on(args["item"], day)
            if there is not None and args["quantity"] > there:
                return f"só há {there} de {scene.facts[args['item']]['name']}"
        return ""

    def promised(self) -> tuple[str, dict, bool] | None:
        """A casa escreveu "se for caso de alergia grave, responda sim que eu chamo alguém": quem cumpre é ela. O sim que o código não reconhece se lê
        como o do registro; a dúvida só chama se a fala trata da alergia ("obrigada" não respondeu à oferta)."""
        offer, said = copy_message("CONCIERGE_ALLERGY_TEAM_OFFER").strip(), self.said[-1]
        clauses = [part for part in re.split(r"[,.;:!?\n]+|\b(?:mas|porém|porem)\b", said) if part.strip()]
        plain, kind = [" ".join(answer_reading.words(part)) for part in clauses], answer_reading.answer_kind(answer_reading.words(said))
        grave = any(_GRAVE.search(part) and not _NOT_GRAVE.search(part) for part in plain)
        if not self._just_read(offer) or kind == "no" or self._cleared() or not grave and any(_NOT_GRAVE.search(part) for part in plain):
            return None
        if not grave and _REGISTER.search(" ".join(plain)) and self._just_read(MAY_REGISTER):
            return None  # "sim, pode registrar": o sim é do resumo que saiu na mesma mensagem
        before = "; ".join(text for ref, text in self.veil.known.items() if ref.startswith(RESTRICTION))
        sure = grave or bool(kind) or bool(clauses) and self.answer(clauses[0]) == "yes"
        call = {"do": "call_person", "reason": f"alergia grave, confirmada pelo cliente: {'; '.join(filter(None, (before, said)))}"}
        return "" if sure else offer, call, {"do": "allergy"} in self.always()

    def _asks_a_person(self) -> bool:
        """Ele pediu uma pessoa da casa, por escrito: quem lê é a regra que a casa já tem (``handoff``), oração por oração."""
        clauses = (part for part in re.split(r"[,.;:!?\n]+|\bmas\b", self.said[-1], flags=re.I) if classify_handoff_request(part) == "customer_request")
        return any(not _NOT_OUR_PERSON.search(plain) and (_REACHES.search(plain) or not re.search(r"\bequipe\b", plain))
                   for plain in (" ".join(answer_reading.words(part)) for part in clauses))

    def always(self) -> tuple[dict, ...]:
        """A alergia não depende da leitura da IA: a casa a reconhece antes, pela trava de hoje (``house_rules``) ou pelo alérgeno dito com um limite. O
        alimento que também é nome de item ("não quero o de amêndoas") pede o limite de quem não pode comer; o resto, a IA relê (``unheard``)."""
        said, late = self.said[-1], verification.overdue(self.ctx.conversation)
        why = (f"pedido do cliente: {said}" if self._asks_a_person() else f"a equipe não respondeu no prazo: {verification.asked(late)}" if late  # "é só pedir", a casa escreveu
               else f"o endereço da entrega saiu errado no resumo duas vezes: {said}" if self._refused_address() else "")
        return (*(({"do": "call_person", "reason": why},) if why else ()), *(({"do": "allergy"},) if self._of_allergy(allergens.undenied(said, self._warned)) else ()))

    @staticmethod
    def _of_allergy(said: str) -> bool:
        products = _product_words()

        def limited(part: str) -> bool:
            plain = re.sub(allergens.PRODUCT_NAMES_RE, " ", allergens.words(part))
            if not allergens.named_allergens(plain)[0]:
                return False
            foods = " ".join(word for word in plain.split() if not {word, word.rstrip("s")} & products)
            asked = re.sub(r"\b(\w+) de \w+", lambda m: " " if m[1] in {"tem", *products} else m[0], plain)  # "tem croissant de pistache?" é item
            return bool(_CANNOT.search(part) or allergens.named_allergens(foods)[0] and (
                _LIMIT.search(re.sub(r"^\W*n[aã]o\s*,", "", part, flags=re.I)) or _LEVA.search(part) and allergens.named_allergens(asked)[0]))

        return house_rules._entry_allergy(said) or any(map(limited, re.findall(r"[^.!?\n]+[.!?]*", said)))

    def _cleared(self) -> bool:
        """Ele disse, com clareza, que não é o caso ("não é alergia grave, pode seguir", "não tenho alergia"), e não contou restrição nenhuma na mesma fala."""
        said = self.said[-1]
        rest = allergens.undenied(said, self._warned)
        no = rest != said or self._warned and answer_reading.answer_kind(answer_reading.words(said)) == "no"
        return no and not _GRAVE.search(allergens.words(rest)) and not self._of_allergy(rest) and not self._unknown(rest) and not re.search(allergens.OTHER_RESTRICTION_RE, allergens.words(rest))

    def _needless(self, reason: str) -> bool:
        """A IA quer chamar a equipe pela alergia que ele acabou de negar. O que a casa chama (``always``) e a pessoa que ele pede não passam por aqui."""
        return bool((house_rules._entry_allergy(reason) or _GRAVE.search(allergens.words(reason))) and self._cleared() and not house_rules._entry_team(self.said[-1])
                    and reason not in [duty.get("reason") for duty in self.always()])

    def _do_set_item(self, item: str, quantity: int, day: str = "") -> Outcome:
        """Acima do que a linha da sacola aceita, quem responde é o estoque do dia; sem número dele, a equipe. O teto da linha não é resposta."""
        there = self._stock_on(item, tools._parse_date(day) or tools.cart_day(self.ctx)) if quantity > tools.MAX_LINE_QTY else quantity
        if there is None or quantity > tools.MAX_LINE_QTY and there >= quantity:
            return self._do_ask_team(self.said[-1])
        if there < quantity:
            name = self.items.get(item, {}).get("name", item)
            return Outcome(False, says=f"{name}: só há {there} nesse dia.", facts={"name": name, "asked": str(quantity), f"quantity@{tools._parse_date(day) or tools.cart_day(self.ctx) or timezone.localdate()}": str(there)})
        return super()._do_set_item(item, quantity, day)

    def _do_look_day(self, day: str, items: list | None = None) -> Outcome:
        chosen, wanted = self._open_day(day), [i for i in items if isinstance(i, str)] if isinstance(items, list) else []
        found, rows = {i.sku: i for i in self._catalogs([chosen])[chosen]}, []
        for sku in wanted or found:
            there = self._on_day(found.get(sku), chosen)
            if sku in self.items:
                self.items[sku] |= there  # daqui em diante a quantidade desse dia é fato do item
            if there.get(f"quantity@{chosen}") != "0":
                rows.append(f"{sku} {' '.join(there.values()) or 'tem'}")
            elif wanted:
                rows.append(f"{sku} não há")
        return Outcome(True, says=f"Em {chosen} ({day_words(chosen, timezone.localdate())}): " + ("; ".join(rows) or "nada")
                       + f". Para marcador: `{{REF.quantity@{chosen}}}`.")

    def _do_item_details(self, item: str) -> Outcome:
        found = build_product_detail(sku=item, channel_ref=self.ctx.channel_ref)
        if found is None:
            return Outcome(False, says="Sem ficha deste item.")
        facts = {"description": found.long_description or found.short_description, "ingredients": found.ingredients_text or "",
                 "size": " ".join(x for x in (found.unit_weight_label, found.approx_dimensions_label) if x),
                 "shelf_life": getattr(found.conservation, "shelf_life_label", ""), "storage": getattr(found.conservation, "storage_tip", "")}
        return Outcome(True, facts={k: v for k, v in facts.items() if v},
                       says=f"Ficha de {found.name}. `shelf_life` é o prazo do item como sai da loja, inteiro ou fechado; `storage`, como guardar. "
                            "Depois de aberto, cortado ou descongelado, o prazo é outro: se a ficha não o diz, você não sabe.")

    def _unknown(self, text: str, cited: str = "") -> list[str]:
        """Os alimentos que ele citou e a casa não conhece: os que a loja lê na fala e os que a IA aponta nela (``cited``)."""
        found, said = allergens.unknown_foods(text, _product_words()), allergens.words(text)
        for food in filter(None, map(str.strip, re.split(r"[,;]", cited))):
            plain = allergens.words(food)
            if plain and plain in said and not allergens.named_allergens(plain)[0] and not re.search(allergens.OTHER_RESTRICTION_RE, plain):
                found += [food] if not any(plain in allergens.words(one) or allergens.words(one) in plain for one in found) else []
        return found

    def _do_allergy(self, items: list | None = None, foods: str = "", undone: str = "") -> Outcome:
        """A resposta da casa, a mesma leitura do caminho de hoje (``commerce_read.safety``), sem redação da IA. A fala desta mensagem vai inteira, já
        sem o que é segredo: nem frase recortada, nem trecho de antes (``undone`` só diz que ele se desfez de algo)."""
        concern = for_team(self.said[-1])
        cited, foods = foods, lambda text: {name for name, _ in allergens.named_allergens(allergens.words(text))[0]}  # noqa: E731
        before = [text for ref, text in self.veil.known.items() if ref.startswith(RESTRICTION)]
        # A conversa não esquece, e a cozinha lê no pedido. Nem o que ele desfez some: a equipe lê as duas falas.
        cleared = self._cleared()
        if cleared and not before:
            return Outcome(True, says=DENIED, internal=True)
        lines = [for_team(line) for line in self.said[-1].splitlines() if line.strip()]  # cada mensagem dele; o segredo se procura na fala inteira
        parts = [part for line in (lines if " ".join(lines) == concern else [concern]) for part in re.split(r'[."]+\s*', line) if part]
        products = _product_words()
        # Só sai o trecho que é do pedido ("coloca 1 ratatouille também"): na dúvida, fica o que ele disse.
        kept = [part for part in parts if foods(part) or house_rules._entry_allergy(part) or _LIMIT.search(part) or not _other_clause(part, products)]
        self._restrict(("depois escreveu: " if undone or cleared else "") + "; ".join(kept or parts))
        if self.proven:
            session = self._cart()
            data = dict(session.data or {})
            self._save(session, {"order_notes": self._with_allergy(data)})
        if cleared:  # quem nega segue com o pedido: nem aviso, nem equipe; no pedido, a negativa fica ao lado do que ele contou antes
            return Outcome(True, says=DENIED, internal=True)
        # Só é assunto já respondido o alimento que a casa reconhece e de que já falou: o que ela não reconhece tem o texto dela e uma pessoa.
        new = self._unknown(concern, cited)
        told = foods(concern) and not new and foods(concern) <= foods(" ".join(before))
        if not items and told and (undone or not self.proven):
            return Outcome(True, says="Ele já leu a resposta da casa. Sem o número confirmado nada fica anotado para a equipe: se é grave, `call_person`."
                           if not self.proven else "Anotado: a equipe lê no pedido o que ele tinha dito e o que disse agora.", internal=True)
        if self.called and not items and not foods(concern) and not new:  # "sim, é alergia grave": a pessoa já foi chamada, e o aviso ele já leu
            return Outcome(True, says="Anotado, e a equipe já foi chamada.", internal=True)
        about_item = items and not foods(concern) and not new and not house_rules._entry_allergy(self.said[-1])  # "e a baguete, posso?" é da alergia que ele já contou
        asked = "; ".join([*before, concern]) if about_item else concern
        read = ShopmanCommerceRead(channel_ref=self.ctx.channel_ref, ownership=None, safety_language=allergens.AllergenLanguage())
        found = [getattr(read.safety(None, item, asked), "value", None) for item in ([items] if isinstance(items, str) else items) or [None]]
        if not all(found) or not found[0]["notice"]:
            return self._do_call_person("dúvida de alergia que a casa não responde por escrito")
        rows = []
        for one in found:
            if one["item_name"]:
                known = "CONCIERGE_ALLERGY_PRODUCT_DECLARED" if one["item_allergens"] else "CONCIERGE_ALLERGY_PRODUCT_UNDECLARED"
                rows.append(copy_message(known).replace("{product}", one["item_name"]).replace("{allergens}", one["item_allergens"] or ""))
        # Cada alimento citado tem resposta: o que as fontes da casa declaram, ou que ela não tem a informação.
        sources = [allergens.words(f"{one['notice']} {one['item_allergens'] or ''}") for one in found]
        cited = [*allergens.named_allergens(re.sub(allergens.PRODUCT_NAMES_RE, " ", allergens.words(asked)))[0], *((food, allergens.words(food)) for food in (self._unknown(asked) if about_item else new))]
        silent = [food for food, written in cited if not all(re.search(rf"\b(?:{written})", source) for source in sources)]
        silent += ["essa restrição"] if re.search(allergens.OTHER_RESTRICTION_RE, allergens.words(asked)) else []
        # O aviso inteiro ele já leu nesta conversa, e o alimento é o mesmo: agora, só o que é do item. Alimento novo recebe tudo de novo.
        again = self._warned and (told or about_item or new and not foods(concern)) and all(one["item_allergens"] for one in found if one["item_name"])
        rows += [] if again else [found[0]["notice"]]
        rows += [f"Sobre {allergens.join_names(silent)}, a casa não tem essa informação por escrito."] if silent else []
        if silent or not all(one["covered"] for one in found):  # a casa não declara nada sobre este alimento: responde uma pessoa
            person = self._do_call_person(f"alergia ou restrição: {concern}")
            return Outcome(True, says=person.says, handoff=person.handoff, verbatim="\n\n".join([*rows, person.verbatim]))
        if again:
            return Outcome(True, verbatim="\n\n".join(rows), says="Anotado: a equipe lê no pedido tudo o que você contou." if self.proven else "O aviso da casa continua valendo.",
                           facts={"note": "A casa já deu o aviso inteiro. Se ele desfez, refaça com `undone`; se é grave, `call_person`."})
        if self.called:  # quem oferece o que já fez confunde
            return Outcome(True, verbatim="\n\n".join(rows), internal=True, says="A casa respondeu com o texto dela, e a equipe já foi chamada.")
        rows.append(copy_message("CONCIERGE_ALLERGY_TEAM_OFFER"))
        return Outcome(True, verbatim="\n\n".join(rows), offer={"do": "call_person", "reason": f"alergia ou restrição: {self.veil.hide(concern)}"},
                       internal=True, says="A casa respondeu com o texto dela." + ("" if items else " Se ele falou de algum item do cardápio, refaça com `items`."))

    def _do_ask_cancel(self, order: str) -> Outcome:
        if (other := self._asking("cancel_order", order)):
            return other
        found = cancellation.self_cancellable(self.ctx.conversation, order_ref=order)
        if found is None:
            line = next((o["line"] for o in self.orders() if o["order_ref"] == order and o["stage"] == "cancelado"), "")
            return Outcome(False, says=line or self._not_cancelled(order), blocks=(Block("state", line),) if line else ())
        text = cancellation.question(found)
        return Outcome(True, says="Pergunta mostrada.", blocks=(Block("cancel", text, asks=True),), offer={
            "do": "cancel_order", "order": order, "request": self.veil.hide(self.said[-1]), "proof": text})

    def _do_cancel_order(self, order: str, request: str = "", proof: str = "") -> Outcome:
        if not proof:  # sem a prova do que ele leu, nada se cancela: pergunta
            return self._do_ask_cancel(order)
        result = cancellation._execute(self.ctx.conversation, {"order_ref": order, "request": self.as_written(request)[:300], "shown": proof})  # o porquê, nas palavras dele, fica no pedido
        if result.code == "stale":  # mudou entre o sim e o cancelamento: ele lê como está agora
            self._confirming.pop("cancel_order", None)
            return self._do_ask_cancel(order)
        if result.code != "cancelled":
            return Outcome(False, says=self._not_cancelled(order))
        return Outcome(True, says="Pedido cancelado.", verbatim=result.text)

    def _not_cancelled(self, order: str) -> str:
        from .subject_order import subject_order

        found = subject_order(self.ctx.conversation, order_ref=order).order if cancellation.may_cancel(self.ctx.conversation) else None
        return cancellation.why_not(found) if found else "Este pedido não se cancela por aqui; quem resolve é a equipe."

    def _asking(self, name: str, order: str) -> Outcome | None:
        """O sim vale para uma pergunta: com a de um pedido no ar nesta mensagem, a do outro espera, e ele fica sabendo."""
        first = self._confirming.setdefault(name, order)
        return None if first == order else Outcome(False, says=f"Primeiro o pedido {first}: depois da sua resposta, vejo o pedido {order}.")

    def _do_change_order(self, order: str, what: str, day: str = "", time: str = "", item: str = "", quantity: int = 0, address: str = "") -> Outcome:
        """A prévia da casa para mudar um pedido: nada muda até o cliente aceitar (``confirm_change``). Tudo o que ele pediu no mesmo pedido, nesta
        mensagem, sai numa prévia só, com o total de tudo; ``what="pending"``: a que ele já viu, relida como está agora."""
        if what == "pending":
            waiting = order_amendment.pending(self.ctx.conversation) or {}
            if waiting.get("order_ref") != order or not waiting.get("token"):
                return Outcome(False, says="A prévia que ele viu não vale mais. Mostre de novo.", internal=True)
            return self._change(order_amendment.propose(self.ctx.conversation, order_amendment.Request(**{**waiting["request"], "kind": waiting["kind"]}), order_ref=order))
        if (other := self._asking("confirm_change", order)):
            return other
        request = order_amendment.Request(
            {"schedule": order_amendment.RESCHEDULE, "add_item": order_amendment.ADD_ITEM, "remove_item": order_amendment.REMOVE_ITEM, "address": order_amendment.CHANGE_ADDRESS}[what],
            day=day, minutes=minutes(time), time_text=time, item=item if what == "add_item" else self.items.get(item, {}).get("name", item), qty=quantity, address=address)
        result = self._together(order, [*self._moving, request])
        if result.confirm_code:
            self._moving.append(request)
        elif result.why == "empty_order":  # pode ser uma troca: o que entra ainda vem
            self._moving.append(request)
            return Outcome(False, says="É o único item do pedido. Se é uma troca, mande também o que entra; se ele quer tirar só este, é `ask_cancel`.", internal=True)
        elif self._moving and not result.team:  # esta não cabe; as que ele já lê nesta mensagem continuam, e a recusa vai antes delas
            kept = self._change(self._together(order, self._moving))
            return replace(kept, blocks=(Block("change_refused", result.lead), *kept.blocks)) if kept.offer else kept
        return self._change(result)

    def _together(self, order: str, requests: list) -> order_amendment.Result:
        first, *more = requests
        return order_amendment.propose(self.ctx.conversation, replace(first, also=[each.args() for each in more]), order_ref=order)

    def _change(self, result) -> Outcome:
        text = "\n".join([result.lead, *result.lines])
        if result.confirm_code:
            return Outcome(True, says="Prévia mostrada.", offer={"do": "confirm_change"}, again={"order": result.order_ref, "what": "pending"},
                           blocks=(Block("change", f"{text}\n\nPosso mudar?", asks=True, read=f"{self.as_read(text)}\n\nPosso mudar?"),))
        if result.code not in {"applied", "already_applied"}:
            asked = self._do_ask_team(self.said[-1]) if result.team else Outcome(False)  # a frase da loja diz que chamou a equipe: chama
            return Outcome(False, says=text, verbatim=asked.verbatim, handoff=asked.handoff)
        return Outcome(True, says="Pedido mudado.", blocks=(
            Block("order", text, read=self.as_read(text)), *(Block("payment_code", code, alone=True, read=CODE) for code in result.copies)))

    def _do_confirm_change(self) -> Outcome:
        waiting = order_amendment.pending(self.ctx.conversation) or {}
        return self._change(order_amendment.confirm(self.ctx.conversation, str(waiting.get("code") or ""), channel_ref=self.ctx.channel_ref))

    def _tool(self, tool: str, args: dict) -> tuple[dict, str]:
        """Uma ferramenta de hoje, com o texto que a casa já escreve para o resultado dela."""
        result = tools.execute(tool, args, self.ctx)
        return result, str(tools.render_result(tool, result) if result.get("ok") else result.get("message") or "").strip()

    def _chose(self, method: str) -> bool:
        """A forma de pagamento é escolha dele: dita nesta fala, ou aceita na pergunta que ele acabou de ler."""
        words = {ref: set(allergens.words(label).split()) for ref, label in self.payments().items()}
        parts = [(set(allergens.words(part).split()), turn_truth.denies(part)) for part in re.split(r"[.!?,;:\n]|\bmas\b", self.said[-1])]
        named = [(ref, denied) for part, denied in parts for ref, label in words.items() if label & part]
        return any(ref == method and not denied for ref, denied in named) or not named and self.answer(self.said[-1]) != "no" and self._just_read(self.payments().get(method, method))

    def _do_pay_order(self, order: str, method: str = "") -> Outcome:
        if method:
            self._payment(method)
            now = next((((found.data or {}).get("payment") or {}).get("method") for found in Order.objects.filter(ref=order)), "")
            if method != now and not self._chose(method):
                return Outcome(False, says=f"Ele não pediu para trocar o pagamento para {self.payments().get(method, method)}: explique por que e pergunte antes.", internal=True)
        result, text = self._tool("repay_order", {"order_ref": order, "method": method})
        if not result.get("payable"):
            return Outcome(False, says=text)
        self.sent, codes = True, [str(a["value"]) for o in result["orders"] for a in o.get("actions") or [] if a.get("ref") == "copy_pix" and a.get("enabled") and a.get("value")]
        return Outcome(True, says="Pagamento mostrado.", blocks=(Block("order", "\n".join(x for x in (text, self._until(order)) if x), read="(o pagamento do pedido, com o código ou o link)"), *(Block("payment_code", code, alone=True, read=CODE) for code in codes[:1])))

    def _do_repeat_order(self, order: str) -> Outcome:
        from .subject_order import subject_order

        asked, session = "", self._session()
        if session is None or not session.items:  # o dia que ele tinha escolhido vale, se a loja ainda o aceita; senão, quem diz o dia é ele
            old = tools._parse_date(str(((getattr(subject_order(self.ctx.conversation, order_ref=order).order, "data", None) or {}).get("delivery_date")) or ""))
            try:
                self._day_first(old.isoformat()) if old else None
            except Refused:
                asked = f"Este pedido era para {day_words(old, timezone.localdate())}, e esse dia não dá mais. Para que dia seria?"
        result, text = self._tool("repeat_order", {"order_ref": order})
        if not result.get("cart"):
            return Outcome(False, says=text or "Este pedido não se monta de novo por aqui.")
        if not asked:
            return Outcome(True, says=result["lead"], blocks=self._cart_block())
        self._save(self._cart(), {"delivery_date": "", "delivery_time_slot": ""})
        bag = self._cart_block(dated=False)[0]  # sem dia: é o que se pergunta; a pergunta leva a sacola junto: a mensagem que pergunta não repete a sacola à parte
        return Outcome(True, says=result["lead"], blocks=(Block("asks", f"{bag.text}\n\n{asked}", asks=True, read=f"{bag.read}\n\n{asked}"),))

    def _do_send_link(self, page: str, order: str = "") -> Outcome:
        if page != "checkout" and not tools._full_authority(self.ctx):
            # Sem a prova completa o link não entra na conta de ninguém: vai o endereço público, ou o do próprio pedido.
            found = next((o["tracking_url"] for o in self.orders() if not order or o["order_ref"] == order), "") if page == "order" else tools.public_site_url(page)
            return Outcome(True, says="Link mostrado.", blocks=(Block("link", f"Abra por aqui: {found}", read="(o link da página)"),)) if found else Outcome(
                False, says="Não encontrei esse pedido.")
        result, text = self._tool("send_web_link", {"destination": page, "order_ref": order})
        return Outcome(True, says="Link mostrado.", blocks=(Block("link", text, read="(o link da página)"),)) if result.get("url") else Outcome(False, says=text)

    def _do_bring_site_cart(self) -> Outcome:
        result = tools.bring_site_cart(self.ctx)
        return Outcome(True, says="A sacola do site veio para cá.", blocks=self._cart_block()) if result.get("ok") else Outcome(
            False, says=str(result.get("message") or ""))

    def _do_discount(self, code: str = "") -> Outcome:
        """O cupom pelas mesmas portas da Loja, ou o arredondamento que a casa autoriza (``concierge/discount.py``): o valor e o texto são dela."""
        if code.strip().casefold() == "nenhum":
            session = self._cart()
            if not discount.is_given(session):
                return Outcome(False, says="A casa não deu desconto nesta conversa. Promoção e cupom que ele trouxe não se tiram por aqui.", internal=True)
            with self._ours():
                discount.withdraw(session, self.ctx.channel_ref)
            return Outcome(True, says="Desconto tirado. Um resumo já mostrado não vale mais: para fechar, `review` de novo.", internal=True, blocks=self._cart_block())
        if code := code.strip():
            if not re.search(rf"(?<!\w){re.escape(code)}(?!\w)", "\n".join(self.said), re.I):
                return Outcome(False, says="Ele não escreveu esse código. Pergunte qual é o cupom.", internal=True)
            session = self._cart()
            try:
                with self._ours():
                    cart_service.validate_and_apply_coupon(session_key=session.session_key, channel_ref=self.ctx.channel_ref, code=code,
                                                           customer=customer_by_ref(self.ctx.conversation.customer_ref or ""))
            except cart_service.CouponRejected:
                return Outcome(False, says=f"O cupom {code} não vale para esta compra.")
            return Outcome(True, says=f"Cupom {code} aplicado.", blocks=self._cart_block())
        given = discount.handle_request(conversation=self.ctx.conversation, channel_ref=self.ctx.channel_ref, customer_text=self.said[-1])
        if given.code != "granted":
            return Outcome(given.code == "already_given", says=given.text) if given.text else self._no_discount()
        self.gave = True
        return Outcome(True, says="Desconto aplicado. Um resumo já mostrado não vale mais: para fechar, `review` de novo.", internal=True,
                       verbatim=given.text, blocks=self._cart_block())

    def _no_discount(self) -> Outcome:
        """Por que a loja não deu: ela não soma desconto a item em promoção, ou nada cabe nesta sacola."""
        if not discount.may_grant(self.ctx.conversation):
            return Outcome(False, says="Por esta conversa eu não consigo dar desconto; quem pode decidir é a equipe.")
        promoted = self._promoted(build_cart(self.ctx.conversation.session_key, self.ctx.channel_ref))
        if not promoted:
            return Outcome(False, says="Nesta sacola não cabe desconto por aqui; quem pode decidir diferente é a equipe.")
        rows = "; ".join(f"{name} já está com {percent} de desconto ({promo})" for name, (promo, percent) in promoted.items())
        promotion, percent = (", ".join(dict.fromkeys(values)) for values in zip(*promoted.values(), strict=True))
        return Outcome(False, says=f"{rows}. A loja não soma outro desconto a item em promoção; quem pode decidir diferente é a equipe.",
                       facts={"percent": percent, "promotion": promotion})

    def _asked(self, words: str) -> str:
        """A pergunta inteira, nas palavras dele: a mensagem de onde a IA copiou, e a de agora, se ela não é só um sim ou não."""
        plain = lambda text: " ".join(text.split()).casefold()  # noqa: E731
        source = next((said for said in reversed(self.said) if plain(words) and plain(words) in plain(said)), self.said[-1])
        return source if source == self.said[-1] or self.answer(self.said[-1]) else f"{source}\n{self.said[-1]}"

    def _do_ask_team(self, words: str) -> Outcome:
        asked, told = self._asked(words), verification.current(self.ctx.conversation)
        if any("pedido" in mark and re.search(r"\d", said or "") and said in asked for marks in self.veil.marks for mark, said in marks):
            return Outcome(False, says="Este pedido não é dele, e de pedido de outra pessoa a loja não fala nem com a equipe por aqui. Diga isso a ele.", internal=True)
        # O cartão de hoje passa a pergunta por um redator que corta tudo depois de "pix"; aqui só sai o que é segredo.
        with self._ours(level=False):
            record = verification.open_for(self.ctx.conversation, asked, actor="concierge", redact=for_team)
        if not record:
            return self._do_call_person(asked)
        return Outcome(True, says="Pergunta enviada à equipe.", verbatim="" if told else f"Já perguntei à equipe e te respondo por aqui até {verification.promised_label(record)}.")

    called = False  # nesta fala, a equipe foi chamada

    def _do_call_person(self, reason: str) -> Outcome:
        self.called = True
        late = verification.expire(self.ctx.conversation)  # a hora prometida passou: ele sabe, e nenhuma outra se promete
        return Outcome(True, says="A equipe foi chamada.", handoff=for_team(reason) or "pedido do cliente",
                       verbatim=f"{LATE} {WITH_A_PERSON}" if late else WITH_A_PERSON)
