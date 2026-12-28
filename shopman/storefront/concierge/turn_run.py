"""O turno novo dentro do atendimento: a conversa que ele lê, a IA que responde e o que fica guardado.

``service.run_turn`` cuida da posse, da janela, das regras da casa e do envio; aqui a fala vira ``TurnOutcome``.
"""
from __future__ import annotations

import logging
from datetime import timedelta

from django.utils.dateparse import parse_datetime

from shopman.shop.conversational.turn import Line, Reply, Request, turn
from shopman.shop.models import ConversationMessage as Message
from shopman.shop.models import Shop

from . import house_rules, metrics, tools, verification
from .model_reader import _address_pending
from .service import RETURN_NOTE, assert_turn_authority, send_out_of_turn
from .triage import NOW, TEAM, Triage
from .turn_outcome import TurnOutcome
from .turn_shop import ShopmanShop
from .turn_text import messages
from .turn_veil import Veil, for_team

logger = logging.getLogger(__name__)
PURPOSE = "concierge_turn"
#: Como a IA pensa antes de responder, e o limite da resposta: o pensamento sai do mesmo limite. Troca-se só aqui.
#: Para pensar, por exemplo: ``{"output_config": {"effort": "low"}, "max_tokens": 8000}``.
REASONING = {"thinking": {"type": "disabled"}, "max_tokens": 2000}
#: Três respostas cabem na posse da conversa (120 s), com folga para a loja.
TIMEOUT_S = 25.0
#: Um silêncio deste tamanho começa outra conversa.
APART = timedelta(hours=12)
#: Quantas mensagens para trás se olham; o tamanho do texto é teto do turno.
LOOK_BACK = 200
#: O que chegou ao cliente. O resto ele pode não ter lido, e um "sim" dele não o aceita.
REACHED = "accepted"
#: O que o cliente precisa saber que foi feito, mesmo que ele escreva no meio.
TOLD = {"place_order", "cancel_order", "confirm_change", "pay_order"}
#: Como a loja diz que uma recusa dela se resolve com uma pessoa.
ONLY_THE_TEAM = "quem resolve é a equipe"
WHY = {"max_tokens": "a resposta da IA foi cortada no limite", "refusal": "a IA se recusou a responder"}


class AnswerCut(Exception):
    """A IA parou antes de terminar: a resposta pela metade nunca vai ao cliente."""


class SwitchedOff(Exception):
    """A loja desligou o que a Concierge pode fazer (``Shop.conversational_live_*``): quem atende é a equipe."""


class Mind:
    """A IA do turno, pela porta única (freio, medidor e conexão). Falha vira resposta vazia e fica anotada."""

    def __init__(self, conversation) -> None:
        self.conversation, self.failures, self.gone = conversation, [], False

    def __call__(self, request: Request) -> str:
        from shopman.shop import ai

        from .reading_health import record_read

        if self.gone:
            return ""
        assert_turn_authority(self.conversation, for_mutation=False)  # ele escreveu no meio: outra resposta já não serve
        meter = getattr(self.conversation, "_meter", None)
        try:
            client, model = ai.anthropic_client(PURPOSE, timeout=TIMEOUT_S, max_retries=0)
            client = meter.wrap(client, "turn") if meter is not None else client
            answer = client.messages.create(  # o texto fixo vai primeiro e marcado, para o cache valer
                model=model, **REASONING, messages=[{"role": "user", "content": request.user}],
                system=[{"type": "text", "text": request.system, "cache_control": {"type": "ephemeral"}}])
            if getattr(answer, "stop_reason", "") in WHY:
                raise AnswerCut(answer.stop_reason)
        except Exception as failure:  # noqa: BLE001 - toda falha da IA vira fato, e o cliente é atendido mesmo assim
            self.gone = isinstance(failure, ai.AINotConfigured)  # sem conexão, ou no teto do dia: insistir não muda
            self.failures.append(str(failure) if isinstance(failure, AnswerCut) else getattr(failure, "code", "") or type(failure).__name__)
            logger.warning("concierge.turn.ai_failed conversation=%s cause=%s", self.conversation.pk, self.failures[-1])
            record_read(ok=False)
            return ""
        record_read(ok=True)
        return "".join(getattr(block, "text", "") or "" for block in answer.content or [] if getattr(block, "type", "") == "text")


class _Shop(ShopmanShop):
    """A loja deste turno, que lembra o que já fez e o cliente ainda não leu."""

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.told: list = []

    def run(self, name: str, args: dict):
        outcome = super().run(name, args)
        if outcome.ok and name in TOLD:
            self.told.append(outcome)
        return outcome


def _before(conversation, first: Message) -> list[Message]:
    """A conversa aberta: para trás, até um silêncio longo, com o que se perdeu no caminho também."""
    found, after = [], first.created_at
    talk = Message.objects.filter(conversation=conversation, kind__in=[Message.Kind.INBOUND, Message.Kind.REPLY])
    for message in talk.exclude(kind=Message.Kind.INBOUND, pk__gte=first.pk).order_by("-pk")[:LOOK_BACK]:
        if after - message.created_at > APART:
            break
        after = message.created_at
        found.insert(0, message)
    return found


def _left(before: list[Message], inbound: list[Message]) -> tuple[dict, dict]:
    """O que o turno anterior guardou, só se vale: ``(memória, referências do que é pessoal)``.

    Um "sim" só aceita o que chegou ao cliente (na dúvida, mostra-se de novo), antes de ele escrever, e nesta estada da
    conversa: a volta da equipe zera. Se a casa falou depois do turno, a última pergunta é outra e só o resumo segue de pé.
    A resposta que se perdeu não traz proposta, mas o que ela derrubou caiu.
    """
    replies = [m for m in reversed(before) if m.kind == Message.Kind.REPLY]
    private = next((m.envelope["private"] for m in replies if (m.envelope or {}).get("private")), {})
    turns = [m for m in replies if "turn" in (m.envelope or {})]
    seen = next((n for n, m in enumerate(turns) if m.transport_state == REACHED), None)
    if seen is None:
        return {}, private
    last = turns[seen]
    wrote = [parse_datetime(str((m.envelope or {}).get("occurred_at") or "")) or m.created_at for m in inbound]
    back = Message.objects.filter(conversation=last.conversation_id, envelope__kind=RETURN_NOTE, pk__gt=last.pk)
    if min(wrote) < last.created_at or back.exists():
        return {}, private
    memory = dict(last.envelope["turn"] or {})
    if last is replies[0]:
        return memory, private
    still = set.intersection(*(set(m.envelope["turn"].get("standing") or {}) for m in turns[:seen + 1]))
    return {"standing": {name: what for name, what in (memory.get("standing") or {}).items() if name in still}}, private


def answer(conversation, inbound: list[Message], said: str) -> TurnOutcome:
    """A resposta à fala ``said`` (as mensagens ``inbound``, juntas), já com o que a loja fez."""
    house = Shop.load()
    if not (house.conversational_live_inform and house.conversational_live_handoff and house.conversational_live_order):
        raise SwitchedOff("as três chaves da Concierge na loja precisam estar ligadas: a conversa vai à equipe")
    ctx = tools.ToolContext(conversation=conversation, channel_ref=conversation.channel_ref)
    before = _before(conversation, inbound[0])
    memory, private = _left(before, inbound)
    veil = Veil(private)
    shop = conversation._turn_shop = _Shop(ctx, [*(m.text for m in before if m.kind == Message.Kind.INBOUND), said], veil)
    orders = [order["order_ref"] for order in shop.orders()]  # só os de quem provou o número
    veil.orders = {ref.upper() for ref in orders}
    read = ((m, m.envelope["as_read"] if "as_read" in (m.envelope or {}) else veil.hide(m.text)) for m in before
            if m.kind == Message.Kind.INBOUND or m.transport_state == REACHED)
    lines = [Line("customer" if m.kind == Message.Kind.INBOUND else "house", text) for m, text in read if text]
    lines.append(Line("customer", veil.hide(said, awaiting_address="delivery_address_details" in _address_pending(conversation)[0])))
    mind = Mind(conversation)
    reply = turn(lines, shop, mind, memory=memory)
    _goes_to_the_team(reply, shop)
    fallback, done = reply.trace.get("fallback", ""), {a["call"].get("do") for a in reply.trace["actions"] if a["ok"]}
    _record(inbound[-1], reply, mind.failures, fallback)
    receipts = {house_rules.CART} if shop._bag() else set()
    if orders or done & TOLD:
        receipts |= {house_rules.CART, house_rules.ORDER}
    if reply.handoff or "ask_team" in done or verification.current(conversation):  # com a equipe: "te respondo por aqui" é verdade
        receipts |= {house_rules.VERIFY, house_rules.TEAM_NOTIFIED, house_rules.HANDOFF}
    texts = messages(reply)
    return TurnOutcome(
        reply_text=texts[0] if texts else "", extra_replies=texts[1:], order_ref=ctx.order_ref, layer=metrics.LAYER_FRAMEWORK,
        receipts=frozenset(receipts), own_words=" ".join(reply.parts), team=_for_team(reply, mind, fallback),
        as_read=messages(reply, shop.as_read), kept={"turn": reply.memory, "private": veil.known})


def _goes_to_the_team(reply: Reply, shop: ShopmanShop) -> None:
    """O que a loja disse que só a equipe resolve vai para ela agora, com a frase da recusa e a de quem continua."""
    refused = next((a for a in reply.trace["actions"] if not a["ok"] and ONLY_THE_TEAM in a["says"]), None)
    if refused is None or reply.handoff:
        return
    person = shop.run("call_person", {"reason": f"pedido que só a equipe resolve: {shop.said[-1]}"})
    says = refused["says"][:1].upper() + refused["says"][1:].rstrip(".") + "."
    reply.parts, reply.choices, reply.memory = [], None, {}
    reply.house, reply.handoff = [*reply.house, says, person.verbatim], person.handoff


def _record(message: Message, reply: Reply, failures: list[str], fallback: str) -> None:
    """O que a leitura fez com a fala, no registro que o Admin já mostra (``envelope["reader"]``)."""
    if failures or fallback:
        logger.warning("concierge.turn.fell_back conversation=%s fallback=%s ai=%s", message.conversation_id, fallback, ",".join(failures))
    message.envelope = {**(message.envelope or {}), "reader": {
        "path": f"regra_local:{failures[-1] if failures else 'resposta_ilegivel'}" if fallback else "ia", "gate": "", "alternatives": [],
        "acts": [{"act": a["call"].get("do") or "?", "fields": {} if a["ok"] else {"recusado": a["says"][:80]}} for a in reply.trace["actions"]],
        "fallbacks": [*failures, *(problem[:120] for found in reply.trace["problems"] for problem in found)], "moves": [fallback] if fallback else [],
        "templates": []}}
    message.save(update_fields=["envelope"])


def _for_team(reply: Reply, mind: Mind, fallback: str) -> Triage | None:
    """O cartão da equipe, quando a conversa passou para ela: o motivo, sem documento nem contato."""
    if not reply.handoff:
        return None
    if fallback != "person":
        return Triage("human", NOW, TEAM, for_team(reply.handoff), "turn")
    cause = WHY.get(mind.failures[-1], "a IA não respondeu") if mind.failures else "a IA não chegou a uma resposta certa"
    return Triage("human", NOW, TEAM, f"A Concierge parou: {cause}", "turn", escalated_by="no_useful_answer")


def envelopes(outcome: TurnOutcome, texts: list[str]) -> list[dict]:
    """O que cada mensagem do turno guarda: como a IA a relê e, na última, a memória."""
    if not outcome.kept:
        return [{} for _ in texts]
    same = len(outcome.as_read) == len(texts)  # um texto longo saiu em pedaços: a leitura inteira vai no primeiro
    read = outcome.as_read if same else ["\n\n".join(outcome.as_read), *[""] * (len(texts) - 1)]
    return [{"as_read": one, "turn": {}} for one in read[:-1]] + [{"as_read": read[-1], **outcome.kept}]


def tell_what_was_done(conversation, inbound: list[Message], heard=()) -> bool:
    """A resposta deste turno não vai sair, e a loja já registrou, mudou, cancelou ou cobrou um pedido: o recibo sai assim mesmo.

    Uma vez só, sem o que ele já recebeu (``heard``), e a fala que o pediu fica atendida; a que chegou no meio segue para outro turno, que lê o recibo.
    """
    shop = getattr(conversation, "_turn_shop", None)
    if shop is None or not shop.told:
        return False
    Message.objects.filter(pk__in=[m.pk for m in inbound], consumed_by__isnull=True).update(consumed_by=conversation.turn_fence)
    receipt = Reply(house=[o.verbatim for o in shop.told if o.verbatim], blocks=[b for o in shop.told for b in o.blocks])
    shop.told = []
    for number, (text, read) in enumerate(zip(messages(receipt), messages(receipt, shop.as_read), strict=True)):
        if text in heard:
            continue
        sent = send_out_of_turn(conversation, text, receipts={house_rules.ORDER}, send_key=f"turn:{inbound[-1].pk}:{number}")
        if sent is not None:
            sent.envelope = {**sent.envelope, "as_read": read, "turn": {}, "private": shop.veil.known}
            sent.save(update_fields=["envelope"])
    return True
