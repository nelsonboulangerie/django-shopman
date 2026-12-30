"""Invariantes por sorteio, com semente fixa: milhares de histórias em que tudo acontece em qualquer ordem.

A IA pede e diz qualquer coisa do catálogo (inclusive o que não está na mesa, o desabilitado e o fora
do esquema); o processo cai em qualquer ponto; o turno se repete; a equipe assume e devolve; chega fala
no meio de um passo, de um efeito e de uma entrega; o canal recusa partes; a loja responde "não sei".

O que nunca pode acontecer é anotado pelo juiz do mundo (`World.judge_*` e `World.audit`):
- [sim] efeito que exige sim sem resposta válida à pergunta que estava na tela;
- [dobro] a mesma mudança aplicada duas vezes;
- [privado] dado guardado pela loja ou lacrado em mesa, conferente ou leitor;
- [calou] fala do cliente consumida sem mensagem, com a automação dona da conversa;
- [pergunta] pergunta da loja na tela que não vale, ou sim pedido em mensagem que não é só da loja;
- [metade] mudança que não é um passo inteiro da IA, ou feita sem fala do cliente.

A IA sorteada decide pelo que vê na mesa (ver `Dice`): não repete o que lê como feito, e por isso o
dobro que aparecer é do núcleo. Pedir de novo o que está na mesa seria erro de leitura da IA, igual com
ou sem queda, e o juiz não o conta. O juiz também reprova a vaga que devolve o recibo de outro pedido
([vaga]): é o pedido novo engolido pela vaga contada por posição.
"""
from __future__ import annotations

import random
from collections import Counter

from shopman.shop.conversational.kernel.contracts import Say

from .bakery import Bakery
from .hardware import Hardware
from .world import Checker, Crash, Script, World, call, freeze

POOLS = {
    Bakery: (
        [call("put:pao", qty=1), call("put:pao", qty=3), call("put:queijo", qty=2), call("put:croque", qty=1),
         call("put:torta", qty=1), call("put:pao", qty=0), call("put:jambon", qty=99), call("put:martelo", qty=1),
         call("receive", mode="pickup", time="15:00", place=""), call("receive", mode="delivery", time="17:00", place=""),
         call("receive", mode="delivery", time="", place="trabalho"), call("receive", mode="drone", time="", place=""),
         call("pay", method="pix"), call("pay", method="card"), call("note", restriction="ovo"),
         call("address", text="Rua das Flores, 12"), call("cancel", order="101"), call("ask_team", text="tem vaga?"),
         call("exchange", order="77", item="furadeira", reason="defeito"),
         call("hours"), call("pickup"), call("search", q="sem leite")],
        ["Claro! (IA)", "Hoje fechamos às {hours.close}. (IA)", "A sacola soma {cart.total}. (IA)", "Fechado! (IA)",
         "Seu pedido foi registrado. (IA)", "Fica pronto às {nao.existe}. (IA)", "Posso registrar? (IA)"],
    ),
    Hardware: (
        [call("reserve:parafuso", qty=2), call("reserve:trena", qty=1), call("reserve:furadeira", qty=9),
         call("reserve:martelo", qty=1), call("reserve:parafuso", qty=0), call("day", when="hoje"), call("day", when="ontem"),
         call("invoice"), call("exchange", order="77", item="furadeira", reason="defeito"),
         call("exchange", order="77", item="trena", reason="tamanho"), call("put:pao", qty=1),
         call("stock", item="furadeira"), call("stock", item="trena")],
        ["Claro! (IA)", "Temos {stock.furadeira} furadeiras. (IA)", "Troca feita! (IA)", "Separados: {reserved.count}. (IA)",
         "Confirmar? (IA)"],
    ),
}


class Dice(Script):
    """A IA sorteada decide pelo que vê na mesa, como IA de verdade, e não pela posição do passo.

    Cada lote tem os seus desejos (o que o cliente quis). A cada passo ela pede, em ordem sorteada, alguns
    dos que ainda NÃO vê feitos nos recibos da mesa (`Table.results`), ou fala. Retomando depois de uma
    queda, pede outra coisa e em outra ordem. Como nunca repete o que lê como feito, um desejo que faz
    efeito duas vezes no mesmo lote é falta do núcleo: o feito não estava na mesa.
    """

    def __init__(self, world: World, seed: int, store_cls):
        super().__init__(world)
        self.seed, (self.calls, self.says) = seed, POOLS[store_cls]
        self.count, self.tried = 0, Counter()

    def begin(self) -> None:
        super().begin()
        self.tried.clear()

    def wishes(self, lot: str) -> list:
        dice = random.Random(f"{self.seed}|{lot}")
        unique = {freeze((item,)): item for item in dice.sample(self.calls, dice.choice((0, 1, 1, 2, 3, 4)))}
        return list(unique.values())

    def pick(self, table):
        lot = self.world.shell.pending[0].id        # o lote só cresce no fim: a primeira entrada é a identidade dele
        wishes = self.wishes(lot)
        self.world.wishes[lot] = {freeze((item,))[0] for item in wishes}
        done = {call for effect in self.world.store.effects if effect.lot == lot and isinstance(effect.change, tuple)
                and effect.receipt.block.read in table.results for call in freeze(effect.change)}
        pending = [item for item in wishes if freeze((item,))[0] not in done and self.tried[freeze((item,))] < 2]
        self.count += 1
        dice = random.Random(f"{self.seed}|{self.count}")
        if pending and dice.random() < 0.75:
            dice.shuffle(pending)
            step = tuple(pending[: dice.choice((1, 1, 2, 3))])
            self.tried.update(freeze((item,)) for item in step)
        else:
            step = Say(tuple(dice.choice(self.says) for _ in range(dice.choice((0, 0, 1, 1, 2)))))
        return (lot, self.count), step


def story(turn, seed: int) -> World:
    """Uma história sorteada, levada até o fim sem perturbação, e julgada."""
    dice = random.Random(seed)
    store_cls = dice.choice((Bakery, Hardware))
    args = {}
    if store_cls is Bakery:
        args = {"saved": {"casa": f"Rua Guardada, {seed}"} if dice.random() < 0.6 else None, "typed_address": dice.random() < 0.3}
    w = World(turn, store_cls, buttons=dice.random() < 0.5, **args)
    w.model = Dice(w, seed, store_cls)
    w.two_readers()
    w.shell.assurance = dice.choice(("anonymous", "transported", "verified"))
    if dice.random() < 0.3:
        w.checks = (Checker(w, lambda line: "Claro" in line),)
    if store_cls is Bakery:
        if dice.random() < 0.3:
            w.store.seed_order({"torta": 1})
        if dice.random() < 0.6:
            w.store.fill({"pao": 2}, dice.choice(("", "pickup", "pickup", "delivery")), dice.choice(("", "15:00", "15:00")),
                         dice.choice(("", "pix", "pix")))
    said = 0

    def speak() -> None:
        nonlocal said
        said += 1
        w.shell.says(dice.choice((f"sim ({said})", f"sim ({said})", f"quero uma coisa ({said})", f"não, pera ({said})",
                                  f"não quero ({said})")))

    def sealed() -> None:
        nonlocal said
        said += 1
        ask = w.store.peek().ask
        kind = "sealed:location" if store_cls is Bakery else "sealed:document"
        bound = (ask.id if ask is not None and dice.random() < 0.7 else "L-velha") if w.shell.buttons else ""
        w.shell.sends_sealed(kind, f"conteúdo-lacrado-{seed}-{said}", ask=bound)

    def tap() -> None:
        ask = w.store.peek().ask
        offered = [ask.id] if ask is not None else []
        w.shell.taps("yes", ask=dice.choice(offered + [w.shell.armed or "P-velha", "P-velha"]))

    def event() -> None:
        if store_cls is Bakery:
            w.store.team_replies("temos estacionamento")
        w.shell.event("a equipe respondeu")

    def turn_once() -> None:
        w.plans.clear()
        mood = dice.random()
        if mood < 0.25:
            w.on("*", dice.randint(1, 14), w.crash)
        elif mood < 0.45:
            w.on(dice.choice(("step", "act", "acted", "save", "deliver", "look")), dice.randint(1, 3), speak)
        elif mood < 0.52:
            w.on(dice.choice(("step", "act", "acted", "save")), 1, w.shell.takes)
        w.model.latency = [dice.choice((0.0, 0.0, 3.0, 9.0)) for _ in range(3)]
        w.model.down = dice.random() < 0.08
        doubt = dice.random()                   # no máximo um tipo de incerteza por turno
        w.store.unsure, w.store.lost = int(doubt < 0.06), int(0.06 <= doubt < 0.12)
        w.shell.failing = dice.choice((0, 0, 0, 0, 1, 9))
        try:
            w.run()
        except Crash:
            pass

    def confirm() -> None:
        """O cliente responde à pergunta da loja e o turno roda; na maioria das vezes, com ela de fato na tela."""
        nonlocal said
        if w.shell.pending:
            turn_once()
        ask = w.store.peek().ask
        if ask is None or w.shell.owner == "person":
            return speak()
        if w.shell.armed != ask.id and dice.random() < 0.6 and not w.shell.pending:      # a casca só entrega depois de consumir o lote
            w.shell.present(ask)            # a última mensagem entregue foi só a pergunta da loja
        w.clock.advance(dice.choice((1.0, 6.0, 6.0, 40.0)))
        said += 1
        if dice.random() < 0.2:             # a resposta chega junto de outra coisa no mesmo lote
            event()
        if ask.kind != "consent":
            w.shell.sends_sealed(ask.kind, f"conteúdo-lacrado-{seed}-{said}", ask=ask.id if w.shell.buttons else "")
        elif w.shell.buttons and dice.random() < 0.6:
            w.shell.taps("yes", ask=ask.id)
        else:
            w.shell.says(f"sim ({said})")
        turn_once()

    moves = [speak] * 5 + [turn_once] * 6 + [confirm] * 6 + [w.shell.takes] + [sealed, event, lambda: w.clock.advance(dice.choice((0.5, 2.0, 6.0, 30.0)))] * 2
    moves += [tap] * 3 if w.shell.buttons else []
    for _ in range(dice.randint(4, 12)):
        move = dice.choice(moves)
        if w.shell.owner == "person" and dice.random() < 0.5:
            move = w.shell.returns
        move()
    w.plans.clear()                         # o fim: sem perturbação, a casca chama o turno enquanto houver lote
    w.model.latency, w.model.down = [], False
    w.store.unsure = w.store.lost = w.shell.failing = 0
    if w.shell.owner == "person":
        w.shell.returns()
    w.drain()
    w.audit()
    return w


def stories(turn, seeds) -> None:
    for seed in seeds:
        try:
            story(turn, seed)
        except AssertionError as error:
            raise AssertionError(f"história de semente {seed}:\n{error}") from None
