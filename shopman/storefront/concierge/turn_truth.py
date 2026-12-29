"""O que a loja sustenta agora em cada assunto que a IA pode afirmar sem número (``turn_topics.json``): os rótulos que valem, e a frase com que ela o diz.

Nada aqui lê o texto da IA: chega de que itens e dias ele fala, e que palavras tem. Tudo o mais sai das mesmas leituras que montam a tela.
"""
from __future__ import annotations

import json
import re
from datetime import date, timedelta
from pathlib import Path

from django.utils import timezone
from shopman.offerman.models import Product
from shopman.orderman.models import Order

from shopman.shop.conversational.turn import check
from shopman.shop.services import attributes
from shopman.shop.services import business_calendar as calendar
from shopman.storefront.presentation import allergen_language as allergens
from shopman.storefront.presentation.product_detail import build_product_detail

from . import verification
from .turn_cart import OUTSIDE, OVER
from .turn_screen import day_words, tax_id_line

TOPICS = json.loads((Path(__file__).parent / "turn_topics.json").read_text(encoding="utf-8"))
GOING = {"pronto", "saiu"}

Truth = tuple[set[str], str]


def _holds(**labels) -> set[str]:
    return {label.replace("_", " ") for label, true in labels.items() if true}


def denies(text: str) -> bool:
    return bool(re.search(r"\b(?:nao|nem|sem|menos|exceto|fecha\w*)\b", allergens.words(text)))


def _stock(shop, items: set[str], days: set[str], when: str, text: str) -> Truth:
    """Sem dia no texto, "tem" vale para qualquer dia da tela, e "não tem", para o dia da sacola ou hoje. O que se nega é o item da frase que nega; o que ele pediu e o cardápio não tem, não tem."""
    names = {sku: item["name"] for sku, item in shop.items.items()}
    there = {(sku, day): shop.has(sku, day) for sku in items for day in days or shop.near | {when}}
    asked = {key: has for key, has in there.items() if days or key[1] == when}
    denied = [part for part in re.split(r"[.!?,;:]|\bmas\b", text) if denies(part)]
    refused = {sku for part in denied for sku in check.nearest(part, names)}
    kinds = {kind for part in denied for kind in re.findall(r"\b(?:de|com) (\w{4,})", allergens.words(part))} & set(allergens.words(shop.said[-1]).split())
    other = refused and kinds - set(allergens.words(" ".join(f"{names[sku]} {shop.items[sku].get('about', '')}" for sku in refused)).split())  # o croissant de pistache que ele pediu não é o da casa
    gone = {sku for (sku, _), has in asked.items() if not has}
    rows = [f"{shop.items[sku]['name']} {'está' if has else 'não está'} disponível {shop.spoken(day)}." for (sku, day), has in asked.items()]
    return (_holds(tem=any(there.values()), não_tem=other or refused & gone if refused else gone or not check.nearest(shop.said[-1], names)),
            " ".join(rows) or "O cardápio não tem nada com esse nome.")


def _recipe(shop, items: set[str], text: str) -> Truth:
    """Os ingredientes de que o texto fala, contra a ficha de cada item: os que a casa usa em algum pão, e os alérgenos por qualquer nome."""
    folded = allergens.words(text)
    known = {word[:5] for used in Product.objects.values_list("ingredients_text", flat=True) for word in allergens.words(used).split() if len(word) > 3}
    known -= {word[:5] for item in shop.items.values() for word in allergens.words(item["name"]).split()}  # nome de item não é ingrediente
    warned_of = [written for _, written in allergens.named_allergens(folded)[0]]
    foods = warned_of + [word[:5] for word in folded.split() if len(word) > 3 and word[:5] in known]
    has, free, rows, maybe = {food: [] for food in foods}, {food: [] for food in foods}, [], re.search(r"\bpodem? (?:conter|ter)\b|\bcontato\b|\btracos?\b", folded)
    for sku in items:
        found = build_product_detail(sku=sku, channel_ref=shop.ctx.channel_ref)
        used, warned = str(found and found.ingredients_text or ""), found.allergen.allergens if found and found.allergen else ()
        shown = allergens.words(f"{used} {found and found.short_description or ''} {' '.join(warned)}")
        product = Product.objects.filter(sku=sku).first()
        near = attributes.may_contain(product, warned) if product else ()  # a mesma leitura da resposta de alergia (``commerce_read.safety``)
        for food in foods:
            there, touched = (bool(re.search(rf"\b(?:{food})", source)) for source in (shown, allergens.words(" ".join(near))))
            has[food].append(there or bool(maybe) and touched)
            free[food].append(not there and not touched)
        rows.append(f"{shop.items[sku]['name']} leva: {used.rstrip('.') or 'a ficha não diz'}." + (f" Pode conter {allergens.join_names(near)}." if near else ""))
    there = {food: any(each) for food, each in has.items()} if items else {}
    sure = all(there[food] for food in warned_of) or denies(text) if there else True  # alérgeno que nenhum deles tem só cabe em frase que nega
    return _holds(leva=not there or sure and any(there.values()), não_leva=any(any(each) for each in free.values())), " ".join(rows) or "O que cada item leva está na ficha dele."


def truth(shop, done: set[str], items: set[str], days: set[str], text: str) -> dict[str, Truth]:
    orders, bag, session = shop.orders(), shop._bag(), shop._session()
    data, today = dict(session.data or {}) if bag else {}, timezone.localdate()
    alive = [order for order in orders if order["stage"] != "cancelado"]
    none = bool(bag) or all(order["stage"] in OVER for order in orders)  # nada em andamento: o que ele quer agora não é pedido ainda
    made = alive and (not bag or "place_order" in done)
    cart, percent = shop._cart_view(session) if bag else {"order": [], "promoted": ""}, lambda said: set(re.findall(r"\d+(?=\s*%)", said))
    ours = percent(text) <= percent(f"{cart['promoted']} {[item.get('promotion') for item in shop.items.values()]}")  # os 20% que ele citou não são desconto da loja
    owed = [order for order in alive if order["until"]]
    going = [order for order in alive if order["stage"] not in OVER]
    due = {order["day"] or str(today) for order in going} if re.search(r"\bpedidos?\b", allergens.words(text)) else set()  # com a sacola aberta, o pedido em andamento tem o dia dele
    promoted = any(item.get("promotion") for sku, item in shop.items.items() if not items or sku in items)
    given = "discount" in done or any(order["discounted"] for order in alive) or any(re.search("Desconto|grátis", row, re.I) for row in cart["order"])
    chosen = str(bag.get("day") or "") or next((order["day"] for order in alive if order["day"]), "")
    place, outside = data.get("delivery_address") or not bag and any(order["delivery"] for order in alive), data.get("delivery_zone_error") or OUTSIDE in shop.limited
    noted = shop.kept(str(data.get("delivery_address") or "")) or "change_order" in done
    opened = [calendar.is_open_on(date.fromisoformat(day)) for day in days] or [calendar.current_business_state().is_open]
    refused = {word for part in re.split(r"[.!?,;:]|\bmas\b", text) if denies(part) for word in allergens.words(part).split()}  # o que o texto nega
    billed = tax_id_line(data) or not bag and alive and tax_id_line(Order.objects.get(ref=alive[0]["order_ref"]).data or {})
    paid_by = {word for label in shop.payments().values() for word in allergens.words(label).split()}
    house = set(allergens.words(" ".join(answer["answer"] for answer in shop.answers.values())).split())
    return {
        "pedido": ({order["stage"] for order in orders} | _holds(registrado=made, confirmado=any(order["sure"] for order in alive) and made, reservado=made, não_registrado=none, alterado=done & shop.CHANGES, cancelado="set_item" in done and not bag and not alive),
                   " ".join([*([shop.not_yet()] if none else []), *(order["line"] for order in orders)])),
        "pagamento": ({order["paid"] for order in orders} | _holds(aguardando=none, enviado=shop.sent),
                      " ".join(f"Pedido {order['order_ref']}: pagamento {order['money']}." for order in alive) or "Ainda não recebemos nenhum pagamento."),
        "desconto": (_holds(concedido=given and ours, promoção=(promoted or given) and ours), "Não há outro desconto neste pedido, só as promoções do cardápio." if any(item.get("promotion") for item in shop.items.values()) else "Não há desconto neste pedido."),
        "estoque": _stock(shop, items, days, chosen or str(today), text),
        "entrega": (_holds(anotada=noted, atende=place and not outside, não_atende=outside), OUTSIDE if outside else "Ainda não anotamos esse endereço." if not noted else
                    "Para saber se entregamos aí, precisamos do endereço completo, com número." if not place else "Entregamos no endereço do pedido."),
        "prazo": (_holds(logo=any(order["stage"] in GOING for order in orders), hoje=chosen in {"", str(today)} or str(today) in due or any(order["until"].partition(" (")[0].split()[-1] in text for order in owed), outro_dia=chosen != str(today) and (not chosen or not days or chosen in days) or any(day != str(today) and (not days or day in days) for day in due)),
                  " ".join([*(f"O pedido {order['order_ref']} está para {order['when'] or 'hoje'}. {order['line']}" for order in going), *([f"A sacola está para {day_words(date.fromisoformat(chosen), today)}."] if bag and chosen else [] if going else ["O dia ainda não foi escolhido."])])),
        "loja": (_holds(aberta=all(opened) or any(opened) and denies(text), fechada=not all(opened), todo_dia=all(calendar.is_open_on(today + timedelta(days=n)) for n in range(7))), " ".join(shop.hours(day) for day in sorted(days or {str(today)}))),
        "receita": _recipe(shop, items, text),
        "regras": ({label for label in TOPICS["regras"]["labels"] if allergens.words(label) in house} | _holds(nega_o_que_faz=(denies(text) or owed) and not refused & paid_by) | ({"CPF na nota"} if billed else set()), ""),
        "equipe": (_holds(avisada=done & {"ask_team", "call_person", "note"} or shop.restricted() or verification.current(shop.ctx.conversation)), "")}
