"""Informar um fato, com o fato como lastro de cada afirmação."""

from __future__ import annotations

from collections.abc import Mapping

from conversational_commerce.contracts import Known
from conversational_commerce.policy import Proposal
from conversational_commerce.reply import PartSpec, SlotSpec, Template

from ..acts import CHANNEL_ACTS
from ..state import CART_ELSEWHERE_KEY, CART_NOTICE_ACT, ORDERS_KEY

MOVE = "inform"
_HOURS = {"opens": SlotSpec(("fact",), "opens"), "closes": SlotSpec(("fact",), "closes")}
_NEXT_OPEN = {"next_open": SlotSpec(("fact",), "next_open")}
_CLOSURE = {"closure": SlotSpec(("fact",), "closure")}
_DAY = {"day": SlotSpec(("fact",), "date")}
# O dia perguntado tem a próxima abertura e o fechamento com o MESMO jeito de dizer o dia da frase (a casa formata
# ``reopens`` e ``closed`` à parte de ``next_open`` e ``closure``, que dizem o agora).
_REOPENS = {"reopens": SlotSpec(("fact",), "next_open")}
_CLOSED = {"closed": SlotSpec(("fact",), "closure")}
_SAFETY = {"notice": SlotSpec(("fact",), "notice")}
_STOCK = {"name": SlotSpec(("fact:promisable",), "name"), "price": SlotSpec(("fact:promisable",))}
_ELSEWHERE = {"elsewhere": SlotSpec(("fact",), "channel"), "count": SlotSpec(("fact",), "count"),
              "subtotal": SlotSpec(("fact",), "subtotal")}
_HERE = {"items": SlotSpec(("fact",), "items"), "total": SlotSpec(("fact",), "total")}
TEMPLATES = (
    # O expediente é o fato do relógio da casa (``ClockPort.business_hours``): aberta ou não agora, o
    # horário do dia, a próxima abertura e o fechamento excepcional cadastrado (feriado, férias). O molde
    # sai do fato, nunca de texto fixo: "abrimos das 9h às 18h" no meio das férias seria promessa errada.
    Template("inform.hours", "1", MOVE, "We are open from {opens} to {closes}.", dict(_HOURS)),
    Template("inform.hours_closure_ahead", "1", MOVE, "We are open from {opens} to {closes}. Closed {closure}.",
             {**_HOURS, **_CLOSURE}),
    Template("inform.hours_closed", "1", MOVE, "We are closed now. We open {next_open}.", dict(_NEXT_OPEN)),
    Template("inform.hours_closed_for", "1", MOVE, "We are closed now. Closed {closure}. We open {next_open}.",
             {**_CLOSURE, **_NEXT_OPEN}),
    Template("inform.hours_closed_until", "1", MOVE, "We are closed now. Closed {closure}.", dict(_CLOSURE)),
    # O dia perguntado ("abrem domingo?"): o expediente DAQUELE dia (``ClockPort.hours_on``), nunca o de agora.
    Template("inform.hours_on", "1", MOVE, "We open {day}, from {opens} to {closes}.", {**_DAY, **_HOURS}),
    Template("inform.hours_on_closed", "1", MOVE, "We don't open {day}. We open {reopens}.",
             {**_DAY, **_REOPENS}),
    Template("inform.hours_on_closed_for", "1", MOVE, "Closed {closed}. We open {reopens}.",
             {**_CLOSED, **_REOPENS}),
    Template("inform.hours_on_closed_only", "1", MOVE, "We don't open {day}.", dict(_DAY)),
    Template("inform.price", "1", MOVE, "{name} costs {price}.",
             {"name": SlotSpec(("fact",), "name"), "price": SlotSpec(("fact",))}),
    # "Tem X?": a frase sai da leitura de disponibilidade (``turn._availability``), e cada espaço aceita só o fato
    # que decidiu a frase (``fact:promisable``). Fato desconhecido deixa o espaço vazio e a resposta segura.
    # Indisponível não diz motivo nem oferece nada: oferecer é o ``recommend``, sob a restrição de conselheiro.
    Template("inform.item_available", "1", MOVE, "{name} is available today: {price}.", dict(_STOCK)),
    # Cabe hoje, mas só a partir de uma hora (a fornada das 15h): a hora vai na frase, a mesma regra da loja.
    # "Disponível hoje" sem hora sugeriria "agora"; e nunca "pronto".
    Template("inform.item_available_from", "1", MOVE, "{name} is available today from {available_from}: {price}.",
             {**_STOCK, "available_from": SlotSpec(("fact:promisable",), "available_from")}),
    # À venda, com um item só na fala e uma sacola onde pôr: confirma e pergunta quantos (D-046). É o passo
    # seguinte do que o cliente pediu, não iniciativa de outro produto; a resposta ("2") vai ao ``change_cart``.
    Template("inform.item_available_ask", "1", MOVE, "Yes, {name} is available today: {price}. How many would you "
             "like?", dict(_STOCK)),
    Template("inform.item_available_from_ask", "1", MOVE, "Yes, {name} is available today from {available_from}: "
             "{price}. How many should I set aside for you?",
             {**_STOCK, "available_from": SlotSpec(("fact:promisable",), "available_from")}),
    # Não cabe hoje, ou não se vende agora: para o cliente é a mesma frase, sem motivo e sem preço (dono, 02/12/2026:
    # "para o cliente é SEMPRE 'não está disponível agora', não importa o motivo!"). Dois moldes, uma frase: o
    # registro guarda qual leitura decidiu.
    Template("inform.item_unavailable", "1", MOVE, "{name} isn't available right now.", {"name": _STOCK["name"]}),
    Template("inform.item_not_for_sale", "1", MOVE, "{name} isn't available right now.", {"name": _STOCK["name"]}),
    # A pergunta frequente: a resposta é o texto que a casa aprovou, citado do fato da porta de conhecimento
    # (``turn._knowledge``), nunca redigido por modelo. Horário e feriado não passam por aqui: saem do relógio.
    Template("inform.faq", "1", MOVE, "{answer}", {"answer": SlotSpec(("fact",), "text")}),
    # A situação do pedido do próprio cliente ("saiu?", "falta pagar?"): os pedidos do sujeito, cada um com a frase
    # do momento que a porta leu. A casa diz cada linha na língua dela (formatador ``orders``); sem pedido, também.
    Template("inform.orders", "1", MOVE, "{orders}", {"orders": SlotSpec(("fact",))}),
    # "Com quem eu falo?": a automação diz que é a automação da casa, pelo nome da casa (política ``identity``).
    Template("inform.identity", "1", MOVE, "I'm the virtual assistant of {shop_name}. If you'd rather talk to the "
             "team, just ask.", {"shop_name": SlotSpec(("fact",), "shop_name")}),
    # Alergia: o aviso da casa, citado inteiro, e a oferta da equipe; com o item citado, antes os alérgenos que ele
    # declara (ou que não há lista: nunca "sem alérgeno"). Só se diz quando o aviso cobre a preocupação
    # (``safety_covered``); o que ele não cobre vai à equipe (``handoff``).
    Template("inform.safety", "1", MOVE, "{notice} If it's a serious allergy, answer \"yes\" and I'll call the "
             "team.", dict(_SAFETY)),
    Template("inform.safety_declared", "1", MOVE, "{item_name}, declared allergens: {item_allergens}. {notice} If "
             "it's a serious allergy, answer \"yes\" and I'll call the team.",
             {**_SAFETY, "item_name": SlotSpec(("fact",), "item_name"),
              "item_allergens": SlotSpec(("fact",), "item_allergens")}),
    Template("inform.safety_undeclared", "1", MOVE, "{item_name}: no allergen list on file, so the notice applies "
             "(it may contain traces). {notice} If it's a serious allergy, answer \"yes\" and I'll call the team.",
             {**_SAFETY, "item_name": SlotSpec(("fact",), "item_name")}),
    # A passagem entre canais (OC-18): onde a sacola está, e seguir aqui (``_channel_template``). Os números (itens,
    # subtotal, total) entram pelos espaços, do fato da sacola de lá ou dos termos da sacola daqui.
    Template("inform.cart_elsewhere", "1", MOVE, "Your cart is {elsewhere}, with {count} ({subtotal}).",
             dict(_ELSEWHERE)),
    Template("inform.cart_elsewhere_offer", "1", MOVE,
             "Your cart is {elsewhere}, with {count} ({subtotal}). I can bring the items here if you like.",
             dict(_ELSEWHERE)),
    Template("inform.stay_here_cart_elsewhere", "1", MOVE,
             "Sure, let's continue here.\nYour cart is {elsewhere}, with {count} ({subtotal}).", dict(_ELSEWHERE)),
    Template("inform.stay_here_cart_elsewhere_offer", "1", MOVE,
             "Sure, let's continue here.\nYour cart is {elsewhere}, with {count} ({subtotal}). I can bring the "
             "items here if you like.", dict(_ELSEWHERE)),
    Template("inform.stay_here_cart", "1", MOVE, "Sure, let's continue here.\n{items}\nTotal: {total}", dict(_HERE)),
    Template("inform.cart_already_here", "1", MOVE, "Your cart is already here.\n{items}\nTotal: {total}",
             dict(_HERE)),
    Template("inform.stay_here_ask", "1", MOVE, "Sure, let's continue here. What would you like to order?"),
    Template("inform.no_cart_elsewhere", "1", MOVE,
             "I couldn't find an open cart on the website. What would you like to order?"),
    # A mesma pergunta com a sacola aberta: a sacola de agora, pelos termos cotados (nunca um pedido antigo).
    # O que o cliente copia (o código Pix do pedido), sozinho em mensagem própria (``PartSpec.separate``).
    Template("inform.copy_text", "1", MOVE, "{text}", {"text": SlotSpec(("fact",), "pix_code")}),
    Template("inform.cart_now", "1", MOVE, "Your cart now:\n{items}\nTotal: {total}.",
             {"items": SlotSpec(("fact",), "items"), "total": SlotSpec(("fact",), "total")}),
)
STOCK_TEMPLATES = {"available": "inform.item_available", "available_from": "inform.item_available_from",
                   "unavailable": "inform.item_unavailable",
                   "not_for_sale": "inform.item_not_for_sale"}


def safety_covered(state, need) -> bool:
    """A preocupação de saúde tem o aviso da casa que a cobre: só então se informa; senão, é a equipe."""
    facts = [state.facts.get(key) for key in state.fact_keys_for(need)]
    return bool(facts) and all(isinstance(fact, Known) and isinstance(fact.value, Mapping)
                               and fact.value.get("covered") is True for fact in facts)


def safety_template(fact) -> str:
    """O molde do aviso pelo que o fato diz do item: com lista declarada, sem lista, ou só o aviso da casa."""
    value = fact.value if isinstance(fact, Known) and isinstance(fact.value, Mapping) else {}
    if not value.get("item_name"):
        return "inform.safety"
    return "inform.safety_declared" if value.get("item_allergens") else "inform.safety_undeclared"


def propose(state, need):
    if need.act in CHANNEL_ACTS or need.act == CART_NOTICE_ACT:
        return _propose_channel(state, need)
    if not need.is_query or len(need.readings) != 1:
        return None
    if need.act == "ask_allergen" and not safety_covered(state, need):
        return None
    return Proposal(candidate_ref=f"{need.need_id}:{MOVE}", need_id=need.need_id, move=MOVE,
                    content={"facts": list(state.fact_keys_for(need))}, situation=state.situation(need))


def hours_template(fact) -> str:
    """O molde do expediente pelo que o fato diz. Fato que não se leu fica com ``inform.hours``: o espaço
    sem lastro segura a resposta, nunca vira frase."""
    value = fact.value if isinstance(fact, Known) else None
    if not isinstance(value, Mapping):
        return "inform.hours"
    closure, next_open = value.get("closure"), value.get("next_open")
    if value.get("open"):
        return "inform.hours_closure_ahead" if closure else "inform.hours"
    if closure:
        return "inform.hours_closed_for" if next_open else "inform.hours_closed_until"
    return "inform.hours_closed" if next_open else "inform.hours"


def hours_on_template(fact) -> str:
    """O molde do expediente de um dia perguntado. Fato que não se leu fica com ``inform.hours_on``: o espaço
    sem lastro segura a resposta."""
    value = fact.value if isinstance(fact, Known) else None
    if not isinstance(value, Mapping) or value.get("open"):
        return "inform.hours_on"
    if value.get("closure") and value.get("next_open"):
        return "inform.hours_on_closed_for"
    return "inform.hours_on_closed" if value.get("next_open") else "inform.hours_on_closed_only"


def stock_template(fact) -> str:
    """O molde da disponibilidade pelo que o fato diz. Fato que não se leu fica com ``inform.item_available``: o
    espaço sem lastro segura a resposta, nunca vira "indisponível"."""
    value = fact.value if isinstance(fact, Known) else None
    state = value.get("stock") if isinstance(value, Mapping) else None
    return STOCK_TEMPLATES.get(state, "inform.item_available")


#: O molde que confirma e pergunta quantos, para cada molde de "à venda".
ASK_QUANTITY = {"inform.item_available": "inform.item_available_ask",
                "inform.item_available_from": "inform.item_available_from_ask"}


def quantity_item(state) -> str | None:
    """O item de que o agente pergunta "quantos?" neste turno, ou ``None`` (D-046).

    Só quando a fala pergunta por UM item, ele está à venda, nada na fala já muda a sacola e o sujeito tem
    sacola onde pôr: com dois itens, "2" não diria de qual; sem sacola, a resposta não teria efeito. A fala que
    menciona dois (um deles sem item, que vira "quis dizer?" ou "não temos") também não pergunta quantos: a
    mensagem faz UMA pergunta só, a última (#3907).
    """
    if state.subject.cart_ref is None or any(need.act == "change_quantity" for need in state.needs):
        return None
    if sum(1 for need in state.needs if need.act == "ask_item") != 1:
        return None
    keys = {key for need in state.needs if need.act == "ask_item" for key in state.fact_keys_for(need)}
    if len(keys) != 1:
        return None
    key = next(iter(keys))
    if stock_template(state.facts.get(key)) not in ASK_QUANTITY:
        return None
    fact = state.facts.get(key)
    return key.split(".", 1)[1] if isinstance(fact, Known) else None


def _propose_channel(state, need):
    """Onde a sacola está, ou seguir aqui. O link pedido é do ``send_link``; trazer a sacola, do ``bring_cart``: com
    eles elegíveis, este não se propõe (venceria o empate pela ordem do catálogo)."""
    from conversational_commerce.catalog import evaluate_move

    from . import registry

    if need.act == "ask_other_channel":
        return None
    if need.act == CART_NOTICE_ACT and _elsewhere(state) is None:
        return None
    if need.act == "ask_this_channel":
        bring = registry()["bring_cart"].propose(state, need)
        if bring is not None and evaluate_move("bring_cart", bring.situation, state.profile).eligible:
            return None
    return Proposal(candidate_ref=f"{need.need_id}:{MOVE}", need_id=need.need_id, move=MOVE,
                    content={"facts": list(state.fact_keys_for(need))}, situation=state.situation(need))


def _elsewhere(state) -> Mapping | None:
    fact = state.facts.get(CART_ELSEWHERE_KEY)
    value = fact.value if isinstance(fact, Known) else None
    return value if isinstance(value, Mapping) else None


def _channel_reply(state, need) -> PartSpec:
    """A frase da passagem: o aviso (uma vez), ou seguir aqui com a sacola daqui, a de lá, ou nenhuma."""
    there, offer = _elsewhere(state), False
    if there is not None:
        offer = bool(there.get("can_bring"))
    where = dict.fromkeys(_ELSEWHERE, ("fact", CART_ELSEWHERE_KEY))
    if need.act == CART_NOTICE_ACT:
        return PartSpec(MOVE, "inform.cart_elsewhere_offer" if offer else "inform.cart_elsewhere", where)
    key = state.terms_key(state.subject.cart_ref or "")
    fact = state.facts.get(key)
    here = fact.value if isinstance(fact, Known) and isinstance(fact.value, Mapping) else None
    named = need.act == "ask_this_channel" and any(reading.get("cart") for reading in need.readings)
    if here is not None and here.get("items"):
        template = "inform.cart_already_here" if named else "inform.stay_here_cart"
        return PartSpec(MOVE, template, dict.fromkeys(_HERE, ("fact", key)))
    if there is not None:
        return PartSpec(MOVE, "inform.stay_here_cart_elsewhere_offer" if offer else "inform.stay_here_cart_elsewhere",
                        where)
    return PartSpec(MOVE, "inform.no_cart_elsewhere" if named else "inform.stay_here_ask")


def reply(state, need):
    if need.act in CHANNEL_ACTS or need.act == CART_NOTICE_ACT:
        return _channel_reply(state, need)
    if need.act == "ask_item":
        key = state.fact_keys_for(need)[0]
        template_id = stock_template(state.facts.get(key))
        if quantity_item(state) == key.split(".", 1)[1]:
            template_id = ASK_QUANTITY[template_id]
        slots = next(t for t in TEMPLATES if t.template_id == template_id).slots
        return PartSpec(MOVE, template_id, dict.fromkeys(slots, ("fact", key)))
    if need.act == "ask_order":
        key = state.fact_keys_for(need)[0]
        if key != ORDERS_KEY:
            return PartSpec(MOVE, "inform.cart_now", {"items": ("fact", key), "total": ("fact", key)})
        return PartSpec(MOVE, "inform.orders", {"orders": ("fact", key)})
    if need.act == "ask_info":
        return PartSpec(MOVE, "inform.faq", {"answer": ("fact", state.fact_keys_for(need)[0])})
    if need.act == "ask_identity":
        return PartSpec(MOVE, "inform.identity", {"shop_name": ("fact", "policy.identity")})
    if need.act == "ask_allergen":
        key = state.fact_keys_for(need)[0]
        template_id = safety_template(state.facts.get(key))
        slots = next(t for t in TEMPLATES if t.template_id == template_id).slots
        return PartSpec(MOVE, template_id, dict.fromkeys(slots, ("fact", key)))
    if need.act == "ask_hours":
        key = state.fact_keys_for(need)[0]
        fact = state.facts.get(key)
        template_id = hours_template(fact) if key == "hours" else hours_on_template(fact)
        slots = next(t for t in TEMPLATES if t.template_id == template_id).slots
        return PartSpec(MOVE, template_id, dict.fromkeys(slots, ("fact", key)))
    key = state.fact_keys_for(need)[0]
    return PartSpec(MOVE, "inform.price", {"name": ("fact", key), "price": ("fact", key)})


def copy_parts(state, need) -> list[PartSpec]:
    """O código Pix de cada pedido da situação, cada um em mensagem própria, na ordem dos pedidos (OC-05)."""
    fact = state.facts.get(ORDERS_KEY) if need.act == "ask_order" else None
    orders = fact.value.get("orders") if isinstance(fact, Known) and isinstance(fact.value, Mapping) else ()
    if state.fact_keys_for(need) != (ORDERS_KEY,):
        return []
    seen, parts = set(), []
    for order in orders or ():
        code = str(order.get("pix_code") or "").strip()
        if code and code not in seen:
            seen.add(code)
            parts.append(PartSpec(MOVE, "inform.copy_text", {"text": ("fact", state.order_key(str(order["ref"])))},
                                  separate=True))
    return parts
