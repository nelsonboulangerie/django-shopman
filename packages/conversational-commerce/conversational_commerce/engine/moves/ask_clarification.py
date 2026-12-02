"""Perguntar: campo obrigatório ausente, ou duas leituras numa mudança (v2 4.2)."""

from __future__ import annotations

from conversational_commerce.policy import Proposal
from conversational_commerce.reply import PartSpec, SlotSpec, Template

MOVE = "ask_clarification"
TEMPLATES = (
    Template("ask_clarification.which", "1", MOVE, "Did you mean {option_a} or {option_b}?",
             {"option_a": SlotSpec(("fact",), "name"), "option_b": SlotSpec(("fact",), "name")}),
    # O trecho dito é mais de um item (``engine.reference``): pergunta-se entre eles, pelo nome de cada um.
    Template("ask_clarification.which_of_three", "1", MOVE, "Did you mean {option_a}, {option_b} or {option_c}?",
             {"option_a": SlotSpec(("fact",), "name"), "option_b": SlotSpec(("fact",), "name"),
              "option_c": SlotSpec(("fact",), "name")}),
    Template("ask_clarification.more", "1", MOVE, "Could you tell me a bit more about what you need?"),
    # O trecho que o catálogo não tem, com a sugestão da porta (``engine.reference``): pergunta-se por ela, e o
    # "sim" aplica o mesmo ato com o item sugerido. Quase o nome ("champagne"): "quis dizer?".
    Template("ask_clarification.did_you_mean", "1", MOVE, "Did you mean {option_a}?",
             {"option_a": SlotSpec(("fact",), "name")}),
    # Não há o que foi dito, e a casa tem um da mesma espécie: diz que não tem e oferece UM, com o preço, na
    # mesma forma da alternativa ao indisponível (``recommend.substitute``).
    Template("ask_clarification.not_on_menu_offer", "1", MOVE,
             "We don't have {mention} on our menu. We have {option_a} ({price}). Would you like it?",
             {"mention": SlotSpec(("fact",), "mention"), "option_a": SlotSpec(("fact",), "name"),
              "price": SlotSpec(("fact",))}),
    # A dúvida do verificador (ADR-051): a leitura que responde à pergunta no ar, repetida para o "sim" ou o
    # "não" do cliente. O lastro é a leitura (o que ele disse), não um fato da casa.
    Template("ask_clarification.confirm_reading", "1", MOVE, "Just to confirm: {reading}?",
             {"reading": SlotSpec(("reading",))}),
)
#: O lastro da leitura a confirmar, por necessidade (``Evidence.readings``).
READING_REF = "reading.{need_id}"


def propose(state, need):
    if need.confirm is not None:
        return Proposal(candidate_ref=f"{need.need_id}:{MOVE}", need_id=need.need_id, move=MOVE, content={},
                        situation=state.situation(need, missing_required_field=True))
    if state.unmatched(need) is not None:
        return None  # o item dito não está no catálogo: não há o que perguntar, diz-se que não tem
    two_readings_change = need.request_kind == "change" and len(need.readings) >= 2
    if not (two_readings_change or state.situation(need).missing_required_field):
        return None
    return Proposal(candidate_ref=f"{need.need_id}:{MOVE}", need_id=need.need_id, move=MOVE, content={},
                    situation=state.situation(need))


def reply(state, need):
    suggested = state.suggestion(need)
    if suggested is not None and need.confirm is not None:
        kind, ref = suggested
        if kind == "spelling":
            return PartSpec(MOVE, "ask_clarification.did_you_mean", {"option_a": ("fact", f"item.{ref}")})
        return PartSpec(MOVE, "ask_clarification.not_on_menu_offer",
                        {"mention": ("fact", state.unmatched_key(need.need_id)), "option_a": ("fact", f"item.{ref}"),
                         "price": ("fact", f"item.{ref}")})
    if need.confirm is not None:
        return PartSpec(MOVE, "ask_clarification.confirm_reading",
                        {"reading": ("reading", READING_REF.format(need_id=need.need_id))})
    options = state.option_keys_for(need)
    if 2 <= len(options) <= 3:
        # Mais de três opções não cabem numa pergunta: pede-se mais, e o cliente diz qual.
        template_id = "ask_clarification.which" if len(options) == 2 else "ask_clarification.which_of_three"
        return PartSpec(MOVE, template_id, {slot: ("fact", key)
                                            for slot, key in zip(("option_a", "option_b", "option_c"), options,
                                                                 strict=False)})
    if options:
        return PartSpec(MOVE, "ask_clarification.more")
    keys = state.fact_keys_for(need)
    if len(keys) >= 2 and all(key in state.facts for key in keys[:2]):
        return PartSpec(MOVE, "ask_clarification.which", {"option_a": ("fact", keys[0]),
                                                          "option_b": ("fact", keys[1])})
    return PartSpec(MOVE, "ask_clarification.more")
