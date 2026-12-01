"""A rajada: as bolhas que chegam juntas são UMA fala do turno (v2 5.3, passo 1).

Cada bolha continua sendo uma entrada: o ``receive`` grava e deduplica cada uma pela identidade
dela (K01, K02), e a bolha reentregue não volta à fala. O turno trabalha sobre um evento só, a
fala, que junta as bolhas novas na ordem em que chegaram:

- o conteúdo é a referência da rajada (as referências das bolhas, na ordem), resolvida bolha a
  bolha pela mesma função que resolve uma referência só (``read``): o texto nunca entra no registro;
- a identidade é a da bolha menos garantida (uma rajada vale o que vale a sua parte mais fraca);
- o instante é o da última bolha, a que o cliente espera ver respondida.

Só mensagens da mesma conversa e do mesmo autor formam uma fala; o resto não é rajada.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from collections.abc import Callable, Sequence

from conversational_commerce.contracts import InteractionEvent
from conversational_commerce.contracts.errors import invalid

#: A referência de uma rajada: ``burst:`` e a lista JSON das referências das bolhas, na ordem.
PREFIX = "burst:"
#: As bolhas lidas como uma fala: uma por linha, como o cliente as mandou.
SEPARATOR = "\n"
#: Da garantia mais fraca para a mais forte (``EventAssurance``).
ASSURANCE = ("none", "provider_claimed", "verified")


def burst_ref(refs: Sequence[str | None]) -> str | None:
    """A referência da fala: a da bolha, se só uma tem conteúdo; a da rajada, se várias; ``None`` sem conteúdo."""
    present = [ref for ref in refs if ref]
    if len(present) <= 1:
        return present[0] if present else None
    return PREFIX + json.dumps(present, ensure_ascii=False, separators=(",", ":"))


def parts(content_ref: str | None) -> tuple[str, ...]:
    """As referências das bolhas de uma fala; a referência de uma bolha só é ela mesma."""
    if not content_ref:
        return ()
    if not content_ref.startswith(PREFIX):
        return (content_ref,)
    try:
        refs = json.loads(content_ref[len(PREFIX):])
    except ValueError:
        return ()
    return tuple(ref for ref in refs if isinstance(ref, str) and ref) if isinstance(refs, list) else ()


def read(content_ref: str | None, resolve: Callable[[str], str]) -> str:
    """O texto da fala: cada bolha pela ``resolve`` de uma referência só, uma por linha."""
    return SEPARATOR.join(text for text in (resolve(ref) for ref in parts(content_ref)) if text)


def utterance(events: Sequence[InteractionEvent]) -> InteractionEvent:
    """A fala do turno: a bolha, se só uma; senão, um evento só que junta as bolhas, na ordem."""
    if not events:
        raise invalid("a fala precisa de ao menos uma bolha", "events")
    if len(events) == 1:
        return events[0]
    last = events[-1]
    if any(event.type != "message" or event.actor != last.actor or event.channel_binding != last.channel_binding
           for event in events):
        raise invalid("rajada é só de mensagens da mesma conversa e do mesmo autor", "events")
    weakest = min((event.event_identity.assurance for event in events), key=ASSURANCE.index)
    record_ids = "\x1f".join(event.id for event in events)
    identity_ids = "\x1f".join(event.event_identity.id or "" for event in events)
    evidence = tuple(dict.fromkeys(item for event in events for item in event.identity_evidence))
    return dataclasses.replace(
        last,
        id=f"burst-{_digest(record_ids)}",
        event_identity=dataclasses.replace(
            last.event_identity, assurance=weakest,
            id=None if weakest == "none" else f"burst-{_digest(identity_ids)}"),
        content_ref=burst_ref([event.content_ref for event in events]),
        identity_evidence=evidence,
    )


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:32]
