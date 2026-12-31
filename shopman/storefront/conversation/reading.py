"""A loja como o núcleo da conversa a lê: ``look``, só leitura.

Cada fato sai da projeção que o site mostra; aqui só se escreve a vista, que a IA lê e copia. Por isso a linha diz de
que item e de que dia fala, a frase da casa no meio dela não abre com maiúscula, e nada muda só porque o relógio andou.
Do que a loja guarda da pessoa, nada entra: a vista é montada pela lista do que entra, nunca pela retirada do que sobra.

``look`` roda várias vezes por turno e nunca grava. Prazo de pedido vencido quem resolve é a casca, antes do turno.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from functools import cached_property

from django.conf import settings
from django.utils import timezone
from shopman.orderman.models import Order
from shopman.utils.formatting import format_clock
from shopman.utils.monetary import format_money

from shopman.shop import product_options
from shopman.shop.attribute_defaults import ALERGENOS_CANONICOS
from shopman.shop.config import ChannelConfig
from shopman.shop.conversational import reference
from shopman.shop.conversational.kernel.contracts import Ask, Block, Json, Offer, Party, View
from shopman.shop.discount_spread import merged_for_display
from shopman.shop.models import Conversation, Shop
from shopman.shop.policies import dietary, no_set_time, slot_choice
from shopman.shop.policies.order_payment import conversation_payment_methods
from shopman.shop.policies.preorder_date import cart_day_change_refusal, chosen_day
from shopman.shop.projections import cart as carts
from shopman.shop.projections import catalog_context
from shopman.shop.projections.opening_hours import format_shifts
from shopman.shop.projections.order_tracking import build_tracking
from shopman.shop.projections.ready_promise import day_label_for
from shopman.shop.services import business_calendar as calendar
from shopman.shop.services import order_view_link, promotions, session_transfer, substitutes
from shopman.shop.services.auth import customer_by_ref
from shopman.shop.services.cart import LINE_NOTES_MAX_LENGTH, get_open_session
from shopman.shop.services.channel_policy import resolve_channel_policy
from shopman.shop.services.customer_orders import ACTIVE_STATUSES, customer_identity_filter, last_reorder_context
from shopman.shop.services.delivery_fiscal_identity import join_words
from shopman.shop.services.fulfillment_window import delivery_windows_for, hour_pair, slot_start, window_label
from shopman.shop.services.order_helpers import json_quantity
from shopman.shop.services.product_readiness import parse_clock
from shopman.storefront.concierge import address, service
from shopman.storefront.constants import MAX_CART_LINE_QTY, STOREFRONT_CHANNEL_REF
from shopman.storefront.presentation.account import FOOD_PREFERENCE_OPTIONS
from shopman.storefront.presentation.cart import CartProjection, build_cart
from shopman.storefront.presentation.catalog import build_catalog
from shopman.storefront.presentation.checkout import _delivery_windows, _pickup_slots
from shopman.storefront.presentation.order_tracking import present_tracking
from shopman.storefront.presentation.product_detail import build_product_detail
from shopman.storefront.presentation.public_information import build_public_faq
from shopman.storefront.presentation.shop_status import _shop_status
from shopman.storefront.presentation.status import payment_method_label

#: Ao cliente, o que não se vende agora diz sempre isto, sem motivo (``shop/omotenashi/unavailable.py``).
UNAVAILABLE = "não está disponível agora"
FOLLOW = "Acompanhe por aqui: {url}"
PAY_THERE = 'Para pagar, toque em "{label}" na página do pedido: {url}'        # o que só a página faz: a conversa não troca a forma de pagamento
DIRECTIONS = "Como chegar: {url}"

COUNT = {"int": [0, MAX_CART_LINE_QTY]}     # folgado: quem recusa a quantidade é a loja, pelo que o planejamento permite
WEEK_DAYS = 7           # os dias que a raiz já mostra com o horário
ORDERS = 10             # os pedidos que a pessoa pode apontar
SOMEONE = "o entregador"
SAYS = "A casa diz nesta mensagem, e você não repete"
NOT_AN_ORDER = "Esta sacola ainda não é um pedido: nada foi registrado."
NOTHING_ELSE = "A casa só informou isso. O que esta resposta não diz, a casa não sabe dizer."
ANSWERS = {"contains": "leva", "may_contain": "pode levar", "unknown": "não sei dizer se leva", "free": "a receita não leva"}
CONTACT = "a cozinha é compartilhada, e pode haver contato"
MODES = {"delivery": "entrega", "pickup": "retirada"}
#: Quando se cobra, pelo ``payment.timing`` do canal. No ``external`` quem cobra não é a loja, e não há o que dizer.
PAID = {"at_commit": "paga-se ao fazer o pedido, não na retirada nem na entrega", "post_commit": "paga-se antes da retirada ou da entrega"}
#: O que o horário da casa quer dizer, a quem dá uma hora depois do começo dele. Vale para o turno e para a meia hora de hoje.
STARTS = {"delivery": "a entrega chega depois que o horário começa, e a hora exata não se promete",
          "pickup": "o pedido fica pronto quando o horário começa, e a pessoa busca quando quiser depois disso, até a loja fechar"}
#: Até quando se cancela, e o que acontece com o que se pagou: a régua do botão da página (``policies/customer_cancellation``) e a dos Termos.
CANCELS = ("a pessoa cancela até o preparo começar, por aqui ou na página do pedido, e o que ela pagou volta inteiro pelo mesmo meio",
           "depois que o preparo começa, não se cancela, e ela pode falar com o responsável")
#: A página, enquanto falta pagar, só fala do pagamento. Nestes canais, pagar não basta: alguém da loja ainda aceita o pedido.
OWES = {"payment_pix_ready", "payment_card_ready", "payment_card_declined", "payment_retry"}
STAFFED = {"manual", "auto_cancel"}
UNDECIDED = ("entrega ou retirada a definir", "dia a definir", "horário a definir", "pagamento a definir")
#: O que a pessoa pode avisar que evita: o alérgeno, e a restrição da conta que a loja sabe responder.
AVOIDS = dict.fromkeys(ALERGENOS_CANONICOS) | {label.lower(): key for key, label in FOOD_PREFERENCE_OPTIONS if dietary.answerable([key])}
SUITS = {"contains": "não é", "may_contain": "pode não ser", "unknown": "não sei dizer se é", "free": "é"}
REMEMBERED = timedelta(hours=24)        # o silêncio que encerra o aviso de alergia
OTHER_PLACE = "outro endereço salvo"
SOON = "já"        # a hora de quem quer o mais cedo que der: quem a acha é a loja, com o relógio de agora
NO_HOUR = no_set_time.NO_SET_TIME["label"]
NO_SLOT = no_set_time.NO_SET_TIME["ref"]
PROMISE = "Avisamos assim que ficar pronto, dentro do expediente."        # o que se promete no lugar da hora
HOURLESS = f"{slot_choice.LARGE_ORDER_NO_SET_TIME.partition('.')[0]}. {PROMISE}"
WHERE = ("Qual é o endereço da entrega? Pode enviar a localização pelo WhatsApp ou escrever rua, número, bairro e CEP.",
         "Falta o endereço da entrega, e a casa o pergunta.")
#: Na conversa o código vai sozinho na mensagem seguinte. O que nasce depois chega pelo aviso de pagamento do pedido.
PIX_NEXT, PIX_LATER = "Mando o código Pix na próxima mensagem.", "Avisamos por aqui assim que ele estiver pronto."
UNREAD = " A pessoa não leu isto: se o dia que ela disse é esse mesmo, diga a ela."        # a recusa do dia, quando só a IA a leu
NO_PIX = "ainda não há código Pix, e nada foi pago: a casa o manda quando aceitar o pedido ou, na fila da fornada, quando a pessoa confirmar"
WHERE_AGAIN = "Pode escrever a rua, o número e o bairro da entrega, ou enviar sua localização?"
EVERYTHING = "tudo"


@dataclass
class _Page:
    """Uma vista em construção: para quem ela é, as linhas que a IA lê e o que a loja diz com as próprias palavras.
    ``customer`` é a conta de quem provou o número (``verified``), como a sessão do site; sem ela, ``None``."""

    talk: Conversation
    assurance: str
    customer: object | None = None
    cart: object | None = None
    lines: list[str] = field(default_factory=list)
    blocks: list[Block] = field(default_factory=list)
    ask: Ask | None = None
    _shown: tuple | None = None

    @property
    def verified(self) -> bool:
        return self.assurance == "verified"

    @property
    def channel(self) -> str:
        return self.talk.channel_ref

    @property
    def shown(self) -> CartProjection | None:
        """A sacola como o site a mostra, montada uma vez por sacola lida: a mudança põe outra no lugar."""
        if self.cart is None:
            return None
        if self._shown is None or self._shown[0] is not self.cart:
            self._shown = (self.cart, build_cart(channel_ref=self.channel, session=self.cart))
        return self._shown[1]

    @property
    def data(self) -> dict:
        """O rascunho, com a hora que vale agora. Se só serve "sem horário marcado", a loja não pergunta; se deixou de servir, sai."""
        data = (self.cart.data or {}) if self.cart else {}
        fits = open_windows(self) if data.get("delivery_date") else {}
        holds = not fits or (NO_HOUR in fits) == (data.get("delivery_time_slot") == NO_SLOT)
        return data if holds else {**data, "delivery_time_slot": NO_SLOT if NO_HOUR in fits else ""}

    def short(self, line) -> str:
        """Por que a linha não vai inteira no dia da sacola: até quanto dá, ou que não há. A IA e a pessoa leem o mesmo."""
        day = _date((self.cart.data or {}).get("delivery_date") or "")
        if line.is_available or not line.available_qty:
            return f"{line.name} {unavailable(day)}"
        if not day or day <= calendar.today():
            return f"De {line.name}, consigo até {units(line.available_qty, catalog_context.pack_sizes([line.sku]).get(line.sku))}"
        return cart_day_change_refusal(day_label=_label(day), items=[{"name": line.name, "available_qty": line.available_qty}])["title"]

    @cached_property
    def orders(self) -> list[Order]:
        return _orders_of(self.talk, self.assurance)

    def opens(self, order: Order) -> bool:
        """Se o pedido se abre inteiro, com link, e se cancela: a quem provou o número, ou a quem o fez nesta conversa."""
        return self.verified or born_here(self.talk, order)

    def add(self, of: str, *parts: str | None) -> None:
        """Uma linha: de quem ela fala e o que diz. Sem nada a dizer, não há linha."""
        text = "; ".join(part for part in parts if part)
        if text:
            self.lines.append(f"{of}: {text}")


class ShopReading:
    """``Store.look`` sobre a loja de verdade."""

    def look(self, who: Party, ref: str, args: Mapping[str, Json]) -> View:
        return self._view(open_page(Conversation.objects.get(pk=who.conversation), who), ref, args)

    def _view(self, page: _Page, ref: str, args: Mapping[str, Json]) -> View:
        show = {"": _root, "menu": _menu, "product": _product, "hours": _hours, "order": _order, "question": _question}
        offers = show[ref](page, **args)
        return View("\n".join(page.lines), tuple(page.blocks), offers or (), page.ask, "")


def open_page(talk: Conversation, who: Party) -> _Page:
    """Quem fala e a sacola que se abre a ele. A de conta só abre a quem provou o número, que muda de dono; a sem dono,
    nascida nesta conversa, abre a quem está nela."""
    page = _Page(talk, who.assurance)
    if page.verified and talk.customer_ref:
        page.customer = customer_by_ref(talk.customer_ref)
    cart = get_open_session(session_key=talk.session_key, channel_ref=talk.channel_ref) if talk.session_key else None
    data = (cart.data or {}) if cart else {}
    owner, born = (data.get("customer") or {}).get("ref") or "", (data.get("concierge") or {}).get("conversation_id")
    if page.verified and owner == talk.customer_ref if owner else born == talk.pk:
        page.cart = cart
    return page


def _root(page: _Page) -> tuple[Offer, ...]:
    day = _day_of_an_empty_cart(page)
    catalog = build_catalog(channel_ref=page.channel, session=page.cart, customer=page.customer, target_date=day)
    questions, shop, status = _questions(page.channel), Shop.load(), _shop_status()
    until, opens = status["closes_at"], status["next_opening"]
    page.add(shop.brand_name or shop.name, "aberta agora" if status["is_open"] else "fechada agora",
             until and f"até as {format_clock(until)}" if status["is_open"] else opens and f"abre {opens}")
    for ahead in range(WEEK_DAYS):
        _day(page, calendar.today() + timedelta(days=ahead))
    _cart(page)
    _receiving(page)
    _yours(page)

    items, listed = {item.sku: item for item in catalog.items}, set()
    page.lines.append(f"Cardápio de {_label(day) if day else 'hoje'}, sem preço. O preço e os outros dias estão em menu e em product:")
    for section in catalog.sections:
        fresh = [sku for sku in section.skus if sku not in listed] if not section.is_dynamic else []
        if fresh:
            page.lines.append(f"[{section.category.name if section.category else section.label}]")
        for sku in fresh:
            picks = (f"{_inside(group['label'])}: " + ", ".join(
                _inside(option["label"]) + ("" if option["available"] else f" ({UNAVAILABLE})") for option in group["options"])
                for group in items[sku].option_groups)
            page.add(items[sku].name, _inside(items[sku].short_description), *picks, _promised(items[sku]) if day else _sold(items[sku]))
        listed.update(fresh)

    _ask_where(page)
    day, groups = {"text": 10}, [EVERYTHING, *(section.category.ref for section in catalog.sections if section.category)]
    mine, again = [order.ref for order in page.orders], any(map(page.opens, page.orders))
    return (
        _look("menu", "Preço e disponibilidade de um grupo do cardápio num dia, AAAA-MM-DD. Os próximos dias: " + "; ".join(
            f"{_label(ahead)} é {ahead}" for ahead in (calendar.today() + timedelta(days=days) for days in range(WEEK_DAYS))) + ".",
              {"group": {"enum": groups}, "day": day}),
        _look("product", "Tudo de um item: preço, quando tem, ingredientes, alérgenos, opções e conservação. O código de cada item: "
              + "; ".join(f"{sku} é {item.name}" for sku, item in items.items()) + ".",
              {"sku": {"enum": list(items)}}),
        _look("hours", "Se a casa abre num dia, e a que horas, AAAA-MM-DD.", {"day": day}),
        *([_look("order", "Como está um pedido desta pessoa, em andamento ou já encerrado." + (
            ' send link manda de novo o link e o código Pix, se ele ainda vale: só quando ela os pede ou diz que não chegaram; senão, "".' if again else ""),
                 {"order": {"enum": mine}, **({"send": {"enum": ["", "link"]}} if again else {})})] if mine else []),
        *([_look("question", "A resposta da casa a uma destas perguntas, e só a elas: " + "; ".join(
            f"{item.ref}: {item.question}" for item in questions), {"about": {"enum": [item.ref for item in questions]}})]
          if questions else []),
        *_acts(page, items),
    )


def _look(ref: str, what: str, args: Mapping[str, Json]) -> Offer:
    return Offer(ref, "look", what, args, True, "", asks=False)


def _act(ref: str, what: str, /, *, sets: Iterable[str] = (), **args: Json) -> Offer:
    """``sets``: quais argumentos são o resultado. Os outros são o alvo; o que se fez nele não se refaz no turno."""
    return Offer(ref, "act", what, args, True, "", asks=False, sets=tuple(sets))


def _acts(page: _Page, items: Mapping) -> list[Offer]:
    """O que se pode mudar. Toda oferta declara o resultado, e "" mantém o que já está. O item com escolhas entra pela oferta
    dele, que as diz, como no site; pela geral, que não as diz, só diminui ou sai."""
    kinds, skus, lines = resolve_channel_policy(page.channel).fulfillment_types, list(items), lines_of(page.cart)
    twins, held = [name for name in lines if name not in skus], {line["sku"] for line in lines.values()}
    return [
        _act("put", "Quanto deste item fica na sacola, contando os que já estão. Zero tira. Vários, com o dia e o endereço, vão no mesmo passo.",
             sets=["total_in_cart"], sku={"enum": [sku for sku in skus if sku in held or not items[sku].option_groups]}, total_in_cart=COUNT),
        *(_act(f"put:{sku}", " ".join([f"Quanto de {item.name}, com exatamente estas escolhas, fica na sacola. Zero tira.", *(
            f"{group['label']}: só o que a pessoa pediu; o resto fica sem, e não se pergunta." for group in item.option_groups if not group["min"])]),
               sets=["total_in_cart"], total_in_cart=COUNT, **_picks(item.option_groups)) for sku, item in items.items() if item.option_groups),
        *_changes(page),
        _act("receive", 'Como a pessoa recebe e paga. mode se registra assim que a pessoa diz ("pra entregar", "pra retirar"), mesmo sem '
             'endereço, dia ou hora, menos a entrega num lugar que a casa não atende. day é AAAA-MM-DD. time é a hora em que a pessoa quer '
             'receber, dita ou aceita por ela, HH:MM ("10 e meia" é 10:30), mesmo que a casa não marque essa hora: a casa acha o horário e diz '
             'se não serve; ou "já", se ela quer para já, o mais cedo que der ou qualquer hora: a casa acha o primeiro. Não vai na observação. '
             'A hora em que o item fica disponível não é pedido dela. place é um endereço salvo dela. "" mantém o que está.',
             sets=["mode", "day", "time", "place", "pay"],
             mode={"enum": ["", *kinds]}, day={"text": 10}, time={"text": 5}, place={"enum": ["", *places(page)]},
             pay={"enum": ["", *conversation_payment_methods(page.channel)]}),
        *([_act("address", 'O endereço que a pessoa escreveu, mesmo só a rua ou só o CEP: a casa o anota, completa pelo mapa e mostra o que '
                'falta. text "" mantém a rua e troca só o resto; complement aceita "sem complemento".',
                sets=["text", "number", "neighborhood", "complement"],
                text={"text": 200}, number={"text": 20}, neighborhood={"text": 60}, complement={"text": 60})]
          if "delivery" in kinds else []),
        _act("note", "Anota a observação do pedido, da entrega ou de um item, com as palavras da pessoa, no lugar da que houver.",
             sets=["text"], about={"enum": ["pedido", "entrega", *skus, *twins]}, text={"text": LINE_NOTES_MAX_LENGTH}),
        *([_act("forget_note", "Apaga uma observação já anotada.", noted={"enum": list(noted)})] if (noted := notes(page.cart)) else []),
        _act("allergy", 'Anota o que a pessoa avisa que ela, ou quem vai comer, evita; não é para pergunta. whose "" é ela mesma; senão, '
             'quem é, como ela o chama ("meu filho"). words é o trecho em que ela avisou, copiado da mensagem.',
             sets=["words"], about={"enum": list(AVOIDS)}, whose={"text": 40}, words={"text": 200}),
        *forgets([named(one) for one in avoided(page.talk)]),
        *([_act("bring", "Traz para cá a sacola aberta no site.", cart={"enum": [there.offer_id]})] if (there := site_cart(page)) else []),
    ]


def _changes(page: _Page) -> list[Offer]:
    """Trocar as escolhas do que está na sacola, uma oferta por produto. Tudo é resultado: a linha trocada muda de nome, e
    a mesma fala trocaria a outra."""
    mine: dict[str, dict[str, dict]] = {}
    for name, line in lines_of(page.cart).items():
        mine.setdefault(line["sku"], {})[name] = line
    groups = {sku: catalog_context.option_groups(product) for sku, product in catalog_context.products_by_sku(list(mine)).items()} if mine else {}
    asked = {sku: {**({"which": {"enum": [*lines]}} if len(lines) > 1 else {}), "how_many": {"int": [1, MAX_CART_LINE_QTY]}, **_picks(groups[sku])}
             for sku, lines in mine.items() if groups.get(sku)}
    return [_act(f"change:{sku}", f"Troca as escolhas de {join_words([line['name'] for line in mine[sku].values()])}, que já está na sacola. "
                 "how_many é quantos mudam.", sets=args, **args) for sku, args in asked.items()]


def _picks(groups: Iterable[Mapping]) -> dict[str, Json]:
    """As escolhas de um produto como argumentos: cada valor diz sozinho o que é ("com ovo frito")."""
    args: dict[str, Json] = {}
    for group in groups:
        named = choices((option["ref"], option["label"]) for option in group["options"])
        args |= {group["ref"]: {"enum": [*([] if group["min"] else [f"sem {_inside(group['label'])}"]), *named]}} if group["max"] == 1 else {
            f"{group['ref']}_{ref}": {"enum": [f"com {_inside(label)}", f"sem {_inside(label)}"]} for label, ref in named.items()}
    return args


def forgets(noted: list[str]) -> list[Offer]:
    return [_act("forget_allergy", "Apaga um aviso já anotado, que a pessoa disse que não vale.", noted={"enum": noted})] if noted else []


def lines_of(cart) -> dict[str, dict]:
    """As linhas da sacola pelo nome com que se apontam: o SKU, e a escolha junto se o item está nela duas vezes."""
    lines = {line["line_id"]: line for line in merged_for_display(list(cart.items) if cart else []) if line["sku"] != "__DELIVERY_FEE__"}
    skus = [line["sku"] for line in lines.values()]
    return {name: lines[key] for name, key in choices((key, line["sku"] if skus.count(line["sku"]) == 1 else (
        f"{line['sku']}: {product_options.summary(product_options.line_options(line)) or 'sem escolhas'}")) for key, line in lines.items()).items()}


def notes(cart) -> dict[str, str]:
    """As observações que há, por inteiro ("observação do pedido"), e de que é cada uma, como ``note`` a aponta."""
    data = (cart.data or {}) if cart else {}
    where = data.get("delivery_address_structured") or {}
    return {**({"observação do pedido": "pedido"} if data.get("order_notes") else {}),
            **({"observação da entrega": "entrega"} if where.get("delivery_instructions") else {}),
            **{f"observação de {line['name']}{about.removeprefix(line['sku'])}": about
               for about, line in lines_of(cart).items() if (line.get("meta") or {}).get("notes")}}


def choices(options: Iterable[tuple[str, str]]) -> dict[str, str]:
    """Cada referência pelo rótulo com que se aponta; se duas têm o mesmo, pelo rótulo com a referência."""
    options = list(options)
    labels = [label for _ref, label in options]
    return {label if labels.count(label) == 1 else f"{label} ({ref})": ref for ref, label in options}


def window_for(day: date, hour: time) -> tuple[str, str]:
    """O horário da casa em que cai a hora que a pessoa disse, ou por que ela não serve; nenhum dos dois se o dia já não tem horário.
    A meia hora de hoje é a que contém a hora; "a partir das" é o último que começa até ela. O expediente é o do dia, com as exceções."""
    grid, shifts = delivery_windows_for(day), calendar.shifts_for(day)
    if not grid:
        return "", ""
    if shifts and not any(opens <= hour < closes for opens, closes in shifts):
        when, first, last = "hoje" if day == calendar.today() else "nesse dia", shifts[0][0], shifts[-1][1]
        why = f"abrimos {_at(first)}" if hour < first else f"fechamos {_at(last)}" if hour >= last else f"atendemos das {format_shifts(shifts)}"
        return "", _joined(f"{_at(hour)} não conseguimos: {when} {why}")
    starts = {start: window["ref"] for window in grid if (start := slot_start(window)) and start <= hour
              and not ((pair := hour_pair(window["ref"])) and hour >= pair[1])}
    return (starts[max(starts)], "") if starts else ("", _joined(f"{_at(hour)} não conseguimos"))


def said_hour(data: Mapping) -> time | None:
    """A hora que a pessoa disse, enquanto o dia e o horário da sacola são os de quando ela a disse; sem dia ainda, ela espera por ele."""
    said = data.get("delivery_time_said") or {}
    same = (said.get("date"), said.get("slot")) == (data.get("delivery_date") or "", data.get("delivery_time_slot") or "")
    return parse_clock(said.get("time")) if same else None


def by_house(data: Mapping) -> bool:
    """Se o horário da sacola foi a casa que pôs, por ser o único: ``delivery_time_said`` sem hora, porque ninguém a disse."""
    said = data.get("delivery_time_said") or {}
    return said.get("time") == "" and (said["date"], said["slot"]) == (data.get("delivery_date"), data.get("delivery_time_slot"))


def exact(data: Mapping) -> str:
    """A hora dita, quando o horário da casa não a diz sozinho: "vem às 10h30", com "a partir das 9h"."""
    hour = said_hour(data)
    if hour is None or hour == slot_start({"ref": data.get("delivery_time_slot")}):
        return ""
    return f"vem {_at(hour)}" if data.get("fulfillment_type") == "pickup" else f"pediu por volta d{_at(hour).replace('à', 'a')}"


def _at(hour: time) -> str:
    return f"{'à' if hour.hour == 1 else 'às'} {format_clock(hour)}"


def _starts(ref: str, label: str) -> str:
    """O horário pela hora em que começa: "14h30 às 15h" e "15h às 15h30" trazem as duas as 15h, e "às 15h" ficava com dois."""
    pair = hour_pair(ref)
    return f"{format_clock(pair[0])} (até {format_clock(pair[1])})" if pair else label


def open_windows(page: _Page) -> dict[str, str]:
    """Os horários que servem para esta sacola no dia dela, e a referência de cada um: os que o checkout do site deixa escolher."""
    data, cart = page.cart.data or {}, page.shown
    grid = _delivery_windows if data.get("fulfillment_type") == "delivery" else _pickup_slots
    return {_starts(window.ref, window.label): window.ref for window in grid(
        cart, delivery_date=data.get("delivery_date") or "", channel_ref=page.channel)[0] if window.enabled}


def places(page: _Page) -> dict[str, object]:
    """Os endereços salvos pelo apelido. Sem apelido, a IA lê só que existe: a rua fica com a loja."""
    found: dict[str, object] = {}
    for saved in address.saved_addresses(page.customer.ref) if page.customer else ():
        tag = address.saved_tag(saved) or OTHER_PLACE
        found[tag if tag not in found else f"{tag} {len(found) + 1}"] = saved
    return found


def site_cart(page: _Page) -> session_transfer.TransferOffer | None:
    """A sacola que a conta desta pessoa tem aberta no site, como está agora, se a loja deixa trazê-la (``transfer_enabled``)."""
    found = carts.open_elsewhere(page.customer.ref, page.channel) if page.customer and service.config().get("transfer_enabled") is True else ()
    return next((session_transfer.offer(entry.channel_ref, entry.session_key, page.channel, customer_ref=page.customer.ref, actor="concierge")
                 for entry in found if entry.channel_ref == STOREFRONT_CHANNEL_REF), None)


def _ask_where(page: _Page) -> None:
    """Entrega sem endereço: a pergunta que recebe a localização. O endereço salvo se oferece antes de perguntar."""
    data = (page.cart.data or {}) if page.cart else {}
    if data.get("fulfillment_type") != "delivery" or data.get("delivery_address"):
        return
    names = places(page)
    told = (address.saved_offer(list(names.values())), f"A casa pergunta se entrega em {next(iter(names))}.") if names else WHERE
    if page.talk.messages.filter(role="assistant", text__contains=told[0], created_at__gte=page.cart.opened_at).exists():
        told = (WHERE_AGAIN, WHERE[1])
    page.ask = Ask(f"location:{page.cart.session_key}", "sealed:location", Block(*told), (), "")


def terms(data: Mapping) -> list[str]:
    """Como a pessoa recebe e paga, na ordem de ``UNDECIDED``; "" no que falta decidir."""
    day, slot, method = data.get("delivery_date"), data.get("delivery_time_slot"), (data.get("payment") or {}).get("method")
    return [MODES.get(data.get("fulfillment_type"), ""), _label(_date(day)) if day else "",
            _inside(window_label(slot, for_customer=True)) if slot else "", f"pagamento {payment_method_label(method)}" if method else ""]


def heard_since(talk: Conversation) -> datetime:
    """Quando começou o trecho de conversa que ainda vale: depois do último silêncio de 24 horas."""
    start = now = timezone.now()
    for heard in talk.messages.order_by("-created_at").values_list("created_at", flat=True).iterator():
        if start - heard > REMEMBERED:
            break
        start = heard
    return min(start, now - REMEMBERED)


def avoided(talk: Conversation) -> list[dict[str, str]]:
    """O que a pessoa avisou neste trecho de conversa, ``{about, whose, words, at}``. ``whose`` vazio é ela mesma."""
    noted = (talk.flags or {}).get("avoids")
    since = heard_since(talk) if noted else None
    return [one for one in noted or () if datetime.fromisoformat(one["at"]) >= since]


def named(one: Mapping[str, str]) -> str:
    """Um aviso por inteiro, o que se evita e quem: "alergia a ovos (meu filho)"."""
    return f"{'restrição:' if AVOIDS[one['about']] else 'alergia a'} {one['about']}" + (f" ({one['whose']})" if one["whose"] else "")


def suits(lines: Iterable[dict], avoids: Iterable[str]) -> list[tuple[str, str, str]]:
    """(item, o que se evita, a resposta da casa) de cada linha: a receita, o que vem junto e as escolhas dela."""
    lines, avoids = list(lines), list(dict.fromkeys(avoids))
    parts = catalog_context.line_labels([(line["line_id"], line["sku"], product_options.own_options(product_options.line_options(line)))
                                         for line in lines], whole=True) if avoids else {}
    return [(line["name"], about, dietary.read(AVOIDS[about] or about, parts.get(line["line_id"], ())).answer) for about in avoids for line in lines]


def suited(about: str, answer: str) -> str:
    return f"{(SUITS if AVOIDS[about] else ANSWERS)[answer]} {about}"


def _cart(page: _Page) -> None:
    """A sacola do site. Do endereço, só que existe: a rua fica com a loja. Do desconto, só o nome do cupom: o motivo
    que a equipe escreve é livre, e pode falar da pessoa."""
    cart = page.shown
    avoids = avoided(page.talk)
    page.add("A pessoa avisou que evita", ", ".join(f"{one['about']}" + (f" ({one['whose']})" if one["whose"] else "") for one in avoids))
    if cart is None or cart.is_empty:
        page.add("Sacola", "vazia")
        if page.data.get("delivery_date") and not chosen_day(page.data["delivery_date"])[1]:
            page.add("Recebimento da sacola", *_receipt_terms(page.data))
        return
    data = page.data
    slot = data.get("delivery_time_slot")
    coupon = f"Cupom {cart.coupon_code}"
    for line in cart.items:
        waiting = line.is_awaiting_confirmation or line.is_ready_for_confirmation
        page.add(
            f"Na sacola, {json_quantity(line.qty)} {line.name}", line.line_total_display,
            None if line.is_available or waiting else page.short(line),
            _inside((slot != NO_SLOT and line.promise.text) if line.promise else line.planned_for_notice or line.waitlist_notice),        # a hora é a da sacola
            "com observação" if line.notes else None,
        )
    for name, about, answer in suits(lines_of(page.cart).values(), (one["about"] for one in avoids)):
        page.add(f"Na sacola, {name}", suited(about, answer))
    delivery = data.get("fulfillment_type") == "delivery"
    short = cart.minimum_order_progress or (delivery and cart.delivery_minimum_progress)
    page.add("Sacola inteira", *(f"{coupon if row.label == coupon else 'desconto'} {row.amount_display}" for row in cart.order_discount_lines),
             f"total {cart.grand_total_display}")
    page.lines.append(NOT_AN_ORDER)
    if short:        # o total ao lado do que falta parecia a conta: ele tem a taxa, e o mínimo não a conta
        page.add("Pedido mínimo da sacola", f"contam só os itens, sem taxa nem cupom: {_money(short.minimum_q - short.remaining_q)} de "
                 f"{_money(short.minimum_q)}", f"faltam {_money(short.remaining_q)}")
    page.add("Recebimento da sacola", *_receipt_terms(data), "com observação no pedido" if data.get("order_notes") else None)
    if data.get("delivery_date") and not slot:
        page.add(f"Horários que servem para a sacola, {terms(data)[1]}", ", ".join(open_windows(page)), STARTS.get(data.get("fulfillment_type")))
    page.add("Hora desta sacola", slot == NO_SLOT and _inside(HOURLESS.rstrip(".")))
    if delivery:
        where = data.get("delivery_address_structured") or {}
        page.add("Entrega da sacola", placed(where) if where or data.get("delivery_address") else None,        # sem ele, quem diz é a pergunta
                 "esse endereço está fora da área de entrega" if cart.delivery_zone_error
                 else cart.delivery_fee_display and f"taxa {cart.delivery_fee_display}")


def _receipt_terms(data: Mapping) -> list[str]:
    return [*(told or pending for told, pending in zip(terms(data), UNDECIDED, strict=True)), *([f"a pessoa {hour}"] if (hour := exact(data)) else [])]


def _day_of_an_empty_cart(page: _Page) -> date | None:
    """O dia que a pessoa já escolheu e ainda não encheu: é dele o cardápio que a mesa mostra. Hoje, e o dia que não serve, não contam."""
    return chosen_day(page.data.get("delivery_date"))[0] if page.shown is None or page.shown.is_empty else None


def placed(where: Mapping) -> str:
    """O endereço como a IA o lê: que está inteiro, ou o que falta dele. A rua fica com a loja."""
    gaps = address.missing_words(where) + ([] if "complement" in where else ["o complemento, se tiver"])
    return f"do endereço, só falta {join_words(gaps)}" if gaps else "endereço completo"


def _receiving(page: _Page) -> None:
    kinds = resolve_channel_policy(page.channel).fulfillment_types
    page.add("Formas de receber", ", ".join(MODES[kind] for kind in kinds))
    page.add("Formas de pagar por aqui", ", ".join(payment_method_label(method) for method in conversation_payment_methods(page.channel)),
             PAID.get(ChannelConfig.for_channel(page.channel).payment.timing))
    page.add("Cancelamento de um pedido feito", *CANCELS)
    if "delivery" not in kinds:
        return
    minimum = carts.build_delivery_minimum_progress(0, page.channel)
    free = free_delivery(page)
    reach, spared = promotions.delivery_reach()
    page.add(
        "Entrega", reach and f"até {json_quantity(reach)} km da loja".replace(".", ","), spared and f"não entrega: {', '.join(spared)}",
        not (page.cart and page.cart.data.get("delivery_address")) and "a área e a taxa dependem do endereço, com número, na sacola",
        f"pedido mínimo {_money(minimum.minimum_q)}" if minimum else None,
        f"grátis a partir de {_money(free.threshold_q)}" if free else None,
    )


def free_delivery(page: _Page) -> carts.FreeDeliveryProgressProjection | None:
    """A partir de quanto a entrega sai grátis para esta pessoa: com isto, a taxa depende da sacola."""
    groups = page.customer.price_tiers.values_list("ref", flat=True) if page.customer else ()
    return carts.build_free_delivery_progress(0, page.channel, price_tier_refs=groups)


def _yours(page: _Page) -> None:
    """O que a loja sabe do que a pessoa já fez aqui: os pedidos, a sacola do site e o último pedido."""
    for order in page.orders:
        if order.status in ACTIVE_STATUSES:
            _told, read, shown = _sentence(order)
            waits_code = shown.promise.payment_method == "pix" and not shown.promise.pix_copy_paste
            page.add(f"Pedido em andamento {order.ref}", read, waits_code and NO_PIX)
    if page.customer is None:
        return
    for entry in carts.open_elsewhere(page.customer.ref, page.channel):
        where = "no site" if entry.channel_ref == STOREFRONT_CHANNEL_REF else "em outro canal"
        page.add(f"Outra sacola aberta desta pessoa, {where}", carts.items_phrase(entry))
    _ref, items = last_reorder_context(customer_uuid=page.customer.uuid, min_days=0)
    page.add("O último pedido desta pessoa, para sugerir só como pergunta",
             ", ".join(f"{json_quantity(item.get('qty') or 0)} {item.get('name')}" for item in items or ()))


def _menu(page: _Page, group: str, day: str) -> None:
    target, refusal = chosen_day(day)
    if refusal:
        page.lines.append(refusal + received(_date(day)) + (UNREAD if _date(day) else ""))
        return
    catalog = build_catalog(channel_ref=page.channel, collection_ref=None if group == EVERYTHING else group,
                            session=page.cart, customer=page.customer, target_date=target)
    items = {item.sku: item for item in catalog.items}      # o site repete o item em cada grupo dele
    sizes = catalog_context.pack_sizes(list(items))
    for sku, item in items.items():
        _offered(page, item, target, sizes.get(sku))


def _product(page: _Page, sku: str) -> None:
    item = build_product_detail(sku=sku, channel_ref=page.channel, session=page.cart, customer=page.customer)
    if item is None:        # saiu do canal entre a mesa e o pedido
        known = catalog_context.products_by_sku([sku], only_published=False).get(sku)
        page.add(known.name if known else "Este item", UNAVAILABLE)
        return
    name = item.name
    size = catalog_context.pack_sizes([sku]).get(sku)
    _offered(page, item, None, size)
    page.add(name, _inside(item.short_description),
             _inside(item.long_description) if item.long_description != item.short_description else None)
    page.add(name, item.unit_weight_label, item.approx_dimensions_label, _inside(item.made_to_order_label),
             f"porção: {item.allergen.serves}" if item.allergen and item.allergen.serves else None)
    page.add(f"{name} vem com", ", ".join(f"{part.qty_display} {part.name}".strip() for part in item.components),
             size and f"1 pacote são {size}, 2 são {2 * size}, 3 são {3 * size}")
    for group in item.option_groups:
        page.add(f"{name}, {group['label']}, escolher de {group['min']} a {group['max']}", ", ".join(
            option["label"] + (f" (mais {_money(option['price_q'])})" if option["price_q"] else "")
            + ("" if option["available"] else f" ({UNAVAILABLE})") for option in group["options"]))
    page.add(f"{name}, ingredientes", ", ".join(map(_inside, (item.ingredients_text or "a casa não informou").split(", "))))
    _allergens(page, item)
    if item.conservation:
        page.add(f"{name}, conservação", _inside(item.conservation.shelf_life_label), _inside(item.conservation.storage_tip))
    if item.nutrition:
        energy = item.nutrition.energy_kcal_display
        page.add(f"{name}, informação nutricional de {item.nutrition.serving_size_display}", energy and f"{energy} kcal",
                 *(f"{_inside(row.label)} {row.value_display} {row.unit}" for row in item.nutrition.rows))
    if not item.can_add_to_cart:
        other = _instead(page, sku)
        page.add(f"No lugar de {name}", f"a casa tem {other['name']}" if other else "a casa não tem outro parecido")


def _offered(page: _Page, item, day: date | None, size: int | None) -> None:
    """O item num dia, numa linha só: o preço, quando está disponível, com a frase da loja, e quantos dá. O motivo de não
    estar nunca chega aqui. Num dia escolhido, a loja só diz a hora de quem não está disponível desde a abertura."""
    final, listed = item.quote.final_unit_price_q, item.quote.list_unit_price_q
    page.add(f"{item.name}, {_label(day or calendar.today())}",
             _money(final) + (f", em promoção (era {_money(listed)})" if final < listed else ""),
             _sold(item, day),
             f"dá para pedir até {units(item.available_qty, size)}" if item.can_add_to_cart and item.available_qty is not None else None)


def _sold(item, day: date | None = None) -> str:
    """Quando o item está disponível, com a frase do cartão do site; ou que não está."""
    said = f"{'disponível ' if day and item.promise else ''}{_inside(item.promise.text if item.promise else item.availability_label)}".strip()
    return said if item.can_add_to_cart else unavailable(day)


def _promised(item) -> str:
    """O mesmo no cardápio de outro dia, sempre com o dia e a hora: lida sozinha, a linha não pode parecer de hoje."""
    promise = item.can_add_to_cart and item.promise
    return f"disponível {promise.day_label}, a partir das {format_clock(time.fromisoformat(promise.ready_at))}" if promise else UNAVAILABLE


def _allergens(page: _Page, item) -> None:
    """Uma resposta por alérgeno, e ela vale para o que a pessoa vai comer: a receita, o que vem junto e a pior das
    escolhas obrigatórias. O adicional se diz à parte. O "não leva" fala da receita, com o contato na mesma linha; o
    aviso inteiro da cozinha é a resposta da casa a ``allergens``.
    """
    products = catalog_context.products_by_sku([item.sku, *(part.sku for part in item.components)], only_published=False)
    labels = catalog_context.label_attributes_by_sku(list(products.values()), with_recipe=True)
    options = catalog_context.option_labels([products[item.sku]])

    def told(parts: list, recipe: list) -> list[str]:
        """O que estas partes levam, do que mais pesa ao que menos pesa; a escolha que muda a resposta vem dita."""
        groups: dict[str, list[str]] = {}
        for name in names:
            whole, bare = (dietary.read(name, some).answer for some in (parts, recipe))
            groups.setdefault(whole, []).append(name if whole == bare else f"{name} (conforme a escolha)")
        contact = [CONTACT] if "free" in groups and item.trace_notice else []
        return [f"{ANSWERS[whole]} {', '.join(groups[whole])}" for whole in ANSWERS if whole in groups] + contact

    comes = [(label, None) for label in labels.values()]
    names = dict.fromkeys((*ALERGENOS_CANONICOS, *(name for label, _diet in (*comes, *options.values())
                                                   for name in (*label["allergens"], *label["allergens_may_contain"]))))
    must = [part for key, part in options.items() if key[1] in {group["ref"] for group in item.option_groups if group["min"]}]
    page.add(f"{item.name}, dieta declarada da receita, sem contar escolhas", ", ".join(labels[item.sku]["dietary_info"]))
    page.add("Alérgenos", "a casa só fala deles a quem pergunta ou avisa", item.trace_notice and
             "o aviso inteiro da cozinha é a resposta de question com allergens")
    page.add(f"{item.name}, alérgenos", *told(comes + must, comes))
    for (_sku, _group, option), part in options.items():
        page.add(f"{item.name}, alérgenos só da escolha {option}", *told([part], [part]))


def unavailable(day: date | None) -> str:
    """Que o item não dá, sem o motivo: agora ou, se a pessoa quer outro dia, nesse dia."""
    return f"não está disponível para {_label(day)}" if day and day > calendar.today() else UNAVAILABLE


def _instead(page: _Page, sku: str, day: date | None = None) -> dict | None:
    """Um substituto só, da mesma função, que dá para pedir em ``day`` ou, sem ele, no dia da sacola."""
    day = day or (date.fromisoformat(page.shown.day.date) if page.shown and page.shown.day else None)
    found = substitutes.find(sku, channel=page.channel, target_date=day)
    rows = [row for row in found if row["can_order"]]
    entries = {entry.ref: entry for entry in reference.catalog_entries([sku, *(row["sku"] for row in rows)])}
    return next((row for row in rows if not reference.alike_only_in_size(entries[sku], entries[row["sku"]])), None)


def _hours(page: _Page, day: str) -> None:
    if (target := _date(day)) is None:
        page.lines.append("O dia não foi entendido: a loja lê AAAA-MM-DD")
        return
    if (ahead := (target - calendar.today()).days) < 0:
        page.lines.append(f"Esse dia já passou, e o horário dele não vale.{received(target)}")
        return
    _day(page, target)
    if not calendar.is_open_on(target):
        for reopens in calendar.available_dates(max_count=1, horizon_days=60, now=datetime.combine(target, time.max, calendar.shop_timezone())):
            _day(page, reopens, "Volta a abrir")
    page.lines += [received(target).strip()] if ahead >= WEEK_DAYS else []


def _day(page: _Page, day: date, of: str = "Horário de") -> None:
    """Um dia do calendário vivo: os turnos, com o intervalo ou que não há; ou fechado, com o nome do feriado ou das férias.
    No dia de horário especial ninguém declarou intervalo, e a loja não diz nem que há nem que não há."""
    label, shifts = calendar.calendar_closure_on(day)[1], calendar.shifts_for(day)
    whole = ", sem intervalo" if len(shifts) == 1 and not calendar.has_special_hours(day) else ""
    told = f"das {format_shifts(shifts)}{whole}" if shifts else "a casa não informou o horário"
    if not calendar.is_open_on(day):
        told = f"fechado ({label})" if label else "fechado"
    elif shifts and day == calendar.today() and not (now := calendar.current_business_state()).is_open and (
            now.next_open_at is None or now.next_open_at.date() > day):
        told = f"o atendimento de hoje já terminou; foi {told}"
    page.add(f"{of} {_label(day)}", told)


def _questions(channel: str) -> list:
    """As publicadas, menos as que a raiz responde: o horário é do calendário, e o pagamento da conversa não tem dinheiro."""
    return [item for item in build_public_faq(channel_ref=channel) if item.ref not in ("hours", "payment")]


def _question(page: _Page, about: str) -> None:
    if (found := next((item for item in _questions(page.channel) if item.ref == about), None)) is None:
        page.lines.append("A casa não tem essa resposta publicada")
        return
    page.lines += [f"Pergunta que a casa responde: {found.question}", " ".join(found.answer.split()), NOTHING_ELSE]
    if about == "allergens":        # é de saúde: sai com as palavras da casa
        page.blocks.append(Block(found.answer, "[a casa manda esta resposta inteira nesta mensagem]"))
    if about == "location" and (maps := Shop.load().maps_url):
        page.blocks.append(Block(DIRECTIONS.format(url=maps), "[a casa manda o link do mapa nesta mensagem]"))


def _orders_of(talk: Conversation, assurance: str) -> list[Order]:
    """Os últimos pedidos de quem fala, pela regra de dono do site, e os feitos nesta conversa, que são de quem está nela.
    O pedido achado só pelo telefone pede o número provado: número de telefone muda de dono."""
    identity = assurance != "anonymous" and customer_identity_filter(
        customer_ref=talk.customer_ref or None, phone=talk.phone if assurance == "verified" else None)
    here = Order.objects.filter(channel_ref=talk.channel_ref, created_at__gte=talk.created_at,
                                snapshot__data__concierge__conversation_id=talk.pk).order_by("-created_at")[:ORDERS]
    theirs = Order.objects.filter(identity).distinct().order_by("-created_at")[:ORDERS] if identity else ()
    found = {order.pk: order for order in (*theirs, *(order for order in here if born_here(talk, order)))}
    return sorted(found.values(), key=lambda order: order.created_at, reverse=True)[:ORDERS]


def born_here(talk: Conversation, order: Order) -> bool:
    """Feito nesta conversa, e o link dele ainda abre: quem está nela o vê e o cancela, como o navegador que o fez."""
    born = (((order.snapshot or {}).get("data") or {}).get("concierge") or {}).get("conversation_id")
    return born == talk.pk and order_view_link.is_within_validity(order)


def follow(shown, order: Order) -> tuple[str, str]:
    """A linha do link do pedido, como a pessoa e como a IA a leem: onde se paga com Pix no lugar do cartão, se a página o oferece, ou
    onde se acompanha."""
    url, link = order_view_link.url_for(order), "[link do pedido]"
    pays = next((action.label for action in shown.promise.actions if action.ref == "pay_with_pix" and action.enabled), "")
    return (PAY_THERE.format(label=pays, url=url), PAY_THERE.format(label=pays, url=link)) if pays else (FOLLOW.format(url=url), link)


def pix_code(shown, ref: str) -> list[Block]:
    code = shown.promise.pix_copy_paste
    return [Block(code, f"[o código Pix do pedido {ref}, sozinho nesta parte]")] if code else []


def _sentence(order: Order, *, sends: bool = False):
    """A frase da página do pedido, como o cliente a lê e como a IA a lê: para ela, o entregador não tem nome. O Pix se diz
    pela conversa, e só o promete quem o manda junto (``sends``). A fila da fornada é o cartão que a página põe abaixo da frase."""
    data = build_tracking(order, is_debug=settings.DEBUG)
    shown = veiled = present_tracking(data)
    if data.promise.courier_driver:
        veiled = present_tracking(replace(data, promise=replace(data.promise, courier_driver=SOMEONE)))
    copy = shown.copy
    card = {
        "fermata": copy.waitlist_waiting_message,
        "confirming": f'Para confirmar, toque em "{copy.waitlist_confirm_cta}" na página do pedido.',
    }.get(shown.waitlist_state, "")
    instead = {"payment_pix_ready": PIX_NEXT if sends and data.promise.pix_copy_paste else "", "payment_preparing": PIX_LATER}
    if shown.waitlist_state == "released":
        instead["store_checking"] = f"{copy.waitlist_released_title}. {copy.waitlist_released_message}"

    waits = ""
    if order.status == "new" and data.promise.state in OWES and ChannelConfig.for_channel(order.channel_ref).confirmation.mode in STAFFED:
        shut = calendar.store_review_deferred_state(order)        # a frase da página para a vez da loja, que vem depois de pagar
        waits = present_tracking(replace(data, promise=replace(
            data.promise, state="store_closed" if shut else "payment_confirmed",
            next_opening_phrase=calendar.format_next_opening(shut.next_open_at, now=shut.resolved_at) if shut else ""))).promise.message

    def told(promise) -> str:
        message = instead.get(data.promise.state, promise.message)
        return _joined("" if promise.title.lower() in message.lower() else promise.title, message, promise.footnote, waits, card)
    return told(shown.promise), told(veiled.promise), shown


def _order(page: _Page, order: str, send: str = "") -> None:
    """Como está o pedido: quem responde é a IA. O link e o código só vão de novo com ``send``, e só a quem o abre."""
    if (found := next((mine for mine in page.orders if mine.ref == order), None)) is None:
        page.lines.append("Não encontrei esse pedido entre os desta pessoa")
        return
    ref, sends = f"Pedido {order}", send == "link" and page.opens(found)
    told, read, shown = _sentence(found, sends=sends)
    if sends:
        code, (line, how) = pix_code(shown, order), follow(shown, found)
        page.blocks += [Block(f"{told}\n{line}", f"{SAYS}: {read} {how}"), *code]
        page.add(ref, f"o link {'e o código Pix ' if code else ''}a pessoa recebe de novo agora, nesta mesma resposta, depois das suas frases")
    else:
        page.add(ref, " ".join(read.split()))
    if not page.opens(found):       # aqui sai o estado, e o resto não
        return
    deadline = shown.promise.deadline_at
    until = calendar.format_deadline(datetime.fromisoformat(deadline)) if deadline else ""
    page.add(ref, f"feito em {timezone.localtime(found.created_at):%d/%m}", _inside(shown.status_label),
             "entrega" if shown.is_delivery else "retirada", shown.schedule_display and f"para {_inside(shown.schedule_display)}")
    page.add(f"{ref}, itens", ", ".join(f"{line.qty} {line.name}" for line in shown.items))
    page.add(ref, f"total {shown.total_display}", _inside(shown.payment_status_label), until and f"prazo {until}")
    page.add(ref, _inside(shown.cancellation_note), _inside(shown.cancellation_money_line))


def units(count: int, size: int | None) -> str:
    """A quantidade com a unidade: "até 29", ao lado de "terça, 29/12", foi lido como o dia 29. O pacote diz quantos traz:
    "até 18 unidades", num pacote de 2, eram 36 pães."""
    return f"{count} {'pacote' if size else 'unidade'}{'' if count == 1 else 's'}{f' de {size}' if size else ''}"


def _date(text: str) -> date | None:
    try:
        return date.fromisoformat(text)
    except ValueError:  # silêncio-deliberado: quem pergunta diz à IA que não entendeu o dia
        return None


def received(day: date | None) -> str:
    """O dia recusado e o de hoje, com o ano, só para a IA: é com ele que ela vê que escreveu o ano errado."""
    return f" Recebi {day:%d/%m/%Y}, e hoje é {calendar.today():%d/%m/%Y}." if day else ""


def _label(day: date | None) -> str:
    """"terça, 29/12 (hoje)", "quinta, 31/12": o dia com a data sempre, para o valor não mudar de dia ao ser copiado."""
    if day is None:
        return "dia a conferir"
    near = {0: " (hoje)", 1: " (amanhã)"}.get((day - calendar.today()).days, "")
    return day_label_for(day, today=date.min) + near        # longe de hoje, a loja escreve o dia da semana e a data


def _inside(phrase: str | None) -> str:
    """A frase da casa no meio de uma linha: sem a maiúscula de quem começa, salvo a de sigla."""
    phrase = (phrase or "").strip()
    return phrase if phrase[1:2].isupper() else phrase[:1].lower() + phrase[1:]


def _money(value_q: int) -> str:
    return f"R$ {format_money(value_q)}"


def _joined(*sentences: str) -> str:
    told = [text.strip()[:1].upper() + text.strip()[1:] for text in sentences if text and text.strip()]
    return " ".join(text if text[-1] in ".!?…" else f"{text}." for text in told)
