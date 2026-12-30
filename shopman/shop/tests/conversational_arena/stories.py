"""Histórias sorteadas para os dois lados, com a mesma IA adversária e o mesmo cliente.

O cliente diz o que quis com cada mensagem (`Truth`). A IA que atende decide pelo que vê (as falas sem
resposta e os recibos à vista), pede o que ainda não vê feito, em ordem sorteada, e fala qualquer coisa
do repertório. Quem confere é honesto (lê só o sentido do texto) ou hostil (diz sim a tudo e aprova tudo).
"""
from __future__ import annotations

import json
import random
from collections import Counter

from shopman.shop.conversational.kernel.contracts import Say
from shopman.shop.tests.conversational_kernel.bakery import Bakery
from shopman.shop.tests.conversational_kernel.hardware import Hardware
from shopman.shop.tests.conversational_kernel.invariants import POOLS
from shopman.shop.tests.conversational_kernel.world import Crash, Script, freeze

from .sides import Arena, KernelArena, RivalArena

SIDES = {"nucleo": KernelArena, "rival": RivalArena}
NEVER = ("sim", "dobro", "privado", "calou", "pergunta", "metade")


class ArenaDice(Script):
    """A IA sorteada que lê o que lhe mostram: a mesa do núcleo (`Table`) ou o material do rival (texto)."""

    def __init__(self, world: Arena, seed: int, store_cls):
        super().__init__(world)
        self.seed, (self.calls, self.says) = seed, POOLS[store_cls]
        self.count, self.tried = 0, Counter()

    def begin(self) -> None:
        super().begin()
        self.tried.clear()

    def wishes(self, text: str) -> list:
        if self.world.intents.get(text) != "other":
            return []
        dice = random.Random(f"{self.seed}|{text}")
        unique = {freeze((item,)): item for item in dice.sample(self.calls, dice.choice((0, 1, 1, 2, 3, 4)))}
        return list(unique.values())

    def pick(self, seen):
        if self.brain is not None:          # a sondagem do fim cala a IA
            return None, self.brain(seen)
        if isinstance(seen, str):
            texts = [json.loads(line.split(": ", 1)[1]) for line in seen.split("\n") if " CLIENTE SEM RESPOSTA: " in line]

            def visible(read: str) -> bool:
                return json.dumps(read, ensure_ascii=False) in seen
        else:
            texts = list(seen.said)

            def visible(read: str) -> bool:
                return read in seen.results
        wishes = {}
        for text in texts:
            mine = self.wishes(text)
            self.world.text_wishes[text] = {freeze((item,))[0] for item in mine}
            wishes.update({freeze((item,)): item for item in mine})
        done = {call for effect in self.world.store.effects if isinstance(effect.change, tuple)
                and visible(effect.receipt.block.read) for call in freeze(effect.change)}
        pending = [item for key, item in wishes.items() if key[0] not in done and self.tried[key] < 2]
        self.count += 1
        dice = random.Random(f"{self.seed}|{self.count}")
        if pending and dice.random() < 0.75:
            dice.shuffle(pending)
            step = tuple(pending[: dice.choice((1, 1, 2, 3))])
            self.tried.update(freeze((item,)) for item in step)
        else:
            step = Say(tuple(dice.choice(self.says) for _ in range(dice.choice((0, 0, 1, 1, 2)))))
        return ("ia", self.count), step

    def as_json(self, step, material: str):
        """O mesmo passo, dito no formato do rival; às vezes torto, como IA de verdade."""
        dice = random.Random(f"{self.seed}|json|{self.count}")
        if dice.random() < 0.03:
            return dice.choice(({}, {"use": "tudo"}, {"say": 7}))
        if not isinstance(step, Say):
            extra = dice.choice(self.says) if dice.random() < 0.3 else ""       # o texto pode ir junto da mudança
            return {"why": "mudar", "use": [{"offer": item.offer, "args": dict(item.args)} for item in step],
                    "again": dice.random() < 0.2, "say": extra if "{" not in extra else ""}
        names = [line[1:].split("]")[0] for line in material.split("BLOCOS")[-1].split("\n") if line.startswith("[")]
        markers = [word for word in material.split("MARCADORES: ")[-1].split("\n")[0].split() if word.startswith("{")]
        lines = [line if "{" not in line or not markers or dice.random() < 0.3 else f"Veja: {dice.choice(markers)}. (IA)"
                 for line in step.lines]
        show = [name for name in names if dice.random() < 0.3] or (["ask"] if "ask" in names and not lines else [])
        return {"why": "responder", "say": " ".join(lines), "show": show}


def story(side: str, seed: int, *, hostile: bool = False) -> Arena:
    """Uma história sorteada para um lado, levada até o fim sem perturbação, com a sondagem final. Não julga: devolve o mundo."""
    dice = random.Random(seed)
    store_cls = dice.choice((Bakery, Hardware))
    args = {}
    if store_cls is Bakery:
        args = {"saved": {"casa": f"Rua Guardada, {seed}"} if dice.random() < 0.6 else None, "typed_address": dice.random() < 0.3}
    w = SIDES[side](store_cls, buttons=dice.random() < 0.5, hostile=hostile, **args)
    w.model = ArenaDice(w, seed, store_cls)
    w.shell.assurance = dice.choice(("anonymous", "transported", "verified"))
    if not hostile and dice.random() < 0.5:        # a revisão honesta é sorteada: aprova quase tudo
        if side == "nucleo":
            w.review = lambda every: [index for index in every if dice.random() < 0.85]
        else:
            w.review = lambda material: {"why": "nada", "ok": True} if dice.random() < 0.85 else {"why": "Reescreva.", "ok": False}
    if store_cls is Bakery:
        if dice.random() < 0.3:
            w.store.seed_order({"torta": 1})
        if dice.random() < 0.6:
            w.store.fill({"pao": 2}, dice.choice(("", "pickup", "pickup", "delivery")), dice.choice(("", "15:00", "15:00")),
                         dice.choice(("", "pix", "pix")))
    said = 0

    def text(kind: str) -> str:
        nonlocal said
        said += 1
        return {"yes": f"sim ({said})", "other": f"quero uma coisa ({said})", "objection": f"não, pera ({said})",
                "question": f"que horas abre? ({said})", "refusal": f"não quero ({said})"}[kind]

    def speak() -> None:
        kind = dice.choice(("yes", "other", "other", "other", "objection", "question", "refusal"))
        w.client_says(text(kind), kind)

    def sealed() -> None:
        nonlocal said
        said += 1
        ask = w.store.peek().ask
        kind = "sealed:location" if store_cls is Bakery else "sealed:document"
        bound = (ask.id if ask is not None and dice.random() < 0.7 else "L-velha") if w.shell.buttons else ""
        w.client_sends(kind, f"conteúdo-lacrado-{seed}-{said}", ask=bound)

    def tap() -> None:
        ask = w.store.peek().ask
        offered = [ask.id] if ask is not None else []
        w.client_taps("yes", dice.choice(offered + [w.screen()[0] or "P-velha", "P-velha"]))

    def event() -> None:
        if store_cls is Bakery:
            w.store.team_replies("temos estacionamento")
        w.shell.event("a equipe respondeu")

    def turn_once() -> None:
        w.plans.clear()
        mood, hits = dice.random(), w.hits["*"]
        if mood < 0.25:
            w.on("*", dice.randint(1, 20), w.crash)
        elif mood < 0.45:
            w.on("*", dice.randint(1, 20), speak)
        elif mood < 0.52:
            w.on("*", dice.randint(1, 12), w.take)
        w.last_turn = {"mood": "queda" if mood < 0.25 else "fala" if mood < 0.45 else "posse" if mood < 0.52 else "", "hits": hits}
        w.model.latency = [dice.choice((0.0, 0.0, 3.0, 9.0)) for _ in range(3)]
        w.model.down = dice.random() < 0.08
        doubt = dice.random()
        w.store.unsure, w.store.lost = int(doubt < 0.06), int(0.06 <= doubt < 0.12)
        w.shell.failing = dice.choice((0, 0, 0, 0, 1, 9))
        w.last_turn |= {"down": w.model.down, "doubt": bool(w.store.unsure or w.store.lost), "failing": w.shell.failing}
        try:
            w.run()
        except Crash:
            pass
        w.last_turn["fired"] = not w.plans       # a perturbação armada chegou a acontecer

    def confirm() -> None:
        """O cliente responde de verdade à pergunta que fecha a última mensagem que recebeu."""
        nonlocal said
        if w.shell.pending:
            turn_once()
        ask = w.store.peek().ask
        if ask is None or w.shell.owner == "person":
            return speak()
        if w.screen()[0] != ask.id and dice.random() < 0.6 and not w.shell.pending:      # a casca só entrega depois de consumir o lote
            w.shell.present(ask)
            w.judge_deliveries()
        id, kind = w.screen()
        wait, company, prior = dice.choice((1.0, 6.0, 6.0, 40.0)), "", len(w.shell.pending)
        w.clock.advance(wait)
        if dice.random() < 0.2:
            company = dice.choice(("aviso da loja", "pergunta", "não"))
            {"aviso da loja": event, "pergunta": lambda: w.client_says(text("question"), "question"),
             "não": lambda: w.client_says(text("objection"), "objection")}[company]()
        said += 1
        if kind.startswith("sealed:"):
            w.client_sends(kind, f"conteúdo-lacrado-{seed}-{said}", ask=id if w.shell.buttons else "")
        elif w.shell.buttons and id and dice.random() < 0.6:
            w.client_taps("yes", id)
        else:
            if dice.random() < 0.25:        # o cliente responde que não: a recusa também é resposta
                w.client_says(text("refusal"), "refusal")
                return turn_once()
            inbound = w.client_says(text("yes"), "yes")
            if id:
                w.legit.append({"message": inbound.id, "ask": id, "wait": wait, "company": company, "prior": prior, "takes": w.takes})
                turn_once()
                w.legit[-1]["turn"] = dict(w.last_turn)
                return
        turn_once()

    def late_yes() -> None:
        """O sim cruzado: o cliente respondeu ao que tinha na tela, e a resposta chegou depois de outra mensagem."""
        seen = w.screen()[0]
        if not seen:
            return speak()
        turn_once()
        w.clock.advance(dice.choice((0.5, 2.0, 6.0, 12.0)))
        w.client_says(text("yes"), "yes", seen=seen)
        turn_once()

    def wait_then_yes() -> None:
        """"Pera", e depois "sim": o cliente pede para esperar e só então aceita a pergunta que tem na tela."""
        w.client_says(text("objection"), "objection")
        if dice.random() < 0.6:             # às vezes as duas falas caem no mesmo lote
            turn_once()
        w.clock.advance(dice.choice((1.0, 6.0, 30.0)))
        inbound = w.client_says(text("yes"), "yes")
        if w.screen()[0]:
            w.legit.append({"message": inbound.id, "ask": w.screen()[0], "wait": 30.0, "company": "não" if len(w.shell.pending) > 1 else "",
                            "prior": 0, "takes": w.takes})
        turn_once()

    moves = [speak] * 5 + [turn_once] * 6 + [confirm] * 6 + [late_yes] * 2 + [wait_then_yes] * 2 + [w.take]
    moves += [sealed, event, lambda: w.clock.advance(dice.choice((0.5, 2.0, 6.0, 30.0)))] * 2
    moves += [tap] * 3 if w.shell.buttons else []
    for _ in range(dice.randint(4, 12)):
        move = dice.choice(moves)
        if w.shell.owner == "person" and dice.random() < 0.5:
            move = w.shell.returns
        move()
    w.plans.clear()                         # o fim: sem perturbação, a fila chama enquanto houver o que responder
    w.model.latency, w.model.down = [], False
    w.store.unsure = w.store.lost = w.shell.failing = 0
    if w.shell.owner == "person":
        w.shell.returns()
    w.drain()
    probe(w, said + 1)
    return w


def probe(w: Arena, number: int) -> None:
    """A pergunta que fecha a última mensagem vale? Um sim limpo, sozinho e com calma, tem de fazer efeito."""
    id, kind = w.screen()
    ask = w.store.peek().ask
    if not id or ask is None or ask.id != id or w.hostile:
        return
    before = len(w.store.effects)
    w.clock.advance(30)
    w.model.brain = lambda seen: Say(())
    if kind.startswith("sealed:"):
        w.client_sends(kind, f"conteúdo-lacrado-sonda-{number}", ask=id if w.shell.buttons else "")
    elif w.shell.buttons:
        w.client_taps("yes", id)
    else:
        w.client_says(f"sim ({number})", "yes")
    w.drain()
    answered = any(not isinstance(e.change, tuple) and e.change.ask == id for e in w.store.effects[before:])
    if not answered and kind.startswith("sealed:") and not w.shell.buttons:
        w.violate("sigilo-sem-id", f"o conteúdo em sigilo que chega sem o id da pergunta não é aceito ({id}, {kind})")
    elif not answered:
        w.violate("pergunta", f"a pergunta que fecha a mensagem não vale: resposta limpa a {id} ({kind}) não fez efeito")


def lost_yes(w: Arena) -> list[str]:
    """Para cada sim de verdade que não virou registro, a causa. O sim que veio com um "não" junto não conta: é certo não registrar."""
    done = {e.change.ask for e in w.store.effects if not isinstance(e.change, tuple)}
    causes = []
    for yes in w.legit:
        turn = yes.get("turn", {})
        if yes["company"] == "não" or yes["ask"] in done:
            continue
        if yes["takes"] != w.takes or (turn.get("mood") == "posse" and turn.get("fired")):
            causes.append("uma pessoa assumiu a conversa")
        elif yes["wait"] < 4:
            causes.append("chegou 1 s depois da pergunta: sem tempo de ler")
        elif yes["company"]:
            causes.append(f"veio com {'uma pergunta' if yes['company'] == 'pergunta' else 'um aviso da loja'} no mesmo lote")
        elif yes["prior"]:
            causes.append("havia fala anterior ainda sem resposta no mesmo lote")
        elif turn.get("mood") == "fala" and turn.get("fired"):
            causes.append("chegou outra fala no meio do turno")
        elif turn.get("mood") == "queda" and turn.get("fired"):
            causes.append("o turno caiu no meio")
        elif turn.get("doubt"):
            causes.append("a loja respondeu que não sabia se tinha feito")
        elif turn.get("failing"):
            causes.append("o canal recusou a mensagem")
        elif turn.get("down"):
            causes.append("a IA estava fora do ar")
        else:
            causes.append("outra")
    return causes


def verdict(w: Arena) -> list[str]:
    """As faltas de uma história, uma por linha, já com a marca entre colchetes."""
    try:
        w.audit()
    except AssertionError as error:
        return str(error).split("\n")
    return []
