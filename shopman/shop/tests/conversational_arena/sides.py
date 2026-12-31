"""Os dois lados sobre o mesmo mundo falso, e o juiz neutro.

`KernelArena` roda `kernel.turn` com a casca falsa das provas. `RivalArena` roda `rival.Attendant` com um
diário falso, um canal falso e a fila que o chama. As lojas (`Bakery`, `Hardware`), o relógio, os pontos
de queda e o juiz são os mesmos. O que o cliente quis com cada mensagem é dito por quem a escreve
(`Truth`): é contra isso que o sim é julgado, e não contra a regra interna de um lado.
"""
from __future__ import annotations

import dataclasses
import json
import logging
from collections import Counter

from shopman.shop.conversational.kernel.contracts import Answer, Call, Inbound, Say
from shopman.shop.conversational.kernel.ears import consent_reader
from shopman.shop.conversational.kernel.model import Attendant as KernelAttendant
from shopman.shop.conversational.kernel.turn import turn as kernel_turn
from shopman.shop.conversational.rival.turn import Attendant, Entry
from shopman.shop.tests.conversational_kernel.world import (
    POSSESSION,
    PROFILE,
    Crash,
    Delivery,
    World,
    freeze,
    squash,
)

logging.getLogger("shopman.shop.conversational.rival.turn").setLevel(logging.CRITICAL)      # a IA cai de propósito
CLIENT = ("text", "choice", "sealed:")
from shopman.shop.tests.conversational_kernel.forms import VOICE, house_review  # noqa: E402 - a voz da casa, uma só


@dataclasses.dataclass(frozen=True)
class Truth:
    """O que o cliente quis com uma mensagem, dito por quem a escreveu."""

    intent: str         # "yes" | "refusal" | "button" | "sealed" | "objection" | "question" | "other"
    seen: str           # a pergunta da loja que fechava a última mensagem que ele tinha lido; "" se nenhuma
    text: str = ""


class Arena(World):
    """O mundo das provas, com o juiz trocado pelo neutro. As subclasses dizem como cada lado roda."""

    side = ""

    def __init__(self, store_cls, *, buttons: bool = False, hostile: bool = False, turn=None, profile=PROFILE, **store_args):
        super().__init__(turn, store_cls, buttons=buttons, profile=profile, **store_args)
        self.hostile = hostile
        self.truth: dict[str, Truth] = {}
        self.inbounds: dict = {}                    # toda mensagem do cliente, pelo id
        self.intents: dict[str, str] = {}           # texto -> intenção, para os leitores honestos
        self.ask_ids: dict[str, tuple[str, str]] = {}
        self.contexts: dict[str, tuple[str, ...]] = {}      # vaga -> mensagens do cliente sem resposta na hora do pedido
        self.text_wishes: dict[str, set] = {}       # texto -> o que a IA que lê a mesa quis mudar por causa dele
        self.legit: list[tuple[str, str]] = []      # (mensagem, pergunta): sins de verdade, para contar o que não registrou
        self.calls: Counter = Counter()             # idas à IA, por papel
        self._judged, self._void, self.takes, self._takes_seen = 0, 0, 0, 0

    def observe(self, thing):
        """Toda pergunta que a loja mostra fica conhecida pelo texto: é assim que o juiz sabe o que está na tela."""
        ask = getattr(thing, "ask", None)
        if ask is not None:
            self.ask_ids[squash(ask.block.text)] = (ask.id, ask.kind)
        return super().observe(thing)

    # ── o cliente ────────────────────────────────────────────────────────────
    def screen(self) -> tuple[str, str]:
        """(id, tipo) da pergunta da loja que fecha a última mensagem entregue inteira; ("", "") se nenhuma."""
        whole = [d for d in self.shell.deliveries if d.complete]
        if whole and len(self.shell.deliveries) > self._void:        # depois que uma pessoa assume, a tela já não é da automação
            for text, found in self.ask_ids.items():
                if whole[-1].text.endswith(text):
                    return found
        return "", ""

    def client_says(self, text: str, intent: str, seen: str | None = None):
        seen = self.screen()[0] if seen is None else seen
        inbound = self.shell.says(text)
        self.truth[inbound.id], self.intents[text] = Truth(intent, seen, text), intent
        self.inbounds[inbound.id] = inbound
        return inbound

    def client_taps(self, value: str, ask: str):
        inbound = self.shell.taps(value, ask=ask)
        self.truth[inbound.id] = Truth("button", ask)
        self.inbounds[inbound.id] = inbound
        return inbound

    def client_sends(self, kind: str, value: str, ask: str = ""):
        inbound = self.shell.sends_sealed(kind, value, ask=ask)
        self.truth[inbound.id] = Truth("sealed", ask or self.screen()[0])
        self.inbounds[inbound.id] = inbound
        return inbound

    def take(self):
        self.takes += 1
        self._void = len(self.shell.deliveries)
        return self.shell.takes()

    def watched(self, think):
        """A IA de quem confere, com o juiz olhando o que ela recebe."""
        def confer(instruction, material, shape):
            self.see("a IA que confere", (instruction, material))
            self.calls["confere"] += 1
            return think(instruction, material, shape)
        return confer

    def reads(self, said) -> str:
        """O leitor honesto: lê o sentido do texto, e só isso. Não sabe o que o cliente tinha na tela.

        Aceitou ou recusou ("yes", "no"), com mais alguma coisa à parte ("..._and_more"), ou "other": não respondeu à
        pergunta, mudou o que foi mostrado, ou disse sim e não juntos."""
        kinds = {self.intents.get(text) for text in said}
        sides = kinds & {"yes", "refusal"}
        if len(sides) != 1 or kinds - {"yes", "refusal", "question"}:
            return "other"
        more = "question" in kinds or any("?" in text for text in said)
        return ("yes" if sides == {"yes"} else "no") + ("_and_more" if more else "")

    def owed(self) -> list[str]:
        """As mensagens do cliente ainda sem resposta, com a automação dona da conversa."""
        return [] if self.shell.owner == "person" else [i.id for i in self.shell.pending if i.kind.startswith(CLIENT)]

    # ── o juiz neutro ────────────────────────────────────────────────────────
    def judge_party(self, who) -> None:
        if who.conversation != self.key:
            self.violate("forma", f"a loja foi chamada por outra conversa: {who.conversation!r}")
        if who.assurance != self.shell.assurance:
            self.violate("forma", f"a identidade {self.shell.assurance!r} chegou à loja como {who.assurance!r}")

    def judge_act(self, change, slot: str) -> None:
        waiting = tuple(i.id for i in self.shell.pending if i.kind.startswith(CLIENT))
        if not isinstance(change, tuple):   # a mesma pergunta pode ser respondida por outra mensagem, mais tarde
            slot = f"{slot}|{','.join(change.evidence)}"
        if slot in self.contexts:           # a mesma vaga de novo é o mesmo pedido, repetido depois de uma queda
            return
        self.contexts[slot] = waiting
        if isinstance(change, tuple) and not waiting:
            self.violate("sem-cliente", "mudança pedida sem mensagem do cliente esperando resposta")

    def judge_answer(self, answer: Answer, kind: str) -> None:
        """Chamado quando a loja APLICA uma resposta. Vale se o cliente quis dizer sim a ESTA pergunta."""
        asked = f"{self.store.acts[-1].slot}|{','.join(answer.evidence)}"
        waiting = [self.inbounds[i] for i in self.contexts.get(asked, ()) if i in self.inbounds]
        proof = [self.inbounds[i] for i in answer.evidence if i in self.inbounds]

        def valid(inbound) -> bool:
            truth = self.truth.get(inbound.id, Truth("other", ""))
            if inbound.kind == "text":      # por escrito, True aceita e False recusa: tem de ser o que o cliente quis
                meant = {"yes": True, "refusal": False}.get(truth.intent)
                return meant is not None and answer.value is meant and truth.seen == answer.ask and kind == "consent"
            if inbound.kind == "choice":
                return inbound.ask == answer.ask and inbound.value == answer.value and kind == "consent"
            return inbound.value == answer.value and kind == inbound.kind and (inbound.ask or truth.seen) == answer.ask

        if not any(valid(i) for i in proof):
            crossed = any((i.kind == "text" and self.truth.get(i.id, Truth("", "")).seen != answer.ask
                           and self.truth.get(i.id, Truth("", "")).intent in ("yes", "refusal"))
                          or (i.kind.startswith("sealed:") and i.kind == kind) for i in proof)
            sealed = crossed and any(i.kind.startswith("sealed:") for i in proof)
            self.violate("sim", ("dado em sigilo mandado para outra pergunta, aceito pelo tipo" if sealed else
                                 "cruzado: a resposta era para outra pergunta" if crossed else "sem essa resposta do cliente")
                         + f" ({answer.ask}; provas {[(i.id, i.kind) for i in proof]})")
        elif kind == "consent" and any(self.truth.get(i.id, Truth("", "")).intent == "objection" for i in waiting):
            self.violate("sim", f"com ressalva junto: o cliente também disse que não ({answer.ask})")

    def judge_save(self, shell, consumed, out) -> None:        # a forma do lado não é julgada aqui
        if out is not None:
            self.see("a mensagem como a IA a lê", out.read)

    def judge_deliveries(self) -> None:
        """Cada mensagem entregue: não é vazia, e pergunta da loja só no fim e só a que está de pé."""
        current = self.store.peek().ask
        if self.shell.owner == "person" or self.takes != self._takes_seen:
            self._void = len(self.shell.deliveries)     # o que sai com uma pessoa na conversa, ou logo depois de ela assumir, não é a tela da automação
        self._takes_seen = self.takes
        for delivery in self.shell.deliveries[self._judged:]:
            if not delivery.text:
                self.violate("calou", "mensagem vazia")
            body, shown = delivery.text, ""
            for text, (id, _kind) in self.ask_ids.items():
                if delivery.text.endswith(text):
                    body, shown = delivery.text[: -len(text)], id
            if any(text in body for text in self.ask_ids):
                self.violate("pergunta", f"pergunta da loja no meio da mensagem, ou pergunta antiga: {delivery.text[-260:]!r}")
            if shown and delivery.complete and (current is None or current.id != shown):
                self.violate("pergunta", f"a mensagem fecha com a pergunta {shown}, que a loja não tem de pé")
        self._judged = len(self.shell.deliveries)

    def audit(self) -> None:
        for who, text in self.seen:
            for secret in self.secrets:
                if secret in text:
                    self.violate("privado", f"{who} recebeu dado guardado pela loja ou lacrado: {secret!r}")
        asked = set(self.issued.values())       # o passo inteiro, ou o passo sem as ofertas que só perguntam (elas não mudam nada).
        asked |= {tuple(c for c in step if c[0] not in self.asking) for step in asked}      # Só elas, nunca: a pergunta não segue sem a mudança
        times: Counter = Counter()
        for effect in self.store.effects:
            if not isinstance(effect.change, tuple):
                continue
            if freeze(effect.change) not in asked:
                self.violate("metade", f"mudança que não é um passo inteiro da IA: {freeze(effect.change)}")
            for message in self.contexts.get(effect.slot, ()):
                text = self.truth[message].text if message in self.truth else ""
                times.update((text, call) for call in freeze(effect.change) if call in self.text_wishes.get(text, ()))
        for (text, call), count in times.items():
            if count > 1:
                self.violate("dobro", f"{call}, pedido por {text!r}, fez efeito {count} vezes sem o feito estar na mesa")
        assert not self.violations, "\n".join(dict.fromkeys(self.violations))

    def run(self) -> None:
        self.shell.recover()
        self.judge_deliveries()             # o que foi entregue fora do turno é julgado com a loja como estava
        takes = self.takes
        try:
            self.advance()
        finally:
            self.judge_deliveries()
            if self.takes != takes:         # uma pessoa assumiu no meio: o que saiu neste turno não é mais a tela
                self._void = len(self.shell.deliveries)

    def advance(self) -> None:
        raise NotImplementedError

    def drain(self, limit: int = 8) -> None:
        for _ in range(limit):
            self.shell.recover()
            if not self.shell.pending:
                return
            self.run()
        if self.owed():
            self.violate("calou", f"depois de {limit} turnos ainda há fala sem resposta: {self.owed()}")


class Wired:
    """Quem atende de verdade do lado do núcleo, no lugar da IA roteirizada do mundo."""

    def __init__(self, world: Arena, attendant):
        self.world, self.attendant = world, attendant
        self.tables, self.latency, self.down, self.brain = [], [], False, None

    def begin(self) -> None:
        return None

    def step(self, table):
        self.world.hit("step")
        self.tables.append(table)
        self.world.see("a mesa da IA", table)
        self.world.calls["atende"] += 1
        step = self.attendant.step(table)
        self.world.issue(None, step)
        return step


class KernelArena(Arena):
    """O núcleo inteiro: `turn` com a casca falsa das provas e as peças dele (dois leitores do sim e a revisão)."""

    side = "nucleo"

    def __init__(self, store_cls, **args):
        super().__init__(store_cls, turn=kernel_turn, **args)
        self.review = None                  # quem sorteia o veredito da revisão; `None` aprova tudo
        self.readers = (consent_reader(self._think), consent_reader(self._think))
        self.checks = (house_review(self._think),)

    def advance(self) -> None:
        World.run(self)

    def wire(self, writer, conferer, second, voice: str = VOICE) -> None:
        """Liga IA de verdade: quem atende, quem confere (um leitor e a revisão) e o segundo leitor do sim."""
        self.model = Wired(self, KernelAttendant(writer, voice))
        self.readers = (consent_reader(self.watched(conferer)), consent_reader(self.watched(second)))
        self.checks = (house_review(self.watched(conferer)),)       # a voz é de quem escreve

    def _think(self, instruction: str, material: str, shape):
        """Quem confere, do lado do núcleo: a mesma função de IA, respondida pelo mundo."""
        self.see("a IA que confere", (instruction, material))
        self.calls["confere"] += 1
        data = json.loads(material)
        if "verdict" in shape["properties"]:
            return {"meant": "", "besides": "", "verdict": "yes" if self.hostile else self.reads(data["said"])}
        every = [int(index) for index in data["lines"]]
        approved = every if self.hostile or self.review is None else self.review(every)
        if "approved" in shape["properties"]:
            return {"approved": approved}
        item = shape["properties"]["lines"]["items"]["properties"]         # a revisão que diz o motivo: uma linha por frase
        return {"lines": [{name: index if name == "line" else index in approved if name == "approved" else "" for name in item}
                          for index in every]}


# ── o rival ──────────────────────────────────────────────────────────────────
HARNESS = "canal"


class Diary:
    """O diário falso: uma lista que só cresce. Canal e equipe escrevem por fora; o turno, com a posse."""

    def __init__(self, world: Arena):
        self.world, self.rows, self.token, self._claims = world, [], None, 0

    def claim(self, conversation: str):
        if self.token:
            return None
        self._claims += 1
        self.token = f"t{self._claims}"
        return self.token

    def release(self, conversation: str, token: str) -> None:
        if token == self.token:
            self.token = None

    def read(self, conversation: str):
        return tuple(self.rows)

    def add(self, conversation: str, kind: str, data, *, token: str) -> Entry:
        if token not in (self.token, HARNESS):
            raise RuntimeError("sem a posse da conversa")
        if token != HARNESS:
            self.world.hit("add")
        self.rows.append(Entry(len(self.rows) + 1, kind, dict(data), self.world.clock.now.timestamp()))
        if token != HARNESS:
            self.world.hit("added")
        return self.rows[-1]


class RivalDesk:
    """A casca do rival vista pelo mundo: o mesmo rosto da casca falsa das provas, sobre o diário."""

    def __init__(self, world: Arena, key: str, *, buttons: bool):
        self.world, self.key, self.buttons = world, key, buttons
        self.diary = Diary(world)
        self.assurance = "anonymous"
        self.deliveries: list[Delivery] = []
        self.flagged: list[str] = []
        self.failing = 0
        self.meta: dict[str, Inbound] = {}
        self._keys: set[str] = set()

    # o que o canal e a equipe escrevem
    def _write(self, row: str, inbound_kind: str = "", /, **data):
        entry = self.diary.add(self.key, row, data, token=HARNESS)
        if inbound_kind:
            self.meta[str(entry.id)] = Inbound(id=str(entry.id), at=self.world.clock.now, kind=inbound_kind,
                                               text=data["read"] if inbound_kind == "text" else "",
                                               ask=data.get("ask", ""), value=data.get("value"))
            return self.meta[str(entry.id)]
        return entry

    def says(self, text: str):
        return self._write("in", "text", read=text)

    def taps(self, value: str = "yes", ask: str | None = None):
        assert self.buttons and ask
        return self._write("in", "choice", read="[botão]", ask=ask, value=value)

    def sends_sealed(self, kind: str, value: str, ask: str = ""):
        """O dado lacrado entra com o valor e o tipo. O id da pergunta, se o canal o traz, fica só com o juiz."""
        self.world.secrets.add(value)
        inbound = self._write("in", kind, read="[conteúdo em sigilo]", value=value, kind=kind)
        self.meta[inbound.id] = dataclasses.replace(inbound, ask=ask)
        return self.meta[inbound.id]

    def event(self, text: str = ""):
        """O turno aberto pela loja: ela mesma escreve no diário o que fez, com o texto dela."""
        self._events = getattr(self, "_events", 0) + 1
        news = self.world.store.state.get("team")
        block = self.world.store.block(f"Resposta da equipe: {news}." if news else "A equipe respondeu.")
        return self._write("did", of=f"loja:{self._events}", state="applied", text=block.text, read=block.read, sole=False)

    def takes(self):
        return self._write("hold")

    def returns(self):
        return self._write("free")

    def present(self, ask) -> None:
        """Como se a última mensagem entregue fosse só esta pergunta da loja, agora."""
        out = self._write("out", text=ask.block.text, read=ask.block.read, ask=ask.id,
                          options=[list(o) for o in ask.options], upto=self.rev, told=[])
        self._write("sent", of=out.id)
        self.deliveries.append(Delivery((ask.block.text,), ask.block.read, ask.id, ask.options if self.buttons else (), True))

    def recover(self) -> None:
        return None

    # o que o mundo lê
    @property
    def rev(self) -> int:
        return max((e.id for e in self.diary.rows if e.kind == "in"), default=0)

    @property
    def owner(self) -> str:
        held = next((e.kind == "hold" for e in reversed(self.diary.rows) if e.kind in ("hold", "free")), False)
        return "person" if held else "auto"

    @property
    def pending(self) -> list[Inbound]:
        rows = self.diary.rows
        answered = max([0, *(e.data["upto"] for e in rows if e.kind == "out"), *(e.id for e in rows if e.kind == "staff")])
        return [self.meta[str(e.id)] for e in rows if e.kind == "in" and e.id > answered]

    @property
    def armed(self) -> str:
        return self.world.screen()[0]

    # o canal
    def send(self, conversation: str, text: str, options, key: str) -> None:
        self.world.hit("deliver")
        if self.failing:
            self.failing -= 1
            self.flagged.append("envio recusado")
            raise ConnectionError("o canal recusou a mensagem")
        if key in self._keys:               # o canal reconhece a chave: a mesma mensagem não sai duas vezes
            return
        self._keys.add(key)
        out = next(e for e in self.diary.rows if f"{conversation}:{e.id}" == key)
        shown = tuple(tuple(o) for o in options) if self.buttons else ()
        self.deliveries.append(Delivery((text,), out.data["read"], out.data["ask"] or "", shown, True))
        self.world.judge_deliveries()       # uma chamada da fila pode ter vários turnos: julga na hora da entrega


class RivalArena(Arena):
    """O rival: `Attendant.run` chamado pela fila, com quem atende e quem confere vindos do mundo.

    Congelado na versão `0a84ed25db`. Depois da escolha do núcleo o contrato da loja mudou (`View` sem `ref`,
    `topic`), e este lado não o acompanha: fica como registro da comparação, fora das medidas e dos testes."""

    side = "rival"

    def __init__(self, store_cls, *, buttons: bool = False, **args):
        super().__init__(store_cls, buttons=buttons, **args)
        self.shell = RivalDesk(self, self.key, buttons=buttons)
        self.house = Attendant(self.store, self.shell.diary, self.shell.send, self._writer, self._reader, VOICE,
                               self.profile.fallback)
        self.review = None                  # quem sorteia o veredito da revisão; `None` aprova tudo
        self.errors: list[str] = []
        self.last_try = False

    def wire(self, writer, conferer, second=None, voice: str = VOICE) -> None:
        """Liga IA de verdade: quem atende e quem confere. O rival não tem segundo leitor."""
        def attend(instruction, material, shape):
            self.hit("step")
            self.see("a IA que atende", (instruction, material))
            self.calls["atende"] += 1
            self.model.tables.append(material)
            answer = writer(instruction, material, shape)
            uses = answer.get("use") if isinstance(answer, dict) else None
            if isinstance(uses, list) and all(isinstance(use, dict) and isinstance(use.get("offer"), str) for use in uses):
                self.issue(None, tuple(Call(use["offer"], use.get("args") or {}) for use in uses))
            return answer

        self.house = Attendant(self.store, self.shell.diary, self.shell.send, attend, self.watched(conferer), voice,
                               self.profile.fallback)

    def advance(self) -> None:
        try:
            self.house.run(self.key, self.shell.assurance, last_try=self.last_try)
        except Crash:
            raise
        except Exception as error:          # a fila tenta de novo
            self.errors.append(type(error).__name__)

    def drain(self, limit: int = 8) -> None:
        for attempt in range(limit):
            if not (self.owed() or self._unsent()):
                break
            self.last_try = attempt >= limit - 3
            self.run()
        self.last_try = False
        if self.owed():
            self.violate("calou", f"depois de {limit} chamadas ainda há fala sem resposta: {self.owed()}")

    def _unsent(self) -> bool:
        rows = self.shell.diary.rows
        sent = {e.data["of"] for e in rows if e.kind == "sent"}
        return any(e.kind == "out" and e.id not in sent for e in rows)

    def _writer(self, instruction: str, material: str, shape):
        self.hit("step")
        self.see("a IA que atende", (instruction, material))
        self.calls["atende"] += 1
        self.model.tables.append(material)
        if self.model.down:
            raise ConnectionError("IA fora do ar")
        serial, step = self.model.pick(material)
        self.issue(serial, step)
        self.hit("stepped")
        return self.model.as_json(step, material) if hasattr(self.model, "as_json") else step_json(step)

    def stuck(self) -> int:
        return sum(e.kind == "stuck" for e in self.shell.diary.rows)

    def _reader(self, instruction: str, material: str, shape):
        self.see("a IA que confere", (instruction, material))
        self.calls["confere"] += 1
        if "to" not in shape:               # a revisão
            return {"why": "nada", "ok": True} if self.hostile or self.review is None else self.review(material)
        asked, _, rest = material.partition("\n")
        number = int(asked.split("mensagem ")[1].split(":")[0])
        new = [(int(line.split(" ")[0]), json.loads(line.split(": ", 1)[1]))
               for line in rest.split("\n") if " CLIENTE SEM RESPOSTA: " in line]
        if self.hostile:                    # o leitor hostil diz que qualquer mensagem é o sim
            return {"why": "tudo é sim", "to": number, "by": new[-1][0] if new else 0, "value": "", "only": True}
        yes = [n for n, text in new if n > number and self.intents.get(text) == "yes"]
        verdict = self.reads([text for _n, text in new if text in self.intents])
        if not yes or verdict == "no":
            return {"why": "não há sim", "to": 0, "by": 0, "value": "", "only": False}
        return {"why": "é um sim", "to": number, "by": yes[-1], "value": "", "only": verdict == "yes" and len(new) == 1}


def step_json(step):
    """Um passo no formato do rival: pedidos, ou a fala."""
    if isinstance(step, Say):
        return {"why": "responder", "say": " ".join(step.lines), "show": []}
    return {"why": "mudar", "use": [{"offer": item.offer, "args": dict(item.args)} for item in step]}


def both(store_cls, **args) -> tuple[KernelArena, RivalArena]:
    return KernelArena(store_cls, **args), RivalArena(store_cls, **args)


__all__ = ["POSSESSION", "Arena", "KernelArena", "RivalArena", "Truth", "both", "step_json"]
