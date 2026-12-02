"""O que não se pode fazer aqui: dizer a limitação e oferecer encaminhar (K39).

Proposto quando o que se pede não tem movimento elegível que o faça: o pedido
de mudança cujo movimento de efeito está inelegível (ou não existe), a
reclamação sem caso possível, o pedido de pessoa sem fila declarada, o "sim"
aos termos que não autoriza nem pede termos novos, e a consulta cujo fato está
desconhecido sem verificação possível com a equipe (desconhecido não vira
frase, J1). Quando o movimento que faz o pedido é
elegível, este não é proposto: ele vem antes no catálogo e venceria o empate.
"""

from __future__ import annotations

from conversational_commerce.catalog import evaluate_move
from conversational_commerce.policy import Proposal
from conversational_commerce.reply import PartSpec, SlotSpec, Template

from ..acts import CHANGE_ACTS, CHANNEL_ACTS, ORDER_CHANGE_ACTS

MOVE = "inform_limitation"
TEMPLATES = (
    Template("inform_limitation.offer_team", "1", MOVE, "I can't do that here. I can hand you to the team."),
    # A mudança que o domínio recusou com o motivo dele (``ChangeRefusal``): o motivo, e a equipe.
    Template("inform_limitation.change_refused", "1", MOVE, "{refusal} I can hand you to the team.",
             {"refusal": SlotSpec(("fact",), "refusal")}),
    # A parte que a sequência de efeitos não tentou (o efeito anterior não teve sucesso): não foi impossível,
    # só fica para depois de acertar o passo anterior (spec 08 §5).
    # O "sim" com uma mudança junto que não se concluiu: o pedido espera a sacola, não foi impossível.
    Template("inform_limitation.confirm_after_change", "1", MOVE,
             "I'll register it once your cart change is settled; then I'll show you the summary again."),
    Template("inform_limitation.not_attempted", "1", MOVE,
             "That part waits until the earlier step is settled; tell me again once it is."),
    # O item dito que o catálogo não tem (``engine.reference``): diz que não tem, com as palavras do cliente.
    Template("inform_limitation.not_on_menu", "1", MOVE, "We don't have {mention} on our menu.",
             {"mention": SlotSpec(("fact",), "mention")}),
    # A recusa do cliente segura a oferta até ele mudar de ideia (F10).
    Template("inform_limitation.offers_declined", "1", MOVE,
             "You asked me not to make suggestions. Tell me if you'd like them again."),
)
LIMITED_ACTS = CHANGE_ACTS | CHANNEL_ACTS | {"complain", "request_human", "ask_recommendation", "business_inquiry"}
# O movimento que faz cada pedido de mudança.
HANDLED_BY = {"change_quantity": ("change_cart",), "choose_fulfillment": ("set_fulfillment",),
              "choose_payment": ("set_payment",), "give_address": ("set_delivery_address",),
              "place_order": ("present_terms",),
              "cancel_order": ("present_change",), "add_to_order": ("present_change",),
              "ask_discount": ("grant_discount",), "pay_again": ("repay_order",), "repeat_order": ("repeat_order",),
              "complain": ("open_case",), "request_human": ("handoff",),
              "ask_recommendation": ("recommend",), "business_inquiry": ("handoff",),
              "ask_other_channel": ("send_link",), "ask_this_channel": ("bring_cart", "inform"),
              "decline_other_channel": ("inform",)}


def _fact_missing(state, need) -> bool:
    """Consulta cujo fato não se tem: a resposta pedida não pode ser dada (desconhecido não vira frase)."""
    from conversational_commerce.contracts import Known

    keys = state.fact_keys_for(need)
    if need.act == "ask_allergen":
        from .inform import safety_covered

        return not safety_covered(state, need)  # o aviso que não cobre também não responde: é a equipe
    return need.is_query and bool(keys) and any(not isinstance(state.facts.get(key), Known) for key in keys)


def _handled(state, need) -> bool:
    """Algum movimento elegível faz o que foi pedido."""
    from . import registry

    moves = registry()
    if state.answers_offer(need):
        names = ("commit_order", "present_terms")
    elif state.changed_under_offer(need):
        names = ("present_terms",)  # a mudança já feita com termos no ar: quem atende são os termos novos
    elif need.act == "ask_allergen":
        names = ("handoff",)  # alergia sem aviso que cubra: a pessoa, nunca a promessa de verificar depois
    elif _fact_missing(state, need):
        names = ("verify_with_staff",)
    else:
        names = HANDLED_BY.get(need.act, ())
    for name in names:
        module = moves.get(name)
        proposal = module.propose(state, need) if module is not None else None
        if proposal is not None and evaluate_move(name, proposal.situation, state.profile).eligible:
            return True
    return False


def propose(state, need):
    if state.unmatched(need) is not None and state.suggestion(need) is not None:
        return None  # há sugestão: quem fala é a pergunta por ela (``ask_clarification``), que já diz que não tem
    if state.unmatched(need) is not None:
        # O item dito não está no catálogo: a casa não tem, e diz isso (nunca "não entendi").
        return Proposal(candidate_ref=f"{need.need_id}:{MOVE}", need_id=need.need_id, move=MOVE, content={},
                        situation=state.situation(need, requested_move_ineligible=True,
                                                  missing_required_field=False))
    if need.act not in LIMITED_ACTS and not _fact_missing(state, need) and not state.answers_offer(need):
        return None
    if need.request_kind == "change" and len(need.readings) >= 2:
        return None  # pedido ambíguo: pergunta antes; não se sabe ainda o que foi pedido
    if need.request_kind == "change" and state.situation(need).missing_required_field:
        return None  # falta o campo sem o qual o pedido não se cumpre ("vou pagar"): pergunta antes
    if _handled(state, need):
        return None
    return Proposal(candidate_ref=f"{need.need_id}:{MOVE}", need_id=need.need_id, move=MOVE, content={},
                    situation=state.situation(need, requested_move_ineligible=True))


def reply(state, need):
    if state.unmatched(need) is not None:
        return PartSpec(MOVE, "inform_limitation.not_on_menu", {"mention": ("fact", state.unmatched_key(need.need_id))})
    if state.refused.get(need.need_id) == "sequence_stopped":
        return PartSpec(MOVE, "inform_limitation.not_attempted")
    from .change_cart import eligible_change

    if state.answers_offer(need) and eligible_change(state):
        return PartSpec(MOVE, "inform_limitation.confirm_after_change")
    if need.act == "choose_payment":
        from .set_payment import limitation_part

        part = limitation_part(state, need)
        if part is not None:
            return part  # a forma que o canal não oferece: diz que não, com as opções
    if need.act == "give_address":
        from .set_delivery_address import refusal_part

        refused = refusal_part(state, need)
        if refused is not None:
            return refused  # fora da área, ou não se localiza: o cliente sabe o que fazer
    refusal = _change_refusal(state, need)
    if refusal is not None:
        return refusal
    if need.act == "ask_recommendation" and state.declined_offers:
        return PartSpec(MOVE, "inform_limitation.offers_declined")
    return PartSpec(MOVE, "inform_limitation.offer_team")


def _change_refusal(state, need):
    """O motivo que o domínio deu ao recusar a mudança no pedido (``ChangeRefusal``), quando deu."""
    from conversational_commerce.contracts import Known

    if need.act not in ORDER_CHANGE_ACTS:
        return None
    key = state.change_key(need.need_id)
    fact = state.facts.get(key)
    value = getattr(fact, "value", None)
    if not isinstance(fact, Known) or not hasattr(value, "get") or not value.get("refusal"):
        return None
    return PartSpec(MOVE, "inform_limitation.change_refused", {"refusal": ("fact", key)})
