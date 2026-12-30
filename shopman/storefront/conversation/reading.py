"""A loja como o núcleo da conversa a lê: ``look``, só leitura.

Cada fato sai da projeção que o site mostra; aqui só se escreve a vista. O que muda de valor (preço, dia, hora,
quantidade) é fato com id, porque a IA não escreve número. A IA lê ``View.read`` e ``Block.read``, e neles não entra o
que a loja guarda da pessoa: a vista é montada pela lista do que entra, nunca pela retirada do que sobra.

``look`` roda várias vezes por turno e nunca grava. Prazo de pedido vencido quem resolve é a casca, antes do turno.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta

from django.conf import settings
from django.utils import timezone
from shopman.orderman.models import Order
from shopman.utils.monetary import format_money

from shopman.shop.attribute_defaults import ALERGENOS_CANONICOS
from shopman.shop.conversational import reference
from shopman.shop.conversational.kernel.contracts import Block, Json, Offer, Party, View
from shopman.shop.models import Conversation, Shop
from shopman.shop.policies.order_payment import conversation_payment_methods
from shopman.shop.policies.preorder_date import chosen_day
from shopman.shop.projections import cart as carts
from shopman.shop.projections import catalog_context
from shopman.shop.projections.opening_hours import format_shifts
from shopman.shop.projections.order_tracking import build_tracking
from shopman.shop.projections.ready_promise import day_label_for
from shopman.shop.services import business_calendar as calendar
from shopman.shop.services import order_view_link, substitutes
from shopman.shop.services.auth import customer_by_ref
from shopman.shop.services.cart import get_open_session
from shopman.shop.services.channel_policy import resolve_channel_policy
from shopman.shop.services.customer_orders import ACTIVE_STATUSES, customer_identity_filter, last_reorder_context
from shopman.shop.services.fulfillment_window import window_label
from shopman.shop.services.order_helpers import json_quantity
from shopman.storefront.constants import STOREFRONT_CHANNEL_REF
from shopman.storefront.presentation.cart import build_cart
from shopman.storefront.presentation.catalog import build_catalog
from shopman.storefront.presentation.order_tracking import present_tracking
from shopman.storefront.presentation.product_detail import build_product_detail
from shopman.storefront.presentation.public_information import build_public_faq
from shopman.storefront.presentation.shop_status import _shop_status
from shopman.storefront.presentation.status import payment_method_label

#: Ao cliente, o que não se vende agora diz sempre isto, sem motivo (``shop/omotenashi/unavailable.py``).
UNAVAILABLE = "não está disponível agora"
FOLLOW = "Acompanhe por aqui: {url}"
DIRECTIONS = "Como chegar: {url}"

WEEK_DAYS = 7           # os dias que a raiz já mostra com o horário
ORDERS = 10             # os pedidos que a pessoa pode apontar
SOMEONE = "o entregador"
ANSWERS = {"contains": "leva", "may_contain": "pode levar", "unknown": "não sei dizer se leva", "free": "não leva"}
MODES = {"delivery": "entrega", "pickup": "retirada"}
EVERYTHING = "tudo"


@dataclass
class _Page:
    """Uma vista em construção: para quem ela é, as linhas que a IA lê, os fatos e o que a loja diz com as próprias
    palavras. ``customer`` é a conta de quem provou o número (``verified``), como a sessão do site; sem ela, ``None``."""

    channel: str
    verified: bool
    customer: object | None = None
    cart: object | None = None
    orders: list[Order] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)
    facts: dict[str, str] = field(default_factory=dict)
    blocks: list[Block] = field(default_factory=list)

    def fact(self, ref: str, value: str) -> str:
        """Guarda o fato e devolve como ele aparece na vista: o id, que a IA escreve, e o valor, que ela só lê."""
        self.facts[ref] = value
        return f"{{{ref}}} = {value}"

    def add(self, *parts: str | None) -> None:
        text = "; ".join(part for part in parts if part)
        if text:
            self.lines.append(text)


class ShopReading:
    """``Store.look`` sobre a loja de verdade."""

    def look(self, who: Party, ref: str, args: Mapping[str, Json]) -> View:
        talk = Conversation.objects.get(pk=who.conversation)
        page = _Page(talk.channel_ref, who.assurance == "verified")
        if page.verified and talk.customer_ref:
            page.customer = customer_by_ref(talk.customer_ref)
        # O canal é o mesmo depois que o número muda de dono, e a chave fica: a sacola de conta conhecida só abre à conta.
        if talk.session_key and (page.verified or not talk.customer_ref):
            page.cart = get_open_session(session_key=talk.session_key, channel_ref=talk.channel_ref)
        if who.assurance != "anonymous":
            page.orders = _orders_of(talk, page.verified)
        show = {"": _root, "menu": _menu, "product": _product, "hours": _hours, "order": _order, "question": _question}
        offers = show[ref](page, **args)
        return View("\n".join(page.lines), page.facts, tuple(page.blocks), offers or (), None, "")


# ── a raiz: o que está sempre na mesa ────────────────────────────────────────


def _root(page: _Page) -> tuple[Offer, ...]:
    catalog = build_catalog(channel_ref=page.channel, session=page.cart, customer=page.customer)
    questions, shop, today = _questions(page.channel), Shop.load(), _today()

    page.add(f"A casa: {shop.brand_name or shop.name}. Agora: {page.fact('now', _shop_status()['label'])}")
    page.add("Horário por dia: " + "; ".join(_day(page, today + timedelta(days=n)) for n in range(WEEK_DAYS)))
    _cart(page)
    _receiving(page)
    _yours(page)

    items, listed = {item.sku: item for item in catalog.items}, set()
    page.add("Cardápio (sku, nome, descrição). Preço e disponibilidade: consulte menu ou product.")
    for section in catalog.sections:
        fresh = [sku for sku in section.skus if sku not in listed] if not section.is_dynamic else []
        if fresh:
            page.add(f"[{section.category.name if section.category else section.label}]")
        for sku in fresh:
            page.add(" | ".join(filter(None, (sku, items[sku].name, items[sku].short_description))))
        listed.update(fresh)

    day, groups = {"text": 10}, [EVERYTHING, *(section.category.ref for section in catalog.sections if section.category)]
    mine = [order.ref for order in page.orders]
    return (
        _look("menu", "Preço e disponibilidade de um grupo do cardápio num dia, AAAA-MM-DD.",
              {"group": {"enum": groups}, "day": day}),
        _look("product", "Tudo de um item: preço, quando tem, ingredientes, alérgenos, opções e conservação.",
              {"sku": {"enum": list(items)}}),
        _look("hours", "Se a casa abre num dia, e a que horas, AAAA-MM-DD.", {"day": day}),
        *([_look("order", "Onde está um pedido desta pessoa.", {"order": {"enum": mine}})] if mine else []),
        *([_look("question", "A resposta da casa a uma pergunta frequente: " + "; ".join(
            f"{item.ref}: {item.question}" for item in questions), {"about": {"enum": [item.ref for item in questions]}})]
          if questions else []),
    )


def _look(ref: str, what: str, args: Mapping[str, Json]) -> Offer:
    return Offer(ref, "look", what, args, True, "", asks=False)


def _cart(page: _Page) -> None:
    """A sacola do site. Do endereço, só que existe: a rua fica com a loja. Do desconto, só o nome do cupom: o motivo
    que a equipe escreve é livre, e pode falar da pessoa."""
    cart = build_cart(channel_ref=page.channel, session=page.cart) if page.cart else None
    if cart is None or cart.is_empty:
        page.add("Sacola: vazia")
        return
    page.add("Sacola:")
    for number, line in enumerate(cart.items, start=1):
        waiting = line.is_awaiting_confirmation or line.is_ready_for_confirmation
        page.add(
            f"{line.sku} | {page.fact(f'cart.{number}', f'{json_quantity(line.qty)} {line.name}')}",
            line.options_summary, page.fact(f"cart.{number}.total", line.line_total_display),
            None if line.is_available or waiting else UNAVAILABLE,
            line.promise.text if line.promise else line.planned_for_notice or line.waitlist_notice,
        )
    coupon = f"Cupom {cart.coupon_code}"
    page.add(
        *(f"{coupon if row.label == coupon else 'desconto'}: {page.fact(f'cart.discount.{number}', row.amount_display)}"
          for number, row in enumerate(cart.order_discount_lines, start=1)),
        f"total {page.fact('cart.total', cart.grand_total_display)}",
    )
    data = page.cart.data or {}
    delivery, method = data.get("fulfillment_type") == "delivery", (data.get("payment") or {}).get("method")
    day, slot = data.get("delivery_date"), data.get("delivery_time_slot")
    page.add(
        f"Recebimento: {MODES.get(data.get('fulfillment_type'), 'a definir')}",
        f"dia {page.fact('cart.day', _label(day))}" if day else "dia a definir",
        f"horário {page.fact('cart.slot', window_label(slot, for_customer=True))}" if slot else "horário a definir",
        f"pagamento {payment_method_label(method)}" if method else "pagamento a definir",
    )
    if delivery:
        page.add("endereço informado" if data.get("delivery_address") else "endereço a informar",
                 "esse endereço está fora da área de entrega" if cart.delivery_zone_error
                 else cart.delivery_fee_display and f"taxa de entrega {page.fact('cart.fee', cart.delivery_fee_display)}")
    short = cart.minimum_order_progress or (delivery and cart.delivery_minimum_progress)
    page.add(short and f"faltam {page.fact('cart.short', short.remaining_display)} para o pedido mínimo")


def _receiving(page: _Page) -> None:
    channel = page.channel
    kinds = resolve_channel_policy(channel).fulfillment_types
    page.add("Formas de receber: " + ", ".join(MODES[kind] for kind in kinds),
             "de pagar: " + ", ".join(payment_method_label(method) for method in conversation_payment_methods(channel)))
    if "delivery" not in kinds:
        return
    groups = page.customer.price_tiers.values_list("ref", flat=True) if page.customer else ()
    minimum = carts.build_delivery_minimum_progress(0, channel)
    free = carts.build_free_delivery_progress(0, channel, price_tier_refs=groups)
    page.add(
        "Entrega: a área e a taxa dependem do endereço completo, com número, na sacola",
        f"pedido mínimo {page.fact('delivery.minimum', _money(minimum.minimum_q))}" if minimum else None,
        f"grátis a partir de {page.fact('delivery.free', _money(free.threshold_q))}" if free else None,
    )


def _yours(page: _Page) -> None:
    """O que a loja sabe do que a pessoa já fez aqui: os pedidos, a sacola do site e o último pedido."""
    for order in page.orders:
        if order.status in ACTIVE_STATUSES:
            _told, read, _shown = _sentence(order)
            page.add(f"Pedido em andamento {page.fact(f'order.{order.ref}', order.ref)}", read)
    closed = [order.ref for order in page.orders if order.status not in ACTIVE_STATUSES]
    page.add(f"Pedidos já encerrados: {', '.join(closed)}" if closed else None)
    if page.customer is None:
        return
    for number, entry in enumerate(carts.open_elsewhere(page.customer.ref, page.channel), start=1):
        where = "no site" if entry.channel_ref == STOREFRONT_CHANNEL_REF else "em outro canal"
        page.add(f"Ela tem outra sacola aberta {where}: {page.fact(f'elsewhere.{number}', carts.items_phrase(entry))}")
    _ref, items = last_reorder_context(customer_uuid=page.customer.uuid, min_days=0)
    if items:
        usual = ", ".join(f"{json_quantity(item.get('qty') or 0)} {item.get('name')}" for item in items)
        page.add(f"O último pedido dela, para sugerir só como pergunta: {page.fact('usual', usual)}")


# ── o cardápio ───────────────────────────────────────────────────────────────


def _menu(page: _Page, group: str, day: str) -> None:
    target, refusal = chosen_day(day)
    if refusal:
        page.add(refusal)
        return
    catalog = build_catalog(channel_ref=page.channel, collection_ref=None if group == EVERYTHING else group,
                            session=page.cart, customer=page.customer, target_date=target)
    suffix = f".{target}" if target else ""
    page.add(f"Cardápio para {_label(str(target or _today()))}:")
    for item in {item.sku: item for item in catalog.items}.values():      # o site repete o item em cada grupo dele
        page.add(f"{item.sku} | {item.name} | {_price(page, item, suffix)} | {_when(page, item, target or _today(), suffix)}")


def _product(page: _Page, sku: str) -> None:
    item = build_product_detail(sku=sku, channel_ref=page.channel, session=page.cart, customer=page.customer)
    if item is None:        # saiu do canal entre a mesa e o pedido
        page.add(f"{sku}: {page.fact(f'when.{sku}', UNAVAILABLE)}")
        return
    page.add(f"{sku} | {item.name} | {_price(page, item)} | {_when(page, item, _today())}",
             f"dá para pedir até {page.fact(f'most.{sku}', str(item.available_qty))}"
             if item.can_add_to_cart and item.available_qty is not None else None)
    page.add(item.short_description, item.long_description if item.long_description != item.short_description else None)
    page.add(item.unit_weight_label, item.approx_dimensions_label, item.made_to_order_label,
             item.allergen.serves if item.allergen else None)
    if item.components:
        page.add("Vem com: " + ", ".join(f"{part.qty_display} {part.name}".strip() for part in item.components))
    for group in item.option_groups:
        page.add(f"{group['label']} (escolher de {group['min']} a {group['max']}): " + ", ".join(
            f"{option['label']}" + (f" (mais {page.fact(f'option.{sku}.{group['ref']}.{option['ref']}', _money(option['price_q']))})"
                                    if option["price_q"] else "")
            + ("" if option["available"] else f", {UNAVAILABLE}") for option in group["options"]))
    page.add(f"Ingredientes: {item.ingredients_text or 'a casa não informou'}")
    _allergens(page, item)
    if item.conservation:
        page.add(item.conservation.shelf_life_label, item.conservation.storage_tip)
    if item.nutrition:
        rows = [f"{row.label} {row.value_display} {row.unit}" for row in item.nutrition.rows]
        energy = [f"{item.nutrition.energy_kcal_display} kcal"] if item.nutrition.energy_kcal_display else []
        facts = page.fact(f"nutrition.{sku}", f"{item.nutrition.serving_size_display}: {', '.join(energy + rows)}")
        page.add(f"Informação nutricional: {facts}")
    if not item.can_add_to_cart:
        other = _instead(page, sku)
        page.add(f"No lugar, a casa tem {other['name']} ({other['sku']})" if other else "A casa não tem outro parecido agora")


def _price(page: _Page, item, suffix: str = "") -> str:
    final, listed = item.quote.final_unit_price_q, item.quote.list_unit_price_q
    price = page.fact(f"price.{item.sku}{suffix}", _money(final))
    return f"{price}, em promoção (era {page.fact(f'was.{item.sku}{suffix}', _money(listed))})" if final < listed else price


def _when(page: _Page, item, day: date, suffix: str = "") -> str:
    """Quando o item está disponível, com a frase da loja. O motivo de não estar nunca chega aqui."""
    if not item.can_add_to_cart:
        phrase = UNAVAILABLE
    elif item.promise:      # sem texto: disponível desde a abertura do dia escolhido
        phrase = item.promise.text or f"Disponível {_label(day.isoformat())}"
    else:
        phrase = item.availability_label
    return page.fact(f"when.{item.sku}{suffix}", phrase)


def _allergens(page: _Page, item) -> None:
    """Uma resposta por alérgeno, e ela vale para o que a pessoa vai comer: a receita, o que vem junto e a pior das
    escolhas obrigatórias. O adicional se diz à parte. O "não leva" fala da receita, com o aviso da casa na mesma frase.

    Provisório: sem ``policies.dietary`` (branch ``concierge/loja-alergia``) a casa diz que não sabe, porque o silêncio
    do cadastro de hoje não quer dizer "não leva".
    """
    sku, groups = item.sku, item.option_groups
    products = catalog_context.products_by_sku([sku, *(part.sku for part in item.components)], only_published=False)
    labels = catalog_context.label_attributes_by_sku(list(products.values()))
    try:
        from shopman.shop.policies.dietary import read
        options = catalog_context.option_labels([products[sku]])
    except ImportError:  # silêncio-deliberado: "não sei" é a resposta segura; sai daqui quando a branch entrar
        read, options = None, {}

    def answer(name: str, parts: list) -> str:
        return read(name, parts).answer if read else "unknown"

    known = [*labels.values(), *(label for label, _diet in options.values())]
    names = dict.fromkeys((*ALERGENOS_CANONICOS, *(
        name for label in known for name in (*label["allergens"], *label["allergens_may_contain"]))))
    comes = [(label, None) for label in labels.values()]
    must = [part for key, part in options.items() if key[1] in {group["ref"] for group in groups if group["min"]}]
    told: dict[str, list[str]] = {}
    for name in names:
        whole = answer(name, comes + must)
        phrase = f"{ANSWERS[whole]} {name}"
        if whole == "free":
            phrase = f"{phrase} na receita. {item.trace_notice}".strip()
        elif whole != answer(name, comes):
            phrase = f"{phrase}, conforme a escolha"
        page.facts[f"has.{sku}.{name}"] = phrase
        told.setdefault(whole, []).append(f"{{has.{sku}.{name}}}")
    diet = ", ".join(labels[sku]["dietary_info"])
    page.add(f"Dieta declarada da receita, sem contar escolhas: {diet}" if diet else None)
    page.add("Alérgenos, só se a pessoa perguntar ou avisar. Responda só pelo id, que sai como a frase inteira",
             f"todo 'não leva' sai com o aviso da casa: {item.trace_notice}" if item.trace_notice else None)
    page.add(*(f"{ANSWERS[whole]}: {', '.join(told[whole])}" for whole in ANSWERS if whole in told))
    for (_sku, _group, option), part in options.items():
        found = {whole: [name for name in names if answer(name, [part]) == whole] for whole in ANSWERS}
        page.add(f"A escolha {option}: " + ("; ".join(
            f"{ANSWERS[whole]} {', '.join(found[whole])}" for whole in ANSWERS if found[whole] and whole != "free")
            or "nada dessa lista"))


def _instead(page: _Page, sku: str) -> dict | None:
    """Um substituto só, da mesma função, que dá para pedir no dia da sacola."""
    chosen = build_cart(channel_ref=page.channel, session=page.cart).day if page.cart else None
    day = date.fromisoformat(chosen.date) if chosen else None
    rows = [row for row in substitutes.find(sku, channel=page.channel, target_date=day) if row["can_order"]]
    entries = {entry.ref: entry for entry in reference.catalog_entries([sku, *(row["sku"] for row in rows)])}
    return next((row for row in rows if not reference.alike_only_in_size(entries[sku], entries[row["sku"]])), None)


# ── a casa: horário e perguntas ──────────────────────────────────────────────


def _hours(page: _Page, day: str) -> None:
    target = _date(day)
    if target is None:
        page.add("Não entendi o dia: peça de novo, como AAAA-MM-DD")
        return
    page.add(_day(page, target))
    if not calendar.is_open_on(target):
        after = datetime.combine(target, time.max, tzinfo=calendar.shop_timezone())
        reopens = calendar.available_dates(max_count=1, horizon_days=60, now=after)
        page.add(f"Volta a abrir: {_day(page, reopens[0])}" if reopens else "Não sei quando volta a abrir")


def _day(page: _Page, day: date) -> str:
    """Um dia do calendário vivo: os turnos, com o intervalo; ou fechado, com o nome do feriado ou das férias."""
    closed, label = calendar.calendar_closure_on(day)
    shifts = calendar.shifts_for(day)
    if closed or not calendar.is_open_on(day):
        told = f"fechado ({label})" if label else "fechado"
    else:
        told = f"das {format_shifts(shifts)}" if shifts else "a casa não informou o horário"
    ref = day.isoformat()
    return f"{ref}, {page.fact(f'day.{ref}', _label(ref))}, {page.fact(f'hours.{ref}', told)}"


def _questions(channel: str) -> list:
    """As publicadas. O horário fica de fora: quem responde é o calendário."""
    return [item for item in build_public_faq(channel_ref=channel) if item.ref != "hours"]


def _question(page: _Page, about: str) -> None:
    found = next((item for item in _questions(page.channel) if item.ref == about), None)
    if found is None:
        page.add("A casa não tem essa resposta publicada")
        return
    page.add(f"{found.question} {page.fact(f'answer.{about}', found.answer)}")
    maps = Shop.load().maps_url
    if about == "location" and maps:
        page.blocks.append(Block(DIRECTIONS.format(url=maps), "[a casa manda o link do mapa nesta mensagem]"))


# ── os pedidos da pessoa ─────────────────────────────────────────────────────


def _orders_of(talk: Conversation, verified: bool) -> list[Order]:
    """Os últimos pedidos de quem fala, pela regra de dono do site. O pedido achado só pelo telefone pede o número
    provado: número de telefone muda de dono."""
    identity = customer_identity_filter(customer_ref=talk.customer_ref or None, phone=talk.phone if verified else None)
    return list(Order.objects.filter(identity).distinct().order_by("-created_at")[:ORDERS]) if identity else []


def _sentence(order: Order):
    """A frase da página do pedido, como o cliente a lê e como a IA a lê: para ela, o entregador não tem nome."""
    data = build_tracking(order, is_debug=settings.DEBUG)
    shown = veiled = present_tracking(data)
    if data.promise.courier_driver:
        veiled = present_tracking(replace(data, promise=replace(data.promise, courier_driver=SOMEONE)))
    told, read = (_joined(page.promise.title, page.promise.message, page.promise.footnote) for page in (shown, veiled))
    return told, read, shown


def _order(page: _Page, order: str) -> None:
    ref, found = order, next((mine for mine in page.orders if mine.ref == order), None)
    if found is None:
        page.add("Não encontrei esse pedido entre os desta pessoa")
        return
    told, read, shown = _sentence(found)
    says = "A casa diz nesta mensagem, e você não repete"
    if not page.verified:       # o site só abre o pedido a quem provou o número: aqui sai o estado, e o resto não
        page.blocks.append(Block(told, f"{says}: {read}"))
        return
    follow = FOLLOW.format(url=order_view_link.url_for(found))
    page.blocks.append(Block(f"{told}\n{follow}", f"{says}: {read} [link do pedido]"))
    deadline, made = shown.promise.deadline_at, timezone.localtime(found.created_at)
    page.add(f"Pedido {page.fact(f'order.{ref}', ref)}, feito em {page.fact(f'order.{ref}.made', f'{made:%d/%m}')}",
             shown.status_label, "entrega" if shown.is_delivery else "retirada",
             f"para {page.fact(f'order.{ref}.when', shown.schedule_display)}" if shown.schedule_display else None)
    page.add("Itens: " + ", ".join(f"{line.qty} {line.name}" for line in shown.items),
             f"total {page.fact(f'order.{ref}.total', shown.total_display)}", shown.payment_status_label)
    until = calendar.format_deadline(datetime.fromisoformat(deadline)) if deadline else ""
    page.add(f"prazo: {page.fact(f'order.{ref}.until', until)}" if until else None,
             shown.cancellation_note, shown.cancellation_money_line)


# ── a escrita da casa ────────────────────────────────────────────────────────


def _today() -> date:
    return timezone.localdate(timezone=calendar.shop_timezone())


def _date(text: str) -> date | None:
    try:
        return date.fromisoformat(text)
    except ValueError:  # silêncio-deliberado: quem pergunta diz à IA que não entendeu o dia
        return None


def _label(day: str) -> str:
    """"hoje", "amanhã, terça", "quinta, 26/11": o dia como a loja o diz."""
    found = _date(str(day))
    return day_label_for(found, today=_today()) if found else "dia a conferir"


def _money(value_q: int) -> str:
    return f"R$ {format_money(value_q)}"


def _joined(*sentences: str) -> str:
    told = [text.strip() for text in sentences if text and text.strip()]
    return " ".join(text if text[-1] in ".!?…" else f"{text}." for text in told)
