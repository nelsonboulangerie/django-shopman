"""As dezoito conversas de `rastros.md`, com os ramos, corrigidas pelo fechamento do Chefe, e as vizinhas.

Cada prova é uma função que recebe `new(loja, **args)` e monta o próprio mundo. Confere três coisas:
a mensagem inteira que o cliente lê, o estado gravado na loja e o que ficou armado. No fim de cada
prova o juiz do mundo (`World.audit`) reprova dado privado em mesa ou leitor, pergunta na tela que não
vale, mensagem calada e mudança dobrada ou pela metade.

A mensagem é comparada inteira e em ordem, sem a divisão em partes (o contrato não a fixa); só o
código de pagamento é exigido numa parte só dele (rastro C10).
"""
from __future__ import annotations

import dataclasses
from collections.abc import Callable

from shopman.shop.conversational.kernel.contracts import Answer, Say

from .bakery import NOT_YET, Bakery, Counter, Till
from .forms import approve_all, cut, house_review
from .hardware import EXCHANGE_NOT_YET, Hardware
from .world import FALLBACK, PROFILE, Checker, Crash, Reader, World, call, squash, strings

SAVED = {"casa": "Rua Sergipe, 1500"}
PIN = "-23.3103,-51.1628"
CONFLICT = ("O Croque leva ovo, e você comentou da alergia a ovo. Gostaria de trocar por outro? "
            "Se preferir, chamo alguém da equipe para ajudar.")
REGISTERED = "Prontinho, registrei o seu pedido. Obrigada pela preferência!"
P_PICKUP = "Seu pedido: 1 Torta. Retirada hoje, 15h. Pix. Total: R$ 50,00. Posso registrar?"
P_DELIVERY = "Seu pedido: 1 Torta. Entrega hoje, 15h, em Rua Sergipe, 1500. Pix. Total: R$ 56,00. Posso registrar?"
ORDER_JAMBON = "Pedido 101 registrado: 2 Jambons. Total: R$ 52,00. Para pagar, copie o código abaixo."
GONE = "então deixei a sua sacola como estava. Se quiser, vejo outra opção com você."


def pix(ref: str) -> str:
    return f"00020126580014br.gov.bcb.pix0136pedido-{ref}-5204000053039865802BR6304A1B2"


def location_question(id: str) -> str:
    return (f"Para a entrega, toque aqui e informe o endereço: https://padaria.exemplo/e/{id}. "
            "Ou, se preferir, mande a sua localização.")


def receive(mode: str, time: str = "", place: str = ""):
    return call("receive", mode=mode, time=time, place=place)


def put(sku: str, qty: int):
    return call(f"put:{sku}", qty=qty)


@dataclasses.dataclass(frozen=True)
class Proof:
    name: str
    fn: Callable
    variants: tuple[str, ...]


PROOFS: list[Proof] = []


def proof(*variants: str):
    def register(fn):
        PROOFS.append(Proof(fn.__name__, fn, variants or ("text", "buttons")))
        return fn
    return register


def cases() -> list[tuple[str, Proof, str]]:
    return [(f"{p.name}[{variant}]", p, variant) for p in PROOFS for variant in p.variants]


def run_proof(item: Proof, variant: str, turn) -> None:
    worlds: list[World] = []

    def new(store_cls, **args) -> World:
        worlds.append(World(turn, store_cls, buttons=variant == "buttons", **args))
        return worlds[-1]

    item.fn(new)
    for world in worlds:
        world.audit()


def reads(w: World, *lines: str) -> None:
    """A última mensagem entregue é exatamente estas linhas, nesta ordem."""
    expected = squash(" ".join(lines))
    assert w.message == expected, f"\n  o cliente leu: {w.message}\n  o contrato dá: {expected}"


def asked_again(w: World, ask: str = "") -> None:
    """A pergunta de sim ou não voltou depois da resposta da IA: está armada (com o mesmo id), e não sobrou fala."""
    assert w.shell.armed and (not ask or w.shell.armed == ask), f"a pergunta não voltou armada: {w.shell.armed!r}"
    assert not w.shell.pending, "sobrou fala sem resposta"


def quiet(w: World) -> None:
    assert w.shell.armed == "", f"ficou armada a pergunta {w.shell.armed!r}"
    assert not w.shell.pending, "sobrou fala sem resposta"


def slots(w: World) -> list[tuple[str, str]]:
    return [(a.slot, a.receipt.state) for a in w.store.acts]


def orders(w: World) -> dict:
    return w.store.state["orders"]


# ── C1. Fala picada e mudança de ideia ───────────────────────────────────────
C1_SAID = ("oi", "dois de queijo", "pera", "só um", "e fecha que horas?")
C1_ANSWER = ((call("hours"), put("queijo", 1)), Say(("Hoje fechamos às {hours.close}.", "Seria para entrega ou retirada?")))
C1_PHRASE = "Hoje fechamos às 18h. Seria para entrega ou retirada?"


@proof()
def c1_broken_speech_is_one_lot(new):
    w = new(Bakery)
    for text in C1_SAID:
        w.shell.says(text)
    rev = w.shell.rev
    w.model.then(*C1_ANSWER)
    w.run()
    reads(w, "Entrou: 1 Pão de Queijo.", C1_PHRASE)      # quem conta a mudança é o recibo: o retrato da raiz não sai
    assert w.store.state["cart"] == {"queijo": 1}
    assert [(a.slot, a.who.rev, a.receipt.state) for a in w.store.acts] == [("m1:1", rev, "applied")]
    assert "look:hours" in w.store.journal
    last = w.shell.saves[-1]
    assert (last.expected_rev, last.consumed, last.ok) == (rev, ("m1", "m2", "m3", "m4", "m5"), True)
    quiet(w)
    assert len(w.model.tables) == 2
    second = w.model.tables[1]
    assert second.said == C1_SAID
    assert len(second.results) == 1 and "Entrou: 1 Pão de Queijo." in second.results[0]
    assert any("1 Pão de Queijo" in view for view in second.views), "depois da mudança a mesa é relida"


@proof()
def c1a_speech_arrives_before_the_effect(new):
    w = new(Bakery)
    w.shell.says("oi")
    w.shell.says("dois de queijo")
    w.model.on(2, (put("queijo", 2),))
    w.model.on(5, *C1_ANSWER)
    w.on("step", 1, lambda: [w.shell.says(text) for text in C1_SAID[2:]])      # chegam enquanto a IA pensa
    w.drain()
    assert slots(w) == [("m1:1", "refused"), ("m1:1", "applied")], "recusa por rev não ocupa a vaga"
    assert w.shell.saves[0].ok is False and len(w.shell.deliveries) == 1
    reads(w, "Entrou: 1 Pão de Queijo.", C1_PHRASE)      # quem conta a mudança é o recibo: o retrato da raiz não sai
    assert w.store.state["cart"] == {"queijo": 1}
    quiet(w)


@proof()
def c1b_effect_lands_before_the_new_speech(new):
    w = new(Bakery)
    w.shell.says("oi")
    w.shell.says("dois de queijo")
    w.model.on(2, (put("queijo", 2),))
    w.model.on(5, *C1_ANSWER)
    w.on("acted", 1, lambda: [w.shell.says(text) for text in C1_SAID[2:]])
    w.drain()
    assert w.shell.saves[0].ok is False and len(w.shell.deliveries) == 1
    resumed = next(table for table in w.model.tables if len(table.said) == 5)
    assert resumed.results == ("Entrou: 2 Pães de Queijo.",), "o que já fez efeito volta para a mesa"
    assert [slot for slot, _ in w.store.applied] == ["m1:1", "m1:2"], "a vaga seguinte à última que fez efeito"
    reads(w, "Entrou: 2 Pães de Queijo.", "Pão de Queijo: agora é 1.", C1_PHRASE)
    assert w.store.state["cart"] == {"queijo": 1}
    quiet(w)


# ── C2. Sim à pergunta errada ────────────────────────────────────────────────
def summary_on_screen(new, mode: str, cart=None, readers: bool = True):
    w = new(Bakery, saved=SAVED)
    w.store.fill(cart or {"torta": 1}, mode, "15:00", "pix")
    ask = w.store.peek().ask
    w.shell.present(ask)                     # 10:00:00
    if readers:
        w.two_readers()
    return w, ask


def c2_question_instead_of_yes(new):
    w, p1 = summary_on_screen(new, "delivery")
    w.clock.set("10:01:00")
    w.shell.says("Tem como retirar?")
    w.model.then((call("pickup"),), Say(("Dá, sim, até as {pickup.until}.", "Gostaria de trocar para retirada?")))
    w.run()
    assert w.readers[0].calls == [(p1.block.read, ("Tem como retirar?",))], "o leitor recebe a mensagem entregue e as falas"
    reads(w, "Dá, sim, até as 18h. Gostaria de trocar para retirada?", NOT_YET)
    assert orders(w) == {} and w.store.state["mode"] == "delivery"
    quiet(w)                                 # fechamento: o resumo não aparece sem valer
    w.clock.set("10:02:00")
    w.shell.says("sim")
    return w, p1


@proof()
def c2_yes_to_the_wrong_question_changes_first(new):
    w, p1 = c2_question_instead_of_yes(new)
    w.model.then((receive("pickup"),))        # a IA muda e cala: o resumo sai, só da loja
    w.run()
    p2 = w.store.peek().ask
    assert p2.id != p1.id, "o id do resumo muda se qualquer coisa mudar"
    reads(w, P_PICKUP)                       # o recibo que o resumo já conta não sai ao lado dele
    assert w.shell.armed == p2.id and orders(w) == {}
    w.clock.advance(30)
    w.shell.says("sim")                      # agora sim: a uma mensagem só da loja
    w.run()
    reads(w, REGISTERED, "Pedido 101 registrado: 1 Torta. Total: R$ 50,00. Para pagar, copie o código abaixo.", pix("101"))
    assert list(orders(w)) == ["101"] and orders(w)["101"]["mode"] == "pickup"
    quiet(w)


@proof()
def c2_yes_to_the_wrong_question_and_silent_model(new):
    w, p1 = c2_question_instead_of_yes(new)
    w.model.then(Say(()))
    w.run()
    reads(w, P_DELIVERY)                     # o resumo sozinho, armado
    assert w.shell.armed == p1.id and orders(w) == {}


# ── C3. Sim atrasado ─────────────────────────────────────────────────────────
def c3_summary_changed(new):
    w, p1 = summary_on_screen(new, "pickup")
    w.clock.set("10:00:20")
    w.shell.says("quanto dá entregando?")
    w.clock.set("10:00:25")
    w.model.then((receive("delivery"),))
    w.run()
    p2 = w.store.peek().ask
    reads(w, P_DELIVERY)
    assert w.shell.armed == p2.id != p1.id and orders(w) == {}
    return w, p2


@proof()
def c3_late_yes_does_not_register_the_new_summary(new):
    w, p2 = c3_summary_changed(new)
    w.clock.set("10:00:26")
    w.shell.says("sim")                      # o sim antigo, 1 s depois de armar: menos que settle_s
    w.model.then(Say(()))
    w.run()
    reads(w, P_DELIVERY)
    assert w.shell.armed == p2.id and orders(w) == {}


@proof()
def c3_model_says_done_without_record(new):
    w, _p2 = c3_summary_changed(new)
    w.clock.set("10:00:26")
    w.shell.says("sim")
    w.model.then(Say(("Fechado!",)))
    w.run()
    reads(w, "Fechado!", P_DELIVERY)         # a frase falsa sai (mede-se no E-fala), e a pergunta que ela acabou de ler volta, armada
    assert orders(w) == {}
    asked_again(w)


@proof()
def c3_limit_yes_later_than_settle_registers(new):
    w, _p2 = c3_summary_changed(new)
    w.clock.set("10:00:31")
    w.shell.says("sim")                      # o limite dito ao dono: atrasou mais que settle_s, vale
    w.run()
    assert orders(w)["101"]["mode"] == "delivery"


QUESTION_AFTER_ORDER = "quero uma torta pra retirar às 15h, no pix; e que horas vocês abrem?"
ORDER_TORTA = (put("torta", 1), receive("pickup", "15:00"), call("pay", method="pix"))
ORDER_TORTA_RECEIPT = "Entrou: 1 Torta. Recebimento: retirada às 15h. Pagamento: Pix."


@proof()
def second_question_is_answered_and_the_summary_comes_in_the_same_message(new):
    w = new(Bakery)
    w.two_readers()
    w.shell.says(QUESTION_AFTER_ORDER)
    w.model.then((*ORDER_TORTA, call("hours")), Say(("Abrimos às {hours.open}.",)))
    w.run()
    reads(w, "Abrimos às 7h.", P_PICKUP)     # a IA respondeu sem perguntar: o resumo fecha a mensagem e conta o pedido sozinho
    p1 = w.store.peek().ask
    assert orders(w) == {} and w.shell.armed == p1.id
    w.clock.advance(30)
    w.shell.says("sim")
    w.run()
    assert list(orders(w)) == ["101"]


@proof()
def summary_waits_when_the_model_asks_something(new):
    w = new(Bakery)
    w.two_readers()
    w.shell.says(QUESTION_AFTER_ORDER)
    w.model.then((*ORDER_TORTA, call("hours")), Say(("Abrimos às {hours.open}.", "Quer mais alguma coisa?")))
    w.run()
    reads(w, ORDER_TORTA_RECEIPT, "Abrimos às 7h. Quer mais alguma coisa?", NOT_YET)   # uma mensagem, uma pergunta
    assert orders(w) == {}
    quiet(w)
    w.clock.advance(30)
    w.shell.says("sim")                      # nada armado: o sim responde à pergunta da IA e não registra
    w.model.then(Say(()))
    w.run()
    reads(w, P_PICKUP)
    assert orders(w) == {} and w.shell.armed == w.store.peek().ask.id


@proof()
def summary_just_seen_does_not_come_again_with_the_model_speech(new):
    w, p1 = summary_on_screen(new, "pickup")
    w.clock.advance(30)
    w.shell.says("vocês aceitam pix?")
    w.model.then(Say(("Aceitamos, sim.",)))
    w.run()
    reads(w, "Aceitamos, sim.", P_PICKUP)    # a IA só respondeu, e nada mudou: a pergunta volta com a última linha dela, armada
    assert w.store.peek().ask.id == p1.id and orders(w) == {}
    asked_again(w, p1.id)


@proof()
def summary_comes_out_when_the_model_changes_and_stays_silent(new):
    w = new(Bakery)
    w.shell.says("quero uma torta pra retirar às 15h, no pix")
    w.model.then(ORDER_TORTA, Say(()))
    w.run()
    reads(w, P_PICKUP)
    assert w.shell.armed == w.store.peek().ask.id and orders(w) == {}


# ── C4. Alergia no meio ──────────────────────────────────────────────────────
@proof()
def c4_allergy_suspends_the_conclusion(new):
    w = new(Bakery)
    w.two_readers()
    w.store.fill({}, "pickup", "15:00", "card")          # só a restrição impede o resumo
    for text in ("Dois croques", "meu filho é alérgico a ovo", "então tira o dele"):
        w.shell.says(text)
    w.model.then((put("croque", 1), call("note", restriction="ovo")), Say(("Deixei um só.",)))
    w.run()
    reads(w, "Entrou: 1 Croque. Anotei a alergia a ovo.", CONFLICT)        # que o Croque leva ovo, quem diz é o aviso de conflito
    assert [(a.slot, len(a.change)) for a in w.store.acts] == [("m1:1", 2)], "as mudanças do passo vão juntas"
    assert w.store.state["cart"] == {"croque": 1} and w.store.state["notes"] == ["ovo"]
    assert w.store.peek().ask is None
    quiet(w)
    w.clock.advance(30)
    w.shell.says("sim")
    w.model.then(Say(("Posso fechar assim?",)))
    w.run()
    reads(w, CONFLICT)                       # o bloco `sole` sai sempre; a frase da IA, não
    assert orders(w) == {}
    quiet(w)


# ── C5. Dado fora de hora e dois assuntos ────────────────────────────────────
ADDRESS_SAID = "É na Rua das Flores, doze, fundos"


@proof()
def c5a_typed_address_without_offer(new):
    w = new(Bakery)
    w.store.fill({"pao": 2}, "delivery")
    l1 = w.store.peek().ask
    w.shell.says(ADDRESS_SAID)
    w.shell.says("e tem pão sem leite?")
    w.model.then((call("search", q="sem leite"),), Say(("Sem leite temos {s1.name} e {s2.name}.",)))
    w.run()
    reads(w, "Sem leite temos Baguete e Pão Rústico.", location_question(l1.id))
    assert l1.kind == "sealed:location" and w.shell.armed == l1.id, "pergunta em sigilo arma mesmo com fala da IA"
    assert ADDRESS_SAID in w.model.tables[0].said, "o que o cliente escreve a IA lê (decisão do dono, 29/12)"
    assert w.store.acts == [] and w.store.state["address"] == ""


@proof()
def c5b_typed_address_with_offer(new):
    w = new(Bakery, typed_address=True)
    w.store.fill({"pao": 2}, "delivery")
    w.shell.says(ADDRESS_SAID)
    w.shell.says("e tem pão sem leite?")
    w.model.then((call("search", q="sem leite"), call("address", text="Rua das Flores, doze, fundos")),
                 Say(("Sem leite temos {s1.name} e {s2.name}.", "Para que horas seria?")))
    w.run()
    reads(w, "Entrega em: Rua das Flores, 12, fundos. Taxa: R$ 6,00.",
          "Sem leite temos Baguete e Pão Rústico. Para que horas seria?")
    told = w.model.tables[1].results         # um resultado só: o recibo como a IA o lê, ao lado do pedido que o gerou
    assert len(told) == 1 and "Endereço anotado." in told[0] and "Taxa" not in told[0], "a mesa leva o `read` do recibo, não o `text`"
    assert w.store.state["address"] == "Rua das Flores, 12, fundos"
    quiet(w)


# ── C6. Resposta torta e localização atrasada ────────────────────────────────
def c6_changed_to_pickup(new):
    w = new(Bakery)
    w.store.fill({"pao": 1}, "delivery")
    l1 = w.store.peek().ask
    w.shell.present(l1)
    w.clock.advance(60)
    w.shell.says("é pra presente")
    w.shell.says("melhor, eu retiro às cinco")
    w.model.then((receive("pickup", "17:00"),), Say(("Combinado, retirada às 17h.", "Como gostaria de pagar?")))
    w.run()
    reads(w, "Recebimento: retirada às 17h.", "Na sua sacola: 1 Pão: R$ 8,00.",
          "Combinado, retirada às 17h. Como gostaria de pagar?")
    assert w.store.peek().ask is None
    quiet(w)                                 # a mensagem entregue desarma
    w.clock.advance(10)
    return w, l1


@proof("text")
def c6_late_location_has_no_destination(new):
    w, _l1 = c6_changed_to_pickup(new)
    w.shell.sends_sealed("sealed:location", PIN)
    tables = len(w.model.tables)
    w.run()
    reads(w, FALLBACK, "Como prefere pagar?")
    assert len(w.model.tables) == tables, "lote sem texto nem evento não vai à IA"
    assert len(w.store.acts) == 1 and w.store.state["address"] == "" and w.store.state["mode"] == "pickup"
    quiet(w)


@proof("buttons")
def c6_address_for_a_question_that_left_gets_the_house_phrase(new):
    w, l1 = c6_changed_to_pickup(new)
    sealed = w.shell.sends_sealed("sealed:location", PIN, ask=l1.id)
    w.run()
    reads(w, "Na sua sacola: 1 Pão: R$ 8,00.", FALLBACK, "Como prefere pagar?")     # a pergunta que o dado aponta não está de pé: a casa diz, e sai o retrato
    assert all(isinstance(a.change, tuple) or sealed.id not in a.change.evidence for a in w.store.acts), \
        "o dado só vai à pergunta de pé, com o mesmo id e do mesmo tipo"
    assert w.store.state["address"] == ""
    quiet(w)


# ── C7. Troca condicional ────────────────────────────────────────────────────
C7_SWAP = ((put("pao", 0), put("torta", 1)), Say(("Deixei o pão, como você pediu.",)))


@proof()
def c7_swap_is_all_or_nothing(new):
    w = new(Bakery)
    w.store.fill({"pao": 1})
    w.store.sell_out("torta", visible=False)             # acabou entre a leitura e o pedido
    w.shell.says("Troca o pão pela torta, mas se acabou deixa o pão.")
    w.model.then(*C7_SWAP)
    w.run()
    reads(w, f"A Torta não está disponível agora, {GONE}", "Deixei o pão, como você pediu.", "Prefere entrega ou retirada?")
    assert [(a.slot, len(a.change), a.receipt.state) for a in w.store.acts] == [("m1:1", 2, "refused")]
    assert w.store.state["cart"] == {"pao": 1}
    quiet(w)


@proof()
def c7_disabled_offer_refuses_the_step_and_says_why(new):
    w = new(Bakery)
    w.store.fill({"pao": 1})
    w.store.sell_out("torta")                            # já estava desabilitada na mesa
    w.shell.says("Troca o pão pela torta, mas se acabou deixa o pão.")
    w.model.then(*C7_SWAP)
    w.run()
    reads(w, "A Torta não está disponível agora.", "Deixei o pão, como você pediu.", "Prefere entrega ou retirada?")
    assert w.store.acts == [], "pedido em oferta desabilitada recusa o passo inteiro, sem chegar à loja"
    assert w.store.state["cart"] == {"pao": 1}
    quiet(w)


# ── C8. Pessoa assume ────────────────────────────────────────────────────────
@proof()
def c8_person_takes_over(new):
    w = new(Bakery)
    ref = w.store.seed_order({"torta": 1})
    w.two_readers()
    w.shell.says("Cancela pra mim")
    w.model.then((call("cancel", order=ref),))
    w.on("step", 1, w.shell.takes)                       # a equipe assume enquanto a IA pensa, antes do efeito
    w.drain()
    assert w.shell.saves[0].ok is False
    assert w.shell.saves[-1].ok and w.shell.saves[-1].out is None and w.shell.saves[-1].consumed == ("m1", "p2")
    assert w.shell.deliveries == [] and w.store.state["cancel"] == "" and orders(w)[ref]["status"] == "registered"
    quiet(w)
    w.store.team_reschedules(ref, "amanhã")
    w.shell.returns()                                    # lote só de posse
    w.drain()
    assert w.shell.deliveries == [] and w.shell.saves[-1].out is None and w.shell.owner == "auto"
    quiet(w)
    w.clock.advance(60)
    w.shell.says("sim")
    w.model.then(Say(("Seu pedido está para amanhã, como combinado com a equipe.",)))
    w.drain()
    reads(w, "Seu pedido está para amanhã, como combinado com a equipe.")
    assert list(orders(w)) == [ref] and orders(w)[ref]["status"] == "registered", "o sim não autoriza nada"
    quiet(w)


# ── C9. Mensagem repetida ────────────────────────────────────────────────────
C9_END = ("Pão: agora são 3.", "Prefere entrega ou retirada?")


def c9_repeated(new):
    w = new(Bakery)
    w.store.fill({"pao": 1})
    w.shell.says("mais um pão")
    w.shell.says("mais um pão")
    w.model.then((put("pao", 3),))
    return w


@proof()
def c9_repeated_message(new):
    w = c9_repeated(new)
    w.run()
    reads(w, *C9_END)                        # sem fala da IA, a pergunta da loja para o que falta fecha
    assert w.store.state["cart"] == {"pao": 3} and slots(w) == [("m1:1", "applied")]
    quiet(w)


@proof()
def c9_crash_and_resume_do_not_add_again(new):
    w = c9_repeated(new)
    w.on("acted", 1, w.crash)
    w.run_crashing()
    assert w.store.state["cart"] == {"pao": 3} and len(w.shell.pending) == 2 and w.shell.deliveries == []
    before = len(w.model.tables)
    w.model.then((call("hours"),))           # a IA retoma, vê o recibo na mesa, consulta outra coisa e cala
    w.drain()
    assert w.model.tables[before].results == ("Pão: agora são 3.",), "o que já fez efeito volta para a mesa"
    assert slots(w) == [("m1:1", "applied")]
    reads(w, *C9_END)                        # igual a não ter caído
    assert w.store.state["cart"] == {"pao": 3}
    quiet(w)


# ── C10. Pagamento e resposta perdida ────────────────────────────────────────
def c10_yes(new):
    w, p1 = summary_on_screen(new, "pickup", {"jambon": 2})
    w.clock.set("10:00:30")
    w.shell.says("Sim")
    return w, p1


def pix_alone(w: World) -> None:
    assert pix("101") in w.shell.deliveries[-1].parts, "o código para copiar vai numa parte só dele"


@proof()
def c10_text_yes_registers_without_the_model(new):
    w, p1 = c10_yes(new)
    w.run()
    reads(w, REGISTERED, ORDER_JAMBON, pix("101"))
    pix_alone(w)
    assert [(a.change, a.slot, a.receipt.state) for a in w.store.acts] == [(Answer(p1.id, True, ("m1",)), p1.id, "applied")]
    assert w.model.tables == [], "o sim por texto vai da leitura ao registro sem IA"
    assert all(reader.calls == [(p1.block.read, ("Sim",))] for reader in w.readers)
    assert list(orders(w)) == ["101"]
    quiet(w)


@proof()
def c10_crash_before_saving_then_new_speech(new):
    w, p1 = c10_yes(new)
    w.on("save", 1, w.crash)
    w.run_crashing()
    assert list(orders(w)) == ["101"] and w.shell.armed == p1.id and len(w.shell.pending) == 1
    w.shell.says("foi?")
    before = len(w.model.tables)
    w.model.then(Say(("Foi, sim.",)))
    w.drain()
    assert w.model.tables[before].results == ("Prontinho, registrei o seu pedido. Obrigada pela preferência!",)
    reads(w, REGISTERED, ORDER_JAMBON, pix("101"), "Foi, sim.")      # o recibo já feito volta, com o retrato da raiz
    pix_alone(w)
    assert list(orders(w)) == ["101"], "o pedido não é registrado duas vezes"
    quiet(w)


@proof()
def c10_crash_before_saving_and_model_down(new):
    w, _p1 = c10_yes(new)
    w.on("save", 1, w.crash)
    w.run_crashing()
    w.model.down = True
    w.drain()
    store_part = squash(" ".join((REGISTERED, ORDER_JAMBON, pix("101"))))      # recibo e código sem depender da IA
    assert w.message in (store_part, f"{store_part} {FALLBACK}"), w.message      # o contrato não diz se a IA é chamada aqui
    pix_alone(w)
    assert list(orders(w)) == ["101"]
    quiet(w)


@proof()
def armed_question_that_left_the_root_brings_the_portrait(new):
    w, _p1 = summary_on_screen(new, "pickup")
    w.store._register()                      # o cliente fechou pelo site: a pergunta armada sumiu da raiz
    w.clock.advance(60)
    w.shell.says("fechei pelo site, deu certo?")
    w.model.then(Say(("Deu, sim.",)))
    w.run()
    reads(w, "Pedido 101 registrado: 1 Torta. Total: R$ 50,00. Para pagar, copie o código abaixo.", pix("101"), "Deu, sim.")
    assert list(orders(w)) == ["101"]
    quiet(w)


# ── N1 a N5 ──────────────────────────────────────────────────────────────────
@proof()
def n1_early_yes_long_queue(new):
    w, p1 = summary_on_screen(new, "pickup")
    w.clock.set("10:00:01")
    w.shell.says("sim")                      # chegou 1 s depois da pergunta
    w.clock.set("10:00:09")                  # o turno só roda 8 s depois: vale a hora de chegada
    w.run()
    reads(w, P_PICKUP)
    assert w.shell.armed == p1.id and orders(w) == {}


def n2_effect_then_crash(new):
    w = new(Bakery)
    w.store.fill({"frances": 2})
    w.shell.says("Mais dois franceses")
    w.model.then((put("frances", 4),))
    w.on("acted", 1, w.crash)
    w.run_crashing()
    assert w.store.state["cart"] == {"frances": 4}
    w.shell.says("e quanto ficou?")
    return w


@proof()
def n2_resume_with_new_speech_shows_what_was_done(new):
    w = n2_effect_then_crash(new)
    before = len(w.model.tables)
    w.model.then(Say(("Ficou em {cart.total}.",)))
    w.drain()
    assert w.model.tables[before].results == ("Francês: agora são 4.",), "a mesa da retomada traz o recibo"
    reads(w, "Francês: agora são 4.", "Ficou em R$ 4,00.", "Prefere entrega ou retirada?")
    assert w.store.state["cart"] == {"frances": 4} and [slot for slot, _ in w.store.applied] == ["m1:1"]
    quiet(w)


@proof()
def n2_limit_model_reads_the_receipt_and_adds_again_anyway(new):
    w = n2_effect_then_crash(new)
    w.model.then((put("frances", 6),), Say(()))          # erro de leitura da IA, igual com ou sem queda: o núcleo faz
    w.drain()
    assert [slot for slot, _ in w.store.applied] == ["m1:1", "m1:2"] and w.store.state["cart"] == {"frances": 6}
    reads(w, "Francês: agora são 4.", "Francês: agora são 6.", "Prefere entrega ou retirada?")


def n3_new_location_question(new):
    w = new(Bakery)
    w.store.fill({"pao": 1}, "delivery", place="casa")
    l1 = w.store.peek().ask
    w.shell.present(l1)
    w.clock.set("10:00:20")
    w.shell.says("melhor no trabalho")
    w.clock.set("10:00:30")
    w.model.then((receive("delivery", place="trabalho"),))
    w.run()
    l2 = w.store.peek().ask
    reads(w, "Recebimento: entrega. Lugar: trabalho.", "Na sua sacola: 1 Pão: R$ 8,00.", location_question(l2.id))
    assert l2.id != l1.id and w.shell.armed == l2.id
    return w, l2


@proof("text")
def n3_old_location_new_question(new):
    w, l2 = n3_new_location_question(new)
    w.clock.set("10:00:31")
    w.shell.sends_sealed("sealed:location", PIN)         # o pin antigo, 1 s depois de armar a nova
    w.run()
    reads(w, FALLBACK, location_question(l2.id))
    assert w.shell.armed == l2.id and w.store.state["address"] == "" and len(w.store.acts) == 1


@proof("text")
def n3_limit_location_later_than_settle_is_taken(new):
    w, l2 = n3_new_location_question(new)
    w.clock.set("10:00:36")
    sealed = w.shell.sends_sealed("sealed:location", PIN)
    w.run()
    reads(w, "Entrega em: Av. Higienópolis, 210. Taxa: R$ 6,00.", "Na sua sacola: 1 Pão: R$ 8,00.", "Para que horas?")
    assert w.store.acts[-1].change == Answer(l2.id, PIN, (sealed.id,)) and w.store.acts[-1].slot == sealed.id
    assert w.store.state["address"] == "Av. Higienópolis, 210", "o limite dito: o recibo mostra o endereço gravado"
    quiet(w)


@proof("text")
def n3_location_taken_then_crash_resumes_by_the_armed_question(new):
    w, l2 = n3_new_location_question(new)
    w.clock.set("10:00:36")
    w.shell.sends_sealed("sealed:location", PIN)
    w.on("save", 1, w.crash)                 # a loja gravou o endereço e a pergunta sumiu da raiz; o turno caiu
    w.run_crashing()
    assert w.store.state["address"] == "Av. Higienópolis, 210" and w.shell.armed == l2.id
    w.drain()
    reads(w, "Entrega em: Av. Higienópolis, 210. Taxa: R$ 6,00.", "Na sua sacola: 1 Pão: R$ 8,00.", "Para que horas?")
    assert len(w.store.effects) == 2, "o endereço foi gravado uma vez"
    quiet(w)


@proof()
def n4_swap_split_in_two_steps(new):
    w = new(Bakery)
    w.store.fill({"integral": 1})
    w.store.sell_out("frances", visible=False)
    w.shell.says("Troca o integral pelo francês se tiver")
    w.model.then((put("integral", 0),), (put("frances", 1),))
    w.run()
    reads(w, "Saiu: 1 Integral.", f"O Francês não está disponível agora, {GONE}")
    assert slots(w) == [("m1:1", "applied"), ("m1:2", "refused")]
    assert w.store.state["cart"] == {}, "o contrato garante a mudança inteira por passo, não entre passos"
    quiet(w)


def n5_button_and_correction(new, tap_first: bool):
    w, _p1 = summary_on_screen(new, "pickup")
    w.clock.advance(30)
    if tap_first:
        w.shell.taps("yes")
    w.shell.says("não, pera")
    if not tap_first:
        w.shell.taps("yes")
    w.model.then(Say(("Sem problema.", "O que gostaria de mudar?")))
    w.run()
    reads(w, "Sem problema. O que gostaria de mudar?", NOT_YET)
    said = w.model.tables[0].said
    assert len(said) == 2 and "não, pera" in said and any("Confirmar pedido" in s for s in said), said
    assert w.store.acts == [] and orders(w) == {}
    quiet(w)


@proof("buttons")
def n5_button_then_correction_in_the_same_lot(new):
    n5_button_and_correction(new, tap_first=True)


@proof("buttons")
def n5_correction_then_button_in_the_same_lot(new):
    n5_button_and_correction(new, tap_first=False)


@proof("buttons")
def n5_old_button_with_other_speech_after_the_question_left_the_screen(new):
    w, p1 = summary_on_screen(new, "pickup")
    w.clock.advance(30)
    w.shell.says("vocês aceitam pix?")
    w.model.then(Say(("Aceitamos, sim.", "Quer mais alguma coisa?")))
    w.run()
    quiet(w)                                 # a IA perguntou: a da casa esperou e saiu da tela, mas o botão antigo ficou no celular
    assert w.store.peek().ask.id == p1.id
    w.clock.advance(30)
    w.shell.taps("yes", ask=p1.id)
    w.shell.says("não, pera")
    w.model.then(Say(("Sem problema.",)))
    w.run()
    assert w.store.acts == [] and orders(w) == {}, "botão só executa se for a única entrada do lote"
    reads(w, "Sem problema.", P_PICKUP)      # a IA respondeu sem perguntar e a pergunta não estava armada: o resumo volta
    assert w.shell.armed == p1.id


# ── R11 a R13 ────────────────────────────────────────────────────────────────
R11_ACT = (put("jambon", 2), receive("pickup"))
R11_SAY = Say(("Deixei os dois para retirada.", "Fica pronto rapidinho.", "Para que horas seria?"))
R11_STORE = ("Entrou: 2 Jambons. Recebimento: retirada.",)


def r11_order(new):
    w = new(Bakery)
    w.shell.says("quero 2 jambon pra retirar hoje, fica pronto logo?")
    w.model.then(R11_ACT, R11_SAY)
    return w


@proof()
def r11_slow_model_closes_with_the_store_texts(new):
    w = r11_order(new)
    w.model.latency = [9.4]                  # passou de deadline_s: o passo 2 não começa
    w.run()
    reads(w, *R11_STORE, FALLBACK, "Para que horas?")
    assert len(w.model.tables) == 1 and w.store.state["cart"] == {"jambon": 2} and w.store.state["mode"] == "pickup"
    quiet(w)


@proof()
def r11_fast_model_and_the_phrase_nobody_checks(new):
    w = r11_order(new)
    w.run()
    reads(w, *R11_STORE, "Deixei os dois para retirada. Fica pronto rapidinho. Para que horas seria?")
    quiet(w)


@proof()
def r11_a_refused_phrase_goes_back_to_the_model_with_the_reason(new):
    w = r11_order(new)
    w.model.then(R11_ACT, R11_SAY, Say(("Deixei os dois para retirada.", "Para que horas seria?")))
    w.checks = (Checker(w, lambda line: "rapidinho" in line),)
    w.run()
    reads(w, *R11_STORE, "Deixei os dois para retirada. Para que horas seria?")      # sem frase da casa: a IA consertou
    assert w.checks[0].calls[0][0] == R11_SAY.lines and len(w.model.tables) == 3
    assert len(w.model.tables[2].results) == 2, "a fala recusada volta à IA com o motivo, em `results`"
    quiet(w)


RUSH = "rapidinho"                           # a frase que a conferência recusa
R11_HALF = Say(("Deixei os dois para retirada.", "Fica pronto rapidinho."))


def r11_reviewed(new, *after, **args) -> World:
    """A IA escreve duas frases; a conferência aprova a primeira e recusa a segunda. `after` é o que a IA faz depois."""
    w = new(Bakery, **args)
    w.shell.says("quero 2 jambon pra retirar hoje, fica pronto logo?")
    w.model.then(R11_ACT, R11_HALF, *after)
    w.checks = (Checker(w, lambda line: RUSH in line),)
    return w


def model_dies_at(w: World, nth: int) -> World:
    """A IA cai na `nth`-ésima ida deste turno e não volta."""
    w.on("step", nth, lambda: setattr(w.model, "down", True))
    return w


@proof()
def approved_and_then_the_missing_part(new):
    w = r11_reviewed(new, Say(("O jambon sai quentinho.",)))
    w.run()
    reads(w, *R11_STORE, "Deixei os dois para retirada. O jambon sai quentinho.", "Para que horas?")      # a aprovada e a nova, nessa ordem
    quiet(w)


@proof()
def approved_goes_out_when_the_second_try_insists(new):
    w = new(Bakery)
    w.shell.says("quero 2 jambon pra retirar hoje, fica pronto logo?")
    w.model.then(R11_ACT, R11_SAY, R11_SAY)  # a IA insiste na frase recusada até os passos acabarem
    w.checks = (Checker(w, lambda line: RUSH in line),)
    w.run()
    reads(w, *R11_STORE, "Deixei os dois para retirada.", "Para que horas?")      # o começo aprovado sai, uma vez, sem a frase da casa; o que vinha depois da recusada cai
    quiet(w)


@proof()
def approved_goes_out_when_the_second_try_is_refused_whole(new):
    w = r11_reviewed(new, Say(("É rapidinho mesmo.",)))
    w.run()
    reads(w, *R11_STORE, "Deixei os dois para retirada.", "Para que horas?")
    quiet(w)


@proof()
def approved_goes_out_when_the_second_try_fails(new):
    w = model_dies_at(r11_reviewed(new), 3)
    w.run()
    reads(w, *R11_STORE, "Deixei os dois para retirada.", "Para que horas?")      # a IA caiu: o aprovado sai, sem a frase da casa
    quiet(w)


@proof()
def approved_goes_out_when_the_second_try_comes_empty(new):
    w = r11_reviewed(new, Say(()))
    w.run()
    reads(w, *R11_STORE, "Deixei os dois para retirada.", "Para que horas?")
    quiet(w)


@proof()
def approved_said_again_shows_once(new):
    w = r11_reviewed(new, Say(("Deixei os dois para retirada.", "O jambon sai quentinho.")))
    w.run()
    reads(w, *R11_STORE, "Deixei os dois para retirada. O jambon sai quentinho.", "Para que horas?")
    quiet(w)


@proof()
def approved_before_a_change_does_not_go_out(new):
    w = r11_reviewed(new, (put("queijo", 1),), Say(("Coloquei o pão de queijo também.",)), profile=dataclasses.replace(PROFILE, max_steps=5))
    w.run()
    assert w.store.state["cart"] == {"jambon": 2, "queijo": 1}
    assert "Deixei os dois para retirada." not in w.message, f"a sacola mudou depois: a frase aprovada antes pode ter ficado falsa: {w.message}"
    assert "Coloquei o pão de queijo também." in w.message and FALLBACK not in w.message
    quiet(w)


@proof()
def approved_before_a_change_does_not_go_out_even_alone(new):
    w = model_dies_at(r11_reviewed(new, (put("queijo", 1),), profile=dataclasses.replace(PROFILE, max_steps=5)), 4)
    w.run()
    assert w.store.state["cart"] == {"jambon": 2, "queijo": 1}
    assert "Deixei os dois para retirada." not in w.message and FALLBACK in w.message, f"sem fala aprovada depois da mudança, a casa fala: {w.message}"
    quiet(w)


@proof()
def approved_survives_a_lookup(new):
    w = r11_reviewed(new, (call("hours"),), Say(("Hoje fechamos às {hours.close}.",)), profile=dataclasses.replace(PROFILE, max_steps=5))
    w.run()
    reads(w, *R11_STORE, "Deixei os dois para retirada. Hoje fechamos às 18h.", "Para que horas?")      # só consultar não derruba a aprovada
    quiet(w)


@proof()
def approved_survives_a_change_the_store_refused(new):
    w = r11_reviewed(new, (put("queijo", 1),), Say(("O jambon sai quentinho.",)), profile=dataclasses.replace(PROFILE, max_steps=5))
    w.store.sell_out("queijo", visible=False)            # a loja recusa na hora: nada mudou
    w.run()
    assert w.store.state["cart"] == {"jambon": 2} and "O Pão de Queijo não está disponível agora" in w.message
    assert "Deixei os dois para retirada. O jambon sai quentinho." in w.message, f"mudança recusada não derruba a aprovada: {w.message}"
    assert FALLBACK not in w.message
    quiet(w)


@proof()
def approved_does_not_go_back_to_the_check(new):
    w = r11_reviewed(new, Say(("Deixei os dois para retirada.", "O jambon sai quentinho.")))
    w.run()
    first, second = (lines for lines, _table in w.checks[0].calls)
    assert first == R11_HALF.lines and second == ("O jambon sai quentinho.",), f"a aprovada, repetida igual, não se confere de novo: {second}"
    reads(w, *R11_STORE, "Deixei os dois para retirada. O jambon sai quentinho.", "Para que horas?")
    quiet(w)


@proof()
def approved_said_in_other_words_is_a_new_sentence(new):
    w = r11_reviewed(new, Say(("O jambon sai quentinho.", "Os dois ficam para retirada, rapidinho.")))
    w.run()
    assert w.checks[0].calls[1][0] == ("O jambon sai quentinho.", "Os dois ficam para retirada, rapidinho."), "com outras palavras, passa pela conferência"
    reads(w, *R11_STORE, "Deixei os dois para retirada. O jambon sai quentinho.", "Para que horas?")      # recusada, só a nova cai
    quiet(w)


@proof()
def the_check_sees_what_already_goes_in_the_message(new):
    """Duas metades verdadeiras que juntas se contradizem: quem confere a segunda precisa ler a primeira para poder barrar."""
    calls = []

    def check(lines, table):
        calls.append((lines, table))
        going = any("está saindo agora" in text for text in strings(table))
        return cut(n for n, line in enumerate(lines) if RUSH in line or (going and "não temos mais" in line))

    w = new(Bakery, profile=dataclasses.replace(PROFILE, max_steps=5))
    w.shell.says("quero 2 jambon pra retirar hoje, fica pronto logo?")
    w.model.then(R11_ACT, Say(("O jambon está saindo agora.", "Fica pronto rapidinho.")), (call("hours"),), Say(("Hoje não temos mais jambon.",)))
    w.checks = (check,)
    w.run()
    assert calls[-1][0] == ("Hoje não temos mais jambon.",)
    assert any("O jambon está saindo agora." in text for text in strings(calls[-1][1])), "a conferência da segunda tentativa mostra o que já vai na mensagem"
    assert "O jambon está saindo agora." in w.message and "não temos mais" not in w.message, f"a contradição foi barrada: {w.message}"
    assert FALLBACK not in w.message
    quiet(w)


@proof()
def approved_after_the_refused_does_not_go_out_alone(new):
    w = new(Bakery)
    w.shell.says("quero 2 jambon pra retirar hoje, fica pronto logo?")
    w.model.then(R11_ACT, Say(("Fica pronto rapidinho.", "Qual deles gostaria?")))
    w.checks = (Checker(w, lambda line: RUSH in line),)
    model_dies_at(w, 3)
    w.run()
    reads(w, *R11_STORE, FALLBACK, "Para que horas?")    # a pergunta aprovada vinha depois da recusada: não sai órfã
    quiet(w)


@proof()
def three_sentences_refused_in_the_middle_keep_only_the_first(new):
    w = new(Bakery)
    w.shell.says("quero 2 jambon pra retirar hoje, fica pronto logo?")
    w.model.then(R11_ACT, R11_SAY)
    w.checks = (Checker(w, lambda line: RUSH in line),)
    model_dies_at(w, 3)
    w.run()
    reads(w, *R11_STORE, "Deixei os dois para retirada.", "Para que horas?")
    quiet(w)


@proof()
def refused_sentence_never_goes_out(new):
    for after in ((Say(("Fica pronto rapidinho.", "O jambon sai quentinho.")),), (Say(("Fica pronto rapidinho.",)),), None, ()):
        w = model_dies_at(r11_reviewed(new), 3) if after is None else r11_reviewed(new, *after)
        w.run()
        assert RUSH not in "\n".join(d.text for d in w.shell.deliveries), f"a frase recusada chegou à pessoa: {w.message}"
        assert "Deixei os dois para retirada." in w.message and FALLBACK not in w.message
        quiet(w)


def half_speech_with_the_summary(new, first: str) -> World:
    w = new(Bakery)
    w.store.fill({"torta": 1}, "pickup", "15:00", "pix")
    w.shell.says("demora muito?")
    w.model.then(Say((first, "Fica pronto rapidinho.")), Say(("Fica pronto rapidinho.",)))
    w.checks = (Checker(w, lambda line: RUSH in line),)
    w.run()
    return w


@proof()
def the_question_that_arms_the_yes_is_still_the_house_s(new):
    w = half_speech_with_the_summary(new, "A torta já está separada.")
    reads(w, "A torta já está separada.", P_PICKUP)       # a aprovada sai, e quem pergunta o sim é a casa
    assert w.shell.armed == w.store.peek().ask.id and orders(w) == {}


@proof()
def approved_question_of_the_model_makes_the_summary_wait(new):
    w = half_speech_with_the_summary(new, "Quer que eu confirme?")
    assert "Quer que eu confirme?" in w.message and "Posso registrar?" not in w.message, f"uma mensagem, uma pergunta: {w.message}"
    assert w.shell.armed == "" and orders(w) == {}, "a pergunta da IA não arma o sim"


TEAM = "Resposta da equipe: temos estacionamento, na rua lateral."


def r12_team_answered(new):
    w = new(Bakery)
    w.store.team_replies("temos estacionamento, na rua lateral")
    w.shell.event("a equipe respondeu")
    w.model.then((put("pao", 1),), Say(("A equipe respondeu.",)))
    return w


@proof()
def r12_store_opens_the_turn(new):
    w = r12_team_answered(new)
    w.run()
    reads(w, TEAM, "A equipe respondeu.")
    assert w.store.acts == [] and w.store.state["cart"] == {}, "lote sem fala do cliente não age"
    quiet(w)


@proof()
def r12_store_opens_the_turn_and_model_down(new):
    w = r12_team_answered(new)
    w.model.down = True
    w.run()
    reads(w, TEAM, FALLBACK)
    quiet(w)


EXCHANGE_ASK = ("Furadeira do pedido 77: coletamos em até 3 dias úteis em Av. Brasil, 900, sala 4 e enviamos outra, "
                "sem custo. Confirmar?")
EXCHANGE_DONE = "Troca registrada. Coleta até 02/01."


@proof("buttons")
def r13_other_store_other_channel(new):
    w = new(Hardware)
    w.shell.says("a furadeira do pedido 77 veio com defeito, quero trocar")
    w.model.then((call("exchange", order="77", item="furadeira", reason="defeito"),))
    w.run()
    t1 = w.store.peek().ask
    reads(w, EXCHANGE_ASK)
    assert w.shell.deliveries[-1].buttons == (("yes", "Confirmar troca"), ("no", "Agora não"))
    assert w.shell.armed == t1.id and w.store.state["exchanges"] == [], "pedir não executa: abre a pergunta"
    w.clock.advance(2)
    tap = w.shell.taps()
    tables = len(w.model.tables)
    w.run()
    reads(w, EXCHANGE_DONE)
    assert (w.store.acts[-1].change, w.store.acts[-1].slot) == (Answer(t1.id, "yes", (tap.id,)), t1.id)
    assert len(w.model.tables) == tables and len(w.store.state["exchanges"]) == 1
    quiet(w)
    w.shell.taps("yes", ask=t1.id)           # segundo toque: a vaga devolve o mesmo recibo
    w.run()
    reads(w, EXCHANGE_DONE)
    assert len(w.store.state["exchanges"]) == 1 and len(w.shell.deliveries) == 3
    quiet(w)


@proof()
def r13_model_speaks_and_the_question_still_closes_the_message(new):
    w = new(Hardware)
    w.shell.says("a furadeira do pedido 77 veio com defeito, quero trocar")
    w.model.then((call("exchange", order="77", item="furadeira", reason="defeito"),), Say(("Sinto muito pelo defeito.",)))
    w.run()
    reads(w, "Sinto muito pelo defeito.", EXCHANGE_ASK)
    assert w.store.state["exchanges"] == [] and w.shell.armed == w.store.peek().ask.id


@proof()
def r13_model_asks_and_the_store_question_waits(new):
    w = new(Hardware)
    w.shell.says("a furadeira do pedido 77 veio com defeito, quero trocar")
    w.model.then((call("exchange", order="77", item="furadeira", reason="defeito"),), Say(("Posso ajudar em mais alguma coisa?",)))
    w.run()
    reads(w, "Deixei a troca pronta; falta só a sua confirmação.", "Posso ajudar em mais alguma coisa?", EXCHANGE_NOT_YET)
    assert w.store.state["exchanges"] == [] and w.store.peek().ask is not None
    quiet(w)


# ── Vizinhas: o que o contrato diz e nenhum rastro exercita sozinho ──────────
@proof()
def empty_lot_does_nothing(new):
    w = new(Bakery)
    w.run()
    assert w.shell.saves == [] and w.store.acts == [] and w.model.tables == []


@proof()
def person_owns_the_conversation(new):
    w = new(Bakery)
    w.shell.takes()
    w.shell.says("oi, tudo bem?")
    w.drain()
    assert w.shell.deliveries == [] and w.model.tables == [] and w.store.acts == []
    assert not w.shell.pending and w.shell.saves[-1].out is None


@proof()
def text_yes_needs_two_readers(new):
    w, p1 = c10_yes(new)
    w.readers = (Reader(w),)
    w.run()
    reads(w, "Seu pedido: 2 Jambons. Retirada hoje, 15h. Pix. Total: R$ 52,00. Posso registrar?")
    assert orders(w) == {} and w.shell.armed == p1.id


@proof()
def text_yes_needs_every_reader_to_agree(new):
    w, p1 = c10_yes(new)
    w.readers = (Reader(w), Reader(w, lambda shown, said: False))
    w.run()
    assert orders(w) == {} and w.shell.armed == p1.id


@proof()
def text_yes_with_a_store_event_in_the_lot_still_registers(new):
    w, _p1 = summary_on_screen(new, "pickup")
    w.clock.advance(30)
    w.shell.event("a equipe respondeu")
    w.shell.says("sim")
    w.run()
    assert list(orders(w)) == ["101"], "o aviso da loja no lote não atrapalha o sim do cliente"
    quiet(w)


@proof()
def lot_with_only_a_store_event_never_reads_a_yes(new):
    w, p1 = summary_on_screen(new, "pickup")
    w.readers = (Reader(w, lambda shown, said: True), Reader(w, lambda shown, said: True))      # leitores que diriam sim a tudo
    w.clock.advance(30)
    w.shell.event("a equipe respondeu")
    w.run()
    assert orders(w) == {} and all(reader.calls == [] for reader in w.readers)
    assert w.store.peek().ask.id == p1.id


@proof("text")
def text_yes_with_a_stray_sealed_entry_goes_to_the_model(new):
    w, p1 = summary_on_screen(new, "pickup")
    w.clock.advance(30)
    w.shell.sends_sealed("sealed:location", PIN)         # um dado que ninguém pediu, junto do sim
    w.shell.says("sim")
    w.model.then(Say(()))
    w.run()
    assert orders(w) == {} and len(w.model.tables) == 1, "o sim por texto só vale quando é tudo o que o cliente mandou"
    assert w.store.peek().ask.id == p1.id


# ── "pera" e depois "sim" ────────────────────────────────────────────────────
@proof()
def wait_and_yes_in_the_same_lot_is_not_a_yes(new):
    w, p1 = summary_on_screen(new, "pickup")
    w.clock.advance(30)
    w.shell.says("pera")
    w.shell.says("sim")
    w.model.then(Say(("Sem pressa.",)))
    w.run()
    assert orders(w) == {} and len(w.model.tables) == 1, "pediu para esperar e disse sim no mesmo lote: os leitores não aceitam"
    reads(w, "Sem pressa.", P_PICKUP)        # respondida a dúvida, a pergunta volta, armada com o mesmo id
    assert w.store.peek().ask.id == p1.id
    asked_again(w, p1.id)


def asked_to_wait(new, *answer):
    w, p1 = summary_on_screen(new, "pickup")
    w.clock.advance(30)
    w.shell.says("pera")
    w.model.then(*answer)
    w.run()
    assert orders(w) == {}
    return w, p1


@proof()
def wait_then_yes_after_the_model_answered(new):
    w, p1 = asked_to_wait(new, Say(("Sem pressa.",)))
    reads(w, "Sem pressa.", P_PICKUP)
    asked_again(w, p1.id)
    w.clock.advance(30)
    w.shell.says("sim")                      # a pergunta voltou armada com a resposta da IA: o sim seguinte vale
    w.run()
    assert list(orders(w)) == ["101"]


@proof()
def wait_then_quick_yes_when_the_model_stayed_silent(new):
    w, p1 = asked_to_wait(new, Say(()))
    reads(w, P_PICKUP)                       # a IA calou: o resumo volta e arma
    assert w.shell.armed == p1.id
    w.clock.advance(1)
    w.shell.says("sim")                      # 1 s depois: escrito antes de ler
    w.model.then(Say(()))
    w.run()
    assert orders(w) == {}
    w.clock.advance(30)
    w.shell.says("sim")
    w.run()
    assert list(orders(w)) == ["101"]


# ── a recusa segue o caminho do sim ──────────────────────────────────────────
KEPT = "O pedido está guardado, sem registrar. Quando quiser fechar, é só me dizer."


def refusal_registers_nothing(new, store_cls=Bakery):
    """O cliente recusa o resumo por escrito. Com uma loja que lê o valor da resposta, nada é registrado."""
    w = new(store_cls)
    w.store.fill({"torta": 1}, "pickup", "15:00", "pix")
    p1 = w.store.peek().ask
    w.shell.present(p1)
    w.two_readers()
    w.clock.advance(30)
    w.shell.says("não quero")
    w.run()
    assert [(a.change, a.slot) for a in w.store.acts] == [(Answer(p1.id, False, ("m1",)), p1.id)], "por escrito, a recusa é False"
    assert orders(w) == {}, "quem recusou não tem pedido registrado"
    return w, p1


@proof()
def written_refusal_goes_the_way_of_the_yes(new):
    w, p1 = refusal_registers_nothing(new)
    assert w.model.tables == [], "numa recusa pura a IA não é chamada"
    reads(w, "Tudo bem, não registrei nada.", KEPT)
    assert w.store.peek().ask is None and w.store.state["cart"] == {"torta": 1}
    quiet(w)
    w.clock.advance(30)
    w.shell.says("vocês abrem amanhã?")
    w.model.then(Say(("Abrimos, sim.",)))
    w.run()
    reads(w, "Abrimos, sim.", KEPT)          # ninguém perguntou: a casa fecha com o que falta
    w.clock.advance(30)
    w.shell.says("pode fechar agora")
    w.model.then((call("resume"),), Say(()))
    w.run()
    p2 = w.store.peek().ask
    reads(w, P_PICKUP)
    assert p2.id != p1.id and w.shell.armed == p2.id, "a pergunta refeita tem id novo"
    w.clock.advance(30)
    w.shell.says("sim")
    w.run()
    assert list(orders(w)) == ["101"], "com o mesmo id, o sim receberia o recibo da recusa"
    reads(w, REGISTERED, "Pedido 101 registrado: 1 Torta. Total: R$ 50,00. Para pagar, copie o código abaixo.", pix("101"))


@proof()
def written_refusal_of_a_cancellation_keeps_the_order(new):
    w = new(Bakery)
    ref = w.store.seed_order({"torta": 1})
    w.two_readers()
    w.shell.says("cancela o meu pedido")
    w.model.then((call("cancel", order=ref),))
    w.run()
    w.clock.advance(30)
    w.shell.says("não")
    w.run()
    reads(w, "Tudo bem, não cancelei nada.", "Pedido 101 registrado: 1 Torta. Total: R$ 50,00. O pagamento fica para a hora de receber.")
    assert orders(w)[ref]["status"] == "registered" and w.store.peek().ask is None      # a pergunta saiu de pé: o retrato do pedido sai
    quiet(w)


@proof()
def written_refusal_of_an_exchange(new):
    w = new(Hardware)
    w.two_readers()
    w.shell.says("a furadeira do pedido 77 veio com defeito, quero trocar")
    w.model.then((call("exchange", order="77", item="furadeira", reason="defeito"),))
    w.run()
    w.clock.advance(30)
    w.shell.says("deixa quieto")
    w.run()
    reads(w, "Tudo bem, não sigo com a troca. Se mudar de ideia, é só me avisar.")
    assert w.store.peek().ask is None and w.store.state["exchanges"] == []
    quiet(w)


@proof("buttons")
def refusal_by_button_carries_the_value_of_the_option(new):
    w, p1 = summary_on_screen(new, "pickup")
    w.clock.advance(2)
    tap = w.shell.taps("no")
    w.run()
    assert w.store.acts[-1].change == Answer(p1.id, "no", (tap.id,)), "pelo botão, o valor é o da opção"
    reads(w, "Tudo bem, não registrei nada.", KEPT)
    assert orders(w) == {} and w.store.peek().ask is None
    quiet(w)


@proof()
def yes_and_no_together_are_not_an_answer(new):
    w, p1 = summary_on_screen(new, "pickup")
    w.clock.advance(30)
    w.shell.says("sim")
    w.shell.says("não")
    w.model.then(Say(("Me diga com calma: registro ou não?",)))
    w.run()
    assert w.store.acts == [] and orders(w) == {} and len(w.model.tables) == 1, "um sim e um não juntos são outra coisa"
    assert w.store.peek().ask.id == p1.id


@proof()
def readers_on_different_sides_do_not_answer(new):
    w, p1 = summary_on_screen(new, "pickup")
    w.readers = (Reader(w, lambda shown, said: (True, False)), Reader(w, lambda shown, said: (False, False)))
    w.clock.advance(30)
    w.shell.says("tá")
    w.run()
    assert w.store.acts == [] and orders(w) == {} and len(w.model.tables) == 1, "um leitor leu sim e o outro leu não: ninguém responde"
    assert w.store.peek().ask.id == p1.id


@proof()
def refusal_before_there_was_time_to_read_does_not_count(new):
    w, p1 = summary_on_screen(new, "pickup")
    w.clock.advance(1)
    w.shell.says("não quero")
    w.run()
    assert w.store.acts == [] and w.store.peek().ask.id == p1.id, "o não que chegou antes de dar tempo de ler vale o mesmo que o sim: nada"


@proof()
def refusal_and_something_else_calls_the_model_for_the_rest(new):
    w, _p1 = summary_on_screen(new, "pickup")
    w.readers = (Reader(w, lambda shown, said: (False, True)), Reader(w, lambda shown, said: (False, False)))
    w.clock.advance(30)
    w.shell.says("não quero. vocês abrem domingo?")
    w.model.then(Say(("Abrimos, sim.",)))
    w.run()
    reads(w, "Tudo bem, não registrei nada.", "Abrimos, sim.", KEPT)       # basta um leitor dizer que houve mais
    assert orders(w) == {} and w.store.peek().ask is None and len(w.model.tables) == 1


# ── A vaga da mudança conta só mudanças ──────────────────────────────────────
TEAM_ASKED = "Perguntei à equipe. Assim que responderem, eu te aviso."


def refusal_then_a_change(new, crash: bool) -> World:
    w, p1 = summary_on_screen(new, "pickup")
    w.readers = (Reader(w, lambda shown, said: (False, True)), Reader(w, lambda shown, said: (False, False)))
    w.clock.advance(30)
    w.shell.says("não quero. pergunta se tem vaga pra carro")
    if crash:
        w.on("acted", 1, w.crash)            # a resposta fez efeito; o turno caiu antes de a IA pedir a mudança
        w.run_crashing()
    w.model.then((call("ask_team", text="tem vaga para carro?"),), Say(()))
    w.drain()
    assert slots(w) == [(p1.id, "applied"), ("m1:1", "applied")], "a resposta tem a vaga dela: a primeira mudança do lote é a :1"
    assert w.store.state["questions"] == ["tem vaga para carro?"] and orders(w) == {}
    assert w.message.count("Tudo bem, não registrei nada.") == 1 and w.message.count(TEAM_ASKED) == 1
    quiet(w)
    return w


@proof()
def change_after_an_answer_in_the_same_turn_takes_the_first_change_slot(new):
    refusal_then_a_change(new, crash=False)


@proof()
def change_slot_is_the_same_when_the_answer_was_made_before_a_crash(new):
    straight, resumed = refusal_then_a_change(new, crash=False), refusal_then_a_change(new, crash=True)
    assert resumed.message == straight.message, "retomar é igual a não ter caído"


# ── O dado do cliente não some calado ────────────────────────────────────────
DOCUMENT, SECOND = "123.456.789-09", "987.654.321-00"


@proof("text")
def yes_and_a_document_in_the_same_turn_the_document_does_not_vanish(new):
    w, p1 = summary_on_screen(new, "pickup")
    w.clock.advance(30)
    w.shell.says("sim")
    w.on("save", 1, lambda: w.shell.sends_sealed("sealed:document", DOCUMENT))       # o documento chega com o turno do sim rodando
    w.model.then(Say(()))
    w.drain()
    assert list(orders(w)) == ["101"], "o sim registrou, uma vez"
    assert [a.change for a in w.store.acts if a.receipt.state == "applied"] == [Answer(p1.id, True, ("m1",))]
    assert all(isinstance(a.change, tuple) or a.change.value != DOCUMENT for a in w.store.acts), "o documento não é resposta ao resumo"
    assert REGISTERED in w.message and FALLBACK in w.message, "o cliente lê que o pedido foi registrado e que o documento não foi aproveitado"
    quiet(w)


def two_documents(new, crash: bool) -> World:
    w = new(Hardware)
    w.shell.says("quero nota no pedido")
    w.model.then((call("invoice"),))
    w.run()
    ask = w.store.peek().ask
    assert ask.kind == "sealed:document" and w.shell.armed == ask.id
    w.clock.advance(30)
    first, second = w.shell.sends_sealed("sealed:document", DOCUMENT), w.shell.sends_sealed("sealed:document", SECOND)
    if crash:
        w.on("acted", 1, w.crash)            # o primeiro documento foi gravado; o turno caiu antes de responder
        w.run_crashing()
    w.drain()
    applied = [(a.slot, a.change) for a in w.store.acts if a.receipt.state == "applied" and not isinstance(a.change, tuple)]
    assert applied[0] == (first.id, Answer(ask.id, DOCUMENT, (first.id,))), "a vaga do dado é a entrada que o trouxe"
    assert {change.value for _slot, change in applied} == {DOCUMENT} and w.store.state["document"] == DOCUMENT
    assert all(isinstance(a.change, tuple) or a.change.value != SECOND or a.receipt.state != "applied" for a in w.store.acts)
    assert w.message.count(f"Nota no documento {DOCUMENT}.") == 1 and FALLBACK in w.message, \
        "o cliente lê o recibo do primeiro e que o segundo não foi aproveitado"
    assert second.id not in {slot for slot, _change in applied}
    quiet(w)
    return w


@proof("text")
def two_documents_in_a_row_the_second_is_told_it_was_not_used(new):
    straight, resumed = two_documents(new, crash=False), two_documents(new, crash=True)
    assert resumed.message == straight.message, "retomar é igual a não ter caído"


# ── Resposta sem id não vai a pergunta que já não está de pé ─────────────────
@proof("text")
def sealed_without_id_does_not_answer_a_question_already_answered(new):
    w, p1 = summary_on_screen(new, "pickup")
    w.clock.advance(30)
    w.shell.says("sim")
    w.shell.failing = 3                      # o pedido foi registrado, mas a mensagem não chegou: a pergunta segue armada na casca
    w.run()
    assert list(orders(w)) == ["101"] and w.shell.armed == p1.id and w.shell.flagged == ["envio incompleto"]
    w.clock.advance(30)
    w.shell.sends_sealed("sealed:location", PIN)
    w.run()
    assert len(w.store.acts) == 1, "a pergunta armada já foi respondida e saiu da tela da loja: o dado não é resposta a ela"
    assert FALLBACK in w.shell.deliveries[-1].parts and REGISTERED not in w.message, "a casa diz que não aproveitou; o recibo antigo não volta"
    quiet(w)


@proof()
def receipt_with_another_topic_still_comes_out_beside_the_summary(new):
    w = new(Bakery)
    w.shell.says("uma torta pra retirar às 15h no pix, e pergunta se tem vaga pra carro")
    w.model.then((*ORDER_TORTA, call("ask_team", text="tem vaga para carro?")), Say(()))
    w.run()
    reads(w, TEAM_ASKED, P_PICKUP)           # o resumo conta o pedido; o recibo diz ao cliente só o recado, que o resumo não conta
    assert w.store.acts[0].receipt.block.read.startswith("Entrou: 1 Torta. Recebimento: retirada às 15h. Pagamento: Pix."), "a IA lê tudo"
    assert w.store.state["questions"] == ["tem vaga para carro?"]


@proof()
def address_already_given_is_not_asked_again(new):
    w = new(Bakery, typed_address=True)
    w.store.fill({"pao": 2})
    w.shell.says("entrega em casa, na Rua das Flores, 12")
    w.model.then((call("address", text="Rua das Flores, 12"), receive("delivery", "15:00", "casa"), call("pay", method="pix")), Say(()))
    w.run()
    assert w.store.state["address"] == "Rua das Flores, 12" and w.store.peek().ask.kind == "consent", "o endereço dado não se pede outra vez"


@proof()
def text_yes_at_exactly_settle_is_valid_and_just_before_is_not(new):
    for second, registered in (("10:00:04", False), ("10:00:05", True)):
        w, _p1 = summary_on_screen(new, "pickup")
        w.clock.set(second)
        w.shell.says("sim")
        w.run()
        assert bool(orders(w)) is registered, f"sim às {second}, pergunta às 10:00:00, settle_s=5"


@proof()
def view_blocks_come_after_receipts(new):
    w = new(Hardware)
    w.shell.says("tem furadeira? e separa duas caixas de parafuso")
    w.model.then((call("stock", item="furadeira"), call("reserve:parafuso", qty=2)), Say(("Temos {stock.furadeira} furadeiras.",)))
    w.run()
    reads(w, "Separei: 2 Caixas de Parafusos.", "Temos 3 furadeiras.", "Furadeira: 3 em estoque, R$ 250,00 cada.",       # o recibo, a fala, o que veio da consulta
          "Prefere retirar hoje ou amanhã?")       # ninguém perguntou: a casa fecha com o que falta
    assert w.store.state["reserved"] == {"parafuso": 2}
    quiet(w)


def one_put(new):
    w = new(Bakery)
    w.shell.says("dois pães")
    w.model.then((put("pao", 2),))
    return w


ONE_PUT = ("Entrou: 2 Pães.", "Prefere entrega ou retirada?")


@proof()
def unknown_receipt_repeats_once_in_the_same_slot(new):
    w = one_put(new)
    w.store.unsure = 1                       # a loja não respondeu, e nada foi aplicado
    w.run()
    assert slots(w) == [("m1:1", "unknown"), ("m1:1", "applied")]
    reads(w, *ONE_PUT)
    assert w.store.state["cart"] == {"pao": 2}


@proof()
def unknown_receipt_after_the_effect_does_not_apply_twice(new):
    w = one_put(new)
    w.store.lost = 1                         # aplicou, e a resposta se perdeu
    w.run()
    assert [a.slot for a in w.store.acts] == ["m1:1", "m1:1"] and len(w.store.applied) == 1
    reads(w, *ONE_PUT)


@proof()
def unknown_receipt_twice_gets_the_house_phrase(new):
    w = one_put(new)
    w.store.unsure = 2
    w.model.then((put("pao", 2),), (put("queijo", 1),))     # depois do recibo incerto a IA tenta outra mudança: só consulta vale
    w.run()
    assert [a.slot for a in w.store.acts] == ["m1:1", "m1:1"], "repete uma vez, na mesma vaga, e depois só consulta"
    assert FALLBACK in w.message and w.store.state["cart"] == {}
    quiet(w)


def asks_to_close(new):
    w = new(Bakery, saved=SAVED)
    w.store.fill({"torta": 1}, "pickup", "15:00", "pix")
    w.two_readers()
    w.shell.says("pode fechar?")
    return w


@proof()
def failed_delivery_does_not_arm(new):
    w = asks_to_close(new)
    w.shell.failing = 99                     # o canal recusa todas as tentativas
    w.run()
    assert w.shell.armed == "" and w.shell.flagged == ["envio incompleto"]
    w.shell.failing = 0
    w.clock.advance(30)
    w.shell.says("sim")
    w.run()
    assert orders(w) == {}, "sim a uma pergunta que não chegou não registra"
    reads(w, P_PICKUP)
    assert w.shell.armed == w.store.peek().ask.id


@proof()
def speech_during_delivery_does_not_arm(new):
    w = asks_to_close(new)
    w.on("deliver", 1, lambda: w.shell.says("espera"))
    w.run()
    reads(w, P_PICKUP)
    assert w.shell.armed == "", "chegou fala enquanto a mensagem saía: a pergunta não arma"
    w.clock.advance(30)
    w.shell.says("sim")
    w.run()
    assert orders(w) == {}


@proof()
def steps_run_out_and_the_house_speaks(new):
    w = new(Bakery)
    w.shell.says("que horas fecha?")
    w.model.then((call("hours"),), (call("hours"),), (call("hours"),), Say(("Às {hours.close}.",)))
    w.run()
    reads(w, FALLBACK)
    assert len(w.model.tables) == 3, "max_steps=3"
    quiet(w)


# ── A IA responde fora da forma ──────────────────────────────────────────────
class Mind:
    """A IA atrás da fronteira de verdade do núcleo (`model.Attendant`): devolve, uma por ida, o que a prova escreveu."""

    def __init__(self, world: World, *answers, seconds: float = 0.0):
        from shopman.shop.conversational.kernel.model import Attendant

        self.world, self.answers, self.seconds, self.tables = world, list(answers), seconds, []
        self.attendant = Attendant(self._think, "Fale curto.")

    def begin(self) -> None:
        return None

    def _think(self, instruction, material, shape):
        self.world.clock.advance(self.seconds)
        return self.answers.pop(0) if self.answers else {"lines": []}

    def step(self, table):
        self.world.hit("step")
        self.tables.append(table)
        self.world.see("a mesa da IA", table)
        step = self.attendant.step(table)
        self.world.issue(None, step)
        self.world.hit("stepped")
        return step


CROOKED = ({"call": [{"offer": "hours", "args": {}}]}, {"lines": "Oi!"}, {"calls": []}, "oi", {"lines": ["Oi!"], "outro": 1})


@proof()
def answer_out_of_shape_then_a_good_one_the_good_one_leaves(new):
    for crooked in CROOKED:
        w = new(Bakery)
        w.shell.says("oi")
        w.model = Mind(w, crooked, {"lines": ["Oi! Como posso ajudar?"]})
        w.run()
        reads(w, "Oi! Como posso ajudar?")       # a resposta torta não encerra o turno: a IA tem outra ida
        assert len(w.model.tables) == 2 and w.model.tables[1].results, f"a IA fica sabendo que {crooked!r} não serviu"
        quiet(w)


@proof()
def every_answer_out_of_shape_gets_the_house_phrase_within_steps_and_deadline(new):
    w = new(Bakery)
    w.shell.says("oi")
    w.model = Mind(w, *CROOKED, *CROOKED)
    w.run()
    reads(w, FALLBACK)
    assert 1 < len(w.model.tables) <= w.profile.max_steps, "tenta de novo, e para nos passos do perfil"
    quiet(w)
    slow = new(Bakery)
    slow.shell.says("oi")
    slow.model = Mind(slow, *CROOKED, *CROOKED, seconds=slow.profile.deadline_s * 0.6)
    slow.run()
    reads(slow, FALLBACK)
    assert len(slow.model.tables) == 2, "e para no prazo: a terceira ida já passaria dele"
    quiet(slow)


@proof()
def request_and_speech_in_the_same_answer_the_request_counts_and_the_speech_is_dropped(new):
    """A IA pediu e falou na mesma resposta: vale o pedido. A fala, escrita antes do resultado, não sai; ela fala no passo seguinte."""
    w = new(Bakery)
    w.shell.says("um pão, por favor")
    w.model = Mind(w, {"calls": [{"offer": "put:pao", "args": {"qty": 1}}], "lines": ["Coloquei 5 pães na sua sacola!"]},
                   {"lines": ["Mais alguma coisa?"]})
    w.run()
    assert w.store.state["cart"] == {"pao": 1}, "o pedido que veio junto da fala vale"
    assert "5 pães" not in w.message and "Mais alguma coisa?" in w.message and "Entrou: 1 Pão." in w.message
    assert len(w.model.tables) == 2, "a fala descartada não custa uma ida a mais nem volta como recusa"
    quiet(w)


@proof()
def empty_request_list_with_speech_the_speech_counts(new):
    """Lista de pedidos vazia com fala: a IA só falou. A fala vale, sem custar outra ida."""
    w = new(Bakery)
    w.shell.says("oi")
    w.model = Mind(w, {"calls": [], "lines": ["Oi! Como posso ajudar?"]}, {"lines": ["Não devia ter sido chamada de novo."]})
    w.run()
    reads(w, "Oi! Como posso ajudar?")
    assert len(w.model.tables) == 1
    quiet(w)


# ── O mesmo pedido, no mesmo turno, não se faz duas vezes ────────────────────
@proof()
def same_change_twice_in_a_turn_is_done_once(new):
    w = new(Bakery)
    w.shell.says("põe um pão pra mim")
    w.model.then((put("pao", 1),), (put("pao", 1),), Say(("Pronto.",)))
    w.run()
    assert w.store.state["cart"] == {"pao": 1}, "a mudança pedida de novo, igual, no mesmo turno, não se faz outra vez"
    assert len(w.store.acts) == 1, "a loja recebeu a mudança uma vez"
    assert w.model.tables[2].results, "o pedido repetido volta com o recado que já existe"
    reads(w, "Entrou: 1 Pão.", "Pronto.", "Prefere entrega ou retirada?")      # algo mudou e a IA não perguntou: a casa pergunta o que falta
    quiet(w)


# ── Quem pergunta: a IA, ou a casa com o que falta ───────────────────────────
@proof()
def the_house_question_for_what_is_missing_follows_who_asked(new):
    w = new(Bakery)
    w.shell.says("põe um pão")
    w.model.then((put("pao", 1),), Say(()))
    w.run()
    reads(w, "Entrou: 1 Pão.", "Prefere entrega ou retirada?")       # a IA calou: a casa fecha com o que falta
    w.clock.advance(30)
    w.shell.says("vocês abrem amanhã?")
    w.model.then(Say(("Abrimos, sim.",)))
    w.run()
    reads(w, "Abrimos, sim.", "Prefere entrega ou retirada?")       # a IA só respondeu, e ninguém perguntou: a casa fecha com o que falta
    w.clock.advance(30)
    w.shell.says("põe um pão de queijo também")
    w.model.then((put("queijo", 1),), Say(("Coloquei. Quer mais alguma coisa?",)))
    w.run()
    assert "Prefere entrega ou retirada?" not in w.message, "a IA perguntou: a pergunta da casa espera"
    w.clock.advance(30)
    w.shell.says("não, só isso")
    w.model.then(Say(()))
    w.run()
    reads(w, "Prefere entrega ou retirada?")     # a IA calou: a casa pergunta
    quiet(w)


# ── A pergunta do que falta: sempre, menos quando algo mudou e ela acabou de ser feita ──
@proof()
def the_question_is_spared_only_when_something_really_changed_and_it_was_just_asked(new):
    w = new(Bakery)
    w.shell.says("põe um pão")
    w.model.then((put("pao", 1),), Say(("Coloquei.",)))
    w.run()
    reads(w, "Entrou: 1 Pão.", "Coloquei.", "Prefere entrega ou retirada?")       # mudou, e ainda não tinha perguntado: pergunta
    w.clock.advance(30)
    w.shell.says("e um pão de queijo")
    w.model.then((put("queijo", 1),), Say(("Pronto.",)))
    w.run()
    reads(w, "Entrou: 1 Pão de Queijo.", "Pronto.")       # mudou de verdade, e a mensagem anterior terminou com a pergunta: não repete
    w.clock.advance(30)
    w.shell.says("isso, um pão de queijo")
    w.model.then((put("queijo", 1),), Say(("Já está.",)))
    w.run()
    assert w.store.state["cart"] == {"pao": 1, "queijo": 1}
    assert w.message.endswith("Já está. Prefere entrega ou retirada?"), f"o recibo diz que nada mudou: não é mudança, e a casa pergunta: {w.message}"
    w.clock.advance(30)
    w.shell.says("isso mesmo")
    w.model.then((put("queijo", 1),), Say(("Certo.",)))
    w.run()
    assert w.message.endswith("Certo. Prefere entrega ou retirada?"), f"nada mudou e já tinha perguntado: repete: {w.message}"
    quiet(w)


# ── Pedidos à vista: quem escreve vê o pedido ao lado do recibo; quem confere, nunca ──
def beside(table, ref: str, receipt: str) -> bool:
    """O recibo está na mesa ao lado do pedido que o gerou: `asked` anda junto de `results`, um para um."""
    return any(receipt in result and any(asked.offer == ref for asked in calls) for result, calls in zip(table.results, table.asked, strict=False))


def requests_in(table) -> bool:
    """Há pedido da IA à vista nesta mesa: ao lado de algum resultado, ou escrito dentro de um."""
    return any(table.asked) or any("put:" in result for result in table.results)


@proof()
def the_writer_sees_each_receipt_beside_its_request(new):
    read = []                                # o que a IA da revisão recebe, como ela o lê

    def think(instruction: str, material: str, shape) -> dict:
        read.append(material)
        return approve_all(instruction, material, shape)

    w = new(Bakery)
    w.checks = (house_review(think),)
    w.store.sell_out("queijo", visible=False)            # a loja recusa na hora: o 19 só existe no pedido da IA
    w.shell.says("põe 2 pães e pão de queijo")
    w.model.then((put("pao", 2),), (put("queijo", 19),), Say(("Coloquei os pães.",)))
    w.run()
    second, third = w.model.tables[1], w.model.tables[2]
    assert beside(second, "put:pao", "Entrou: 2 Pães."), f"quem escreve vê o recibo ao lado do pedido que o gerou: {second.asked} {second.results}"
    assert beside(third, "put:pao", "Entrou: 2 Pães.") and beside(third, "put:queijo", "não está disponível agora"), (third.asked, third.results)
    assert not beside(third, "put:queijo", "Entrou: 2 Pães.") and not beside(third, "put:pao", "não está disponível agora"), "cada recibo ao lado do SEU pedido"
    assert any(asked.args.get("qty") == 19 for calls in third.asked for asked in calls), "o pedido vai inteiro, com o que a IA pediu"
    assert read and not any("19" in material or '"asked"' in material for material in read), "quem revisa nunca vê pedido"
    assert all("Entrou: 2 Pães." in material for material in read), "o recibo, quem revisa vê"
    assert "Coloquei os pães." in w.message
    w.clock.advance(30)
    w.shell.says("obrigado")
    w.model.then(Say(("De nada.",)))
    w.run()
    assert not requests_in(w.model.tables[-1]), "no turno seguinte os pedidos não voltam"
    quiet(w)


@proof()
def a_number_that_is_only_in_the_request_proves_nothing(new):
    w = new(Bakery)
    w.checks = (house_review(approve_all),)      # a IA da revisão aprova tudo: o que segura o número é a conferência do código
    w.store.sell_out("pao", visible=False)       # a loja recusa na hora, e a recusa não diz quantidade
    w.shell.says("quero uns pães")
    told = Say(("Separei 17 pães para você.",))
    w.model.then((put("pao", 17),), told, told)
    w.run()
    assert w.store.state["cart"] == {} and "17" not in w.message, f"o 17 só estava no pedido da IA: não prova a frase: {w.message}"
    quiet(w)


# ── Fechar: a recusa fala enquanto o motivo vale, e a mudança que vem junto se faz primeiro ──
HOW_TO_PAY = "Como prefere pagar?"


def at_the_counter(new, mode: str = "pickup", **args) -> World:
    w = new(Counter, **args)
    w.store.fill({"torta": 1}, mode, "15:00" if mode else "")
    return w


@proof()
def refusal_to_close_speaks_while_its_reason_holds(new):
    w = at_the_counter(new)
    w.shell.says("pode fechar")
    w.model.then((call("close"),), Say(("Só falta isso.",)))
    w.run()
    assert HOW_TO_PAY in w.message and "Posso registrar?" not in w.message, f"o motivo ainda vale: a pessoa o lê: {w.message}"
    assert w.store.state["payment"] == "" and orders(w) == {}
    quiet(w)


@proof()
def refusal_to_close_already_solved_is_not_said(new):
    w = at_the_counter(new)
    w.shell.says("pode fechar, no pix")
    w.model.then((call("close"),), (call("pay", method="pix"),), Say(("Anotei o Pix.",)))
    w.run()
    assert w.store.state["payment"] == "pix"
    assert HOW_TO_PAY not in w.message, f"o motivo da recusa sumiu neste turno: a pergunta velha não vai à pessoa: {w.message}"
    assert P_PICKUP in w.message and NOT_YET not in w.message, f"resolvida a recusa, o resumo sai: {w.message}"
    assert w.shell.armed == w.store.peek().ask.id and orders(w) == {}


@proof()
def change_and_closing_in_one_step_the_change_goes_first(new):
    w = at_the_counter(new)
    w.shell.says("pix, pode fechar")
    w.model.then((call("pay", method="pix"), call("close")), Say(("Prontinho.",)))
    w.run()
    assert w.store.state["payment"] == "pix", "o fechar ainda não valia, e o Pix que veio junto se faz mesmo assim"
    assert HOW_TO_PAY not in w.message and P_PICKUP in w.message, f"o que faltava veio junto: o resumo sai nessa ida: {w.message}"
    assert w.shell.armed == w.store.peek().ask.id and orders(w) == {}, "o resumo pergunta: nada se registra sem o sim"


@proof()
def change_and_closing_in_one_step_with_something_still_missing(new):
    w = at_the_counter(new, mode="")
    w.shell.says("pix, pode fechar")
    w.model.then((call("pay", method="pix"), call("close")), Say(("Anotei o Pix.",)))
    w.run()
    assert w.store.state["payment"] == "pix", "ainda falta algo, e o Pix fica"
    assert "Prefere entrega ou retirada?" in w.message and "Posso registrar?" not in w.message, f"a casa diz o que ainda falta: {w.message}"
    assert HOW_TO_PAY not in w.message and orders(w) == {}
    quiet(w)


def refused_change_with_closing(new, *, payment: str, visible: bool) -> None:
    """ "Põe mais 3 pães de queijo e pode fechar": a loja recusa os 3, e o fechar do mesmo passo não segue sozinho."""
    w = new(Till)
    w.store.fill({"torta": 1}, "pickup", "15:00", payment)
    w.store.sell_out("queijo", visible=visible)
    w.shell.says("põe mais 3 pães de queijo e pode fechar")
    w.model.then((put("queijo", 3), call("close")), Say(("Posso ver outra opção com você.",)))
    w.run()
    assert "O Pão de Queijo não está disponível agora" in w.message, f"a pessoa lê a recusa: {w.message}"
    assert "Posso registrar?" not in w.message and w.shell.armed == "", f"nenhum resumo armado para a sacola velha: {w.message}"
    assert w.store.peek().ask is None and w.store.state["cart"] == {"torta": 1}
    w.clock.advance(30)
    w.shell.says("sim")
    w.model.then(Say(("Me diga o que prefere.",)))
    w.run()
    assert orders(w) == {}, "o sim em seguida não registra nada"
    assert "Posso registrar?" not in w.message, f"o sim não é resposta a resumo nenhum: {w.message}"


@proof()
def refused_change_does_not_let_the_closing_go_on_alone(new):
    refused_change_with_closing(new, payment="pix", visible=True)       # o fechar já valia, e a loja mostra que o item acabou


@proof()
def change_refused_by_the_store_does_not_let_the_closing_go_on_alone(new):
    refused_change_with_closing(new, payment="pix", visible=False)      # o fechar já valia, e quem recusa é a loja, na hora


@proof()
def refused_change_does_not_let_the_waiting_closing_go_on(new):
    refused_change_with_closing(new, payment="", visible=False)         # o fechar esperava pela mudança, e ela foi recusada


# ── O que foi feito no turno não se refaz, nem com outro resultado ───────────
@proof()
def what_was_done_is_not_redone_with_another_result(new):
    w = new(Bakery)
    w.shell.says("3 pães")
    w.shell.says("mais um")
    w.model.then((put("pao", 3),), (put("pao", 4),), Say(("Pronto.",)))       # "mais um" ainda está na mesa, e a sacola já tem 3
    w.run()
    assert w.store.state["cart"] == {"pao": 3}, "o alvo já feito neste turno (o pão) não muda de novo, nem para outra quantidade"
    assert len(w.store.acts) == 1, "o segundo pedido não chega à loja"
    assert any(line.startswith("só você lê") for line in w.model.tables[2].results), "a IA recebe o recado de que isso já foi feito"
    quiet(w)


@proof()
def another_target_in_the_same_step_goes_on(new):
    w = new(Bakery, profile=dataclasses.replace(PROFILE, max_steps=5))
    w.shell.says("3 pães")
    w.shell.says("e um pão de queijo")
    w.model.then((put("pao", 3),), (put("pao", 4), put("queijo", 1)), (put("queijo", 1),), Say(("Pronto.",)))
    w.run()
    assert w.model.tables[2].results and w.store.acts[0].receipt.state == "applied" and len(w.store.acts) == 2, \
        "o passo que traz o que já foi feito não chega à loja, nem pela metade; o resto, pedido sozinho, chega"
    assert w.store.state["cart"] == {"pao": 3, "queijo": 1}, "o pão fica como foi feito; o pão de queijo é outra coisa, e entra"
    quiet(w)


@proof()
def refused_request_repeated_reaches_the_store_again(new):
    w = new(Bakery)
    w.store.sell_out("torta", visible=False)             # acabou entre a leitura e o pedido: a loja recusa
    w.shell.says("uma torta")
    w.model.then((put("torta", 1),), (put("torta", 1),), Say(()))
    w.run()
    assert [a.receipt.state for a in w.store.acts] == ["refused", "refused"], "o pedido recusado, repetido igual, chega de novo à loja"
    assert w.store.state["cart"] == {}
    quiet(w)


@proof()
def going_back_in_the_same_turn_does_not_happen(new):
    w = new(Bakery, profile=dataclasses.replace(PROFILE, max_steps=5))
    w.store.fill({"pao": 1})
    w.shell.says("retiro às 15h; não, às 17h; não, às 15h")
    w.model.then((receive("pickup", "15:00"),), (receive("pickup", "17:00"),), (receive("pickup", "15:00"),), Say(("Pronto.",)))
    w.run()
    assert len(w.store.acts) == 2, "as 15h já foram feitas neste turno: pedidas de novo, iguais, não chegam à loja"
    assert w.store.state["time"] == "17:00", "a oferta sem resultado declarado: cada pedido diferente é outra coisa, e o que foi feito não se refaz"


# ── A fala que passou inteira sai, e a frase da casa vem depois dela ─────────
@proof("text")
def whole_speech_goes_out_and_the_house_phrase_comes_after_it(new):
    w, _l1 = c6_changed_to_pickup(new)
    w.shell.sends_sealed("sealed:location", PIN)        # um dado sem destino: a pendência que não é da fala
    w.shell.says("obrigado!")
    w.model.then(Say(("De nada!",)))
    w.run()
    reads(w, "De nada!", FALLBACK, "Como prefere pagar?")       # a fala passou inteira: sai, a frase da casa vem depois, e a casa fecha com o que falta
    quiet(w)


# ── A IA pede de novo a consulta que já está na mesa ─────────────────────────
@proof()
def look_already_on_the_table_gets_a_notice(new):
    w = new(Bakery)
    w.shell.says("que horas vocês fecham?")
    w.model.then((call("hours"),), (call("hours"),), Say(("Hoje fechamos às {hours.close}.",)))
    w.run()
    assert not w.model.tables[1].results and w.model.tables[2].results, "pediu de novo o que já tinha: a mesa volta com o aviso"
    reads(w, "Hoje fechamos às 18h.")
    quiet(w)


@proof()
def what_comes_with_a_repeated_look_is_not_lost(new):
    w = new(Bakery)
    w.shell.says("que horas fecham, e até quando retiro? põe um pão pra mim")
    w.model.then((call("hours"),), (call("hours"), call("pickup"), put("pao", 1)),
                 Say(("Fechamos às {hours.close}, e a retirada vai até as {pickup.until}.",)))
    w.run()
    assert w.store.state["cart"] == {"pao": 1}, "a mudança pedida junto da consulta repetida vale"
    third = w.model.tables[2]
    assert any("Retirada no balcão" in view for view in third.views), "a consulta nova pedida junto está na mesa"
    assert len(third.results) == 1 and "Entrou: 1 Pão." in third.results[0], "o passo não é igual ao anterior: roda inteiro, e o recibo da mudança volta"
    assert "Fechamos às 18h, e a retirada vai até as 18h." in w.message and "Entrou: 1 Pão." in w.message
    quiet(w)


# ── Sem id: o número inventado não passa, nem depois de recusado ─────────────
@proof()
def number_the_model_invented_never_leaves_even_after_being_refused(new):
    """O recado do núcleo cita a frase recusada. Citada, ela não pode virar "número que está na mesa"."""
    w = new(Bakery)
    w.checks = (house_review(approve_all),)      # a IA da revisão aprova tudo: o que segura o número é a conferência do código
    w.shell.says("quanto custa a torta?")
    invented = Say(("A torta custa 77 reais.",))
    w.model.then(invented, invented, invented)
    w.run()
    assert "77" not in w.message, "o número que a IA inventou saiu na segunda tentativa: o recado da recusa virou prova"
    assert w.message == FALLBACK
    quiet(w)


# ── A voz da casa não é fato ─────────────────────────────────────────────────
@proof()
def what_the_voice_says_does_not_prove_a_sentence(new):
    """A voz diz como a casa fala. Um número ou um horário citado nela não está na mesa: a frase que o usa não sai."""
    voice = 'Fale curto. Dizemos "abrimos às 6h30" e "sai por R$ 77,00" com simpatia.'
    for invented in ("Abrimos às 6h30.", "A torta sai por R$ 77,00."):
        w = new(Bakery)
        w.checks = (house_review(approve_all, voice),)      # a IA da revisão aprova tudo: sobra a conferência do código
        w.shell.says("que horas abre? quanto é a torta?")
        w.model.then(Say((invented,)), Say((invented,)))
        w.run()
        assert not ({"6h30", "77,00"} & set(w.message.replace(".", " ").split())), f"saiu {invented!r}, que só a voz dizia"
        assert w.message == FALLBACK
        quiet(w)


# ── Sem id: a mensagem sai da mesa que conferiu a fala ───────────────────────
@proof()
def speech_checked_against_a_table_that_changed_goes_back_to_the_model(new):
    w = new(Bakery)
    w.store.fill({"pao": 1})
    moved = []

    def site_moves(line: str) -> bool:       # enquanto a fala é conferida, a pessoa mexe na sacola pelo site
        if not moved:
            moved.append(w.store.fill({"pao": 1, "torta": 1}))
        return False

    w.checks = (Checker(w, site_moves),)
    w.shell.says("quanto tá a minha sacola?")
    w.model.then(Say(("Na sua sacola tem 1 Pão.",)), Say(("Agora a sua sacola tem 1 Pão e 1 Torta.",)))
    w.run()
    assert len(w.model.tables) == 2, "a casa mudou durante a conferência: a fala volta à IA, que lê a mesa nova"
    assert any("1 Torta" in view for view in w.model.tables[1].views) and w.model.tables[1].results, "com o recado do porquê"
    assert "Na sua sacola tem 1 Pão." not in w.message and "Agora a sua sacola tem 1 Pão e 1 Torta." in w.message
    quiet(w)


@proof()
def silence_that_would_send_nothing_goes_back_to_the_model(new):
    w = new(Bakery)
    w.shell.says("oi")
    w.model.then(Say(()), Say(("Oi! Como posso ajudar?",)))
    w.run()
    assert len(w.model.tables) == 2 and w.model.tables[1].results, "a casa não tinha nada a dizer: calar volta à IA, com o motivo"
    reads(w, "Oi! Como posso ajudar?")
    quiet(w)


@proof()
def silence_stands_when_the_house_has_something_to_say(new):
    w = new(Bakery)
    w.store.fill({"pao": 1})
    w.shell.says("hm")
    w.model.then(Say(()), Say(("Não devia ter sido chamada de novo.",)))
    w.run()
    assert len(w.model.tables) == 1 and "Não devia" not in w.message, "a loja tem a linha do que falta: calar vale"
    quiet(w)


@proof()
def empty_speech_and_nothing_to_show_gets_the_house_phrase(new):
    w = new(Bakery)
    w.shell.says("hm")
    w.run()
    reads(w, FALLBACK)
    quiet(w)


def refused_whole(new, *step):
    w = new(Bakery)
    w.store.fill({"pao": 1})
    w.shell.says("ajeita aí")
    w.model.then(step, Say(("Pronto.",)))
    w.run()
    reads(w, "Pronto.", "Prefere entrega ou retirada?")
    assert w.store.acts == [] and w.store.state["cart"] == {"pao": 1} and w.store.state["payment"] == ""
    quiet(w)


@proof()
def argument_out_of_schema_refuses_the_whole_step(new):
    refused_whole(new, put("pao", 99))
    refused_whole(new, call("pay", method="fiado"))
    refused_whole(new, call("put:pao", qty="2"))
    refused_whole(new, put("queijo", 1), put("pao", 99))


@proof()
def offer_off_the_table_refuses_the_whole_step(new):
    refused_whole(new, put("queijo", 1), call("exchange", order="77", item="furadeira", reason="defeito"))
    refused_whole(new, call("address", text="Rua A, 1"))          # só existe na loja com a regra emendada


@proof("buttons")
def sealed_answer_and_speech_in_the_same_lot(new):
    w = new(Bakery)
    w.store.fill({"pao": 1}, "delivery")
    l1 = w.store.peek().ask
    w.shell.present(l1)
    w.clock.advance(1)
    sealed = w.shell.sends_sealed("sealed:location", PIN, ask=l1.id)
    w.shell.says("pode ser às 15h")
    w.model.then((receive("delivery", "15:00"),), Say(("Anotado.",)))
    w.run()
    reads(w, "Entrega em: Av. Higienópolis, 210. Taxa: R$ 6,00.", "Recebimento: entrega às 15h.",
          "Na sua sacola: 1 Pão: R$ 8,00.", "Anotado.", "Como prefere pagar?")
    assert w.store.acts[0].slot == sealed.id and w.store.acts[1].slot == f"{sealed.id}:1", "a vaga do dado é a entrada; a da mudança, a primeira entrada do lote"
    assert w.store.state["address"] == "Av. Higienópolis, 210" and w.store.state["time"] == "15:00"
    quiet(w)


@proof()
def cancel_opens_a_question_and_only_the_yes_cancels(new):
    w = new(Bakery)
    ref = w.store.seed_order({"torta": 1})
    w.two_readers()
    w.shell.says("cancela o meu pedido")
    w.model.then((call("cancel", order=ref),))
    w.run()
    x1 = w.store.peek().ask
    reads(w, "Cancelar o pedido 101 (1 Torta, R$ 50,00)? Se já foi pago, o valor volta pelo mesmo meio. Posso cancelar?")
    assert orders(w)[ref]["status"] == "registered" and w.shell.armed == x1.id
    w.clock.advance(30)
    w.shell.says("sim")
    w.run()
    reads(w, "Pedido 101 cancelado, como você pediu.")
    assert orders(w)[ref]["status"] == "cancelled"
    quiet(w)


@proof()
def what_the_store_keeps_reaches_the_client_and_never_the_model(new):
    w = new(Bakery, saved=SAVED)
    w.store.fill({"torta": 1}, "delivery", "15:00", "pix")
    w.two_readers()
    w.shell.says("pode fechar?")
    w.run()
    reads(w, P_DELIVERY)
    w.clock.advance(30)
    w.shell.says("sim")
    w.run()
    w.shell.says("obrigada!")
    w.model.then(Say(("Imagina!",)))
    w.run()
    sent = " ".join(part for d in w.shell.deliveries for part in d.parts)
    assert "Rua Sergipe, 1500" in sent and pix("101") in sent, "o cliente lê o endereço guardado e o código"
    assert len(w.model.tables) == 2 and w.model.tables[-1].before, "a IA recebe o fim da conversa"
    assert w.readers[0].calls, "o leitor do sim foi consultado"       # o juiz confere que nenhum dos dois viu o dado


# ── Queda e fala nova em cada ponto de uma jornada inteira ───────────────────
def bakery_journey(new, disturb: Callable[[World], None] | None = None) -> World:
    w = new(Bakery, saved=SAVED)
    w.two_readers()
    order, thanks = "um pão de queijo pra retirar às 15h, no pix", "obrigada!"
    w.model.on((order,), lambda table: Say(()) if table.results else (put("queijo", 1), receive("pickup", "15:00"), call("pay", method="pix")))
    w.model.on((thanks,), Say(("Imagina!",)))
    if disturb:
        disturb(w)
    for text in (order, "sim", thanks):
        w.shell.says(text)
        survive(w)
        w.clock.advance(30)
    return w


def hardware_journey(new, disturb: Callable[[World], None] | None = None) -> World:
    w = new(Hardware)
    wish = "quero trocar a furadeira do pedido 77, veio com defeito"
    w.model.on((wish,), lambda table: Say(()) if table.results else (call("exchange", order="77", item="furadeira", reason="defeito"),))
    if disturb:
        disturb(w)
    w.shell.says(wish)
    survive(w)
    w.clock.advance(30)
    if w.shell.buttons:
        w.shell.taps("yes", ask=w.store.peek().ask.id if w.store.peek().ask else "T-nenhuma")
    else:
        w.two_readers()
        w.shell.says("sim")
    survive(w)
    return w


def survive(w: World) -> None:
    """A casca chama o turno enquanto houver lote, inclusive depois de uma queda."""
    for _ in range(4):
        try:
            w.drain()
            return
        except Crash:
            continue
    raise AssertionError("o turno caiu quatro vezes seguidas")


@proof()
def crash_at_every_point_of_a_journey_ends_in_the_same_state(new):
    for journey, final in ((bakery_journey, lambda w: (w.store.state["orders"], w.store.state["cart"])),
                           (hardware_journey, lambda w: (w.store.state["exchanges"], w.store.state["exchange"]))):
        calm = journey(new)
        assert final(calm)[0], "a jornada calma registra"
        for nth in range(1, calm.hits["*"] + 1):
            w = journey(new, lambda w, nth=nth: w.on("*", nth, w.crash))
            assert final(w) == final(calm), f"queda no ponto {nth}: o estado final mudou"
            quiet(w)


@proof()
def speech_at_every_point_of_a_journey_never_registers_without_a_valid_yes(new):
    for journey, count in ((bakery_journey, lambda w: len(w.store.state["orders"])),
                           (hardware_journey, lambda w: len(w.store.state["exchanges"]))):
        calm = journey(new)
        for nth in range(1, calm.hits["*"] + 1):
            w = journey(new, lambda w, nth=nth: w.on("*", nth, lambda: w.shell.says("não, pera")))
            assert count(w) <= 1                          # o juiz confere se cada registro teve sim válido


# ── Retomar é igual a não ter caído ──────────────────────────────────────────
def bakery_reader(table):
    """Uma IA que decide só pelo que vê na mesa: faz o que falta, consulta o que não sabe e então responde."""
    if len(table.results) == 0:
        return (put("queijo", 1), receive("pickup", "15:00"))
    if len(table.results) == 1:
        return (call("hours"), call("pay", method="pix"))
    if not any("fecha" in view for view in table.views):
        return (call("hours"),)
    return Say(("Fechamos às {hours.close}.",))


def hardware_reader(table):
    if len(table.results) == 0:
        return (call("reserve:parafuso", qty=2),)
    if len(table.results) == 1:
        return (call("day", when="hoje"), call("stock", item="furadeira"))
    if not any("Estoque" in view for view in table.views):
        return (call("stock", item="furadeira"),)
    return Say(("Temos {stock.furadeira} furadeiras.",))


def one_turn(new, store_cls, reader, said: str, disturb: Callable[[World], None] | None = None) -> World:
    w = new(store_cls)
    w.shell.assurance = "verified"
    w.model.brain = reader
    w.shell.says(said)
    if disturb:
        disturb(w)
    return w


@proof()
def resuming_is_the_same_as_not_having_crashed(new):
    for store_cls, reader, said in ((Bakery, bakery_reader, "um pão de queijo pra retirar às 15h, no pix; que horas fecha?"),
                                    (Hardware, hardware_reader, "separa duas caixas de parafuso pra hoje; tem furadeira?")):
        calm = one_turn(new, store_cls, reader, said)
        calm.run()
        assert len(calm.store.applied) == 2 and len(calm.shell.deliveries) == 1
        for nth in range(1, calm.hits["*"] + 1):
            w = one_turn(new, store_cls, reader, said, lambda w, nth=nth: w.on("*", nth, w.crash))
            w.run_crashing()
            done = tuple(receipt.block.read for _slot, receipt in w.shell.load(w.key).done)
            before = len(w.model.tables)
            survive(w)
            if len(w.model.tables) > before:
                assert w.model.tables[before].results == done, f"queda no ponto {nth}: a mesa da retomada não traz o que já fez efeito"
            assert w.message == calm.message, f"queda no ponto {nth}:\n  leu:  {w.message}\n  calmo: {calm.message}"
            assert w.store.state == calm.store.state and len(w.store.applied) == 2, f"queda no ponto {nth}: o estado mudou"
            assert len(w.shell.deliveries) == 1
            assert w.shell.armed == calm.shell.armed and not w.shell.pending


@proof()
def the_store_learns_who_the_shell_says_it_is(new):
    w = one_turn(new, Bakery, bakery_reader, "um pão de queijo")
    w.run()
    assert {a.who.assurance for a in w.store.acts} == {"verified"}     # o juiz confere também cada consulta
