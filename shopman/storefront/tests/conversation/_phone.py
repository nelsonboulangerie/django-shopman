"""O telefone de quem escreve e a IA de roteiro: tudo entre os dois é de verdade.

O WhatsApp é falso só na rede (``urlopen`` do ManyChat), e a IA só na borda dela (``minds.think``). Entrada, fila, trabalhador,
núcleo, loja e banco são os do ar.
"""

from __future__ import annotations

import json
from datetime import timedelta
from io import BytesIO

import pytest
from django.core.management import call_command
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from shopman.orderman.models import Directive

from shopman.shop.adapters import notification_manychat
from shopman.shop.conversational.kernel.ears import CONSENT, REVIEW
from shopman.shop.models import Conversation, ConversationBinding, ConversationMessage, OutboundAttempt
from shopman.storefront.concierge import service
from shopman.storefront.conversation import minds

CPF, WRONG, CARD = "390.533.447-05", "390.533.447-06", "4111 1111 1111 1111"
KEY, SUBJECT, CONNECTION = "chave-de-teste", "4685528796186498", "manychat-whatsapp-primary"
#: A voz que se mediu com IA de verdade (``Shop.ai_routes["conversation"]["voice"]``).
VOICE = ('Fale curto, com gentileza, na primeira pessoa do plural ("nós", nunca "a gente"), sem travessão e sem emoji, a não ser um 💛 ao '
         'agradecer ou se despedir. Ao perguntar ou oferecer algo, dizemos "gostaria". Para saber como a pessoa recebe o pedido, dizemos '
         '"Seria para entrega ou retirada?". Ao agradecer, dizemos "obrigada". Quando um item não está disponível, dizemos só isso e, se '
         'a casa mostra, quando volta; nunca o motivo.')


class Mind:
    """A IA de roteiro. Cada passo de quem atende é um pedido, uma fala, ou uma função que devolve um dos dois."""

    def __init__(self):
        self.steps, self.verdicts, self.read, self.meanwhile = [], {}, [], []
        self.bars = {}        # a frase que a revisão barra uma vez, e por quê
        self.cuts = {}        # a frase que a revisão não chega a ler, e quantas vezes

    def will(self, *steps):
        self.steps += steps

    def think(self, purpose, _meter):
        def answers(instruction, material, _shape):
            self.read.append(material)
            if instruction == CONSENT:
                said = json.loads(material)["said"]
                verdict = self.verdicts.get(" ".join(said), "other")
                return {"meant": "", "besides": "", "verdict": verdict() if callable(verdict) else verdict}
            if instruction == REVIEW:
                for text in json.loads(material)["lines"].values():
                    if self.cuts.get(text):
                        self.cuts[text] -= 1
                        raise minds.Failed("cortada")
                whys = {line: self.bars.pop(text, "") for line, text in json.loads(material)["lines"].items()}
                return {"lines": [{"line": int(line), "approved": not why, "why": why} for line, why in whys.items()]}
            step = self.steps.pop(0)
            step = step() if callable(step) else step
            if isinstance(step, Exception):
                raise step
            return step
        return answers


def ask(offer, **args):
    return {"calls": [{"offer": offer, "args": args}]}


def say(*lines):
    return {"lines": list(lines)}


class Phone:
    """Quem escreve, e o que chegou a ela."""

    def __init__(self, world, mind):
        self.world, self.mind, self.heard, self.fields, self.outcomes = world, mind, [], [], []

    @property
    def talk(self) -> Conversation:
        return ConversationBinding.objects.get(subject=SUBJECT).conversation

    def network(self, request, timeout=None):
        body = json.loads(request.data)
        if "field_name" in body:
            self.fields.append(body["field_value"])
        else:
            outcome = self.outcomes.pop(0) if self.outcomes else None
            if callable(outcome):
                outcome = outcome(body)
            if isinstance(outcome, BaseException):
                raise outcome
            self.heard += [one["text"] for one in body["data"]["content"]["messages"]]
        return BytesIO(json.dumps({"status": "success"}).encode())

    def writes(self, text, subject=SUBJECT, **body):
        """A mensagem entra pela porta de fora, e só entra: quem responde é o trabalhador."""
        answer = Client().post(
            reverse("concierge:connection-events", args=[CONNECTION]), content_type="application/json", headers={"x-api-key": KEY},
            data=json.dumps({"subscriber_id": subject, "text": text, "provider_timestamp": f"{timezone.localtime():%Y-%m-%d %H:%M:%S.%f}", **body}))
        assert answer.status_code < 300, answer.content
        return answer.json()

    def works(self):
        """O trabalhador das diretivas, uma volta."""
        Directive.objects.filter(topic=service.TURN_TOPIC, status="queued").update(available_at=timezone.now() - timedelta(seconds=1))
        call_command("process_directives", "--topic", service.TURN_TOPIC, "--limit", "5")

    def says(self, text, *steps, **body) -> str:
        """Escreve, a IA segue o roteiro, e devolve o que chegou a ela."""
        self.mind.will(*steps)
        before = len(self.heard)
        self.writes(text, **body)
        self.works()
        return "\n---\n".join(self.heard[before:])

    def takes_a_minute(self):
        """O "sim" que chega em cima da pergunta não vale: a pessoa não teve tempo de ler."""
        OutboundAttempt.objects.update(completed_at=timezone.now() - timedelta(minutes=1))

    @property
    def replies(self) -> list[ConversationMessage]:
        return list(self.talk.messages.filter(kind="reply").order_by("pk"))


@pytest.fixture
def mind(monkeypatch):
    mind = Mind()
    monkeypatch.setattr(minds, "think", mind.think)
    return mind


@pytest.fixture
def phone(world, mind, settings, monkeypatch):
    """A cliente do mundo pequeno, com o número provado, escrevendo pelo WhatsApp a uma conversa da Concierge nova."""
    settings.SHOPMAN_MANYCHAT = {"api_token": "de-mentira"}
    settings.SHOPMAN_CONCIERGE = {
        "enabled": True, "contract_version": 3, "channel_ref": "web", "human_return_enabled": True, "transfer_enabled": True,
        "connections": {CONNECTION: {
            "active": True, "provider": "manychat", "account": "conta", "channel": "whatsapp",
            "adapter_path": "shopman.storefront.concierge.transport.ManyChatWhatsAppAdapter",
            "options": {
                "authentication": {"scheme": "api_key", "keys": [KEY]}, "allowed_subjects": [SUBJECT], "handoff_field": "concierge_handoff",
                "response_window": {
                    "policy": "manychat-whatsapp-customer-care-24h-v1", "source": "manychat_whatsapp_last_interaction",
                    "field": "provider_timestamp", "timezone": "America/Sao_Paulo", "authentication": "api_key",
                    "duration_seconds": 86400, "purposes": ["reply", "handoff_ack"]},
            }}},
    }
    world.shop.brand_voice = "Responda APENAS com o texto pedido."        # a de quem escreve anúncio: aqui não vale
    world.shop.ai_routes = {"conversation": {"voice": VOICE}}
    world.shop.save()
    Conversation.objects.filter(pk=world.talk.pk).update(flags={"engine": "kernel"})
    ConversationBinding.objects.create(
        conversation=world.talk, provider="manychat", account="conta", transport_channel="whatsapp", subject=SUBJECT,
        connection_key=CONNECTION, status="active", identity_assurance="verified_customer", activated_at=timezone.now())
    phone = Phone(world, mind)
    monkeypatch.setattr(notification_manychat, "urlopen", phone.network)
    return phone
