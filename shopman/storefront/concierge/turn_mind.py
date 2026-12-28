"""A IA do turno, pela porta única da casa (``shopman.shop.ai``): freio, medidor e conexão são os de lá."""
from __future__ import annotations

import logging

from shopman.shop.conversational.turn import Request

from .service import assert_turn_authority
from .turn_veil import Veil

logger = logging.getLogger(__name__)
PURPOSE = "concierge_turn"
#: Como a IA pensa antes de responder, e o limite da resposta: o pensamento sai do mesmo limite. Troca-se só aqui.
#: Para pensar, por exemplo: ``{"output_config": {"effort": "low"}, "max_tokens": 8000}``.
REASONING = {"thinking": {"type": "disabled"}, "max_tokens": 2000}
#: Três respostas cabem na posse da conversa (120 s), com folga para a loja.
TIMEOUT_S = 25.0
#: A leitura do aceite é de uma palavra: se demora, é dúvida, e o resumo volta ao cliente.
ACCEPT_TIMEOUT_S = 8.0
WHY = {"max_tokens": "a resposta da IA foi cortada no limite", "refusal": "a IA se recusou a responder"}


class AnswerCut(Exception):
    """A IA parou antes de terminar: a resposta pela metade nunca vai ao cliente."""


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
            client, model = ai.anthropic_client(PURPOSE, timeout=ACCEPT_TIMEOUT_S if request.purpose == "accept" else TIMEOUT_S, max_retries=0)
            client = meter.wrap(client, "turn") if meter is not None else client
            answer = client.messages.create(  # o texto fixo vai primeiro e marcado, para o cache valer
                model=model, **REASONING, messages=[{"role": "user", "content": self.veil.cover(request.user)}],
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
