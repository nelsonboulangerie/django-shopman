"""O turno da conversa. Uma função pública, ``turn``; cada passo tem o nome e o número do plano.

A loja decide e escreve o que é dela. A IA pede e fala. O núcleo só ordena: quem respondeu a quê, o que
pode ser pedido, o que sai na mensagem e qual pergunta a fecha. Aqui não há regra de loja nem frase para
o cliente: tudo o que ele lê vem da loja, da IA ou do perfil.

O que falha na loja ou na casca sobe: nada foi consumido, e o turno roda de novo nas mesmas vagas. O que
falha na IA ou nos leitores não derruba o turno: vale a resposta segura, e a falha fica no registro.
Retomar é igual a não ter caído: o que já fez efeito volta com a conversa (``done``) e está na mesa.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from itertools import takewhile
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
    TurnRecord,
    View,
)

ROOT = Call("", {})


@dataclass(slots=True)
class _Desk:
    """O que este turno tem na mão. Só vive dentro de ``turn``."""

    store: Store
    who: Party
    talk: Conversation
    looks: list[Call] = field(default_factory=list)      # as consultas abertas; a raiz é a primeira
    views: list[View] = field(default_factory=list)      # a vista de cada consulta, na mesma ordem
    said: tuple[str, ...] = ()                           # as falas do cliente que a IA lê
    receipts: list[tuple[str, Receipt]] = field(default_factory=list)    # (vaga, recibo) de cada pedido, em ordem
    acts: list[tuple[str, str]] = field(default_factory=list)
    steps: list[Step] = field(default_factory=list)
    cut: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)

    @property
    def root(self) -> View:
        return self.views[0]

    @property
    def applied(self) -> int:
        return [receipt.state for _slot, receipt in self.receipts].count("applied")

    def look(self, call: Call) -> None:
        """Abre a consulta na mesa, ou relê a que já está aberta."""
        view = self.store.look(self.who, call.offer, call.args)
        if call in self.looks:
            self.views[self.looks.index(call)] = view
        else:
            self.looks.append(call)
            self.views.append(view)

    def act(self, change: tuple[Call, ...] | Answer, slot: str) -> None:
        """Pede a mudança à loja, repete uma vez se ela não sabe o que houve, e relê a mesa."""
        receipt = self.store.act(self.who, change, slot=slot)
        if receipt.state == "unknown":
            receipt = self.store.act(self.who, change, slot=slot)
        if receipt.state == "unknown":
            self.reasons.append("unknown")
        self.acts.append((slot, receipt.state))
        self.receipts.append((slot, receipt))
        for call in self.looks:
            self.look(call)

    def offers(self) -> dict[str, Offer]:
        """O que a IA pode pedir agora. Sem fala do cliente, só consulta."""
        every = {offer.ref: offer for view in self.views for offer in view.offers}
        return {ref: offer for ref, offer in every.items() if self.said or offer.kind == "look"}

    def table(self) -> Table:
        return Table(
            said=self.said,
            before=self.talk.tail,
            views=tuple(text for view in self.views for text in (view.read, *(block.read for block in view.blocks))),
            results=tuple(receipt.block.read for _slot, receipt in self.receipts),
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
    clock: Callable[[], datetime],
    checks: tuple[Check, ...] = (),
    accepts: tuple[Accept, ...] = (),
) -> None:
    """Responde o lote pendente da conversa ``key``, uma vez. A casca chama enquanto houver lote."""
    began = clock()
    talk = shelf.load(key)                                                       # T0
    if not talk.pending:
        return
    consumed = tuple(entry.id for entry in talk.pending)
    if talk.owner == "person" or _kinds(talk) <= {"took", "returned"}:           # T1
        shelf.save(talk.rev, consumed, None, TurnRecord(at=began))
        return

    desk = _Desk(store=store, who=Party(key, talk.assurance, talk.rev), talk=talk)    # T2
    desk.look(ROOT)
    live = desk.root.ask if desk.root.ask and desk.root.ask.id == talk.armed else None

    lines: tuple[str, ...] = ()
    _bound_answers(desk, live, profile)                                          # T3
    if _yes_in_words(desk, live, accepts, profile) and _kinds(talk) & {"text", "event"}:    # T4
        lines = _steps(desk, model, profile, clock, began)                       # T5
    out = _compose(desk, lines, checks, profile)                                 # T6 e T7

    shelf.save(talk.rev, consumed, out, TurnRecord(                              # T8
        at=began, steps=tuple(desk.steps), acts=tuple(desk.acts), cut=tuple(desk.cut),
        reasons=tuple(desk.reasons), failures=tuple(desk.failures),
    ))


# ── T3 e T4: quem respondeu à pergunta da loja ───────────────────────────────


def _bound_answers(desk: _Desk, live: Ask | None, profile: Profile) -> None:
    """T3. Executa as respostas vinculadas; o resto do que o cliente disse fica para a IA.

    O botão só vale sozinho no lote; com outra entrada junto, é mais uma fala. A resposta sem id é para a
    pergunta que fechou a última mensagem, uma vez só, e nunca para uma pergunta de outro tipo.
    """
    talk, ask, loose, said = desk.talk, desk.root.ask, desk.talk.armed, []
    for entry in talk.pending:
        if entry.kind == "text":
            said.append(entry.text)
        elif entry.kind == "choice" and len(talk.pending) > 1:
            options = ask.options if ask and ask.id == entry.ask else ()
            said.extend(label for value, label in options if value == entry.value)
        elif entry.kind == "choice" or entry.kind.startswith("sealed:"):
            other = live and live.kind != entry.kind
            target = entry.ask or (loose if _settled(entry, talk, profile) and not other else "")
            if target:
                desk.act(Answer(target, entry.value, (entry.id,)), target)
                loose = ""
            else:
                desk.reasons.append("unheard")
    desk.said = tuple(said)
    # A resposta executada antes de uma queda volta com a mesma vaga e o mesmo recibo: é o mesmo fato.
    desk.receipts = list(dict.fromkeys((*talk.done, *desk.receipts)))


def _yes_in_words(desk: _Desk, live: Ask | None, accepts: tuple[Accept, ...], profile: Profile) -> bool:
    """T4. O sim escrito: só à pergunta de pé, lida com calma, e com todos os leitores (dois ou mais) de acordo.

    Devolve se a IA ainda tem o que ler: tudo, se não foi um sim; o resto, se foi um sim e mais alguma coisa.
    """
    talk = desk.talk
    if not (
        live
        and live.kind == "consent"
        and _kinds(talk) == {"text"}
        and all(_settled(entry, talk, profile) for entry in talk.pending)
    ):
        return True
    yeses = list(takewhile(bool, (desk.attempt("", accept, talk.shown, desk.said) for accept in accepts)))
    if len(yeses) < max(2, len(accepts)):
        return True
    desk.act(Answer(live.id, None, tuple(entry.id for entry in talk.pending)), live.id)
    return "more" in yeses


def _settled(entry: Inbound, talk: Conversation, profile: Profile) -> bool:
    return talk.armed_at is not None and entry.at - talk.armed_at >= timedelta(seconds=profile.settle_s)


def _kinds(talk: Conversation) -> set[str]:
    return {entry.kind for entry in talk.pending}


# ── T5: os passos da IA ──────────────────────────────────────────────────────


def _steps(
    desk: _Desk, model: Model, profile: Profile, clock: Callable[[], datetime], began: datetime
) -> tuple[str, ...]:
    """T5. A IA pede até falar ou calar. Devolve as frases dela."""
    for _ in range(profile.max_steps):
        if clock() >= began + timedelta(seconds=profile.deadline_s):
            break
        step = desk.attempt(None, model.step, desk.table())
        if step is None:
            break
        desk.steps.append(step)
        if isinstance(step, Say):
            return step.lines
        offers = desk.offers()
        refusals = [refusal for call in step for refusal in _refusals(call, offers.get(call.offer))]
        desk.receipts += refusals
        if refusals:
            continue
        for call in step:
            if offers[call.offer].kind == "look":
                desk.look(call)
        change = tuple(call for call in step if offers[call.offer].kind == "act")
        if change:
            desk.act(change, f"{desk.talk.pending[0].id}:{desk.applied + 1}")
    desk.reasons.append("silent")
    return ()


def _refusals(call: Call, offer: Offer | None) -> list[tuple[str, Receipt]]:
    """Por que o pedido não cabe, se não cabe. A IA lê o motivo; ao cliente só sai a razão da loja.

    Sai sem vaga: o pedido nem chegou à loja.
    """
    text = ""
    if offer is None:
        why = "não está na mesa"
    elif not offer.enabled:
        why = text = offer.reason
    elif not _fits(call.args, offer.args):
        why = "argumentos fora do esquema"
    else:
        return []
    return [("", Receipt("refused", Block(text, f"recusado, nada mudou: {call.offer}: {why}")))]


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
    gone = armed and not (ask and ask.id == armed)
    portrait = desk.applied or gone or "event" in _kinds(desk.talk)

    shop = [
        *(receipt.block for _slot, receipt in desk.receipts),
        *(block for view in desk.views[1:] for block in view.blocks),
        *(block for block in root.blocks if portrait or block.sole),
    ]
    if any(block.sole for block in shop) or (ask and ask.block.sole):
        lines = ()
    lines = _checked(desk, lines, checks)

    # Se a IA falou, o resumo espera e a loja diz onde estamos; se calou, o resumo sai e arma.
    closing = [] if lines else [_plain(root.missing)]
    if ask and ask.kind == "consent" and lines:
        ask, closing = None, [_plain(root.missing)]
    elif ask:
        closing = [ask.block]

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
