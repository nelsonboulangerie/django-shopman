"""A resposta à pergunta do fechamento, lida sem IA (DEV-2026-1767).

Com a IA da leitura fora do ar, vale a regra local, que só classificava o assunto da fala: "pode fechar" (a frase que a
própria Nice ensina), "quarta", "vou retirar", "às 15h", "pix" e "sim" viravam "não entendi", e em duas falas a conversa
ia para a equipe. Aqui a fala é lida contra a pergunta no ar, pela leitura do fechamento da casa
(``order_closing.read``). O que não é resposta volta vazio e segue pela regra local de sempre.
"""

from __future__ import annotations

import re

#: A pergunta que se responde com sim ou não; as outras do fechamento pedem dia, modo, hora, endereço ou pagamento.
_YES_NO = frozenset({"terms_offer", "team_offer"})
#: Fala de quem compra ou pergunta outra coisa: não é só a resposta à pergunta no ar.
_ASKING_RE = re.compile(r"\b(?:que horas|voces?|vcs?|aceita\w*|quanto|qual|tem)\b")


def closing_acts(text: str, context, allowed: set[str]) -> list[dict]:
    """Os atos do fechamento na fala, no vocabulário do motor; vazio quando ela não é do fechamento."""
    from . import answer_reading, order_closing
    from .local_reader import _fold, local_acts
    from .ports import _cart_fields

    folded = _fold(text)
    if any({"mention", "quantity"} <= _cart_fields(part, text).keys() for part in local_acts(text) if part.act == "order"):
        return []  # tem produto e quantidade: é pedido, com o recebimento dito junto
    said = order_closing.read(text, {})
    pending = getattr(context, "pending", None)
    kind, code = getattr(pending, "kind", ""), str(getattr(pending, "code", "") or "")
    acts: list[dict] = []

    def act(name: str, **fields) -> None:
        if not allowed or name in allowed:
            acts.append({"act": name, "fields": {key: value for key, value in fields.items() if value}})

    asking = said.question or bool(_ASKING_RE.search(folded))
    if said.start and not asking:
        act("place_order")
    if pending is None:
        return acts
    yes_no = kind in _YES_NO or "affirm" in context.expected_acts
    if order_closing._GIVE_UP_RE.search(folded) and not asking:
        act("deny")
        return acts
    if yes_no and said.answer:
        # "Ok" e "beleza" não registram pedido: o resumo volta e espera o "sim".
        act({"yes": "affirm", "no": "deny"}.get(said.answer, "place_order" if kind == "terms_offer" else "affirm"))
        return acts
    if asking or kind == "quantity" or kind == "team_offer":
        return acts
    time = said.time_text and f"{said.minutes // 60:02d}:{said.minutes % 60:02d}"
    if code == "delivery_time_slot" and not time:
        alone = re.fullmatch(r"\D*\b(\d{1,2})\b\D*", folded)
        time = f"{int(alone.group(1)):02d}:00" if alone and 5 <= int(alone.group(1)) <= 22 else ""
    if said.day or said.kind or time:
        act("choose_fulfillment", date=said.day, mode=said.kind, time=time)
    if said.payment:
        act("choose_payment", method=said.payment)
    if not acts and code.startswith("delivery_address") and order_closing._ADDRESS_HINT_RE.search(folded):
        act("give_address")
    if not acts and code == "payment_method" and answer_reading.answer_kind(answer_reading.words(text)):
        act("place_order")  # "sim" a "Pix ou cartão?" não escolhe: a pergunta volta
    return acts
