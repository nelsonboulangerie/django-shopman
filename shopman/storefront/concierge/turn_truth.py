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

from shopman.shop.conversational.turn import check
from shopman.shop.services import business_calendar as calendar
from shopman.storefront.presentation import allergen_language as allergens
from shopman.storefront.presentation.product_detail import build_product_detail

from . import verification
from .turn_cart import NOT_YET

TOPICS = json.loads((Path(__file__).parent / "turn_topics.json").read_text(encoding="utf-8"))
OVER, GOING = {"cancelado", "entregue", "devolvido"}, {"pronto", "saiu"}

Truth = tuple[set[str], str]


def _holds(**labels) -> set[str]:
    return {label.replace("_", " ") for label, true in labels.items() if true}


def _stock(shop, items: set[str], days: set[str], when: str) -> Truth:
    """Sem dia no texto, "tem" vale para qualquer dia da tela, e "não tem", para o dia da sacola ou hoje. O que ele pediu e o cardápio não tem, não tem."""
    names = {sku: item["name"] for sku, item in shop.items.items()}
    there = {(sku, day): shop.has(sku, day) for sku in items for day in days or shop.near | {when}}
    asked = {key: has for key, has in there.items() if days or key[1] == when}
    rows = [f"{shop.items[sku]['name']} {'está' if has else 'não está'} disponível {shop.spoken(day)}." for (sku, day), has in asked.items()]
    return _holds(tem=not items or any(there.values()), não_tem=not check.nearest(shop.said[-1], names) or not all(asked.values())), " ".join(rows)


def _recipe(shop, items: set[str], text: str) -> Truth:
    """Os ingredientes de que o texto fala, contra a ficha de cada item: os que a casa usa em algum pão, e os alérgenos por qualquer nome."""
    folded = allergens.words(text)
    known = {word[:5] for used in Product.objects.values_list("ingredients_text", flat=True) for word in allergens.words(used).split() if len(word) > 3}
    known -= {word[:5] for item in shop.items.values() for word in allergens.words(item["name"]).split()}  # nome de item não é ingrediente
    foods = [written for _, written in allergens.named_allergens(folded)[0]] + [word[:5] for word in folded.split() if len(word) > 3 and word[:5] in known]
    has, rows = [], []
    for sku in items:
        found = build_product_detail(sku=sku, channel_ref=shop.ctx.channel_ref)
        used, warned = str(found and found.ingredients_text or ""), found.allergen.allergens if found and found.allergen else ()
        shown = allergens.words(f"{used} {found and found.short_description or ''} {' '.join(warned)}")
        has += [bool(re.search(rf"\b(?:{food})", shown)) for food in foods]
        rows.append(f"{shop.items[sku]['name']} leva: {used.rstrip('.') or 'a ficha não diz'}.")
    return _holds(leva=not foods or any(has), não_leva=not all(has)), " ".join(rows) or "O que cada item leva está na ficha dele."


def truth(shop, done: set[str], items: set[str], days: set[str], text: str) -> dict[str, Truth]:
    orders, bag, session = shop.orders(), shop._bag(), shop._session()
    data, today, flags = dict(session.data or {}) if bag else {}, timezone.localdate(), shop.ctx.conversation.flags or {}
    alive = [order for order in orders if order["stage"] != "cancelado"]
    none = bool(bag) or all(order["stage"] in OVER for order in orders)  # nada em andamento: o que ele quer agora não é pedido ainda
    made = alive and (not bag or "place_order" in done)
    view = shop._cart_view(session)["order"] if bag else []
    promoted = any(item.get("promotion") for item in shop.items.values())
    given = "discount" in done or any(order["discounted"] for order in alive) or any(re.search("Desconto|grátis", row, re.I) for row in view)
    chosen = str(bag.get("day") or "") or next((order["day"] for order in alive if order["day"]), "")
    place, outside = data.get("delivery_address") or not bag and any(order["delivery"] for order in alive), data.get("delivery_zone_error")
    opened = [calendar.is_open_on(date.fromisoformat(day)) for day in days] or [calendar.current_business_state().is_open]
    house = set(allergens.words(" ".join(answer["answer"] for answer in shop.answers.values())).split())
    return {
        "pedido": ({order["stage"] for order in orders} | _holds(registrado=made, reservado=made, não_registrado=none, alterado=done & shop.CHANGES),
                   " ".join([*([NOT_YET] if none else []), *(order["line"] for order in orders)])),
        "pagamento": ({order["paid"] for order in orders} | _holds(aguardando=none),
                      " ".join(f"Pedido {order['order_ref']}: pagamento {order['paid']}." for order in alive) or "Ainda não recebemos nenhum pagamento."),
        "desconto": (_holds(concedido=given, promoção=promoted or given), "Não há outro desconto neste pedido, só as promoções do cardápio." if promoted else "Não há desconto neste pedido."),
        "estoque": _stock(shop, items, days, chosen or str(today)),
        "entrega": (_holds(atende=place and not outside, não_atende=place and outside), "Para saber se entregamos aí, precisamos do endereço completo, com número."
                    if not place else "Esse endereço está fora da área de entrega." if outside else "Entregamos no endereço do pedido."),
        "prazo": (_holds(logo=any(order["stage"] in GOING for order in orders), hoje=chosen in {"", str(today)}, outro_dia=chosen != str(today) and (not chosen or not days or chosen in days)),
                  f"{'A sacola' if bag else 'O pedido'} está para {shop.spoken(chosen)}." if chosen else "O dia ainda não foi escolhido."),
        "loja": (_holds(aberta=any(opened), fechada=not all(opened), todo_dia=all(calendar.is_open_on(today + timedelta(days=n)) for n in range(7))), " ".join(shop.hours(day) for day in sorted(days or {str(today)}))),
        "receita": _recipe(shop, items, text),
        "regras": ({label for label in TOPICS["regras"]["labels"] if allergens.words(label) in house}, "Sobre isso, quem confirma é a equipe."),
        "equipe": (_holds(avisada=verification.FLAG_KEY in flags or done & {"ask_team", "call_person", "note"} or shop.restricted()), "Ainda não falei com a equipe sobre isso.")}
