"""O turno da conversa. Uma função pública, ``turn``; cada passo tem o nome e o número do plano.

A loja decide e escreve o que é dela. A IA pede e fala. O núcleo só ordena: quem respondeu a quê, o que
pode ser pedido, o que sai na mensagem e qual pergunta a fecha. Aqui não há regra de loja nem frase para
o cliente: tudo o que ele lê vem da loja, da IA ou do perfil.

O que falha na loja ou na casca sobe: nada foi consumido, e o turno roda de novo nas mesmas vagas. O que
falha na IA ou nos leitores não derruba o turno: vale a resposta segura, e a falha fica no registro e no log.
Retomar é igual a não ter caído: o que já fez efeito volta com a conversa (``done``) e está na mesa.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from itertools import takewhile
from typing import Any

from .contracts import (
    NOTE,
    UNREAD,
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
    Reader,
    Receipt,
    Say,
    Shelf,
    Step,
    Store,
    Table,
    TurnRecord,
    View,
)

logger = logging.getLogger(__name__)

ROOT = Call("", {})
NOTHING = Ask("", "", Block("", ""), ())      # nenhuma pergunta: tudo vazio, para ninguém ter de perguntar se há uma
HANDOFF = {"took", "returned"}       # a conversa trocou de mãos: aviso da casca, não fala de ninguém


@dataclass(slots=True)
class _Desk:
    """O que este turno tem na mão. Só vive dentro de ``turn``."""

    store: Store
    who: Party
    talk: Conversation
    looks: list[Call] = field(default_factory=lambda: [ROOT])            # as consultas abertas; a raiz é a primeira
    views: list[View] = field(default_factory=list)      # a vista de cada consulta, na mesma ordem
    said: tuple[str, ...] = ()                           # as falas do cliente que a IA ainda tem de ler
    kept: tuple[str, ...] = ()                           # as frases da IA que passaram: vão na mensagem, se a casa não mudar
    answered: set[str] = field(default_factory=set)      # as perguntas da loja já mostradas ou respondidas
    receipts: list[tuple[str, Receipt]] = field(default_factory=list)    # (vaga, recibo) de cada pedido, em ordem
    acts: list[tuple[str, str]] = field(default_factory=list)
    made: list[Call] = field(default_factory=list)       # as mudanças que a IA pediu e a loja fez neste turno
    asked: dict[int, tuple[Call, ...]] = field(default_factory=dict)     # onde está o recibo -> os pedidos da IA que o geraram
    steps: list[Step] = field(default_factory=list)
    cut: list[str] = field(default_factory=list)
    unread: list[str] = field(default_factory=list)      # as frases que ninguém leu, até uma fala nova passar inteira
    reasons: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)

    @property
    def root(self) -> View:
        return self.views[0]

    @property
    def ask(self) -> Ask:
        """A pergunta da loja que está de pé, ou ``NOTHING``."""
        return self.root.ask or NOTHING

    @property
    def heard(self) -> list[Inbound]:
        """O que veio do cliente neste lote. O que a loja e a casca avisam não muda o que ele respondeu."""
        return [entry for entry in self.talk.pending if entry.kind not in {"event", *HANDOFF}]

    @property
    def slot(self) -> str:
        """A vaga da próxima mudança. Só conta mudança: a resposta tem a sua vaga, e pode não valer na retomada."""
        lot = self.talk.pending[0].id
        made = [(slot.rpartition(":")[0], receipt.state) for slot, receipt in self.receipts].count((lot, "applied"))
        return f"{lot}:{made + 1}"

    @property
    def sole(self) -> bool:
        """Há texto da loja que não divide a mensagem com frase da IA."""
        blocks = [
            *(receipt.block for _slot, receipt in self.receipts),
            *(block for view in self.views for block in view.blocks),
            self.ask.block,
        ]
        return any(block.sole for block in blocks)

    def read(self) -> None:
        """Relê a mesa inteira: tudo o que está nela é do mesmo instante.

        A última palavra é a que vale. Fica só para a IA a recusa do que depois se fez, tal e qual, e a da oferta fechada
        (sem vaga: não chegou à loja) cujo motivo a mesa já não traz: o que faltava veio, e a pergunta dela não é mais uma.
        """
        before, self.views = self.views, [self.store.look(self.who, call.offer, call.args) for call in self.looks]
        if self.sole or self.views[:len(before)] != before:        # consultar só acrescenta: não derruba o que passou
            self.kept = ()
        reasons = {offer.reason for view in self.views for offer in view.offers if not offer.enabled}
        for at, asked in self.asked.items():
            slot, receipt = self.receipts[at]
            done = all(call in self.made for call in asked) or not slot and receipt.block.text not in reasons
            if receipt.state == "refused" and receipt.block.text and done:
                self.receipts[at] = _note(receipt.block.read)

    def refuse(self, calls: Iterable[Call]) -> bool:
        """Anota por que cada um destes pedidos não cabe na mesa de agora. Devolve se algum não coube."""
        offers = self.offers()
        refusals = [(call, refusal) for call in calls for refusal in _refusals(call, offers.get(call.offer), self.made)]
        self.asked |= {at: (call,) for at, (call, _refusal) in enumerate(refusals, len(self.receipts))}
        self.receipts += [refusal for _call, refusal in refusals]
        return bool(refusals)

    def act(self, change: tuple[Call, ...] | Answer, slot: str) -> bool:
        """Pede a mudança à loja, repete uma vez se ela não sabe o que houve, e relê a mesa. Devolve se foi feita."""
        receipt = self.store.act(self.who, change, slot=slot)
        if receipt.state == "unknown":
            receipt = self.store.act(self.who, change, slot=slot)
        if receipt.state == "unknown":
            self.reasons.append("unknown")
        self.acts.append((slot, receipt.state))
        if isinstance(change, tuple):
            self.asked[len(self.receipts)] = change
            self.made += change if receipt.state == "applied" else ()
        self.receipts.append((slot, receipt))
        self.kept = self.kept if receipt.state == "refused" else ()
        self.read()
        return receipt.state == "applied"

    def spoken(self) -> tuple[str, ...]:
        """As frases que vão. Se alguma ficou sem ler, a casa diz que faltou algo; e nada vai pela metade, se a loja o pede."""
        self.reasons += ["unread"] if self.unread else []
        return () if self.unread and self.root.whole else self.kept

    def offers(self) -> dict[str, Offer]:
        """O que a IA pode pedir agora. Sem fala do cliente, ou depois de um resultado incerto, só consulta."""
        every = {offer.ref: offer for view in self.views for offer in view.offers}
        changes = self.said and "unknown" not in self.reasons
        return {ref: offer for ref, offer in every.items() if changes or offer.kind == "look"}

    def table(self) -> Table:
        return Table(
            said=self.said,
            before=self.talk.tail,
            views=(*(text for view in self.views for text in (view.read, *(block.read for block in view.blocks))),
                   *([f"Estas frases já vão na mensagem: {' '.join(self.kept)} Escreva só o que falta, sem repeti-las."] if self.kept else [])),
            results=tuple(receipt.block.read for _slot, receipt in self.receipts),
            offers=tuple(self.offers().values()),
            ask=self.ask.block.read,
            asked=tuple(self.asked.get(at, ()) for at in range(len(self.receipts))),
        )

    def attempt(self, otherwise: Any, call: Callable[..., Any], *args: Any) -> Any:
        """Chama a IA ou um leitor. Quem falha vale ``otherwise``: o tipo do erro vai no registro do turno, e a pilha,
        que diz quem falhou e onde, no log."""
        try:
            return call(*args)
        except Exception as error:
            logger.warning("conversa %s: a IA ou um leitor falhou", self.who.conversation, exc_info=True)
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
    checks: tuple[Check, ...],
    readers: tuple[Reader, ...],
) -> None:
    """Responde o lote pendente da conversa ``key``, uma vez. A casca chama enquanto houver lote.

    ``checks`` e ``readers`` não têm padrão: quem monta o turno diz quem confere a fala e quem lê a resposta.
    """
    began = clock()
    talk = shelf.load(key)                                                       # T0
    if not talk.pending:
        return
    consumed = tuple(entry.id for entry in talk.pending)
    if talk.owner == "person" or _kinds(talk) <= HANDOFF:                        # T1
        shelf.save(talk.rev, consumed, None, TurnRecord(at=began))
        return

    desk = _Desk(store=store, who=Party(key, talk.assurance, talk.rev), talk=talk, answered={talk.armed})    # T2
    desk.read()

    lines: tuple[str, ...] = ()
    _bound_answers(desk, profile)                                                # T3
    _written_answer(desk, readers, profile)                                      # T4
    if desk.said or "event" in _kinds(talk):
        lines = _steps(desk, model, checks, profile, clock, began)               # T5
    out = _compose(desk, lines, profile)                                         # T6 e T7

    shelf.save(talk.rev, consumed, out, TurnRecord(                              # T8
        at=began, steps=tuple(desk.steps), acts=tuple(desk.acts), cut=tuple(desk.cut),
        reasons=tuple(desk.reasons), failures=tuple(desk.failures),
    ))


# ── T3 e T4: quem respondeu à pergunta da loja ───────────────────────────────


def _bound_answers(desk: _Desk, profile: Profile) -> None:
    """T3. Executa as respostas vinculadas; o resto do que o cliente disse fica para a IA.

    O botão só vale se é tudo o que o cliente mandou; com outra entrada dele, é mais uma fala. O dado em sigilo só
    responde à pergunta do tipo dele que está de pé: a que ele traz ou, se não traz, a que fechou a última mensagem.
    """
    talk, said = desk.talk, []
    for entry in desk.heard:
        asked = entry.ask or (talk.armed if _settled(entry, talk, profile) else "")
        desk.answered.add(asked)
        if entry.kind == "text":
            said.append(entry.text)
        elif entry.kind == "choice" and len(desk.heard) > 1:
            said += [label for value, label in desk.ask.options if (desk.ask.id, value) == (entry.ask, entry.value)]
        elif entry.kind == "choice":
            desk.act(Answer(entry.ask, entry.value, (entry.id,)), entry.ask)
        elif (asked, entry.kind) == (desk.ask.id, desk.ask.kind):
            desk.act(Answer(asked, entry.value, (entry.id,)), entry.id)
        elif entry.id not in dict(talk.done):      # não teve destino, nem agora nem antes de uma queda
            desk.reasons.append("unheard")
    desk.said = tuple(said)
    # A resposta executada antes de uma queda volta com a mesma vaga e o mesmo recibo: é o mesmo fato.
    desk.receipts = list(dict.fromkeys((*talk.done, *desk.receipts)))


def _written_answer(desk: _Desk, readers: tuple[Reader, ...], profile: Profile) -> None:
    """T4. O sim ou o não por escrito: só à pergunta de pé, lida com calma, e com todos os leitores de acordo.

    São dois ou mais. A resposta que não diz mais nada está ouvida: a IA não a lê.
    """
    talk = desk.talk
    if (
        (desk.ask.id, desk.ask.kind) != (talk.armed, "consent")
        or {entry.kind for entry in desk.heard} != {"text"}
        or not all(_settled(entry, talk, profile) for entry in desk.heard)
    ):
        return
    heard = list(takewhile(bool, (desk.attempt(None, reader, talk.shown, desk.said) for reader in readers)))
    answers = [accepted for accepted, _more in heard]
    if max(answers.count(True), answers.count(False)) < max(2, len(readers)):
        return
    desk.act(Answer(talk.armed, answers[0], tuple(entry.id for entry in desk.heard)), talk.armed)
    if not any(more for _accepted, more in heard):
        desk.said = ()


def _settled(entry: Inbound, talk: Conversation, profile: Profile) -> bool:
    return talk.armed_at is not None and entry.at - talk.armed_at >= timedelta(seconds=profile.settle_s)


def _kinds(talk: Conversation) -> set[str]:
    return {entry.kind for entry in talk.pending}


# ── T5 e T7: os passos da IA ──────────────────────────────────────────────────────


def _steps(
    desk: _Desk,
    model: Model,
    checks: tuple[Check, ...],
    profile: Profile,
    clock: Callable[[], datetime],
    began: datetime,
) -> tuple[str, ...]:
    """T5. A IA pede até falar ou calar. O que ela devolve e não passa volta a ela, com o motivo; a resposta que não
    chegou, também. A frase que ninguém leu não volta sozinha. Quem encerra é o número de passos ou o prazo.

    Devolve as frases que passaram, contra a mesa que vai com elas, ou nada, com a mesa de agora.
    """
    for _ in range(profile.max_steps):
        if clock() >= began + timedelta(seconds=profile.deadline_s):
            break
        step = desk.attempt(None, model.step, desk.table())
        if step is None:
            desk.receipts.append(_note("a sua resposta não chegou em um dos dois formatos: responda de novo."))
            continue
        desk.steps.append(step)
        if isinstance(step, Say):
            desk.read()
            if not (refusals := _checked(desk, step.lines, checks)):
                return desk.spoken()
            desk.receipts += refusals
            continue
        offers = desk.offers()
        closed = tuple(call for call in step if (offer := offers.get(call.offer)) and offer.asks and not offer.enabled)
        change = tuple(call for call in step if call not in closed and (offer := offers.get(call.offer)) and offer.kind == "act")
        waits = closed if change else ()        # só abre pergunta: esperar pelo resto do passo não deixa nada pela metade
        if desk.refuse(call for call in step if call not in waits):
            continue
        if all(call in desk.looks for call in step):
            desk.asked[len(desk.receipts)] = step
            desk.receipts.append(_note("este pedido é repetido: a resposta já está em `views`."))
            continue
        desk.looks += [call for call in step if call not in (*change, *waits, *desk.looks)]
        if change and desk.act(change, desk.slot):        # o que faltava pode ter vindo junto: aí ela abriu, ou a pergunta já está de pé
            desk.refuse(call for call in waits if call.offer in desk.offers())
        elif not change:
            desk.read()
    desk.read()
    desk.kept = () if desk.root.whole else desk.kept        # a vez acabou com uma frase recusada sem conserto: o resto não é a fala inteira
    desk.reasons += [] if desk.kept or desk.unread else ["silent"]
    return desk.spoken()


def _refusals(call: Call, offer: Offer | None, made: list[Call]) -> list[tuple[str, Receipt]]:
    """Por que o pedido não cabe, se não cabe. A IA lê o motivo; ao cliente só sai a razão da loja.

    O que já se fez neste turno não se refaz, nem com outro resultado: a fala que pediu ainda está na mesa, e a IA a
    obedeceria outra vez. Outra coisa da mesma oferta (``Offer.sets``) é outro pedido.
    """
    if offer is None:
        return [_note(f"{call.offer} não está na mesa. Nada mudou.")]
    if not offer.enabled:
        return [("", Receipt("refused", Block(offer.reason, f"{call.offer} recusado, nada mudou: {offer.reason}")))]
    if not _fits(call.args, offer.args):
        return [_note(f"{call.offer} veio com argumentos fora do esquema. Nada mudou.")]
    if any(_about(call, offer) == _about(one, offer) for one in made):
        return [_note(f"{call.offer} é pedido repetido: isto já foi feito agora. Nada mudou: peça só o resto, ou responda à pessoa.")]
    return []


def _about(call: Call, offer: Offer) -> tuple[str, dict[str, Json]]:
    return call.offer, {name: value for name, value in call.args.items() if name not in offer.sets}


def _note(text: str) -> tuple[str, Receipt]:
    """Recado do núcleo à IA: sem vaga, porque nada chegou à loja, e sem texto para o cliente."""
    return "", Receipt("refused", Block("", NOTE + text))


def _checked(desk: _Desk, lines: tuple[str, ...], checks: tuple[Check, ...]) -> list[tuple[str, Receipt]]:
    """T7. Guarda as frases que passam (``kept``) e devolve os recados sobre as que não podem.

    Aprovada é a frase que passou contra a mesa que vai com ela. Se a casa mudou durante a conferência, nada passou.
    Guarda-se até a primeira recusada: a seguinte pode falar dela ("Qual deles?"), e sem ela diria outra coisa.
    Calar é uma fala vazia: também não passa, se a mensagem sairia vazia. O que não passa volta sempre com o motivo, menos
    se a única coisa que falta é frase que ninguém leu (``UNREAD``): aí não há o que corrigir, e a fala acaba ali.
    """
    table, lines = desk.table(), tuple(line for line in lines if line not in desk.kept)
    if desk.kept and not lines:
        return []
    if not lines or desk.sole:
        unseen = {0: "a pessoa ficaria sem resposta; o que está em `views` ela não vê, diga a ela"}
        lines, why = (), {} if _message(desk, ())[0] else unseen
    else:
        unread = dict.fromkeys(range(len(lines)), UNREAD)
        whys = [desk.attempt(unread, check, lines, table) for check in checks]
        desk.read()
        told = [found for each in whys for found in each.items()]
        why = dict(sorted(told, key=lambda found: found[1] != UNREAD))        # quem recusou vale mais que quem não leu
        if desk.table() != table:
            why = dict.fromkeys(unread, "a casa mudou enquanto você falava, leia a mesa de novo")
    spoken = dict(enumerate(lines))
    cut = {spoken.get(index, ""): why[index] for index in sorted(why.keys() & {*range(max(1, len(lines)))})}
    desk.cut += filter(None, cut)
    desk.kept += tuple(spoken[index] for index in takewhile(lambda index: index not in why, spoken))
    missed = [line for line, motive in cut.items() if motive == UNREAD]
    desk.unread = [*desk.unread, *missed] if cut or not lines else []
    if missed and len(missed) == len(cut):
        return []
    head = "esta frase não vai" if desk.kept else "nada foi enviado, escreva a fala inteira de novo"
    return [_note(f"{head}. Motivo: {cut[line]}. Frase: {line}") for line in cut]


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


# ── T6: a mensagem ───────────────────────────────────────────────────────────


def _compose(desk: _Desk, lines: tuple[str, ...], profile: Profile) -> Out:
    """T6. A mensagem que sai, com a frase da casa depois da fala se algo não se resolveu. Nunca calar."""
    message, ask = _message(desk, lines)
    if not message:
        desk.reasons.append("empty")
    if desk.reasons:
        message, ask = _message(desk, lines, profile.fallback)
    return Out(tuple(block.text for block in message), "\n".join(block.read for block in message), ask)


def _message(desk: _Desk, lines: tuple[str, ...], house: str = "") -> tuple[list[Block], Ask | None]:
    """O que a loja conta, a fala, o que se consultou e a pergunta da loja, nesta ordem; e a pergunta que a mensagem arma.

    Quem conta a mudança é o recibo. O retrato da raiz sai quando algo aconteceu fora desta conversa, ou quando
    uma pergunta da loja deixou de estar de pé: aí mudou mais do que o recibo conta. O recibo do assunto que a
    pergunta já conta não sai ao lado dela. A mesma frase sai uma vez.

    Uma mensagem, uma pergunta. Se a IA e os recibos não fizeram nenhuma, a loja fecha com a dela ou, se não há, com o
    que falta. A de sim ou não espera se já perguntaram, e deixa no lugar o aviso do que falta. Se a IA respondeu e a
    pergunta é a que a pessoa acabou de ler, volta só a última linha dela, que arma a mesma: o ``id`` prova que nada mudou.
    """
    root, talk, missing = desk.root, desk.talk, _plain(desk.root.missing)
    asked = "?" in "".join((*lines, *(receipt.block.text for _slot, receipt in desk.receipts)))
    moved = any(receipt.state == "applied" and receipt.moved for _slot, receipt in desk.receipts)

    ask, closing, told = root.ask, desk.ask.block, {desk.ask.topic} - {""}
    if desk.ask.kind == "consent":
        if asked:
            ask, closing, told = None, missing, set()
        elif lines and desk.ask.id == talk.armed:
            closing, told = Block(*(said.rpartition("\n")[2] for said in (closing.text, closing.read))), set()
    elif not ask and not asked and not (moved and missing.text in talk.shown):
        closing = missing        # se algo mudou e a última mensagem já perguntou isto, a pergunta continua de pé e não se repete

    portrait = desk.answered - {"", desk.ask.id} or "event" in _kinds(talk)
    parts = [
        *(receipt.block for _slot, receipt in desk.receipts if receipt.topic not in told),
        *(block for block in root.blocks if portrait or block.sole),
        *map(_plain, (*lines, house)),
        *(block for view in desk.views[1:] for block in view.blocks),
    ]
    once = {block.text: block for block in parts if block.text != closing.text}
    return [block for block in (*once.values(), closing) if block.text], ask


def _plain(text: str) -> Block:
    return Block(text, text)
