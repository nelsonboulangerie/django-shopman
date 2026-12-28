"""A IA do turno, pela porta única da casa (``shopman.shop.ai``): freio, medidor e conexão são os de lá."""
from __future__ import annotations

import logging

from django.utils import timezone

from shopman.shop.conversational.turn import Request

from .service import assert_turn_authority
from .turn_veil import Veil

logger = logging.getLogger(__name__)
PURPOSE = "concierge_turn"
#: Como a IA pensa antes de responder, e o limite da resposta: o pensamento sai do mesmo limite. Troca-se só aqui.
#: Para pensar, por exemplo: ``{"output_config": {"effort": "low"}, "max_tokens": 8000}``.
REASONING = {"thinking": {"type": "disabled"}, "max_tokens": 2000}
#: O que sobra da posse da conversa para a loja agir e enviar depois da IA. Quanto se espera por resposta é de ``ai.WAIT_S`` e da rota.
MARGIN_S = 15.0
WHY = {"turn_deadline": "a IA demorou demais", "max_tokens": "a resposta da IA foi cortada no limite", "refusal": "a IA se recusou a responder"}


class AnswerCut(Exception):
    """A IA parou antes de terminar: a resposta pela metade nunca vai ao cliente."""


class OutOfTime(Exception):
    """A posse da conversa está no fim: outra resposta chegaria depois dela, e outro turno já poderia estar respondendo."""


class Mind:
    """A IA do turno, pela porta única (freio, medidor e conexão). Falha vira resposta vazia e fica anotada."""

    def __init__(self, conversation, veil: Veil) -> None:
        self.conversation, self.veil, self.failures, self.gone = conversation, veil, [], False

    def __call__(self, request: Request) -> str:
        from shopman.shop import ai

        from .reading_health import record_read

        if self.gone:
            return ""
        assert_turn_authority(self.conversation, for_mutation=False)  # ele escreveu no meio: outra resposta já não serve
        meter = getattr(self.conversation, "_meter", None)
        try:
            left = (self.conversation.claim_until - timezone.now()).total_seconds() - MARGIN_S
            if left <= 0:
                raise OutOfTime("turn_deadline")
            client, model = ai.anthropic_client(PURPOSE, timeout=left / 2, max_retries=1)  # as duas tentativas cabem no que resta
            client = meter.wrap(client, "turn") if meter is not None else client
            answer = client.messages.create(  # o texto fixo vai primeiro e marcado, para o cache valer
                model=model, **REASONING, messages=[{"role": "user", "content": self.veil.cover(request.user)}],
                system=[{"type": "text", "text": request.system, "cache_control": {"type": "ephemeral"}}])
            if getattr(answer, "stop_reason", "") in WHY:
                raise AnswerCut(answer.stop_reason)
        except Exception as failure:  # noqa: BLE001 - toda falha da IA vira fato, e o cliente é atendido mesmo assim
            self.gone = isinstance(failure, (ai.AINotConfigured, OutOfTime))  # sem conexão, no teto do dia ou sem tempo: insistir não muda
            self.failures.append(str(failure) if isinstance(failure, (AnswerCut, OutOfTime)) else getattr(failure, "code", "") or type(failure).__name__)
            logger.warning("concierge.turn.ai_failed conversation=%s cause=%s", self.conversation.pk, self.failures[-1])
            record_read(ok=False)
            return ""
        record_read(ok=True)
        return "".join(getattr(block, "text", "") or "" for block in answer.content or [] if getattr(block, "type", "") == "text")
