"""A casca: toma o lote de uma conversa, monta o turno do núcleo e o roda.

Chegar, esperar a vez, saber quem é, enviar e passar à equipe são do canal (``concierge/service.py``), e valem para as duas
Concierges. Aqui fica só o que liga isso ao núcleo: as portas que não são conversa, quem confere a fala e quem lê o sim.
"""

from __future__ import annotations

import hashlib
import logging
import time
from dataclasses import replace

from django.utils import timezone

from shopman.shop.conversational.kernel.contracts import Answer, Out, Party, Profile, TurnRecord
from shopman.shop.conversational.kernel.ears import consent_reader, reviewer
from shopman.shop.conversational.kernel.model import Attendant
from shopman.shop.conversational.kernel.turn import turn
from shopman.shop.models import Conversation, ConversationMessage, Shop
from shopman.storefront.concierge import login_door, metrics, service
from shopman.storefront.conversation import minds, reading
from shopman.storefront.conversation.card import CARD_TYPED, typed_card
from shopman.storefront.conversation.closing import TAX_ID, ClosingStore
from shopman.storefront.conversation.document import typed_document
from shopman.storefront.conversation.person import WithPerson
from shopman.storefront.conversation.shelf import ASSURANCE, ShopShelf, asked, send
from shopman.storefront.services import orders

logger = logging.getLogger(__name__)


class STORE(WithPerson, ClosingStore):
    """A loja da conversa, num lugar só. Vale por um turno."""


FAILED = "Não consegui terminar de responder. Me diga o que ficou faltando ou, se preferir, chamo alguém da equipe."
#: O prazo mais a última resposta da IA cabem nos 120 s em que a conversa é deste turno (``service._claim``).
PROFILE = Profile(max_steps=6, deadline_s=30, settle_s=5, fallback=FAILED)
CARD_HIDDEN, CARD_READ = "[número de cartão]", "A pessoa mandou o número do cartão. A casa não o guarda, e já disse isso a ela."
TRIES = 3        # quantas vezes o mesmo lote cai antes de a equipe assumir


def attend(conversation_id: int, binding_id: int) -> service.TurnResult:
    """Responde o que chegou, uma vez. Quem chama repete enquanto houver mais (``concierge/handler.py``, por ``service.run_turn``)."""
    talk, binding, lot = service._claim(conversation_id, binding_id)
    result = service.TurnResult(talk.pk, pending_more=bool(getattr(talk, "_claim_busy", False)))
    if not lot:
        return result
    ids = [one.pk for one in lot]
    try:
        if binding.identity_assurance != "verified_customer":
            # O perfil do corpo só vale com a mensagem identificada pelo provedor; sem isso, quem diz é o assinante (ADR-050).
            service.identify(talk, binding, {} if talk._limited_event_assurance else lot[0].envelope.get("profile"))
        if not talk.messages.filter(transport_state="executing").exists():        # o turno que as escreveu caiu: saem antes da resposta nova
            send(talk, binding, talk.messages.filter(transport_state="prepared").order_by("pk"))
        service.assert_turn_authority(talk, for_mutation=False)
        shelf = _answered(talk, binding, lot)
        result.replies = shelf.sent or []
        result.processed_message_ids = ids if shelf.sent is not None else []
    except service.TurnRevoked:
        result.fallback = "revoked"
    except minds.NotReady as error:
        logger.error("conversation.not_ready conversation=%s: %s", talk.pk, error)
        result.handoff = service.mark_handoff(talk, binding, service.ENGINE_ABSTAINED_REASON, consumed_ids=ids)
    except Exception:
        # Nada foi consumido: o turno roda de novo e retoma do recibo. Se cai sempre, a pessoa não fica esperando.
        Conversation.objects.filter(pk=talk.pk).update(consecutive_failures=talk.consecutive_failures + 1)
        if talk.consecutive_failures + 1 < TRIES:
            raise
        logger.exception("conversation.turn_failed conversation=%s", talk.pk)
        result.handoff = service.mark_handoff(talk, binding, service.ENGINE_ABSTAINED_REASON, consumed_ids=ids)
    finally:
        Conversation.objects.filter(pk=talk.pk, turn_fence=talk.turn_fence).update(claim_until=None)
    result.pending_more = bool(service.unanswered_inbound(talk, binding))
    return result


def _answered(talk: Conversation, binding, lot: list) -> ShopShelf:
    meter = metrics.TurnMeter()
    meter.received_at = lot[-1].created_at
    late = any(one.envelope.get("correlation_ref") == service.LATE_SOURCE for one in lot)
    shelf = ShopShelf(talk, binding, lot, opening=service.copy_message(service.LATE_REPLY_COPY_KEY) if late else "", meter=meter)
    said = _door(talk, binding, lot)
    if said is not None:
        meter.layer = metrics.LAYER_CONTEXT
        shelf.save(talk.turn_fence, tuple(str(one.pk) for one in lot), Out((said,), said, None) if said else None,
                   TurnRecord(at=timezone.now()))
        return shelf
    for order in reading._orders_of(talk, binding.identity_assurance == "verified_customer"):
        orders.resolve_timeouts_if_due(order)        # o prazo que venceu se resolve antes de a casa dizer como o pedido está
    meter.layer = metrics.LAYER_FRAMEWORK
    shelf.store = STORE()
    turn(str(talk.pk), store=shelf.store, shelf=shelf, profile=PROFILE, clock=timezone.now, **_minds(binding, meter))
    return shelf


def _minds(binding, meter) -> dict:
    """Quem fala, quem confere a fala e os dois que leem o sim. Falta um, a conversa não atende."""
    voice = ((Shop.load().ai_routes or {}).get(minds.WRITES) or {}).get("voice", "").strip()
    if service._read_only(binding):
        raise minds.NotReady("a conexão está em só leitura")
    if not voice:
        raise minds.NotReady("a voz de quem escreve ao cliente está vazia (Integrações)")
    writes, reviews, second = (minds.think(role, meter) for role in (minds.WRITES, minds.REVIEWS, minds.SECOND))
    ends = time.monotonic() + PROFILE.deadline_s        # o turno começa agora
    line_by_line = minds.by_line(reviews, lambda: ends - time.monotonic())
    return {"model": Attendant(writes, voice), "checks": (reviewer(line_by_line),), "readers": (consent_reader(reviews), consent_reader(second))}


def _door(talk: Conversation, binding, lot: list) -> str | None:
    """O que a casa responde sem conversa: mídia sozinha, o teto do dia, a entrada no site e a sacola que chega pelo código.
    ``""`` se a resposta já saiu por outra porta; ``None`` se é conversa."""
    text = "\n".join(one.text for one in lot)
    if all(one.envelope.get("message_type", "text") not in service.CONVERSATIONAL_MESSAGE_TYPES for one in lot):
        return service.copy_message("CONCIERGE_MEDIA_UNSUPPORTED")
    if service._bump_turn_counter(talk) > int(service.config().get("max_turns_per_day") or 80):
        return service.copy_message("CONCIERGE_TURN_LIMIT")
    if (sent := login_door.answer(talk, binding, text)) is not None:
        return sent
    arrival = service._cart_arrival(talk, binding, text)
    return arrival and arrival.reply_text


# ── o que não se guarda nem se mostra à IA ───────────────────────────────────


def veil(text: str, *, asked: bool) -> tuple[str, str | None]:
    """A fala sem o cartão e sem o documento, e os dígitos do documento; ``None`` se não há documento."""
    if typed_card(text):
        return CARD_HIDDEN, None
    digits, said, _sure = typed_document(text, asked=asked) or (None, text, False)
    return said, digits


def entering(talk: Conversation, text: str, envelope: dict) -> tuple[str, str | None]:
    """A fala como se grava, antes de gravar. O resumo do conteúdo também se refaz: o de um CPF sozinho se descobre."""
    said, digits = veil(text, asked=asked(talk).get("ask_kind") == f"sealed:{TAX_ID}")
    if said != text:
        envelope["payload_hash"] = hashlib.sha256(said.encode()).hexdigest()
    if said == CARD_HIDDEN:
        envelope["receipt"] = ["refused", CARD_TYPED, CARD_READ, ""]
    return said, digits


def sealed(talk: Conversation, binding, entry: ConversationMessage, digits: str) -> None:
    """O documento vai da entrada direto à loja, que é quem o guarda; aqui fica só o que ela respondeu."""
    who = Party(str(talk.pk), ASSURANCE.get(binding.identity_assurance, "anonymous"), 0)
    for _ in range(TRIES):        # outra mensagem pode chegar no meio, e a loja só muda o que a conversa de agora pediu
        fence = Conversation.objects.values_list("turn_fence", flat=True).get(pk=talk.pk)
        receipt = STORE().act(replace(who, rev=fence), Answer(TAX_ID, digits, (str(entry.pk),)), slot=str(entry.pk))
        if fence == Conversation.objects.values_list("turn_fence", flat=True).get(pk=talk.pk):
            break
    ConversationMessage.objects.filter(pk=entry.pk).update(
        envelope={**entry.envelope, "receipt": [receipt.state, receipt.block.text, receipt.block.read, receipt.topic]})
