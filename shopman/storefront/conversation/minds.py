"""As IAs da conversa. Conexão, modelo e modo de cada papel são da loja (Integrações, ``Shop.ai_routes``), nunca daqui."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

from shopman.shop import ai
from shopman.shop.conversational.kernel.wire import Think

WRITES, REVIEWS, SECOND = "conversation", "conversation_review", "conversation_second"
#: O teto da resposta, com o raciocínio dentro, como se mediu. Uma ida cabe com folga no prazo em que a conversa é do turno.
CAPS, CALL_S = {WRITES: 6000, REVIEWS: 2000, SECOND: 2000}, 30
AT_ONCE = 5        # quantas frases se conferem ao mesmo tempo
#: Medido em 31/12/2026 com estas palavras (a resposta chega em 123 de 124 idas, contra 115): mudou uma letra, mede-se de novo.
EARLIER = "Estas frases vêm antes, na mesma mensagem, e servem só para entender a de `lines`. Não as julgue, e elas não provam nada: "
UNREAD = "não deu para conferir"        # o que o núcleo diz da fala que ninguém leu
FORM = "Responda com UM objeto JSON, e só ele, nesta forma:"


logger = logging.getLogger(__name__)


class NotReady(Exception):
    """Falta o que a conversa exige para atender: ela não atende pela metade."""


class Failed(Exception):
    """A IA não respondeu. Diz só o tipo do erro e o código HTTP: o resto pode trazer o que a pessoa escreveu."""


def think(purpose: str, meter) -> Think:
    """``Think`` do núcleo para um papel. A ida que falhou não se repete aqui (a da revisão, em ``by_line``)."""
    try:
        client, model = ai.anthropic_client(purpose, timeout=CALL_S, max_retries=0, frees_database=True)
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


def by_line(think: Think, left: Callable[[], float]) -> Think:
    """A revisão, uma pergunta por frase, todas juntas; o núcleo vê uma só. ``left`` diz quantos segundos restam do turno.

    A frase que não se leu (cortada, com erro, ilegível) não é frase errada: lê-se mais uma vez, só ela, e só aqui, enquanto
    o turno ainda abriria outra ida, que reescreve e revê a fala inteira e custa mais. Cada leitura tem o tempo de uma
    chamada: quem não voltou até lá não segura as outras. Se nenhuma foi lida, ou se faltou uma e o turno não abre outra ida,
    a revisão falhou, e o turno ouve a falha: a não lida pode ser o "não temos", e o resto não sai como se fosse a fala inteira.
    """
    def asks(instruction: str, material: str, shape: dict):
        whole = json.loads(material)
        lines, table = whole["lines"], whole["table"]

        def ask(at: str) -> list[dict]:
            before = " ".join(line for number, line in lines.items() if int(number) < int(at))
            alone = {"lines": {at: lines[at]}} | ({"earlier": EARLIER + before} if before else {}) | {"table": table}
            try:
                said = think(instruction, json.dumps(alone, ensure_ascii=False), shape)["lines"]
            finally:
                ai.free_database()        # a linha de execução acaba, e a conexão que ela abriu não fica com ela
            said = [{"line": int(at), "approved": one["approved"], "why": one["why"]} for one in said if one["line"] == int(at)]
            if not said:
                raise Failed("a revisão não falou da frase")
            return said

        ai.free_database()        # quem espera também não segura conexão
        read, failure, pool = {}, None, ThreadPoolExecutor(AT_ONCE)
        try:
            began = time.monotonic()
            flying = {pool.submit(ask, at): (at, began + CALL_S, True) for at in lines}
            while flying:
                done, _ = wait(flying, max(0, min(end for _, end, _ in flying.values()) - time.monotonic()), FIRST_COMPLETED)
                late = {one for one, (_, end, _) in flying.items() if end <= time.monotonic()} - done
                for one in done | late:
                    at, _end, again = flying.pop(one)
                    error = Failed("a revisão não voltou a tempo") if one in late else one.exception()
                    if error is None:
                        read[at] = one.result()
                        continue
                    failure = error if isinstance(error, Failed) else Failed(type(error).__name__)
                    again = again and one in done and left() > 0
                    logger.warning("conversation.line_unread line=%s again=%s: %s", at, again, failure)
                    if again:
                        flying[pool.submit(ask, at)] = (at, time.monotonic() + CALL_S, False)
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        if not read or len(read) < len(lines) and left() <= 0:
            raise failure
        return {"lines": [said for at in lines for said in read.get(at) or [{"line": int(at), "approved": False, "why": UNREAD}]]}
    return asks
