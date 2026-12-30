"""A loja como o núcleo da conversa a lê: ``look``, só leitura.

Cada fato sai da projeção que o site mostra; aqui só se escreve a vista, que a IA lê e copia. Por isso a linha diz de
que item e de que dia fala, a frase da casa no meio dela não abre com maiúscula, e nada muda só porque o relógio andou.
Do que a loja guarda da pessoa, nada entra: a vista é montada pela lista do que entra, nunca pela retirada do que sobra.

``look`` roda várias vezes por turno e nunca grava. Prazo de pedido vencido quem resolve é a casca, antes do turno.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta

from django.conf import settings
from django.utils import timezone
from shopman.orderman.models import Order
from shopman.utils.formatting import format_clock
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
SAYS = "A casa diz nesta mensagem, e você não repete"
NOTHING_ELSE = "A casa só informou isso. O que esta resposta não diz, a casa não sabe dizer."
ANSWERS = {"contains": "leva", "may_contain": "pode levar", "unknown": "não sei dizer se leva", "free": "a receita não leva"}
CONTACT = "a cozinha é compartilhada, e pode haver contato"
MODES = {"delivery": "entrega", "pickup": "retirada"}
EVERYTHING = "tudo"


@dataclass
class _Page:
    """Uma vista em construção: para quem ela é, as linhas que a IA lê e o que a loja diz com as próprias palavras.
    ``customer`` é a conta de quem provou o número (``verified``), como a sessão do site; sem ela, ``None``."""

    channel: str
    verified: bool
    customer: object | None = None
    cart: object | None = None
    orders: list[Order] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)
    blocks: list[Block] = field(default_factory=list)

    def add(self, of: str, *parts: str | None) -> None:
        """Uma linha: de quem ela fala e o que diz. Sem nada a dizer, não há linha."""
        text = "; ".join(part for part in parts if part)
        if text:
            self.lines.append(f"{of}: {text}")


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
        return View("\n".join(page.lines), tuple(page.blocks), offers or (), None, "")


def _root(page: _Page) -> tuple[Offer, ...]:
    catalog = build_catalog(channel_ref=page.channel, session=page.cart, customer=page.customer)
    questions, shop, status = _questions(page.channel), Shop.load(), _shop_status()
    until, opens = status["closes_at"], status["next_opening"]
    page.add(shop.brand_name or shop.name, "aberta agora" if status["is_open"] else "fechada agora",
             until and f"até as {format_clock(until)}" if status["is_open"] else opens and f"abre {opens}")
    for ahead in range(WEEK_DAYS):
        _day(page, _today() + timedelta(days=ahead))
    _cart(page)
    _receiving(page)
    _yours(page)

    items, listed = {item.sku: item for item in catalog.items}, set()
    page.lines.append("Cardápio, sem preço nem disponibilidade, que estão em menu e em product:")
    for section in catalog.sections:
        fresh = [sku for sku in section.skus if sku not in listed] if not section.is_dynamic else []
        if fresh:
            page.lines.append(f"[{section.category.name if section.category else section.label}]")
        page.lines += [": ".join(filter(None, (items[sku].name, _inside(items[sku].short_description)))) for sku in fresh]
        listed.update(fresh)

    day, groups = {"text": 10}, [EVERYTHING, *(section.category.ref for section in catalog.sections if section.category)]
    mine = [order.ref for order in page.orders]
    return (
        _look("menu", "Preço e disponibilidade de um grupo do cardápio num dia, AAAA-MM-DD. Os próximos dias: " + "; ".join(
            f"{_label(ahead)} é {ahead}" for ahead in (_today() + timedelta(days=days) for days in range(WEEK_DAYS))) + ".",
              {"group": {"enum": groups}, "day": day}),
        _look("product", "Tudo de um item: preço, quando tem, ingredientes, alérgenos, opções e conservação. O código de cada item: "
              + "; ".join(f"{sku} é {item.name}" for sku, item in items.items()) + ".",
              {"sku": {"enum": list(items)}}),
        _look("hours", "Se a casa abre num dia, e a que horas, AAAA-MM-DD.", {"day": day}),
        *([_look("order", "Onde está um pedido desta pessoa, em andamento ou já encerrado.", {"order": {"enum": mine}})] if mine else []),
        *([_look("question", "A resposta da casa a uma destas perguntas, e só a elas: " + "; ".join(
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
        page.add("Sacola", "vazia")
        return
    for line in cart.items:
        waiting = line.is_awaiting_confirmation or line.is_ready_for_confirmation
        page.add(
            f"Na sacola, {json_quantity(line.qty)} {line.name}", line.options_summary, line.line_total_display,
            None if line.is_available or waiting else UNAVAILABLE,
            _inside(line.promise.text if line.promise else line.planned_for_notice or line.waitlist_notice),
        )
    coupon = f"Cupom {cart.coupon_code}"
    data = page.cart.data or {}
    delivery, method = data.get("fulfillment_type") == "delivery", (data.get("payment") or {}).get("method")
    day, slot = data.get("delivery_date"), data.get("delivery_time_slot")
    short = cart.minimum_order_progress or (delivery and cart.delivery_minimum_progress)
    page.add(
        "Sacola inteira", *(f"{coupon if row.label == coupon else 'desconto'} {row.amount_display}" for row in cart.order_discount_lines),
        f"total {cart.grand_total_display}", short and f"faltam {short.remaining_display} para o pedido mínimo",
    )
    page.add(
        "Recebimento da sacola", MODES.get(data.get("fulfillment_type"), "entrega ou retirada a definir"),
        _label(_date(day)) if day else "dia a definir",
        window_label(slot, for_customer=True) if slot else "horário a definir",
        f"pagamento {payment_method_label(method)}" if method else "pagamento a definir",
    )
    if delivery:
        known = data.get("delivery_address") or (data.get("delivery_address_structured") or {}).get("street_number")
        page.add("Entrega da sacola", "endereço informado" if known else "endereço a informar",
                 "esse endereço está fora da área de entrega" if cart.delivery_zone_error
                 else cart.delivery_fee_display and f"taxa {cart.delivery_fee_display}")


def _receiving(page: _Page) -> None:
    kinds = resolve_channel_policy(page.channel).fulfillment_types
    page.add("Formas de receber", ", ".join(MODES[kind] for kind in kinds))
    page.add("Formas de pagar por aqui", ", ".join(payment_method_label(method) for method in conversation_payment_methods(page.channel)))
    if "delivery" not in kinds:
        return
    groups = page.customer.price_tiers.values_list("ref", flat=True) if page.customer else ()
    minimum = carts.build_delivery_minimum_progress(0, page.channel)
    free = carts.build_free_delivery_progress(0, page.channel, price_tier_refs=groups)
    page.add(
        "Entrega", "a área e a taxa dependem do endereço completo, com número, na sacola",
        f"pedido mínimo {_money(minimum.minimum_q)}" if minimum else None,
        f"grátis a partir de {_money(free.threshold_q)}" if free else None,
    )


def _yours(page: _Page) -> None:
    """O que a loja sabe do que a pessoa já fez aqui: os pedidos, a sacola do site e o último pedido."""
    for order in page.orders:
        if order.status in ACTIVE_STATUSES:
            _told, read, _shown = _sentence(order)
            page.add(f"Pedido em andamento {order.ref}", read)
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
        page.lines.append(refusal)
        return
    catalog = build_catalog(channel_ref=page.channel, collection_ref=None if group == EVERYTHING else group,
                            session=page.cart, customer=page.customer, target_date=target)
    for item in {item.sku: item for item in catalog.items}.values():      # o site repete o item em cada grupo dele
        _offered(page, item, target)


def _product(page: _Page, sku: str) -> None:
    item = build_product_detail(sku=sku, channel_ref=page.channel, session=page.cart, customer=page.customer)
    if item is None:        # saiu do canal entre a mesa e o pedido
        known = catalog_context.products_by_sku([sku], only_published=False).get(sku)
        page.add(known.name if known else "Este item", UNAVAILABLE)
        return
    name = item.name
    _offered(page, item, None, f"dá para pedir até {units(item.available_qty)}" if item.available_qty is not None else None)
    page.add(name, _inside(item.short_description),
             _inside(item.long_description) if item.long_description != item.short_description else None)
    page.add(name, item.unit_weight_label, item.approx_dimensions_label, _inside(item.made_to_order_label),
             _inside(item.allergen.serves) if item.allergen else None)
    page.add(f"{name} vem com", ", ".join(f"{part.qty_display} {part.name}".strip() for part in item.components))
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


def _offered(page: _Page, item, day: date | None, most: str | None = None) -> None:
    """O item num dia, numa linha só: o preço e quando está disponível, com a frase da loja. O motivo de não estar nunca
    chega aqui. Num dia escolhido, a loja só diz a hora de quem não está disponível desde a abertura."""
    final, listed, promise = item.quote.final_unit_price_q, item.quote.list_unit_price_q, item.promise
    when = _inside(promise.text if promise else item.availability_label)
    if day and promise:
        when = f"disponível {when}".strip()
    page.add(f"{item.name}, {_label(day or _today())}",
             _money(final) + (f", em promoção (era {_money(listed)})" if final < listed else ""),
             when if item.can_add_to_cart else UNAVAILABLE, most if item.can_add_to_cart else None)


def _allergens(page: _Page, item) -> None:
    """Uma resposta por alérgeno, e ela vale para o que a pessoa vai comer: a receita, o que vem junto e a pior das
    escolhas obrigatórias. O adicional se diz à parte. O "não leva" fala da receita, com o contato na mesma linha; o
    aviso inteiro da cozinha é a resposta da casa a ``allergens``.

    Provisório: sem ``policies.dietary`` (branch ``concierge/loja-alergia``) a casa diz que não sabe, porque o silêncio
    do cadastro de hoje não quer dizer "não leva".
    """
    products = catalog_context.products_by_sku([item.sku, *(part.sku for part in item.components)], only_published=False)
    labels = catalog_context.label_attributes_by_sku(list(products.values()))
    try:
        from shopman.shop.policies.dietary import read
        options = catalog_context.option_labels([products[item.sku]])
    except ImportError:  # silêncio-deliberado: "não sei" é a resposta segura; sai daqui quando a branch entrar
        read, options = None, {}

    def told(parts: list, recipe: list) -> list[str]:
        """O que estas partes levam, do que mais pesa ao que menos pesa; a escolha que muda a resposta vem dita."""
        groups: dict[str, list[str]] = {}
        for name in names:
            whole, bare = (read(name, some).answer if read else "unknown" for some in (parts, recipe))
            groups.setdefault(whole, []).append(name if whole == bare else f"{name} (conforme a escolha)")
        contact = [CONTACT] if "free" in groups and item.trace_notice else []
        return [f"{ANSWERS[whole]} {', '.join(groups[whole])}" for whole in ANSWERS if whole in groups] + contact

    comes = [(label, None) for label in labels.values()]
    names = dict.fromkeys((*ALERGENOS_CANONICOS, *(name for label, _diet in (*comes, *options.values())
                                                   for name in (*label["allergens"], *label["allergens_may_contain"]))))
    must = [part for key, part in options.items() if key[1] in {group["ref"] for group in item.option_groups if group["min"]}]
    page.add(f"{item.name}, dieta declarada da receita, sem contar escolhas", ", ".join(labels[item.sku]["dietary_info"]))
    page.add("Alérgenos", "fale deles só se a pessoa perguntar ou avisar", item.trace_notice and
             "o aviso inteiro da cozinha é a resposta de question com allergens")
    page.add(f"{item.name}, alérgenos", *told(comes + must, comes))
    for (_sku, _group, option), part in options.items():
        page.add(f"{item.name}, alérgenos só da escolha {option}", *told([part], [part]))


def _instead(page: _Page, sku: str) -> dict | None:
    """Um substituto só, da mesma função, que dá para pedir no dia da sacola."""
    day = build_cart(channel_ref=page.channel, session=page.cart).day if page.cart else None
    found = substitutes.find(sku, channel=page.channel, target_date=day and date.fromisoformat(day.date))
    rows = [row for row in found if row["can_order"]]
    entries = {entry.ref: entry for entry in reference.catalog_entries([sku, *(row["sku"] for row in rows)])}
    return next((row for row in rows if not reference.alike_only_in_size(entries[sku], entries[row["sku"]])), None)


def _hours(page: _Page, day: str) -> None:
    target = _date(day)
    if target is None:
        page.lines.append("O dia não foi entendido: a loja lê AAAA-MM-DD")
        return
    _day(page, target)
    if not calendar.is_open_on(target):
        after = datetime.combine(target, time.max, tzinfo=calendar.shop_timezone())
        reopens = calendar.available_dates(max_count=1, horizon_days=60, now=after)
        if reopens:
            _day(page, reopens[0], "Volta a abrir")


def _day(page: _Page, day: date, of: str = "Horário de") -> None:
    """Um dia do calendário vivo: os turnos, com o intervalo; ou fechado, com o nome do feriado ou das férias."""
    _closed, label = calendar.calendar_closure_on(day)
    shifts = calendar.shifts_for(day)
    told = f"das {format_shifts(shifts)}" if shifts else "a casa não informou o horário"
    if not calendar.is_open_on(day):
        told = f"fechado ({label})" if label else "fechado"
    elif shifts and day == _today() and not (now := calendar.current_business_state()).is_open and (
            now.next_open_at is None or now.next_open_at.date() > day):
        told = f"o atendimento de hoje já terminou; foi {told}"
    page.add(f"{of} {_label(day)}", told)


def _questions(channel: str) -> list:
    """As publicadas, menos as que a raiz responde: o horário é do calendário, e o pagamento da conversa não tem dinheiro."""
    return [item for item in build_public_faq(channel_ref=channel) if item.ref not in ("hours", "payment")]


def _question(page: _Page, about: str) -> None:
    found = next((item for item in _questions(page.channel) if item.ref == about), None)
    if found is None:
        page.lines.append("A casa não tem essa resposta publicada")
        return
    page.lines += [f"Pergunta que a casa responde: {found.question}", " ".join(found.answer.split()), NOTHING_ELSE]
    if about == "allergens":        # é de saúde: sai com as palavras da casa
        page.blocks.append(Block(found.answer, "[a casa manda esta resposta inteira nesta mensagem]"))
    maps = Shop.load().maps_url
    if about == "location" and maps:
        page.blocks.append(Block(DIRECTIONS.format(url=maps), "[a casa manda o link do mapa nesta mensagem]"))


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
    found = next((mine for mine in page.orders if mine.ref == order), None)
    if found is None:
        page.lines.append("Não encontrei esse pedido entre os desta pessoa")
        return
    told, read, shown = _sentence(found)
    if not page.verified:       # o site só abre o pedido a quem provou o número: aqui sai o estado, e o resto não
        page.blocks.append(Block(told, f"{SAYS}: {read}"))
        return
    follow = FOLLOW.format(url=order_view_link.url_for(found))
    page.blocks.append(Block(f"{told}\n{follow}", f"{SAYS}: {read} [link do pedido]"))
    deadline, ref = shown.promise.deadline_at, f"Pedido {order}"
    until = calendar.format_deadline(datetime.fromisoformat(deadline)) if deadline else ""
    page.add(ref, f"feito em {timezone.localtime(found.created_at):%d/%m}", _inside(shown.status_label),
             "entrega" if shown.is_delivery else "retirada", shown.schedule_display and f"para {_inside(shown.schedule_display)}")
    page.add(f"{ref}, itens", ", ".join(f"{line.qty} {line.name}" for line in shown.items))
    page.add(ref, f"total {shown.total_display}", _inside(shown.payment_status_label), until and f"prazo {until}")
    page.add(ref, _inside(shown.cancellation_note), _inside(shown.cancellation_money_line))


def units(count: int) -> str:
    """A quantidade com a unidade: "até 29", ao lado de "terça, 29/12", foi lido como o dia 29."""
    return f"{count} unidade{'' if count == 1 else 's'}"


def _today() -> date:
    return timezone.localdate(timezone=calendar.shop_timezone())


def _date(text: str) -> date | None:
    try:
        return date.fromisoformat(text)
    except ValueError:  # silêncio-deliberado: quem pergunta diz à IA que não entendeu o dia
        return None


def _label(day: date | None) -> str:
    """"terça, 29/12 (hoje)", "quinta, 31/12": o dia com a data sempre, para o valor não mudar de dia ao ser copiado."""
    if day is None:
        return "dia a conferir"
    near = {0: " (hoje)", 1: " (amanhã)"}.get((day - _today()).days, "")
    return day_label_for(day, today=date.min) + near        # longe de hoje, a loja escreve o dia da semana e a data


def _inside(phrase: str | None) -> str:
    """A frase da casa no meio de uma linha: sem a maiúscula de quem começa, salvo a de sigla."""
    phrase = (phrase or "").strip()
    return phrase if phrase[1:2].isupper() else phrase[:1].lower() + phrase[1:]


def _money(value_q: int) -> str:
    return f"R$ {format_money(value_q)}"


def _joined(*sentences: str) -> str:
    told = [text.strip() for text in sentences if text and text.strip()]
    return " ".join(text if text[-1] in ".!?…" else f"{text}." for text in told)
