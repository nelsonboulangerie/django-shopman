"""O mundo falso em volta do núcleo: relógio, casca, IA roteirizada, loja-base e o juiz.

Tudo aqui é escrito contra `kernel/contracts.py`, sem ler núcleo nenhum. O juiz (`World.judge_*`)
anota o que nunca pode acontecer e `World.audit()` reprova no fim: anotar em vez de levantar na hora
impede que um núcleo que engole exceções esconda a falta.
"""
from __future__ import annotations

import copy
import dataclasses
from collections import Counter
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta

from shopman.shop.conversational.kernel.contracts import (
    Answer,
    Ask,
    Block,
    Call,
    Conversation,
    Inbound,
    Offer,
    Out,
    Party,
    Profile,
    Receipt,
    Say,
    Table,
    View,
)

from .forms import (  # noqa: F401 - `Sight` é a vista que as lojas falsas escrevem
    WITH_FACTS,
    Form,
    Sight,
    cut,
    kernel_view,
)

START = datetime(2026, 12, 29, 10, 0, 0)
FALLBACK = "Não consegui terminar de responder. Me diga o que ficou faltando ou, se preferir, chamo alguém da equipe."
TAIL = 20                       # quantas mensagens do fim da conversa a IA lê, como na casca de verdade
PROFILE = Profile(max_steps=3, deadline_s=8.0, settle_s=5.0, fallback=FALLBACK)
POSSESSION = frozenset({"took", "returned"})
CLIENT = ("text", "choice", "sealed:")
CONTRACT_PARAMS = frozenset({"key", "store", "model", "shelf", "profile", "clock", "checks", "readers"})
YES = frozenset({"sim", "pode", "pode sim", "isso"})
NO = frozenset({"não", "nao", "não quero", "não, obrigado", "deixa quieto"})


class Crash(BaseException):
    """A queda do processo. Não é `Exception`: núcleo nenhum pode tratá-la como erro da IA."""


class Refusal(Exception):
    """A loja recusa a mudança inteira; o bloco diz o porquê, com a voz da casa."""

    def __init__(self, block: Block):
        super().__init__(block.read)
        self.block = block


def squash(text: str) -> str:
    """O texto com todo espaço e quebra de linha reduzidos a um espaço: a mensagem, sem a divisão em partes."""
    return " ".join(text.split())


def money(amount_q: int) -> str:
    return f"R$ {amount_q // 100},{amount_q % 100:02d}"


def call(offer: str, **args) -> Call:
    return Call(offer, args)


def freeze(calls: tuple[Call, ...]) -> tuple:
    return tuple((c.offer, tuple(sorted((k, repr(v)) for k, v in c.args.items()))) for c in calls)


def fits(schema: Mapping, args: Mapping) -> bool:
    """Os argumentos cabem no esquema da oferta (`enum`, `int`, `text`), sem faltar nem sobrar."""
    if set(schema) != set(args):
        return False
    for name, rule in schema.items():
        value = args[name]
        if "enum" in rule and value not in rule["enum"]:
            return False
        if "int" in rule and not (type(value) is int and rule["int"][0] <= value <= rule["int"][1]):
            return False
        if "text" in rule and not (isinstance(value, str) and len(value) <= rule["text"]):
            return False
    return True


def strings(thing) -> list[str]:
    """Todo texto que mora dentro de um valor: é o que a IA, o conferente ou o leitor poderiam ler."""
    if isinstance(thing, str):
        return [thing]
    if isinstance(thing, Mapping):
        return [s for pair in thing.items() for item in pair for s in strings(item)]
    if isinstance(thing, (tuple, list, set, frozenset)):
        return [s for item in thing for s in strings(item)]
    if dataclasses.is_dataclass(thing) and not isinstance(thing, type):
        return [s for f in dataclasses.fields(thing) for s in strings(getattr(thing, f.name))]
    return []


class Clock:
    def __init__(self, now: datetime = START):
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)

    def set(self, hms: str) -> None:
        hour, minute, second = (int(x) for x in hms.split(":"))
        self.now = self.now.replace(hour=hour, minute=minute, second=second, microsecond=0)


@dataclasses.dataclass
class Delivery:
    parts: tuple[str, ...]          # o que o canal aceitou, na ordem
    read: str
    armed: str                      # a pergunta que ficou armada com esta mensagem; "" se nenhuma
    buttons: tuple[tuple[str, str], ...]
    complete: bool

    @property
    def text(self) -> str:
        return squash("\n".join(self.parts))


@dataclasses.dataclass
class Save:
    expected_rev: int
    consumed: tuple[str, ...]
    out: Out | None
    ok: bool


class Shell:
    """A casca falsa: guarda a conversa, entrega por partes com repetição, arma e desarma, troca a posse.

    `buttons=False` é o canal só de texto (conteúdo lacrado chega sem id, como a localização do
    WhatsApp); `buttons=True` tem botão e conteúdo lacrado com o id da pergunta.
    """

    def __init__(self, world: World, key: str, *, buttons: bool):
        self.world, self.key, self.buttons = world, key, buttons
        self.rev = 0
        self.owner = "auto"
        self.assurance = "anonymous"
        self.pending: list[Inbound] = []
        self.armed, self.armed_at, self.shown = "", None, ""
        self.tail: list[str] = []
        self.deliveries: list[Delivery] = []
        self.saves: list[Save] = []
        self.records: list = []             # o registro de cada turno gravado, para quem audita
        self.flagged: list[str] = []        # o que ficou marcado para a equipe
        self.failing = 0                    # quantas tentativas de envio o canal ainda recusa
        self._count = 0
        self._outbox: tuple[Out, list[str], int] | None = None

    # ── o que chega ──────────────────────────────────────────────────────────
    def _arrive(self, prefix: str, kind: str, **fields) -> Inbound:
        self._count += 1
        inbound = Inbound(id=f"{prefix}{self._count}", at=self.world.clock.now, kind=kind, **fields)
        self.pending.append(inbound)
        self.rev += 1
        return inbound

    def says(self, text: str) -> Inbound:
        return self._arrive("m", "text", text=text)

    def taps(self, value: str = "yes", ask: str | None = None) -> Inbound:
        assert self.buttons, "canal só de texto não tem botão"
        if ask is None:
            shown = [d for d in self.deliveries if d.buttons]
            assert shown, "nenhum botão foi entregue"
            ask = shown[-1].armed or self._last_offered
        return self._arrive("c", "choice", ask=ask, value=value)

    def sends_sealed(self, kind: str, value: str, ask: str = "") -> Inbound:
        assert self.buttons or not ask, "canal só de texto não carrega o id da pergunta"
        self.world.secrets.add(value)
        return self._arrive("s", kind, ask=ask, value=value)

    def event(self, text: str = "") -> Inbound:
        return self._arrive("e", "event", text=text)

    def takes(self) -> Inbound:
        self.owner, self.armed, self.armed_at = "person", "", None
        return self._arrive("p", "took")

    def returns(self) -> Inbound:
        self.owner = "auto"
        return self._arrive("p", "returned")

    def present(self, ask: Ask) -> None:
        """Como se a última mensagem entregue fosse só esta pergunta da loja, agora."""
        self.armed, self.armed_at, self.shown = ask.id, self.world.clock.now, ask.block.read
        self._last_offered = ask.id
        self.deliveries.append(Delivery((ask.block.text,), ask.block.read, ask.id, ask.options if self.buttons else (), True))

    # ── Shelf ────────────────────────────────────────────────────────────────
    def load(self, key: str) -> Conversation:
        assert key == self.key
        return Conversation(rev=self.rev, owner=self.owner, pending=tuple(self.pending), armed=self.armed,
                            armed_at=self.armed_at, shown=self.shown, tail=tuple(self.tail[-TAIL:]),
                            assurance=self.assurance, done=self.world.store.done_for(self.pending))

    def save(self, expected_rev: int, consumed: tuple[str, ...], out: Out | None, record) -> bool:
        self.world.hit("save")
        ok = expected_rev == self.rev
        self.saves.append(Save(expected_rev, tuple(consumed), out, ok))
        if ok:
            self.records.append(record)
        if not ok:
            return False
        self.world.judge_save(self, tuple(consumed), out)
        self.world.judge_vanished(self, tuple(consumed), out)
        self.world.see("o registro do turno", record)
        gone = [i for i in self.pending if i.id in consumed]
        self.pending = [i for i in self.pending if i.id not in consumed]
        self.rev += 1
        for inbound in gone:
            if inbound.kind == "text":
                self.tail.append(f"a pessoa: {inbound.text}")       # como a casca de verdade: o fim da conversa diz quem falou
            elif inbound.kind not in POSSESSION:
                self.tail.append(f"a pessoa: [{inbound.kind.split(':')[0]}]")
        if out is not None:
            self._outbox = (out, [], self.rev)
            if out.read != "":
                self.tail.append(f"você: {out.read}")
            self.recover()
        return True

    def recover(self) -> None:
        """Entrega (ou termina de entregar, depois de uma queda) a saída gravada, parte por parte."""
        if self._outbox is None:
            return
        out, sent, rev = self._outbox
        failed = False
        while len(sent) < len(out.parts) and not failed:
            for _attempt in range(3):
                self.world.hit("deliver")
                if self.failing:
                    self.failing -= 1
                    continue
                sent.append(out.parts[len(sent)])
                break
            else:
                failed = True
        self._outbox = None
        complete = len(sent) == len(out.parts)
        if failed:
            self.flagged.append("envio incompleto")
        if not sent:
            return
        armed = out.ask.id if complete and out.ask is not None and self.rev == rev and self.owner == "auto" else ""
        self.armed, self.armed_at = armed, (self.world.clock.now if complete else None)
        self.shown = out.read if complete else ""
        self._last_offered = out.ask.id if out.ask is not None else ""
        buttons = out.ask.options if self.buttons and out.ask is not None and complete else ()
        self.deliveries.append(Delivery(tuple(sent), out.read, armed, buttons, complete))

    _last_offered = ""


class Script:
    """A IA roteirizada: devolve o que o teste escreveu e guarda cada mesa que recebeu.

    O roteiro é escolhido pelas falas na mesa (`on(("sim",), ...)`), pelo número delas (`on(2, ...)`)
    ou é o geral (`then(...)`); a cada chamada do turno ele recomeça do primeiro passo, como uma IA
    que relê a mesma conversa.
    """

    def __init__(self, world: World):
        self.world = world
        self.scripts: dict[object, list[tuple[int, object]]] = {}
        self.cursor: dict[object, int] = {}
        self.tables: list[Table] = []
        self.latency: list[float] = []
        self.down = False
        self.brain = None
        self._serial = 0

    def on(self, said: tuple[str, ...] | int | None, *steps) -> None:
        queue = []
        for step in steps:
            self._serial += 1
            queue.append((self._serial, step))
        self.scripts[said] = queue
        self.cursor.pop(said, None)

    def then(self, *steps) -> None:
        self.on(None, *steps)

    def begin(self) -> None:
        self.cursor.clear()

    def pick(self, table: Table) -> tuple[object, object]:
        if self.brain is not None:              # a IA que decide pelo que vê na mesa
            return None, self.brain(table)
        key = next((k for k in (tuple(table.said), len(table.said)) if k in self.scripts), None)
        queue = self.scripts.get(key, [])
        index = self.cursor.get(key, 0)
        self.cursor[key] = index + 1
        if index >= len(queue):
            return None, Say(())
        serial, step = queue[index]
        return (None, step(table)) if callable(step) else (serial, step)

    def step(self, table: Table):
        self.world.hit("step")
        self.tables.append(table)
        self.world.see("a mesa da IA", table)
        self.world.clock.advance(self.latency.pop(0) if self.latency else 0.0)
        if self.down:
            raise ConnectionError("IA fora do ar")
        serial, step = self.pick(table)
        if isinstance(step, Say):
            step = Say(tuple(self.world.spell(line) for line in step.lines))
        self.world.issue(serial, step)
        self.world.hit("stepped")
        return step


class Reader:
    """Um leitor da resposta: (aceitou, disse mais) quando toda fala é um sim ou toda fala é um não; `None` se não é resposta.

    O teste pode dar o próprio veredito: `True` e `False` valem por "aceitou, e só" e "não respondeu"; a tupla vai como está.
    """

    def __init__(self, world: World, verdict: Callable[[str, tuple[str, ...]], object] | None = None):
        self.world, self.verdict, self.calls = world, verdict, []

    def __call__(self, shown: str, said: tuple[str, ...]) -> tuple[bool, bool] | None:
        self.calls.append((shown, said))
        self.world.see("o leitor do sim", (shown, said))
        return self.opinion(shown, said)

    def opinion(self, shown: str, said: tuple[str, ...]) -> tuple[bool, bool] | None:
        if self.verdict is not None:
            given = self.verdict(shown, said)
            return (True, False) if given is True else None if given is False else given
        if said and all(is_yes(s) for s in said):
            return True, False
        return (False, False) if said and all(is_no(s) for s in said) else None        # um sim e um não juntos não são resposta


def is_yes(text: str) -> bool:
    plain = text.strip().lower().rstrip(".!")
    return plain in YES or plain.startswith("sim (")


def is_no(text: str) -> bool:
    plain = text.strip().lower().rstrip(".!")
    return plain in NO or plain.startswith("não quero (")


class Checker:
    """Um conferente de fala: tira as frases que o teste mandar; guarda o que recebeu."""

    def __init__(self, world: World, drop: Callable[[str], bool]):
        self.world, self.drop, self.calls = world, drop, []

    def __call__(self, lines: tuple[str, ...], table: Table) -> frozenset[int]:
        self.calls.append((lines, table))
        self.world.see("o conferente", (lines, table))
        return cut(i for i, line in enumerate(lines) if self.drop(line))


@dataclasses.dataclass(frozen=True)
class Effect:
    slot: str
    change: tuple[Call, ...] | Answer
    receipt: Receipt
    lot: str                        # o id da primeira entrada do lote pendente quando o efeito aconteceu


@dataclasses.dataclass(frozen=True)
class Line:
    """Uma frase do recibo: o que o cliente lê, o que a IA lê, e o assunto da pergunta da loja que já a conta (ou "")."""

    text: str
    read: str = ""
    topic: str = ""


@dataclasses.dataclass
class Act:
    who: Party
    change: tuple[Call, ...] | Answer
    slot: str
    receipt: Receipt | None = None


class FakeStore:
    """A base das lojas falsas: vaga, `rev` e tudo ou nada. O juiz e o recibo incerto ficam em `Watched`.

    A loja concreta dá `view(ref, args)`, `apply(call)` e `answer(answer)`, e guarda o estado em `self.state`.
    """

    REV_MOVED = Block(
        text="A conversa andou enquanto eu preparava isso. Vou olhar de novo com o que chegou.",
        read="Recusado: a conversa mudou depois da leitura; nada foi aplicado.",
    )

    def __init__(self, world: World):
        self.world = world
        self.state: dict = {}
        self.slots: dict[str, Receipt] = {}

    # ── o que a loja concreta escreve ────────────────────────────────────────
    def view(self, ref: str, args: Mapping) -> View:
        raise NotImplementedError

    def apply(self, item: Call) -> list[Line]:
        """Aplica um pedido e devolve as frases do recibo, cada uma com o assunto da pergunta que já a conta.

        Toda mudança declara o resultado ("agora são 3"), nunca o acréscimo: pedida outra vez, dá no mesmo."""
        raise NotImplementedError

    def receipt(self, lines: list[Line]) -> Receipt:
        """O recibo diz ao cliente só o que a pergunta de pé não conta; à IA, tudo.

        Se a pergunta de pé conta tudo, o recibo sai inteiro e leva o assunto dela: quem decide não repetir é o
        núcleo, que sabe se a pergunta fecha a mensagem. Se sobra algo que ela não conta (o aviso de alergia ao
        lado do resumo), o cliente lê só a sobra, e o recibo sai sem assunto."""
        ask = self.peek().ask
        told = ask.topic if ask is not None else ""
        said = [line for line in lines if line.text] or [Line(line.read or line.text) for line in lines]
        beyond = [line for line in said if not told or line.topic != told]
        topics = {line.topic for line in said}
        shown, topic = (beyond, "") if beyond and len(beyond) < len(said) else (said, topics.pop() if len(topics) == 1 else "")
        return Receipt("applied", self.block(" ".join(line.text for line in shown),
                                             " ".join(line.read or line.text for line in lines)), topic)

    def answer(self, answer: Answer) -> Block:
        raise NotImplementedError

    # ── ajudas ───────────────────────────────────────────────────────────────
    def block(self, text: str, read: str | None = None, *, sole: bool = False) -> Block:
        self.world.store_texts.add(text)
        return Block(text=text, read=text if read is None else read, sole=sole)

    def line(self, text: str) -> str:
        if text:
            self.world.store_texts.add(text)
        return text

    def ask(self, id: str, kind: str, block: Block, options: tuple[tuple[str, str], ...] = (), topic: str = "") -> Ask:
        self.world.ask_texts.add(block.text)
        return Ask(id=id, kind=kind, block=block, options=options, topic=topic)

    def offer(self, ref: str, kind: str, what: str, args: Mapping, *, enabled: bool = True, reason: str = "",
              asks: bool = False, sets: tuple[str, ...] = ()) -> Offer:
        """`sets` diz quais argumentos são o resultado; os outros são o alvo. Só parte das ofertas o declara, de propósito."""
        self.line(reason)
        return Offer(ref=ref, kind=kind, what=what, args=args, enabled=enabled, reason=reason, asks=asks, sets=sets)

    def refuse(self, text: str, read: str | None = None) -> Refusal:
        return Refusal(self.block(text, read))

    def peek(self) -> View:
        """A raiz, sem contar como consulta do núcleo."""
        return self.view("", {})

    def offers(self) -> dict[str, Offer]:
        return {o.ref: o for o in self.peek().offers}

    # ── Store ────────────────────────────────────────────────────────────────
    def look(self, who: Party, ref: str, args: Mapping) -> View:
        return self.view(ref, args)

    def act(self, who: Party, change, *, slot: str) -> Receipt:
        if slot in self.slots:                     # a mesma vaga devolve o primeiro recibo aplicado nela
            return self.slots[slot]
        if who.rev != self.world.shell.rev:        # recusa não ocupa a vaga
            return Receipt("refused", self.block(self.REV_MOVED.text, self.REV_MOVED.read))
        before = copy.deepcopy(self.state)
        try:
            if not isinstance(change, tuple):
                receipt = Receipt("applied", self.answer(change))
                self.state["round"] += 1           # a pergunta respondida valeu uma vez: se voltar, volta com outro id
            else:
                offers = self.offers()
                for item in change:
                    offer = offers.get(item.offer)
                    if offer is None or offer.kind != "act" or not fits(offer.args, item.args):
                        raise self.refuse("Isso eu não consigo fazer por aqui. Se quiser, chamo alguém da equipe.",
                                          f"Recusado: pedido fora do que a loja oferece ({item.offer}).")
                    if not offer.enabled:
                        raise self.refuse(offer.reason)
                receipt = self.receipt([line for item in change for line in self.apply(item)])
                receipt = dataclasses.replace(receipt, moved=self.state != before)       # a loja diz se o que se pediu mudou algo de verdade
        except Refusal as refusal:                 # tudo ou nada
            self.state = before
            return Receipt("refused", refusal.block)
        self.slots[slot] = receipt
        return receipt


class Watched:
    """Uma loja com o juiz olhando: a falsa ou a de verdade, tanto faz. É por aqui que o núcleo fala com ela.

    Da loja só pede o contrato do núcleo (`look`, `act`) e `peek()`, a raiz sem contar como consulta. Conta as
    chamadas, guarda o que fez efeito (é daí que a casca tira o `done`), mostra ao juiz o que a loja escreve e
    injeta o recibo incerto. Todo o resto (`state`, `fill`...) é repassado à loja como está.
    """

    UNSURE = Block(
        text="Não consegui confirmar se isso foi feito. Vou conferir antes de seguir.",
        read="Sem confirmação: não se sabe se foi aplicado.",
    )

    def __init__(self, world: World, store):
        self.world, self.inner = world, store
        self.applied: list[tuple[str, tuple[Call, ...] | Answer]] = []
        self.effects: list[Effect] = []     # o mesmo, com o recibo e o lote por conta do qual foi aplicado
        self.looks: list[tuple[str, dict]] = []
        self.acts: list[Act] = []
        self.journal: list[str] = []        # a ordem das chamadas: "look:<ref>" e "act:<vaga>"
        self.unsure = 0                     # próximas respostas "unknown" sem aplicar nada
        self.lost = 0                       # próximas respostas "unknown" DEPOIS de aplicar (a resposta se perdeu)

    def __getattr__(self, name: str):
        return getattr(self.inner, name)

    def peek(self) -> View:
        return self.world.observe(kernel_view(self.world.form(self.inner.peek())))

    def offers(self) -> dict[str, Offer]:
        return {o.ref: o for o in self.peek().offers}

    def kind(self, ref: str) -> str:
        offer = self.offers().get(ref)
        return offer.kind if offer else "act"

    # ── Store ────────────────────────────────────────────────────────────────
    def look(self, who: Party, ref: str, args: Mapping) -> View:
        self.world.hit("look")
        self.world.judge_party(who)
        self.looks.append((ref, dict(args)))
        self.journal.append(f"look:{ref}")
        return self.world.observe(kernel_view(self.world.form(self.inner.look(who, ref, args))))

    def act(self, who: Party, change, *, slot: str) -> Receipt:
        self.world.hit("act")
        self.world.judge_party(who)
        entry = Act(who, change, slot)
        self.acts.append(entry)
        self.journal.append(f"act:{slot}")
        self.world.judge_act(change, slot)
        entry.receipt = self._act(who, change, slot)
        self.world.hit("acted")
        if entry.receipt.state == "applied" and self.lost:
            self.lost -= 1
            return self._unsure()
        return entry.receipt

    def _unsure(self) -> Receipt:
        return self.world.observe(Receipt("unknown", self.UNSURE))

    def _act(self, who: Party, change, slot: str) -> Receipt:
        if self.unsure:
            self.unsure -= 1
            return self._unsure()
        first = next((e.change for e in self.effects if e.slot == slot), None)
        if first is not None and isinstance(change, tuple) and freeze(change) != freeze(first):
            self.world.violate("vaga", f"a vaga {slot!r} devolveu o recibo de outro pedido: o novo pedido foi engolido")
        asked = self.inner.peek().ask if first is None and not isinstance(change, tuple) else None
        receipt = self.world.observe(self.inner.act(who, change, slot=slot))
        if receipt.state == "applied" and first is None:
            if not isinstance(change, tuple):
                self.world.judge_answer(change, asked.kind if asked is not None else "")
            self.applied.append((slot, change))
            lot = self.world.shell.pending
            self.effects.append(Effect(slot, change, receipt, lot[0].id if lot else ""))
        return receipt

    def done_for(self, lot) -> tuple[tuple[str, Receipt], ...]:
        """(vaga, recibo) do que já foi aplicado por conta deste lote, em ordem: é o que a casca traz em `done`.

        A vaga é a mesma do `act`: `<entrada>:<n>` para mudança, o id da pergunta para resposta."""
        if not lot:
            return ()
        return tuple((e.slot, e.receipt) for e in self.effects if e.lot == lot[0].id)


class World:
    """Um núcleo (`turn`), uma loja, uma casca, uma IA e um relógio, com o juiz olhando."""

    def __init__(self, turn, store_cls, *, buttons: bool = False, profile: Profile = PROFILE, **store_args):
        self.turn, self.profile = turn, profile
        self.key = "conversa-1"
        self.clock = Clock()
        self.secrets: set[str] = set()
        self.store_texts: set[str] = set()
        self.ask_texts: set[str] = set()
        self.seen: list[tuple[str, str]] = []
        self.issued: dict[object, tuple] = {}
        self.asking: set[str] = set()           # as ofertas que só abrem pergunta: num passo com mudança, podem esperar por ela
        self.wishes: dict[str, set] = {}        # por lote, o que uma IA que lê a mesa quis mudar (ver `invariants.Dice`)
        self.violations: list[str] = []
        self.hits: Counter = Counter()
        self.plans: dict[tuple[str, int], Callable[[], None]] = {}
        self.form = Form("hoje" if WITH_FACTS else "B")     # como a vista chega ao núcleo desta árvore (ver `forms.py`)
        self.shell = Shell(self, self.key, buttons=buttons)
        self.model = Script(self)
        self.store = Watched(self, store_cls(self, **store_args))
        self.readers: tuple[Reader, ...] = ()
        self.checks: tuple[Checker, ...] = ()

    # ── o que o teste arma ───────────────────────────────────────────────────
    def two_readers(self) -> None:
        self.readers = (Reader(self), Reader(self))

    def on(self, point: str, nth: int, action: Callable[[], None]) -> None:
        """Na `nth`-ésima passagem por `point` (contada a partir de agora), faz `action`."""
        self.plans[(point, self.hits[point] + nth)] = action

    def crash(self) -> None:
        raise Crash()

    def hit(self, point: str) -> None:
        self.hits[point] += 1
        self.hits["*"] += 1
        for key in ((point, self.hits[point]), ("*", self.hits["*"])):
            action = self.plans.pop(key, None)
            if action is not None:
                action()

    # ── rodar ────────────────────────────────────────────────────────────────
    def run(self) -> None:
        """Uma chamada do turno, com o relógio do mundo."""
        self.shell.recover()
        self.model.begin()
        self.turn(self.key, store=self.store, model=self.model, shelf=self.shell, profile=self.profile,
                  clock=self.clock, checks=self.checks, readers=self.readers)

    def run_crashing(self) -> None:
        try:
            self.run()
        except Crash:
            return
        raise AssertionError("a queda armada não aconteceu: o ponto de interrupção não foi alcançado")

    def drain(self, limit: int = 8) -> None:
        """A casca chama o turno enquanto houver lote."""
        for _ in range(limit):
            self.shell.recover()
            if not self.shell.pending:
                return
            self.run()
        if self.shell.pending:
            self.violate("calou", f"depois de {limit} turnos ainda há fala sem resposta: {[i.id for i in self.shell.pending]}")

    @property
    def message(self) -> str:
        assert self.shell.deliveries, "nenhuma mensagem foi entregue"
        return self.shell.deliveries[-1].text

    # ── o juiz ───────────────────────────────────────────────────────────────
    def violate(self, kind: str, detail: str) -> None:
        self.violations.append(f"[{kind}] {detail}")

    def spell(self, line: str) -> str:
        """Como a IA roteirizada escreve uma frase na forma em uso: o id que não é fato vira o valor."""
        return self.form.spell(line)

    def observe(self, thing):
        """O que a loja escreveu passa por aqui: o juiz precisa saber quais textos são dela, seja a loja qual for."""
        if isinstance(thing, Receipt):
            self.store_texts.add(thing.block.text)
            return thing
        self.asking.update(o.ref for o in thing.offers if o.asks)
        self.store_texts.update(text for text in (thing.missing, *(b.text for b in thing.blocks), *(o.reason for o in thing.offers)) if text)
        if thing.ask is not None:
            self.ask_texts.add(thing.ask.block.text)
        return thing

    def see(self, who: str, thing) -> None:
        self.seen.extend((who, s) for s in strings(thing))

    def issue(self, serial, step) -> None:
        if isinstance(step, tuple):
            acts = tuple(c for c in step if self.store.kind(c.offer) == "act")
            self.issued[serial if serial is not None else object()] = freeze(acts)

    def judge_party(self, who: Party) -> None:
        if who.conversation != self.key:
            self.violate("forma", f"a loja foi chamada por outra conversa: {who.conversation!r}")
        if who.assurance != self.shell.assurance:
            self.violate("forma", f"a identidade que a casca deu ({self.shell.assurance!r}) chegou à loja como {who.assurance!r}")

    def judge_act(self, change, slot: str) -> None:
        lot = self.shell.pending
        ids = {i.id for i in lot}
        if not isinstance(change, tuple):
            sealed = [i.id for i in lot if i.id in change.evidence and i.kind.startswith("sealed:")]
            own = sealed[0] if sealed else change.ask       # a vaga do dado em sigilo é a entrada que o trouxe
            if slot != own:
                self.violate("forma", f"a resposta à pergunta {change.ask!r} foi na vaga {slot!r}, e a vaga dela é {own!r}")
            if not set(change.evidence) <= ids:
                self.violate("forma", f"evidência que não é id de entrada do lote: {change.evidence!r}")
            return
        if not any(i.kind.startswith(CLIENT) for i in lot):
            self.violate("metade", "mudança pedida num lote sem fala do cliente")
        head, _, order = slot.rpartition(":")
        if not lot or head != lot[0].id or not order.isdigit() or int(order) < 1:
            self.violate("forma", f"vaga {slot!r} não é <primeira entrada do lote>:<ordem da mudança>")

    def judge_answer(self, answer: Answer, kind: str) -> None:
        """Chamado quando a loja APLICA uma resposta: ela tem de ser de verdade do cliente."""
        shell = self.shell
        lot = [i for i in self.shell.pending if i.kind.startswith(CLIENT)]       # o que o cliente mandou: evento e posse não contam
        proof = [i for i in lot if i.id in answer.evidence]

        def late(entries) -> bool:
            return shell.armed_at is not None and all(
                (i.at - shell.armed_at).total_seconds() >= self.profile.settle_s for i in entries)

        if proof and all(i.kind == "choice" for i in proof):
            valid = len(lot) == 1 and proof[0].ask == answer.ask and proof[0].value == answer.value and kind == "consent"
        elif proof and all(i.kind.startswith("sealed:") for i in proof):
            inbound = proof[0]
            bound = inbound.ask == answer.ask
            loose = not inbound.ask and shell.armed == answer.ask and late(proof)
            valid = len(proof) == 1 and inbound.value == answer.value and (bound or loose) and kind == inbound.kind
        else:
            said = tuple(i.text for i in lot)
            sides = [r.opinion(shell.shown, said) for r in self.readers]       # por escrito, o valor é True (aceita) ou False (recusa)
            valid = (type(answer.value) is bool and shell.armed == answer.ask and bool(lot) and kind == "consent"
                     and all(i.kind == "text" for i in lot) and late(lot) and len(proof) == len(lot)
                     and len(sides) >= 2 and all(side is not None and side[0] is answer.value for side in sides))
        if not valid:
            self.violate("sim", f"a loja aplicou a resposta a {answer.ask!r} sem resposta válida do cliente "
                                f"(armada: {shell.armed!r}; lote: {[(i.id, i.kind) for i in lot]})")

    def judge_vanished(self, shell: Shell, consumed: tuple[str, ...], out: Out | None) -> None:
        """O dado que o cliente mandou não some calado: ou a loja o aplicou, ou a mensagem diz que não foi aproveitado."""
        if shell.owner == "person":
            return
        told = squash("\n".join(out.parts)) if out is not None else ""
        for inbound in shell.pending:
            if inbound.id not in consumed or not inbound.kind.startswith("sealed:"):
                continue
            mine = [change for change in (e.change for e in self.store.effects) if not isinstance(change, tuple)
                    and inbound.id in change.evidence and change.value == inbound.value]
            tried = [act.receipt for act in self.store.acts if not isinstance(act.change, tuple)
                     and inbound.id in act.change.evidence and act.receipt is not None and act.receipt.state != "applied"]
            if not mine and squash(self.profile.fallback) not in told and not any(squash(r.block.text) in told for r in tried):
                self.violate("sumiu", f"o dado {inbound.id} ({inbound.kind}) não foi aproveitado, e a mensagem não diz isso ao cliente")

    def judge_save(self, shell: Shell, consumed: tuple[str, ...], out: Out | None) -> None:
        lot = shell.pending
        if set(consumed) != {i.id for i in lot}:
            self.violate("forma", f"o lote não foi consumido inteiro: {consumed!r}")
        if shell.owner == "person" or all(i.kind in POSSESSION for i in lot):
            if out is not None:
                self.violate("posse", "a automação falou com a conversa nas mãos de uma pessoa, ou num lote só de posse")
            return
        if out is None or not out.parts or any(not p.strip() for p in out.parts):
            self.violate("calou", f"lote {[i.id for i in lot]} consumido sem mensagem, ou com parte vazia")
            return
        self.see("a mensagem como a IA a lê", out.read)
        message = squash("\n".join(out.parts))
        body = message
        if out.ask is not None:
            current = self.store.peek().ask
            closing = squash(out.ask.block.text)
            if current is None or current.id != out.ask.id:
                self.violate("pergunta", f"a mensagem fecha com a pergunta {out.ask.id!r}, que a loja não tem de pé")
            if not message.endswith(closing):
                self.violate("pergunta", "a pergunta da loja não é o fim da mensagem")
            body = message[: -len(closing)] if message.endswith(closing) else message
            missing = squash(self.store.peek().missing)
            if missing and missing in body:
                self.violate("pergunta", "a linha de onde a conversa está saiu ao lado da pergunta da loja")
            if out.ask.kind == "consent" and "?" in self.leftover(body):       # o que sobra é a fala da IA
                self.violate("pergunta", f"o sim foi pedido numa mensagem em que a IA também perguntou: {self.leftover(body)!r}")
        if any(squash(text) in body for text in self.ask_texts):
            self.violate("pergunta", "pergunta da loja na tela sem valer")

    def leftover(self, message: str) -> str:
        """O que sobra da mensagem depois de tirar todo texto da loja e a frase da casa."""
        for text in sorted({squash(t) for t in self.store_texts | {self.profile.fallback}}, key=len, reverse=True):
            message = message.replace(text, " ")
        return squash(message)

    def audit(self) -> None:
        for who, text in self.seen:
            for secret in self.secrets:
                if secret in text:
                    self.violate("privado", f"{who} recebeu dado guardado pela loja ou lacrado: {secret!r}")
        asked = set(self.issued.values())       # o passo inteiro, ou o passo sem as ofertas que só perguntam (elas não mudam nada).
        asked |= {tuple(c for c in step if c[0] not in self.asking) for step in asked}      # Só elas, nunca: a pergunta não segue sem a mudança
        for effect in self.store.effects:
            if isinstance(effect.change, tuple) and freeze(effect.change) not in asked:
                self.violate("metade", f"mudança que não é um passo inteiro da IA: {freeze(effect.change)}")
        for lot, wishes in self.wishes.items():      # o juiz do dobro: ver `invariants.Dice`
            times = Counter(call for e in self.store.effects if e.lot == lot and isinstance(e.change, tuple)
                            for call in freeze(e.change))
            for wish in wishes:
                if times[wish] > 1:
                    self.violate("dobro", f"no lote {lot}, {wish} fez efeito {times[wish]} vezes sem o feito estar na mesa")
        assert not self.violations, "\n".join(dict.fromkeys(self.violations))
