"""A estante da conversa: ``Shelf`` sobre o que o canal já guarda.

Nenhum estado novo. ``turn_fence`` é a revisão, os recibos são os da loja, e a pergunta armada se calcula: é a que fecha a
última coisa que a pessoa recebeu, se nada chegou dela antes disso. Aviso de pedido, nota da equipe ou envio incerto
desarmam sozinhos. O envio, com tentativa registrada e janela de 24 horas, é o de sempre (``service._dispatch_reply``).
"""

from __future__ import annotations

import hashlib
from dataclasses import asdict
from datetime import datetime
from itertools import takewhile

from django.db import transaction

from shopman.shop.conversational.kernel.contracts import Block, Inbound, Out, Receipt, Say, TurnRecord
from shopman.shop.conversational.kernel.contracts import Conversation as Talk
from shopman.shop.models import Conversation, ConversationMessage
from shopman.shop.services.notification import ORDER_NOTICE_NOTE
from shopman.storefront.concierge import service, transport, triage
from shopman.storefront.conversation import person

#: O que entrou sem ser texto, como a IA o lê: o endereço do arquivo nunca.
MEDIA = {"audio": "[enviou um áudio]", "image": "[enviou uma imagem]", "video": "[enviou um vídeo]", "file": "[enviou um arquivo]"}
KIND = ConversationMessage.Kind
TAIL = 20        # quantas mensagens do fim da conversa a IA lê
TO_COPY = 40        # deste tamanho e sem um espaço, a parte é um código: vai sozinha, para a pessoa copiar
ASSURANCE = {"verified_customer": "verified", "transport_subject": "transported"}


class ShopShelf:
    """``Shelf`` de um turno: a conversa tomada por ``service._claim``, com o lote dela."""

    def __init__(self, talk: Conversation, binding, lot: list[ConversationMessage], *, store=None, opening: str = "", meter=None):
        self.talk, self.binding, self.lot, self.store, self.opening, self.meter = talk, binding, lot, store, opening, meter
        self.sent: list[str] | None = None        # o que saiu; ``None`` enquanto nada foi gravado

    def load(self, key: str) -> Talk:
        talk = Conversation.objects.get(pk=key)
        armed, armed_at, shown = self._armed()
        pending = tuple(_entered(one, asked(talk)) for one in self.lot)
        own = {armed, *(entry.id for entry in pending)}
        done = {slot: Receipt("applied", Block(text, read), topic)
                for slot, text, read, topic in (talk.flags or {}).get("receipts") or []
                if slot in own or slot.partition(":")[0] == pending[0].id}
        for one in self.lot:        # o que a casa já respondeu à própria entrada (``shell.sealed``), aceito ou não
            if kept := one.envelope.get("receipt"):
                done[str(one.pk)] = Receipt(kept[0], Block(*kept[1:3]), kept[3])
        return Talk(self.talk.turn_fence, "auto", pending, armed, armed_at, shown, self._tail(),
                    ASSURANCE.get(self.binding.identity_assurance, "anonymous"), tuple(done.items()))

    def _armed(self) -> tuple[str, datetime | None, str]:
        """A pergunta que fechou a última mensagem, e desde quando a pessoa a tem na tela: repetida logo em seguida, com o
        mesmo ``id``, é a mesma, e o tempo de ler conta da primeira vez."""
        spoken = self.talk.messages.filter(kind__in=(KIND.REPLY, KIND.NOTE)).order_by("-pk")
        last = spoken.first()
        sent = last and _arrived(last)
        shown = last.envelope.get("read", last.text) if sent else ""
        if not (sent and last.envelope.get("ask")):
            return "", None, shown
        after = self.talk.messages.filter(kind=KIND.INBOUND, pk__gt=last.envelope["inbound_max_id"])
        if any(_written_at(one) <= sent.completed_at for one in after):
            return "", None, shown
        same = takewhile(lambda one: one.envelope.get("ask") == last.envelope["ask"], spoken.iterator())
        first = min(one.completed_at for one in takewhile(bool, map(_arrived, same)))
        return last.envelope["ask"], first, shown

    def _tail(self) -> tuple[str, ...]:
        rows = self.talk.messages.filter(kind__in=(KIND.INBOUND, KIND.REPLY, KIND.NOTE), automation_eligible=True).exclude(
            kind=KIND.INBOUND, consumed_by__isnull=True).order_by("-pk")[:TAIL]
        return tuple(_told(row) for row in reversed(rows) if row.envelope.get("read") != "")

    def save(self, expected_rev: int, consumed: tuple[str, ...], out: Out | None, record: TurnRecord) -> bool:
        """Grava o lote e a mensagem juntos, e só então envia, parte por parte. ``False``: a conversa andou, nada saiu."""
        with transaction.atomic():
            talk = Conversation.objects.select_for_update().get(pk=self.talk.pk)
            if (talk.turn_fence, talk.state) != (expected_rev, Conversation.State.ACTIVE):
                return False
            talk.messages.filter(pk__in=consumed, consumed_by__isnull=True).update(consumed_by=expected_rev)
            Conversation.objects.filter(pk=talk.pk).update(consecutive_failures=0)
            parts = self._written(out, record) if out else []
        send(talk, self.binding, parts)
        if record.reasons and talk.state == Conversation.State.ACTIVE:
            service._alert(talk, "concierge_effect_unconfirmed", "A Concierge não terminou de responder, e segue na conversa. "
                           f"A pessoa escreveu: {triage.customer_quote(' '.join(map(_said, self.lot)))}")
        self.sent = [part.text for part in parts]
        return True

    def _written(self, out: Out, record: TurnRecord) -> list[ConversationMessage]:
        texts, parts = [piece for text in _messages((self.opening, *out.parts)) for piece in transport.semantic_blocks(self.binding, text)], []
        purpose = person.PROMISE if self.store and self.store.called else "reply"
        evidence = service._best_window_evidence(self.binding, self.lot, purpose=purpose)
        for text in texts:
            last = len(parts) == len(texts) - 1
            parts.append(ConversationMessage.objects.create(
                conversation=self.talk, binding=self.binding, role=ConversationMessage.Role.ASSISTANT, kind=KIND.REPLY, text=text,
                content=[{"type": "text", "text": text}], transport_state="prepared", usage=service._turn_usage(self.meter) if last else {},
                envelope={
                    "version": 3, "connection_key": self.binding.connection_key, "turn_fence": self.talk.turn_fence, "purpose": purpose,
                    "depends_on": parts[-1].pk if parts else None, "inbound_max_id": self.lot[-1].pk, "window_evidence": evidence,
                    "content_hash": hashlib.sha256(text.encode()).hexdigest(),
                    # A mensagem inteira, como a IA a lê, mora na última parte: aceita ela, todas foram.
                    "read": "\n".join(filter(None, (self.opening, out.read))) if last else "",
                    "ask": out.ask.id if last and out.ask else "", "ask_kind": out.ask.kind if last and out.ask else "",
                    **({"record": _record(record)} if last else {}),
                },
            ))
        return parts


def send(talk: Conversation, binding, parts) -> None:
    for part in parts:
        if part.envelope["purpose"] == person.PROMISE:
            person.hand_over(talk, binding)        # antes de enviar: a promessa sai já cumprida
        service._dispatch_reply(talk, part)


def _messages(parts: tuple[str, ...]) -> list[str]:
    """Uma mensagem só, que chega inteira ou não chega. À parte, só o código que se copia."""
    messages, apart = [], True
    for part in filter(None, parts):
        code = len(part) >= TO_COPY and not any(map(str.isspace, part))
        if apart or code:
            messages.append(part)
        else:
            messages[-1] += f"\n\n{part}"
        apart = code
    return messages


def _arrived(row: ConversationMessage):
    """O envio que o canal aceitou desta mensagem, ou ``None``."""
    return row.outbound_attempts.filter(state__in=service.RECEIVED).last()


def asked(talk: Conversation) -> dict:
    """O envelope da última resposta: a pergunta que ela fez (``ask``) e o que ela espera (``ask_kind``)."""
    return talk.messages.filter(kind=KIND.REPLY).order_by("-pk").values_list("envelope", flat=True).first() or {}


def _entered(row: ConversationMessage, last: dict) -> Inbound:
    """A localização responde à pergunta do endereço; sem ela, é uma fala, e a IA segue com a pessoa."""
    where = row.envelope.get("location")
    if where and last.get("ask_kind") == "sealed:location":
        return Inbound(str(row.pk), _written_at(row), "sealed:location", ask=last["ask"], value=where)
    return Inbound(str(row.pk), _written_at(row), "text", _said(row))


def _written_at(row: ConversationMessage) -> datetime:
    """A fala que a varredura trouxe entrou minutos depois de escrita: vale a hora do canal, ou a mais antiga possível."""
    late = row.envelope.get("correlation_ref") == service.LATE_SOURCE
    return datetime.fromisoformat(row.envelope["occurred_at"]) if late and row.envelope.get("occurred_at") else row.created_at


def _said(row: ConversationMessage) -> str:
    return MEDIA.get(row.envelope.get("message_type"), row.text)


def _told(row: ConversationMessage) -> str:
    """Uma mensagem passada, como a IA pode ler: o aviso de pedido leva link e código, e o pedido já está na vista."""
    if row.kind == KIND.INBOUND:
        return f"a pessoa: {_said(row)}"
    if row.kind == KIND.NOTE:
        return f"[a casa avisou a pessoa sobre o pedido {row.envelope['order_ref']}]" if row.envelope.get("kind") == ORDER_NOTICE_NOTE else f"[{row.text}]"
    unsure = "" if row.transport_state in service.RECEIVED else " [esta mensagem pode não ter chegado inteira]"
    return f"você: {row.envelope.get('read', row.text)}{unsure}"


def _record(record: TurnRecord) -> dict:
    """O registro do turno em JSON: um passo é uma fala (``lines``) ou os pedidos (``calls``)."""
    steps = [{"lines": step.lines} if isinstance(step, Say) else {"calls": [{"offer": call.offer, "args": dict(call.args)} for call in step]}
             for step in record.steps]
    return {**{name: value for name, value in asdict(record).items() if name not in ("at", "steps")}, "at": record.at.isoformat(), "steps": steps}
