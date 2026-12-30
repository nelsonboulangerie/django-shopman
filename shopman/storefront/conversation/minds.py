"""As IAs da conversa. Conexão, modelo e modo de cada papel são da loja (Integrações, ``Shop.ai_routes``), nunca daqui."""

from __future__ import annotations

import json

from shopman.shop import ai
from shopman.shop.conversational.kernel.wire import Think

WRITES, REVIEWS, SECOND = "conversation", "conversation_review", "conversation_second"
#: O teto da resposta, com o raciocínio dentro, como se mediu. Uma ida cabe com folga no prazo em que a conversa é do turno.
CAPS, CALL_S = {WRITES: 6000, REVIEWS: 2000, SECOND: 2000}, 30
FORM = "Responda com UM objeto JSON, e só ele, nesta forma:"


class NotReady(Exception):
    """Falta o que a conversa exige para atender: ela não atende pela metade."""


class Failed(Exception):
    """A IA não respondeu. Diz só o tipo do erro e o código HTTP: o resto pode trazer o que a pessoa escreveu."""


def think(purpose: str, meter) -> Think:
    """``Think`` do núcleo para um papel. Quem repete a ida que falhou é o turno."""
    try:
        client, model = ai.anthropic_client(purpose, timeout=CALL_S, max_retries=0)
    except ai.AINotConfigured as error:
        raise NotReady(str(error)) from error
    if purpose == SECOND and model == ai.resolve(REVIEWS).model:
        raise NotReady("quem lê o sim do cliente por último usa o mesmo modelo de quem o lê antes (Integrações)")
    client = meter.wrap(client, purpose) if meter else client

    def answers(instruction: str, material: str, shape: dict):
        form = json.dumps(shape, ensure_ascii=False, sort_keys=True)
        try:
            said = client.messages.create(model=model, max_tokens=CAPS[purpose], system=f"{instruction}\n\n{FORM}\n{form}",
                                          messages=[{"role": "user", "content": material}])
            if said.stop_reason == "max_tokens":
                raise ValueError
            text = "".join(part.text for part in said.content if part.type == "text")
            return json.loads(text[text.find("{"):text.rfind("}") + 1])        # sem a cerca de código que alguns põem em volta
        except Exception as error:
            why = " ".join(filter(None, (type(error).__name__, str(getattr(error, "status_code", "")))))
        raise Failed(f"{purpose}: {why}")
    return answers
