"""Cortesia: saudação, agradecimento, e o "entendi" que fecha uma pergunta respondida."""

from __future__ import annotations

from conversational_commerce.policy import Proposal
from conversational_commerce.reply import PartSpec, SlotSpec, Template

from ..acts import ANSWER_ACTS, CHANGE_ACTS, COURTESY_ACTS, DECLARATION_ACTS

MOVE = "acknowledge"
#: O fato do pedido da mudança no ar (``Engine._quote_changes``): o "não" diz qual pedido ficou como está.
CHANGE_OFFER_FACT = "change.offer"
TEMPLATES = (
    Template("acknowledge.thanks", "1", MOVE, "Thank you for your message."),
    # O cumprimento ("oi", "bom dia") não é agradecimento: devolve e se põe à disposição.
    Template("acknowledge.greeting", "1", MOVE, "Hello! How can I help you?"),
    Template("acknowledge.got_it", "1", MOVE, "Got it, thank you."),
    Template("acknowledge.declined_offers", "1", MOVE, "Understood. I won't make suggestions."),
    Template("acknowledge.accepted_offers", "1", MOVE, "Understood. I'll suggest things again when it helps."),
    # O "não" à pergunta dos termos, com NENHUM efeito no turno: nada foi registrado, e o carrinho
    # ficou como estava. Com uma mudança junto ("deixa pra lá, tira o croissant"), esta frase seria falsa.
    Template("acknowledge.terms_declined", "1", MOVE, "Understood, nothing was placed. Your cart stays as it is."),
    # O "não" à mudança no pedido apresentada (cancelar, acrescentar): o pedido fica como está.
    Template("acknowledge.change_declined", "1", MOVE, "Understood, order {order} stays as it is.",
             {"order": SlotSpec(("fact",), "order")}),
)


def propose(state, need):
    if need.act not in COURTESY_ACTS | ANSWER_ACTS | DECLARATION_ACTS or state.answers_offer(need) \
            or state.answers_change(need):
        return None  # o "sim" aos termos é confirmação: quem responde é o fechamento do pedido
    if state.answers_condition(need) or state.declines_condition(need) or state.asks_condition_options(need):
        return None  # o "sim" ou o "não" à condição pendente: quem responde é quem a cumpre, ou o fechamento
    if need.act == "deny" and state.closing and any(
            other.need_id != need.need_id and other.act in CHANGE_ACTS for other in state.needs):
        return None  # "não, o do trabalho": o "não" é a correção, e quem responde é a mudança
    return Proposal(candidate_ref=f"{need.need_id}:{MOVE}", need_id=need.need_id, move=MOVE, content={},
                    situation=state.situation(need, reply_only_courtesy=True))


def reply(state, need):
    if need.act in DECLARATION_ACTS:
        return PartSpec(MOVE, {"decline_offers": "acknowledge.declined_offers",
                               "accept_offers": "acknowledge.accepted_offers"}[need.act])
    if state.declines_change(need):
        return PartSpec(MOVE, "acknowledge.change_declined", {"order": ("fact", CHANGE_OFFER_FACT)})
    if state.declines_terms(need) and not state.effect_chosen:
        return PartSpec(MOVE, "acknowledge.terms_declined")
    if need.answers_question:
        return PartSpec(MOVE, "acknowledge.got_it")
    return PartSpec(MOVE, "acknowledge.greeting" if need.act == "greet" else "acknowledge.thanks")
