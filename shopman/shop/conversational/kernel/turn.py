"""O turno da conversa. Uma função pública, ``turn``; cada passo tem o nome e o número do plano.

A loja decide e escreve o que é dela. A IA pede e fala. O núcleo só ordena: quem respondeu a quê, o que
pode ser pedido, o que sai na mensagem e qual pergunta a fecha. Aqui não há regra de loja nem frase para
o cliente: tudo o que ele lê vem da loja, da IA ou do perfil.

O que falha na loja ou na casca sobe: nada foi consumido, e o turno roda de novo nas mesmas vagas. O que
falha na IA ou nos leitores não derruba o turno: vale a resposta segura, e a falha fica no registro.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from .contracts import (
    Accept,
    Answer,
    Ask,
    Block,
    Call,
    Check,
    Conversation,
    Inbound,
    Json,
    Model,
    Offer,
    Out,
    Party,
    Profile,
    Receipt,
    Say,
    Shelf,
    Step,
    Store,
    Table,
    View,
)

ROOT = Call("", {})
HEARD = frozenset({"text", "event"})     # o que faz a IA trabalhar


@dataclass(frozen=True, slots=True)
class TurnRecord:
    """O que fica do turno para quem audita. Nunca leva conteúdo lacrado nem texto de bloco."""

    at: datetime
    steps: tuple[Step, ...] = ()               # o que a IA pediu e disse, como veio
    acts: tuple[tuple[str, str], ...] = ()     # (vaga, estado do recibo), em ordem
    cut: tuple[str, ...] = ()                  # as frases que a conferência tirou
    reasons: tuple[str, ...] = ()              # por que a frase da casa entrou
    failures: tuple[str, ...] = ()             # quem falhou fora da loja, só o tipo do erro


@dataclass(slots=True)
class _Desk:
    """O que este turno tem na mão. Só vive dentro de ``turn``."""

    store: Store
    who: Party
    talk: Conversation
    looks: list[Call] = field(default_factory=list)      # as consultas abertas; a raiz é a primeira
    views: list[View] = field(default_factory=list)      # a vista de cada consulta, na mesma ordem
    said: tuple[str, ...] = ()                           # as falas do cliente que a IA lê
    blocks: list[Block] = field(default_factory=list)    # o que a loja disse do que foi pedido
    results: list[str] = field(default_factory=list)     # o mesmo, como a IA lê
    acts: list[tuple[str, str]] = field(default_factory=list)
    steps: list[Step] = field(default_factory=list)
    cut: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)

    @property
    def root(self) -> View:
        return self.views[0]

    @property
    def applied(self) -> bool:
        return any(state == "applied" for _slot, state in self.acts)

    def look(self, call: Call) -> None:
        """Abre a consulta na mesa, ou relê a que já está aberta."""
        view = self.store.look(self.who, call.offer, call.args)
        if call in self.looks:
            self.views[self.looks.index(call)] = view
        else:
            self.looks.append(call)
            self.views.append(view)

    def act(self, change: tuple[Call, ...] | Answer, slot: str) -> Receipt:
        """Pede a mudança à loja, repete uma vez se ela não sabe o que houve, e relê a mesa."""
        receipt = self.store.act(self.who, change, slot=slot)
        if receipt.state == "unknown":
            receipt = self.store.act(self.who, change, slot=slot)
        if receipt.state == "unknown":
            self.reasons.append("unknown")
        self.acts.append((slot, receipt.state))
        self.blocks.append(receipt.block)
        self.results.append(receipt.block.read)
        for call in self.looks:
            self.look(call)
        return receipt

    def offers(self) -> dict[str, Offer]:
        """O que a IA pode pedir agora. Sem fala do cliente, só consulta."""
        every = {offer.ref: offer for view in self.views for offer in view.offers}
        return {ref: offer for ref, offer in every.items() if self.said or offer.kind == "look"}

    def table(self) -> Table:
        return Table(
            said=self.said,
            before=self.talk.tail,
            views=tuple(text for view in self.views for text in (view.read, *(block.read for block in view.blocks))),
            results=tuple(self.results),
            offers=tuple(self.offers().values()),
            ask=self.root.ask.block.read if self.root.ask else "",
        )

    def attempt(self, otherwise: Any, call: Callable[..., Any], *args: Any) -> Any:
        """Chama a IA ou um leitor. Quem falha vale ``otherwise``, e a falha fica no registro."""
        try:
            return call(*args)
        except Exception as error:
            self.failures.append(type(error).__name__)
            return otherwise


def turn(
    key: str,
    *,
    store: Store,
    model: Model,
    shelf: Shelf,
    profile: Profile,
    now: datetime,
    checks: tuple[Check, ...] = (),
    accepts: tuple[Accept, ...] = (),
    clock: Callable[[], datetime] | None = None,
    assurance: str = "anonymous",
) -> None:
    """Responde o lote pendente da conversa ``key``, uma vez.

    ``clock`` mede o prazo durante o turno; sem ele o tempo não anda e só ``max_steps`` limita.
    ``assurance`` é o que a casca sabe da identidade; quem não diz, vale o mínimo.
    """
    talk = shelf.load(key)                                                       # T0
    if not talk.pending:
        return
    consumed = tuple(entry.id for entry in talk.pending)
    if talk.owner == "person" or _kinds(talk) <= {"took", "returned"}:           # T1
        shelf.save(talk.rev, consumed, None, TurnRecord(at=now))
        return

    desk = _Desk(store=store, who=Party(key, assurance, talk.rev), talk=talk)    # T2
    desk.look(ROOT)
    live = desk.root.ask if desk.root.ask and desk.root.ask.id == talk.armed else None

    lines: tuple[str, ...] = ()
    _bound_answers(desk, live, profile)                                          # T3
    if not _yes_in_words(desk, live, accepts, profile) and _kinds(talk) & HEARD:    # T4
        lines = _steps(desk, model, profile, clock or (lambda: now), now)        # T5
    out = _compose(desk, lines, checks, profile)                                 # T6 e T7

    shelf.save(talk.rev, consumed, out, TurnRecord(                              # T8
        at=now, steps=tuple(desk.steps), acts=tuple(desk.acts), cut=tuple(desk.cut),
        reasons=tuple(desk.reasons), failures=tuple(desk.failures),
    ))


# ── T3 e T4: quem respondeu à pergunta da loja ───────────────────────────────


def _bound_answers(desk: _Desk, live: Ask | None, profile: Profile) -> None:
    """T3. Executa as respostas vinculadas; o resto do que o cliente disse fica para a IA."""
    pending, ask = desk.talk.pending, desk.root.ask
    said = []
    for entry in pending:
        if entry.kind == "text":
            said.append(entry.text)
        elif entry.kind == "choice" or entry.kind.startswith("sealed:"):
            fits_live = live and live.kind == entry.kind and _settled(entry, desk.talk, profile)
            target = entry.ask or (live.id if fits_live else "")
            consent = ask and ask.id == target and ask.kind == "consent"
            if target and (len(pending) == 1 or not consent):
                desk.act(Answer(target, entry.value, (entry.id,)), target)
                live = None if live and live.id == target else live      # a pergunta vale uma vez
            elif target and _kinds(desk.talk) & HEARD:
                said.extend(label for value, label in ask.options if value == entry.value)
            else:
                desk.reasons.append("unheard")
    desk.said = tuple(said)


def _yes_in_words(desk: _Desk, live: Ask | None, accepts: tuple[Accept, ...], profile: Profile) -> bool:
    """T4. O sim escrito: só à pergunta de pé, lida com calma, e com todos os leitores de acordo."""
    talk = desk.talk
    if not (
        live
        and live.kind == "consent"
        and _kinds(talk) == {"text"}
        and all(_settled(entry, talk, profile) for entry in talk.pending)
        and len(accepts) >= 2
        and all(desk.attempt(False, accept, talk.shown, desk.said) for accept in accepts)
    ):
        return False
    desk.act(Answer(live.id, None, tuple(entry.id for entry in talk.pending)), live.id)
    return True


def _settled(entry: Inbound, talk: Conversation, profile: Profile) -> bool:
    return talk.armed_at is not None and entry.at - talk.armed_at >= timedelta(seconds=profile.settle_s)


def _kinds(talk: Conversation) -> set[str]:
    return {entry.kind for entry in talk.pending}


# ── T5: os passos da IA ──────────────────────────────────────────────────────


def _steps(
    desk: _Desk, model: Model, profile: Profile, clock: Callable[[], datetime], now: datetime
) -> tuple[str, ...]:
    """T5. A IA pede até falar. Devolve as frases dela, ou nada se o turno acabou antes."""
    changes = 0                          # só a mudança aplicada ocupa a vaga: quem retoma acha a mesma
    for _ in range(profile.max_steps):
        if clock() >= now + timedelta(seconds=profile.deadline_s):
            break
        step = desk.attempt(None, model.step, desk.table())
        if step is None:
            break
        desk.steps.append(step)
        if isinstance(step, Say):
            if step.lines:
                return step.lines
            break
        offers = desk.offers()
        if _refused(desk, step, offers):
            continue
        for call in step:
            if offers[call.offer].kind == "look":
                desk.look(call)
        change = tuple(call for call in step if offers[call.offer].kind == "act")
        if change and desk.act(change, f"{desk.talk.pending[0].id}:{changes + 1}").state == "applied":
            changes += 1
            if desk.root.ask and desk.root.ask.kind == "consent":
                return ()                # quem apresenta o resumo é só a loja
    desk.reasons.append("silent")
    return ()


def _refused(desk: _Desk, step: tuple[Call, ...], offers: Mapping[str, Offer]) -> bool:
    """Um pedido que não cabe recusa o passo inteiro. A IA lê por quê; o cliente, só a razão da loja."""
    refused = False
    for call in step:
        offer = offers.get(call.offer)
        if offer is None:
            why = "não está na mesa"
        elif not offer.enabled:
            why = offer.reason
            desk.blocks.append(Block(why, why))
        elif not _fits(call.args, offer.args):
            why = "argumentos fora do esquema"
        else:
            continue
        refused = True
        desk.results.append(f"recusado, nada mudou: {call.offer}: {why}")
    return refused


def _fits(args: Mapping[str, Json], schema: Mapping[str, Json]) -> bool:
    return args.keys() == schema.keys() and all(_fits_one(args[name], schema[name]) for name in schema)


def _fits_one(value: Json, rule: Json) -> bool:
    match rule:
        case {"enum": choices}:
            return any(type(value) is type(choice) and value == choice for choice in choices)
        case {"int": [low, high]}:
            return type(value) is int and low <= value <= high
        case {"text": limit}:
            return type(value) is str and len(value) <= limit
    return False


# ── T6 e T7: a mensagem ──────────────────────────────────────────────────────


def _compose(desk: _Desk, lines: tuple[str, ...], checks: tuple[Check, ...], profile: Profile) -> Out:
    """T6 e T7. A IA primeiro, a loja depois, a pergunta da loja por último; e nunca calar."""
    desk.look(ROOT)
    root, ask, armed = desk.root, desk.root.ask, desk.talk.armed
    consent = ask is not None and ask.kind == "consent"
    gone = armed and not (ask and ask.id == armed)
    portrait = desk.applied or gone or "event" in _kinds(desk.talk)

    shop = [
        *desk.blocks,
        *(block for view in desk.views[1:] for block in view.blocks),
        *(block for block in root.blocks if portrait or block.sole),
    ]
    alone = any(block.sole for block in shop) or (ask is not None and ask.block.sole)
    if alone or (consent and desk.applied):
        lines = ()
    lines = _checked(desk, lines, checks)

    # Frase da IA ao lado do resumo: o sim ficaria sem dono. O resumo espera, e a loja diz onde estamos.
    if consent and lines:
        ask = None
    closing = [] if lines and not consent else [_plain(root.missing)]
    if ask:
        closing.append(ask.block)

    message = [block for block in (*map(_plain, lines), *dict.fromkeys(shop), *closing) if block.text]
    if not message:
        desk.reasons.append("empty")
    if desk.reasons:
        message.insert(0, _plain(profile.fallback))
    return Out(tuple(block.text for block in message), "\n".join(block.read for block in message), ask)


def _checked(desk: _Desk, lines: tuple[str, ...], checks: tuple[Check, ...]) -> tuple[str, ...]:
    """T7. Tira o que as conferências apontam e a frase que cita fato que não existe; preenche as outras.

    A conferência lê a frase como a IA a escreveu, com ``{id}``: é assim que número digitado se distingue de fato.
    """
    if not lines:
        return ()
    table, every = desk.table(), frozenset(range(len(lines)))
    out = frozenset().union(*(desk.attempt(every, check, lines, table) for check in checks))
    facts = _facts(desk.views)
    kept = []
    for index, line in enumerate(lines):
        filled = None if index in out else _filled(line, facts)
        if filled is None:
            desk.cut.append(line)
        else:
            kept.append(filled)
    if desk.cut:
        desk.reasons.append("cut")
    return tuple(kept)


def _facts(views: list[View]) -> dict[str, str]:
    """Os fatos da mesa. O id que duas vistas escrevem diferente não vale: seria chutar um valor."""
    pairs = {pair for view in views for pair in view.facts.items()}
    ids = [ref for ref, _value in pairs]
    return {ref: value for ref, value in pairs if ids.count(ref) == 1}


def _filled(line: str, facts: Mapping[str, str]) -> str | None:
    head, *rest = line.split("{")
    pieces = [head]
    for piece in rest:
        ref, closed, tail = piece.partition("}")
        if not closed or ref not in facts:
            return None
        pieces += [facts[ref], tail]
    return "".join(pieces)


def _plain(text: str) -> Block:
    return Block(text, text)
