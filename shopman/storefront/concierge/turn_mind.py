"""A IA do turno, pela porta única da casa (``shopman.shop.ai``): freio, medidor e conexão são os de lá."""
from __future__ import annotations

import logging
import re

from django.utils import timezone

from shopman.shop.conversational.turn import Request
from shopman.shop.models import Shop

from .service import assert_turn_authority
from .turn_veil import Veil

logger = logging.getLogger(__name__)
PURPOSE = "concierge_turn"
#: A leitura curta do que a resposta afirma: função e rota próprias no Admin.
CHECK = "concierge_confer"
#: Como a IA pensa antes de responder, e o limite, que vale para os dois. Sem pensar: ``{"thinking": {"type": "disabled"}, "max_tokens": 2000}``.
REASONING = {"output_config": {"effort": "low"}, "max_tokens": 8000}
#: Quem só lê e classifica (o aceite, a conferência) não precisa pensar: foi assim que se mediu.
READING = {"thinking": {"type": "disabled"}, "max_tokens": 2000}
#: O que sobra da posse da conversa para a loja agir e enviar depois da IA. Quanto se espera por resposta é de ``ai.WAIT_S`` e da rota.
MARGIN_S = 15.0
WHY = {"turn_deadline": "a IA demorou demais", "max_tokens": "a resposta da IA foi cortada no limite", "refusal": "a IA se recusou a responder"}


def _public() -> re.Pattern:
    """O endereço e os contatos da casa, como estão no cadastro dela, com a pontuação que for: dado da casa não é dado do cliente. A rua só com o número."""
    shop = Shop.load() or Shop()
    digits = re.sub(r"\D", "", shop.phone or "").removeprefix("55")
    street = f"{shop.route} {shop.street_number}" * bool(shop.route and shop.street_number)
    forms = [r"\W{1,3}".join(map(re.escape, re.findall(r"\w+", value or ""))) for value in (shop.full_address, street, shop.postal_code, shop.email)]
    forms += [r"(?:\+?55\W{0,2})?\(?" + r"\W{0,2}".join(digits)] if len(digits) > 7 else []
    return re.compile(rf"(?<!\w)({'|'.join(sorted(filter(None, forms), key=len, reverse=True)) or '(?!)'})(?!\w|[-./]\d)", re.I)


class AnswerCut(Exception):
    """A IA parou antes de terminar: a resposta pela metade nunca vai ao cliente."""


class OutOfTime(Exception):
    """A posse da conversa está no fim: outra resposta chegaria depois dela, e outro turno já poderia estar respondendo."""


class Mind:
    """A IA do turno, pela porta única (freio, medidor e conexão). Falha vira resposta vazia e fica anotada."""

    def __init__(self, conversation, veil: Veil) -> None:
        self.conversation, self.veil, self.failures, self.gone = conversation, veil, [], set()
        self.unchecked: list[str] = []  # as conferências que não vieram

    def _cover(self, text: str) -> str:
        """Todo campo passa pelo mesmo sigilo, menos o que a casa publica dela."""
        return "".join(piece if n % 2 else self.veil.cover(piece) for n, piece in enumerate(_public().split(text)))

    def __call__(self, request: Request) -> str:
        from shopman.shop import ai

        from .reading_health import record_read

        purpose = CHECK if request.purpose == "confer" else PURPOSE
        if purpose in self.gone:
            return ""
        assert_turn_authority(self.conversation, for_mutation=False)  # ele escreveu no meio: outra resposta já não serve
        meter = getattr(self.conversation, "_meter", None)
        try:
            left = (self.conversation.claim_until - timezone.now()).total_seconds() - MARGIN_S
            if left <= 0:
                raise OutOfTime("turn_deadline")
            client, model = ai.anthropic_client(purpose, timeout=left / 2, max_retries=int(purpose == PURPOSE))  # as duas tentativas cabem no que resta; a conferência é o turno que repete
            client = meter.wrap(client, "turn" if purpose == PURPOSE else "check") if meter is not None else client
            answer = client.messages.create(  # o texto fixo vai primeiro e marcado, para o cache valer
                model=model, **(REASONING if request.purpose == "turn" else READING), messages=[{"role": "user", "content": self._cover(request.user)}],
                system=[{"type": "text", "text": self._cover(request.system), "cache_control": {"type": "ephemeral"}}])
            if getattr(answer, "stop_reason", "") in WHY:
                raise AnswerCut(answer.stop_reason)
        except Exception as failure:  # noqa: BLE001 - toda falha da IA vira fato, e o cliente é atendido mesmo assim
            if isinstance(failure, (ai.AINotConfigured, OutOfTime)):
                self.gone.add(purpose)  # sem conexão, no teto do dia ou sem tempo: insistir não muda
            cause = str(failure) if isinstance(failure, (AnswerCut, OutOfTime)) else getattr(failure, "code", "") or type(failure).__name__
            (self.failures if purpose == PURPOSE else self.unchecked).append(cause)
            logger.warning("concierge.turn.ai_failed conversation=%s purpose=%s cause=%s", self.conversation.pk, purpose, cause)
            if purpose == PURPOSE:  # a conferência se conta por mensagem, no fim do turno: a leitura torta também é falha
                record_read(ok=False)
            return ""
        if purpose == PURPOSE:
            record_read(ok=True)
        return "".join(getattr(block, "text", "") or "" for block in answer.content or [] if getattr(block, "type", "") == "text")
