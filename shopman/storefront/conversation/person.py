"""Pedir uma pessoa: uma oferta que está sempre na mesa, em cima da loja que for.

A oferta só promete. Quem passa a conversa é a estante, na ordem que não perde ninguém: grava a promessa, chama a equipe e só
então a envia. Se o processo cai no meio, a promessa por enviar é a dívida que ``service.recover_pending`` paga.
"""

from __future__ import annotations

from dataclasses import replace

from shopman.shop.conversational.kernel.contracts import Answer, Block, Offer, Receipt
from shopman.shop.services import business_calendar as calendar
from shopman.storefront.concierge import service, triage

PERSON, PROMISE = "person", "handoff_ack"        # a oferta, e o propósito com que a promessa pode sair com a equipe já na conversa
CALLED = "Já chamei alguém da equipe, que segue com você por aqui."
CLOSED = "Já avisei a equipe. Agora a casa está fechada, e alguém fala com você por aqui {when}."
OFFER = Offer(PERSON, "act", "Chama alguém da equipe, que passa a atender no seu lugar. Só se a pessoa quer isso.", {}, True, "", False)


class WithPerson:
    """Vai antes da loja na herança: ``class Store(WithPerson, ShopStore)``. Vale por um turno."""

    called = False

    def look(self, who, ref, args):
        view = super().look(who, ref, args)
        if self.called:        # quem segue agora é a equipe: a casa não pergunta mais nada, e só o aviso que não se cala fica
            return replace(view, blocks=tuple(block for block in view.blocks if block.sole), ask=None, missing="")
        return view if ref else replace(view, offers=(*view.offers, OFFER))

    def act(self, who, change, *, slot):
        rest = change if isinstance(change, Answer) else tuple(call for call in change if call.offer != PERSON)
        done = super().act(who, rest, slot=slot) if rest else Receipt("applied", Block("", ""))
        if rest == change or done.state != "applied":
            return done
        self.called = True
        state = calendar.current_business_state()
        text = CALLED if state.is_open else CLOSED.format(when=calendar.format_next_opening(state.next_open_at) or "assim que a casa abrir")
        return Receipt("applied", Block(*(" ".join(filter(None, (said, text))) for said in (done.block.text, done.block.read))))


def hand_over(talk, binding) -> None:
    """A equipe assume, e o cartão diz quem pediu e com que palavras. Repetir não abre outro cartão."""
    where, urgency = triage.ROUTES["human"]
    why = triage.Triage("human", urgency, where, summary="", source="kernel")
    service.mark_handoff(talk, binding, why.reason_line(), triage=why)
