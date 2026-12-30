"""As lojas e a casca falsas cumprem o que o contrato pede delas; sem isso as provas não provariam nada."""
from shopman.shop.conversational.kernel.contracts import Answer, Ask, Block, Out, Party

from .bakery import Bakery
from .conversations import PIN, SAVED, put, receive
from .hardware import Hardware
from .world import World, call


def bakery(**args) -> World:
    return World(None, Bakery, **args)


def who(w: World) -> Party:
    return Party(w.key, "anonymous", w.shell.rev)


def test_same_slot_returns_the_first_applied_receipt_whatever_is_asked():
    w = bakery()
    first = w.store.act(who(w), (put("pao", 2),), slot="m1:1")
    again = w.store.act(who(w), (put("pao", 9), put("queijo", 1)), slot="m1:1")
    assert again is first and first.state == "applied" and w.store.state["cart"] == {"pao": 2}


def test_refusal_does_not_take_the_slot_and_changes_nothing():
    w = bakery()
    w.store.fill({"pao": 1})
    w.store.sell_out("torta", visible=False)
    refused = w.store.act(who(w), (put("pao", 0), put("torta", 1)), slot="m1:1")
    assert refused.state == "refused" and w.store.state["cart"] == {"pao": 1}, "tudo ou nada"
    assert w.store.act(who(w), (put("pao", 3),), slot="m1:1").state == "applied"


def test_stale_rev_is_refused_inside_the_store():
    w = bakery()
    stale = who(w)
    w.shell.says("oi")
    assert w.store.act(stale, (put("pao", 1),), slot="m1:1").state == "refused" and w.store.state["cart"] == {}


def test_store_refuses_what_it_does_not_offer():
    w = bakery()
    for change in ((put("pao", 99),), (call("exchange", order="77", item="furadeira", reason="defeito"),),
                   (call("address", text="Rua A, 1"),), (call("hours"),)):
        assert w.store.act(who(w), change, slot="m1:1").state == "refused"


def test_summary_id_is_closed_over_everything_and_valid_once():
    w = bakery(saved=SAVED)
    w.store.fill({"torta": 1}, "pickup", "15:00", "pix")
    p1 = w.store.peek().ask
    assert p1.kind == "consent" and "leite" not in p1.block.text and "ovo" not in p1.block.text, "alergênico não entra no resumo"
    for change in (receive("delivery"), receive("pickup", "17:00"), call("pay", method="card"), put("torta", 2), put("pao", 1)):
        other = bakery(saved=SAVED)
        other.store.fill({"torta": 1}, "pickup", "15:00", "pix")
        other.store.act(who(other), (change,), slot="m1:1")
        assert other.store.peek().ask.id != p1.id, change
    w.store.act(who(w), (receive("delivery"),), slot="m1:1")
    assert w.store.act(who(w), Answer(p1.id, True, ("m2",)), slot=p1.id).state == "refused", "a pergunta antiga não vale"
    p2 = w.store.peek().ask
    assert w.store.act(who(w), Answer(p2.id, True, ("m3",)), slot=p2.id).state == "applied"
    assert w.store.act(who(w), Answer(p2.id, True, ("m4",)), slot="outra-vaga").state == "refused", "vale uma vez"
    assert list(w.store.state["orders"]) == ["101"]


def test_private_text_differs_from_what_the_model_reads():
    w = bakery(saved=SAVED)
    w.store.fill({"torta": 1}, "delivery", "15:00", "pix")
    ask = w.store.peek().ask
    assert "Rua Sergipe, 1500" in ask.block.text and "Rua Sergipe" not in ask.block.read
    w.store.act(who(w), Answer(ask.id, True, ("m1",)), slot=ask.id)
    code = w.store.peek().blocks[-1]
    assert code.text.startswith("000201") and code.text not in code.read and code.text in w.secrets


def test_restriction_conflict_suspends_the_summary_with_a_sole_block():
    w = bakery()
    w.store.fill({"croque": 1}, "pickup", "15:00", "pix")
    assert w.store.peek().ask is not None
    w.store.act(who(w), (call("note", restriction="ovo"),), slot="m1:1")
    root = w.store.peek()
    assert root.ask is None and root.blocks[-1].sole and "Gostaria de trocar por outro?" in root.blocks[-1].text


def test_location_question_is_sealed_and_dies_with_the_delivery():
    w = bakery()
    w.store.fill({"pao": 1}, "delivery")
    l1 = w.store.peek().ask
    assert l1.kind == "sealed:location" and l1.options == ()
    w.store.act(who(w), (receive("pickup"),), slot="m1:1")
    refused = w.store.act(who(w), Answer(l1.id, PIN, ("s2",)), slot=l1.id)
    assert refused.state == "refused" and "retirada" in refused.block.text and w.store.state["address"] == ""


def test_asking_offer_opens_the_question_and_does_not_execute():
    w = World(None, Hardware)
    opened = w.store.act(who(w), (call("exchange", order="77", item="furadeira", reason="defeito"),), slot="m1:1")
    ask = w.store.peek().ask
    assert opened.state == "applied" and ask.kind == "consent" and w.store.state["exchanges"] == []
    assert w.store.offers()["exchange"].asks and not w.store.offers()["day"].asks
    assert w.store.act(who(w), Answer(ask.id, "yes", ("c2",)), slot=ask.id).state == "applied"
    assert w.store.act(who(w), Answer(ask.id, "yes", ("c3",)), slot=ask.id).block.text == "Troca registrada. Coleta até 02/01."
    assert len(w.store.state["exchanges"]) == 1 and w.store.peek().blocks == ()


def test_everything_that_touches_an_order_asks():
    assert [o.ref for o in bakery().store.peek().offers if o.asks] == ["cancel"]
    assert [o.ref for o in World(None, Hardware).store.peek().offers if o.asks] == ["exchange"]


def out(w: World, *parts: str, ask: Ask | None = None) -> Out:
    return Out(parts + ((ask.block.text,) if ask else ()), "lido", ask)


def test_shell_arms_only_when_the_last_part_is_accepted_and_nothing_arrived():
    question = Ask("Q1", "consent", Block("Posso registrar?", "Posso registrar?"), (("yes", "Confirmar"),))

    def deliver(prepare=lambda w: None, **shell):
        w = bakery(**shell)
        w.shell.says("oi")
        prepare(w)
        assert w.shell.save(w.shell.rev, ("m1",), out(w, "a", "b", ask=question), None)
        return w

    assert deliver().shell.armed == "Q1"
    assert deliver(lambda w: setattr(w.shell, "failing", 2)).shell.armed == "Q1", "a casca repete a parte"
    failed = deliver(lambda w: w.on("deliver", 2, lambda: setattr(w.shell, "failing", 3)))      # a segunda parte não passa
    assert failed.shell.armed == "" and failed.shell.flagged and failed.shell.deliveries[-1].parts == ("a",)
    raced = deliver(lambda w: w.on("deliver", 2, lambda: w.shell.says("pera")))
    assert raced.shell.armed == "" and raced.shell.deliveries[-1].complete
    assert deliver().shell.deliveries[-1].buttons == () and deliver(buttons=True).shell.deliveries[-1].buttons == question.options


def test_shell_disarms_on_any_other_message_and_on_takeover():
    question = Ask("Q1", "consent", Block("Posso registrar?", "Posso registrar?"), ())
    w = bakery()
    w.shell.present(question)
    w.shell.says("oi")
    assert not w.shell.save(w.shell.rev - 1, ("m1",), out(w, "a"), None), "rev antigo não grava"
    assert w.shell.armed == "Q1" and len(w.shell.pending) == 1
    assert w.shell.save(w.shell.rev, ("m1",), out(w, "a"), None)
    assert w.shell.armed == "" and w.shell.pending == []
    w.shell.present(question)
    w.shell.takes()
    assert w.shell.armed == "" and w.shell.owner == "person" and [i.kind for i in w.shell.pending] == ["took"]


def test_shell_brings_what_was_already_done_for_the_pending_lot():
    w = bakery()
    w.store.fill({"pao": 1}, "delivery")
    ask = w.store.peek().ask
    w.shell.says("mais um")
    assert w.shell.load(w.key).done == () and w.shell.load(w.key).assurance == "anonymous"
    change = w.store.act(who(w), (put("pao", 2),), slot="m1:1")
    refused = w.store.act(who(w), (put("pao", 99),), slot="m1:2")
    answer = w.store.act(who(w), Answer(ask.id, PIN, ("m1",)), slot=ask.id)
    assert refused.state == "refused"
    assert w.shell.load(w.key).done == (("m1:1", change), (ask.id, answer)), "a vaga é a mesma do `act`; recusa não entra"
    assert w.shell.save(w.shell.rev, ("m1",), None, None)
    w.shell.says("oi")
    assert w.shell.load(w.key).done == (), "some quando o lote é consumido"


def test_with_a_restriction_noted_the_store_says_for_each_item_whether_it_has_it():
    w = bakery()
    w.store.fill({"baguete": 1})
    noted = w.store.act(who(w), (call("note", restriction="ovo"),), slot="m1:1")
    assert noted.block.text == "Anotei a alergia a ovo. A Baguete não leva ovo." and noted.topic == ""
    added = w.store.act(who(w), (put("rustico", 1), put("croque", 1)), slot="m1:2")
    assert added.block.text == ("Entrou: 1 Pão Rústico. Não sei dizer se o pão rústico leva ovo; se quiser, pergunto à equipe. "
                                "Entrou: 1 Croque.")
    assert added.block.read.endswith("Entrou: 1 Croque. O Croque leva ovo."), "o conflito, quem diz ao cliente é o aviso da raiz; a IA lê no recibo"
    assert added.topic == "", "o aviso de restrição o resumo não conta: o recibo sai sempre"
    w.store.act(who(w), (call("note", restriction="leite"),), slot="m1:3")
    assert w.store.act(who(w), (put("integral", 1),), slot="m1:4").block.text == \
        "Entrou: 1 Integral. O Integral não leva ovo. O Integral pode levar leite."
    assert w.store.view("product", {"sku": "rustico"}).read == "Pão Rústico, R$ 14,00. ovo: não sei; leite: não leva."


def test_beside_the_summary_the_receipt_says_only_what_the_summary_does_not_tell():
    """O exemplo para a loja de verdade: o resumo conta o pedido; o recibo diz ao cliente só a sobra, e à IA tudo."""
    w = bakery()
    w.store.fill({}, "pickup", "15:00", "pix")
    w.store.act(who(w), (call("note", restriction="leite"),), slot="m1:1")
    whole = w.store.act(who(w), (put("baguete", 1),), slot="m1:2")           # com este item o pedido fica completo
    assert w.store.peek().ask.topic == "order"
    assert (whole.block.text, whole.topic) == ("A Baguete não leva leite.", "")
    assert whole.block.read == "Entrou: 1 Baguete. A Baguete não leva leite.", "a IA lê o recibo inteiro"
    early = bakery()
    early.store.act(who(early), (call("note", restriction="leite"),), slot="m1:1")
    open_draft = early.store.act(who(early), (put("baguete", 1),), slot="m1:2")
    assert open_draft.block.text == "Entrou: 1 Baguete. A Baguete não leva leite.", "sem o resumo de pé, ninguém mais conta: o recibo sai inteiro"


def test_removing_what_never_entered_is_not_told_to_the_client():
    w = bakery()
    swap = w.store.act(who(w), (put("torta", 0), put("baguete", 1)), slot="m1:1")
    assert swap.block.text == "Entrou: 1 Baguete." and "Torta não estava na sacola" in swap.block.read
    alone = w.store.act(who(w), (put("torta", 0),), slot="m1:2")
    assert alone.block.text == "Torta não estava na sacola: nada a tirar.", "sozinha, a frase é a resposta ao pedido do cliente"


def test_an_answered_question_comes_back_with_another_id():
    """A vaga da resposta é o id da pergunta: se a mesma pergunta voltasse com o mesmo id, a segunda resposta não faria efeito."""
    w = bakery()
    w.store.fill({"torta": 1}, "pickup", "15:00", "card")
    first = w.store.peek().ask
    assert w.store.act(who(w), Answer(first.id, True, ("m1",)), slot=first.id).state == "applied"
    w.store.fill({"torta": 1}, "pickup", "15:00", "card")                # o mesmo pedido, outra vez
    again = w.store.peek().ask
    assert again.block.text == first.block.text and again.id != first.id
    assert w.store.act(who(w), Answer(again.id, True, ("m2",)), slot=again.id).state == "applied"
    assert len(w.store.state["orders"]) == 2


def test_refusing_the_question_is_an_answer_with_its_own_receipt():
    w = bakery()
    w.store.fill({"torta": 1}, "pickup", "15:00", "pix")
    p1 = w.store.peek().ask
    refused = w.store.act(who(w), Answer(p1.id, "no", ("m1",)), slot=p1.id)
    assert (refused.state, refused.block.text) == ("applied", "Tudo bem, não registrei nada.")
    assert w.store.peek().ask is None and w.store.state["orders"] == {} and w.store.state["cart"] == {"torta": 1}
    assert "withdraw" not in w.store.offers() and w.store.offers()["resume"].enabled
    w.store.act(who(w), (call("resume"),), slot="m2:1")
    p2 = w.store.peek().ask
    assert p2.id != p1.id, "a pergunta recusada valeu uma vez: volta com outro id"
    assert w.store.act(who(w), Answer(p2.id, True, ("m3",)), slot=p2.id).state == "applied" and list(w.store.state["orders"]) == ["101"]
    h = World(None, Hardware)
    h.store.act(who(h), (call("exchange", order="77", item="furadeira", reason="defeito"),), slot="m1:1")
    t1 = h.store.peek().ask
    assert h.store.act(who(h), Answer(t1.id, "no", ("m2",)), slot=t1.id).block.text.startswith("Tudo bem, não sigo com a troca")
    assert h.store.peek().ask is None and h.store.state["exchanges"] == []
