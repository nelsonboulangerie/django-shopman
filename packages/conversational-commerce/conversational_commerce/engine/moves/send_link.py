"""Mandar o link do outro canal da casa (o site), levando a sacola quando há uma (OC-18, A1).

Proposto para o ato ``ask_other_channel`` ("quero ver no site", "manda o link"), só quando o cliente pede: nada
aqui oferece o outro canal sem pedido. O efeito é o convite (``send_link``): o executor cunha o acesso e, com
sacola aqui, a OFERTA dela; oferecer não tira a sacola daqui, quem a leva é o aceite do outro lado (a troca do
link). O alvo é a sacola do sujeito, que o executor lê para decidir o que vai junto.

A resposta sai do recibo: ``url`` (o link cunhado) e ``cart``, o que aconteceu com a sacola:

- ``carried``: a oferta foi junto, e ela passa ao abrir o link;
- ``stays``: havia sacola aqui e ela não pôde ir (fica na conversa);
- ``there``: a sacola já está no outro canal (nada a levar);
- ``none``: não há sacola.
"""

from __future__ import annotations

from conversational_commerce.policy import Proposal
from conversational_commerce.reply import PartSpec, SlotSpec, Template

from ..state import EffectPlan
from ._effects import FAILED, PENDING, SHARED, commitment_id

MOVE = "send_link"
ACT = "ask_other_channel"
EFFECT = True
_URL = {"url": SlotSpec(("receipt:success",), "url")}
TEMPLATES = (
    Template("send_link.sent", "1", MOVE, "Continue on the website: {url}", dict(_URL)),
    Template("send_link.sent_with_cart", "1", MOVE, "Continue on the website: {url}\nYour cart goes along.",
             dict(_URL)),
    Template("send_link.sent_cart_stays", "1", MOVE,
             "Continue on the website: {url}\nYour cart stays here in the conversation.", dict(_URL)),
    Template("send_link.sent_cart_there", "1", MOVE,
             "Continue on the website: {url}\nYour cart is already on the website.", dict(_URL)),
    *SHARED,
)
BY_CART = {"carried": "send_link.sent_with_cart", "stays": "send_link.sent_cart_stays",
           "there": "send_link.sent_cart_there"}


def propose(state, need):
    if need.act != ACT or state.subject.cart_ref is None or need.need_id in state.refused:
        return None
    return Proposal(candidate_ref=f"{need.need_id}:{MOVE}", need_id=need.need_id, move=MOVE, content={},
                    situation=state.situation(need, change_reversible=True))


def effect(state, need) -> EffectPlan:
    # Cada pedido é um convite novo (o link é de uso único): o evento que pediu entra no comando, e um pedido novo
    # nunca recebe o recibo (o link) de antes. O mesmo evento não chega duas vezes: o RECEBER deduplica.
    asked_in = state.event_id or need.need_id
    return EffectPlan(action=MOVE, target=state.subject.cart_ref, parameters={"asked_in": asked_in},
                      expected_versions={}, basis="line")


def reply(state, need):
    receipt = state.receipts.get(need.need_id)
    if receipt is None:
        # Sem recibo neste turno (sombra): o espaço aponta um recibo que não existe e a verificação segura.
        return PartSpec(MOVE, "send_link.sent", {"url": ("receipt", f"none.{need.need_id}")})
    if receipt.status == "failure":
        return PartSpec("inform_limitation", FAILED.template_id)
    if receipt.status != "success":
        return PartSpec("wait", PENDING.template_id, {"deadline": ("commitment", commitment_id(receipt.command_id))})
    template = BY_CART.get(str(receipt.domain_refs.get("cart") or ""), "send_link.sent")
    return PartSpec(MOVE, template, {"url": ("receipt", receipt.command_id)})
