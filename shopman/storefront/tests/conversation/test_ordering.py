"""Do resumo ao pedido, pelo telefone: a loja pergunta, a pessoa diz sim, e o pedido nasce uma vez."""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from urllib.error import HTTPError

import pytest
from django.core.management import call_command
from django.test import Client
from django.utils import timezone
from shopman.craftsman.models import ProductionMode, Recipe
from shopman.offerman.models import Product
from shopman.orderman.models import Order
from shopman.stockman.models import Hold

from shopman.shop.adapters import notification_manychat
from shopman.shop.conversational.kernel.contracts import Call, Party
from shopman.shop.models import Channel, DeliveryDistanceBand, DeliveryZone
from shopman.shop.services import attributes, order_view_link, payment, waitlist
from shopman.shop.tests.test_teto_proposto_dia_sem_plano import _sugestao
from shopman.storefront.conversation import closing, reading, shell
from shopman.storefront.conversation.closing import ClosingStore
from shopman.storefront.conversation.shelf import ShopShelf
from shopman.storefront.tests.conversation._phone import CPF, SUBJECT, ask, say
from shopman.storefront.tests.conversation.test_acting import (  # noqa: F401
    HOURLESS,
    PROMISE,
    atlas,
    avoid,
    put,
    receive,
)
from shopman.storefront.tests.conversation.test_closing import _more, act, ordered, ready
from shopman.storefront.tests.conversation.test_reading import _in
from shopman.storefront.tests.e2e import _journey as journey

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("service_hours_clock")]


@pytest.fixture
def asked(phone):
    """A sacola está pronta e a pessoa acabou de ler "Posso registrar?"."""
    ready(phone.world)
    phone.mind.verdicts["sim"] = "yes"
    heard = phone.says("quero fechar", ask("close"), say())
    assert heard.endswith("Posso registrar?") and "Seu pedido:" in heard, heard
    phone.takes_a_minute()
    return phone


def test_the_yes_makes_the_order_and_the_person_hears_it_from_the_house(asked):
    heard = asked.says("sim", say("nunca se lê"))
    order = Order.objects.get()
    assert heard.startswith(f"Pedido {order.ref} registrado.") and order_view_link.url_for(order).partition("~")[0] in heard
    assert (order.total_q, order.data["payment"]["method"], order.snapshot["data"]["concierge"]) == (5000, "pix", {"conversation_id": asked.talk.pk})
    assert "nunca se lê" not in heard and asked.talk.last_order_ref == order.ref        # o sim já está ouvido: a IA nem foi chamada


@pytest.mark.parametrize("born", ["no aceite", "na vez da fila"])
def test_the_pix_that_is_born_later_reaches_the_person_by_itself(asked, settings, monkeypatch, django_capture_on_commit_callbacks, born):
    """O pedido nasce sem o código. Quando a cobrança nasce, a casa escreve à pessoa com ele, sem ela perguntar."""
    settings.SHOPMAN_MANYCHAT_ALLOW_IN_DEBUG = True
    monkeypatch.setattr(notification_manychat, "_resolve_subscriber", lambda *_: SUBJECT)
    asked.says("sim")
    order, before = Order.objects.get(), len(asked.heard)
    assert not order.data["payment"].get("copy_paste") and reading.PIX_NEXT not in asked.heard[-1]
    if born == "no aceite":
        Order.objects.filter(pk=order.pk).update(status="accepted")        # entre o aceite e a cobrança
        assert reading.PIX_LATER in reading._sentence(Order.objects.get(), sends=True)[0]
        Order.objects.filter(pk=order.pk).update(status="new")
        journey.confirm_order(Order.objects.get(), django_capture_on_commit_callbacks)
    else:
        monkeypatch.setattr(waitlist, "state_for", lambda order, **_: (order.data.get("waitlist") or {}).get("state") or waitlist.CONFIRMING)
        monkeypatch.setattr(waitlist, "_materialized_holds_for_order", lambda *_args, **_more: [True])
        waitlist._write_state(order, state=waitlist.CONFIRMING, sku="PAO", deadline=(timezone.now() + timedelta(minutes=9)).isoformat())
        with django_capture_on_commit_callbacks(execute=True):
            assert waitlist.confirm(order)
    code = Order.objects.get().data["payment"]["copy_paste"]
    call_command("process_directives", "--topic", "notification.send", "--limit", "9")
    assert code and [code in one for one in asked.heard[before:]].count(True) == 1, asked.heard[before:]


def test_the_queue_of_the_batch_says_the_same_as_the_page_and_there_is_no_pix_yet(asked):
    """"já fiz o pix", com o pedido na fila da fornada: a página diz que nada foi cobrado, e a conversa não dizia."""
    waiting = "Quando a fornada ficar pronta, avisamos para você confirmar. Nada foi cobrado ainda."
    heard = asked.says("sim")
    order = Order.objects.get()
    assert waitlist.state_for(order) == waitlist.FERMATA and heard.count(waiting) == 1 and "fila de espera" in heard, heard
    asked.says("já fiz o pix", say("Ainda não há código."))
    views = next("\n".join(table["views"]) for table in map(json.loads, asked.mind.read[::-1]) if "views" in table)
    assert reading.NO_PIX in views and waiting in views


@pytest.mark.parametrize("method", ["pix", "card"])
def test_each_moment_of_the_queue_is_said_as_the_page_says_it(asked, method):
    """Nos dois, a cobrança espera a fila: com cartão, a conversa dizia "Tente gerar o pagamento de novo" em cada momento."""
    asked.says("sim")
    order = Order.objects.get()
    order.data["payment"] = {"method": method}
    order.save(update_fields=["data"])

    def said(**state):
        waitlist._write_state(order, sku="PAO", **state)
        return asked.says("como está?", ask("order", order=order.ref, send="link"), say()), "\n".join(
            block.read for block in ClosingStore().look(Party(str(asked.talk.pk), "verified", 0), "order", {"order": order.ref, "send": "link"}).blocks)

    waiting = asked.says("cadê?", ask("order", order=order.ref, send="link"), say())
    assert "fila de espera" in waiting and "Nada foi cobrado ainda." in waiting and "gerar o pagamento" not in waiting, waiting
    called, read = said(state=waitlist.CONFIRMING, deadline=(timezone.now() + timedelta(minutes=9)).isoformat())
    how = 'Para confirmar, toque em "Confirmar meu pedido" na página do pedido.'
    assert "Chegou a sua vez!" in called and how in called and how in read and "Nada foi cobrado ainda" not in called
    waitlist._write_state(order, deadline=(timezone.now() - timedelta(minutes=1)).isoformat())
    assert waitlist.sweep_expired() == 1
    order.refresh_from_db()
    gone, _read = said(state=waitlist.RELEASED)
    assert "A vaga passou a vez. O prazo de confirmação passou" in gone and "Nada foi cobrado" in gone, gone
    assert "Avisamos em seguida" not in gone and "Quando a fornada" not in gone and "gerar o pagamento" not in called + gone


PAY_HERE = 'Para pagar, toque em "Pagar com Pix" na página do pedido: '


@pytest.fixture
def card_off(asked, settings):
    """O pedido nasceu de cartão, e o cartão está desligado: a página troca para Pix."""
    asked.says("sim")
    Hold.objects.all().delete()        # o pão já está na prateleira, fora da fila da fornada
    order = Order.objects.get()
    order.data = {**{key: value for key, value in order.data.items() if key != "waitlist"}, "payment": {"method": "card"}}
    order.save(update_fields=["data"])
    settings.SHOPMAN_PAYMENT_ADAPTERS = {**settings.SHOPMAN_PAYMENT_ADAPTERS, "card": "disabled"}
    channel = Channel.objects.get(ref=order.channel_ref)
    channel.config = {**(channel.config or {}), "payment": {"method": ["pix", "card"], "timing": "at_commit"}}
    channel.save(update_fields=["config"])
    return asked, order


def test_the_page_of_the_link_takes_the_pix_from_who_never_signed_in(card_off):
    """Se a página não trocasse para quem só tem o link, mandar a pessoa para lá seria um beco sem saída."""
    _phone, order = card_off
    browser, cap = Client(), order_view_link.url_for(order).partition("~")[2]
    assert browser.get(f"/api/v1/tracking/{order.ref}/").status_code == 404
    assert browser.post(f"/api/v1/tracking/{order.ref}/access/", {"cap": cap}, content_type="application/json").status_code == 200
    page = browser.get(f"/api/v1/tracking/{order.ref}/").json()
    offered = next(action for action in page["promise"]["actions"] if action["ref"] == "pay_with_pix")
    assert page["access_mode"] == "capability" and offered["enabled"] and offered["label"] == "Pagar com Pix"
    paid = browser.post(offered["href"], {}, content_type="application/json", headers={"x-idempotency-key": "k1"})
    order.refresh_from_db()
    assert paid.status_code == 200 and order.data["payment"]["method"] == "pix" and order.data["payment"]["copy_paste"]


def test_who_has_no_card_reads_where_to_pay_with_pix(card_off):
    """Treino r19, seis conversas: "Pague com Pix para seguirmos", e o link vinha depois, como acompanhamento."""
    phone, order = card_off
    link = order_view_link.url_for(order)
    desk = ClosingStore().look(Party(str(phone.talk.pk), "verified", 0), "", {})
    told = next(block for block in desk.blocks if link in block.text)
    assert told.text.endswith(f"\n{PAY_HERE}{link}") and "Acompanhe" not in told.text and "O cartão não está disponível agora" in told.text
    assert PAY_HERE.rstrip(": ") in told.read and link not in told.read        # quem responde depois sabe onde se paga
    heard = phone.says("me manda o pix", ask("order", order=order.ref, send="link"), say())
    assert heard.count(f"{PAY_HERE}{link}") == 1 and "Mando o código" not in heard, heard


def test_after_the_change_on_the_page_the_conversation_sends_the_code(card_off):
    phone, order = card_off
    assert payment.switch_declined_card_to_pix(order)
    heard = phone.says("me manda o pix", ask("order", order=order.ref, send="link"), say())
    order.refresh_from_db()
    assert order.data["payment"]["copy_paste"] in phone.heard and "toque em" not in heard and "Acompanhe por aqui: " in "".join(phone.heard[-3:])


def test_the_yes_repeated_makes_no_other_order(asked):
    asked.says("sim")
    asked.takes_a_minute()
    asked.says("sim", say("Já está tudo certo."))
    assert Order.objects.count() == 1 and len(asked.talk.flags["receipts"]) == 2        # a sacola pronta e o pedido


def test_the_yes_in_a_hurry_or_that_is_not_only_yes_makes_no_order(asked):
    assert asked.says("sim, mas com três", say("Um momento.")).endswith("Posso registrar?")
    _more(asked.world)
    assert "3 × Pão de campanha" in asked.says("e domingo?", say("Domingo, não."))
    assert asked.says("sim", say("Um momento.")).endswith("Posso registrar?")        # em cima do resumo novo: ela não leu
    assert not Order.objects.exists()


def test_the_yes_in_a_hurry_to_a_question_already_read_makes_the_order(asked):
    """31/12: quem respondia sempre em 3 segundos ouvia a mesma pergunta para sempre."""
    assert asked.says("abrem amanhã?", say("Abrimos.")).endswith("Posso registrar?")
    asked.says("sim")
    assert Order.objects.get().total_q == 5000


def test_the_question_comes_back_short_after_each_answer_and_its_yes_makes_the_order(asked):
    for said, answer in (("sim, mas até que horas abrem?", "Até o fim da tarde."), ("e amanhã?", "Também."), ("obrigada", "Imagina 💛")):
        assert asked.says(said, say(answer)).replace("\u00a0", " ") == f"{answer}\n\nTotal: R$ 50,00. Posso registrar?"
    asked.takes_a_minute()
    asked.says("sim")
    assert Order.objects.get().total_q == 5000


@pytest.mark.parametrize("said", ["sim", "e domingo?"])
def test_a_cart_that_changed_outside_after_the_short_question_brings_the_whole_summary(asked, said):
    """O sim dado à curta vale para o que a pessoa leu no resumo, e não para o que o site fez depois."""
    assert "Seu pedido:" not in asked.says("abrem amanhã?", say("Abrimos."))
    asked.takes_a_minute()
    _more(asked.world)
    heard = asked.says(said, say("Domingo, não."))
    assert "3 × Pão de campanha" in heard and heard.endswith("Posso registrar?") and not Order.objects.exists(), heard
    asked.takes_a_minute()
    asked.says("sim")
    assert Order.objects.get().total_q == 7500


def test_the_question_waits_when_the_model_asks(asked):
    assert asked.says("será?", say("Gostaria de mudar algo?")).endswith("O seu pedido ainda não foi registrado.")
    asked.takes_a_minute()
    asked.says("sim", say("O que gostaria de mudar?"))
    assert not Order.objects.exists()


def test_a_no_keeps_the_cart_and_the_question_does_not_come_back_alone(asked):
    asked.mind.verdicts["agora não"] = "no"
    assert "não registrei nada" in asked.says("agora não") and "Posso registrar?" not in asked.says("tem bolo?", say("Tem, sim."))
    assert not Order.objects.exists() and "Posso registrar?" in asked.says("fecha", ask("close"), say())


def test_who_falls_after_the_order_tells_the_order_and_does_not_make_another(asked, monkeypatch):
    save = ShopShelf.save
    monkeypatch.setattr(ShopShelf, "save", lambda *args: 1 / 0)
    assert asked.says("sim") == "" and Order.objects.count() == 1
    monkeypatch.setattr(ShopShelf, "save", save)
    asked.works()
    assert f"Pedido {Order.objects.get().ref} registrado." in asked.heard[-1] and Order.objects.count() == 1


def test_the_document_goes_into_the_order_and_never_to_the_mind(asked):
    assert "CPF na nota: final 05" in asked.says(f"cpf na nota {CPF}", say())
    asked.takes_a_minute()
    asked.says("sim")
    assert Order.objects.get().data["fiscal"] == {"tax_id": "39053344705"}
    assert not [one for one in (CPF, "39053344705") if one in "".join(asked.mind.read)]


def test_every_offer_of_the_whole_shop_says_what_it_is_about(phone):
    """A lista inteira: oferta nova que muda algo passa por aqui. O alvo é o que não é resultado (``Offer.sets``)."""
    ordered(phone.world)
    act(phone.world, put("PAO", 1), avoid("ovos"), Call("note", {"about": "PAO", "text": "bem assado"}), slot="m2:1")
    offered = {}
    for asking in (False, True):        # com a casa perguntando o CPF, a oferta é a de não o pôr
        if asking:
            assert act(phone.world, Call("document", {}), slot="m3:1").state == "applied"
        offered |= {offer.ref: offer for offer in shell.STORE().look(Party(str(phone.talk.pk), "verified", 0), "", {}).offers if offer.kind == "act"}
    assert {ref: [name for name in offer.args if name not in offer.sets] for ref, offer in offered.items()} == {
        "put": ["sku"], "receive": [], "address": [], "note": ["about"], "forget_note": ["noted"], "allergy": ["about", "whose"],
        "forget_allergy": ["noted"], "close": [], "cancel": ["order"], "document": [], "no_document": [], "person": []}


# ── a casa não repete ────────────────────────────────────────────────────────


WHEN = "Para quando você gostaria?"


def test_the_question_the_person_let_pass_does_not_come_back_until_it_matters(phone):
    """Treino de 30/12: "3 croissants", "mais 2", e a mesma pergunta no fim das duas (12 de 32 conversas)."""
    act(phone.world, receive(mode="pickup"))
    assert phone.says("3 pães", ask("put", sku="PAO", total_in_cart=3), say()).endswith(WHEN)
    heard = phone.says("mais 2", ask("put", sku="PAO", total_in_cart=5), say())
    assert "Agora são 5 × Pão de campanha" in heard and WHEN not in heard
    assert phone.says("e um bolo", ask("put", sku="BOLO", total_in_cart=1), say()).endswith(WHEN)        # a última mensagem já não a fez
    assert phone.says("pode fechar", ask("close"), say()) == WHEN        # aqui é a resposta, mesmo repetida
    heard = phone.says("deixa só um e fecha", ask("close"), ask("put", sku="PAO", total_in_cart=1), say())
    assert heard.count(WHEN) == 1 and "Agora é 1 × Pão de campanha" in heard


def _lacks_only_the_payment(world):
    hour = journey.today_pickup_slot().partition("-")[0]
    act(world, receive(mode="pickup", day=_in(0).isoformat(), time=hour))


PIX = ask("receive", mode="", day="", time="", place="", pay="pix")


def test_the_payment_and_the_closing_said_together_are_one_step(phone):
    """O mesmo "pix, pode fechar", num passo só: a IA não precisa pedir outra vez, e o resumo já conta o Pix."""
    _lacks_only_the_payment(phone.world)
    both = {"calls": [*PIX["calls"], *ask("close")["calls"]]}
    heard = phone.says("pix, pode fechar", both, say())
    assert heard.startswith("Seu pedido:") and "Pagamento: Pix" in heard and heard.endswith("Posso registrar?"), heard


def test_what_was_said_with_the_closing_stays_when_something_is_still_missing(phone):
    act(phone.world, receive(mode="pickup"))
    heard = phone.says("no pix, pode fechar", {"calls": [
        *ask("receive", mode="", day="", time="", place="", pay="pix")["calls"], *ask("close")["calls"]]}, say())
    assert heard.startswith("Fica com pagamento Pix.") and heard.endswith(WHEN) and heard.count("?") == 1, heard


def test_the_question_that_was_answered_does_not_take_the_place_of_the_summary(phone):
    """Treino r15, f02 e g01: "pix", e a pessoa lia "Como você prefere pagar?" e "O seu pedido ainda não foi registrado."."""
    _lacks_only_the_payment(phone.world)
    heard = phone.says("pix, pode fechar", ask("close"), PIX, say())
    assert heard.startswith("Seu pedido:") and heard.endswith("Posso registrar?") and "prefere pagar" not in heard, heard


def test_the_shop_asks_what_is_due_when_the_mind_only_states(phone):
    """Treino de 30/12, f14, f03 e f12: "Anotei a retirada para hoje.", e a conversa parava ali, sem ninguém perguntar o horário."""
    act(phone.world, receive(mode="pickup"))
    assert phone.says("3 pães", ask("put", sku="PAO", total_in_cart=3), say("Anotei os pães.")).endswith(f"Anotei os pães.\n\n{WHEN}")
    assert phone.says("e um bolo", ask("put", sku="BOLO", total_in_cart=1), say("Quer algo mais?")).endswith("Quer algo mais?")
    assert phone.says("quanto custa o bolo?", say("O bolo sai do forno cedo.")) == f"O bolo sai do forno cedo.\n\n{WHEN}"
    assert phone.says("só isso, obrigada", say("Obrigada!")) == f"Obrigada!\n\n{WHEN}"        # c19: a pessoa saía achando que pediu
    gone = phone.says("deixa, desisti", ask("put", sku="PAO", total_in_cart=0), ask("put", sku="BOLO", total_in_cart=0), say("Tudo bem!"))
    assert gone.endswith("Tudo bem!"), gone        # sem sacola, não falta nada


def test_the_warning_the_house_gives_for_a_stated_allergy_opens_the_message(phone):
    """O texto longo da cozinha vem depois da resposta. O que a casa avisa a quem disse a alergia continua no alto, e não no fim."""
    attributes.set(Product.objects.get(sku="PAO"), "alergenos", ["leite"], source="manual", reviewed=True)
    phone.world.shop.food_safety_notice = "Nossa cozinha é compartilhada."
    phone.world.shop.save()
    act(phone.world, put("PAO", 2))
    heard = phone.says("sou alérgica a leite, o pão leva?", ask("allergy", about="leite", whose="", words=""),
                       ask("question", about="allergens"), say("O pão leva leite, sim."))
    noted, warned, said, notice = map(heard.index, (
        "Anotei a alergia a leite", "Pão de campanha leva leite", "O pão leva leite, sim.", "Nossa cozinha é compartilhada."))
    assert noted == 0 and warned < said < notice, heard


def test_the_warning_of_an_allergy_told_before_comes_before_the_speech(phone):
    """Ninguém perguntou de novo: é a casa que avisa, no item que entra e no pedido que ela segura. A fala da IA não passa na frente."""
    attributes.set(Product.objects.get(sku="PAO"), "alergenos", ["leite"], source="manual", reviewed=True)
    act(phone.world, receive(mode="pickup"))
    act(phone.world, put("PAO", 0), slot="m2:1")
    phone.says("sou alérgica a leite", ask("allergy", about="leite", whose="", words=""), say())
    heard = phone.says("2 pães", ask("put", sku="PAO", total_in_cart=2), say("Uma ótima escolha."))
    assert heard.index("Pão de campanha leva leite") < heard.index("Uma ótima escolha."), heard
    heard = phone.says("pode fechar", ask("close"), say("Quase lá."))
    assert heard.index("Pão de campanha leva leite") < heard.index("Quase lá.") and heard.count("leva leite") == 1, heard


@pytest.mark.usefixtures("atlas")
def test_an_address_that_was_already_so_still_ends_in_the_next_step(phone):
    where = {"text": "", "number": "", "neighborhood": "", "complement": ""}
    phone.says("rua goiás 45", ask("address", **{**where, "text": "Rua Goiás", "number": "45"}), say())
    for said in ("centro", "centro!"):        # na segunda, a última mensagem já fez a mesma pergunta
        assert phone.says(said, ask("address", **{**where, "neighborhood": said.strip("!")}), say()) == (
            f"O endereço já estava assim: nada mudou.\n\n{WHEN}")
    assert phone.says("é 50", ask("address", **{**where, "number": "50"}), say()) .startswith("Anotei o endereço da entrega: número 50. ")        # esta mudou


def test_a_day_proposed_without_looking_is_looked_up_and_proposed_again(phone):
    """Treino, c03: propor o sábado sem o consultar é barrado. No mesmo turno ela consulta o dia, e a proposta passa com ele na mesa."""
    day, line = _in(1), "Gostaria de deixar o bolo para amanhã?"
    act(phone.world, receive(mode="pickup"))
    phone.mind.bars[line] = "a mesa não mostra o bolo amanhã"
    assert phone.says("queria um bolo", say(line), ask("menu", group="tudo", day=day.isoformat()), say(line)) == line        # só a segunda saiu
    first, second = ["\n".join(seen["table"]["views"]) for seen in map(json.loads, phone.mind.read) if "table" in seen]
    of = f"Bolo de fubá, {reading._label(day)}: "
    assert of not in first and of in second


def test_a_question_that_did_not_arrive_is_made_again(phone):
    act(phone.world, receive(mode="pickup"))
    phone.says("oi", say("Bom dia!"))
    phone.outcomes = [HTTPError("u", 400, "recusado", {}, BytesIO(b'{"status": "error"}'))]
    phone.says("3 pães", ask("put", sku="PAO", total_in_cart=3), say())
    assert phone.says("mais 2", ask("put", sku="PAO", total_in_cart=5), say()).endswith(WHEN)


def test_the_allergy_is_said_once_and_again_when_it_holds_the_order(phone):
    attributes.set(Product.objects.get(sku="PAO"), "alergenos", ["leite"], source="manual", reviewed=True)
    ready(phone.world)
    heard = phone.says("sou alérgica a leite", ask("allergy", about="leite", whose="", words=""), say())
    assert heard.count("Pão de campanha leva leite") == 1 and "Se preferir, eu troco" in heard and "você comentou" not in heard
    heard = phone.says("pode fechar", ask("close"), say())
    assert heard.count("Pão de campanha leva leite") == 1 and heard.endswith(closing.TEAM)
    assert "leva leite" not in phone.says("mais 1", ask("put", sku="PAO", total_in_cart=3), say())        # a última mensagem já o disse
    heard = phone.says("menos 1", ask("put", sku="PAO", total_in_cart=2), say())
    assert heard.endswith(closing.TEAM)        # segue segurando o pedido: volta


def _bakes_to_order(monkeypatch, sku, usual, limit):
    """A casa costuma fazer ``usual`` por dia deste item, e o dono aprovou encomendas até ``limit``."""
    Recipe.objects.create(ref=f"ficha-{sku}", name=sku, output_sku=sku, batch_size=Decimal("1"), is_active=True,
                          production_mode=ProductionMode.BATCH, meta={"capacity_per_day": limit, "daily_limit_approved": True})
    _sugestao(monkeypatch, {sku: usual})


def test_the_large_order_is_told_it_has_no_hour_and_the_talk_goes_on(phone, monkeypatch):
    """40 unidades: a casa conta que não marca hora e pergunta o que falta. Insistir na hora não para a conversa nem a marca."""
    _bakes_to_order(monkeypatch, "PAO", usual=20, limit=120)
    heard = phone.says("quero 40 pães para retirar", {"calls": [
        *ask("put", sku="PAO", total_in_cart=40)["calls"], *ask("receive", mode="pickup", day=_in(3).isoformat(), time="", place="", pay="")["calls"]]}, say())
    assert HOURLESS in heard and heard.endswith("Como você prefere pagar?"), heard
    hour = "15:00"
    heard = phone.says("às 15h", ask("receive", mode="", day="", time=hour, place="", pay=""), say())
    assert heard.startswith(HOURLESS) and heard.endswith("Como você prefere pagar?"), heard
    phone.mind.verdicts["sim"] = "yes"
    heard = phone.says("no pix", ask("receive", mode="", day="", time="", place="", pay="pix"), say())
    assert heard.endswith("Posso registrar?") and f"sem horário marcado. {PROMISE}\n" in heard and heard.count(PROMISE) == 1, heard
    phone.takes_a_minute()
    phone.says("sim")
    order = Order.objects.get()
    assert (order.data["delivery_time_slot"], [int(item.qty) for item in order.items.exclude(sku__startswith="__")]) == ("no-set-time", [40])


def test_the_yes_to_an_hour_the_shop_no_longer_sets_reads_the_promise_first(phone, monkeypatch):
    """Entre o resumo e o sim, o pedido virou grande: o sim não vale para o que ela não leu."""
    hour = "15:00"
    act(phone.world, put("PAO", 2), receive(mode="pickup", day=_in(3).isoformat(), time=hour, pay="pix"))
    phone.mind.verdicts["sim"] = "yes"
    heard = phone.says("quero fechar", ask("close"), say())
    assert heard.endswith("Posso registrar?") and PROMISE not in heard, heard
    phone.takes_a_minute()
    monkeypatch.setattr("shopman.shop.services.stock.beyond_suggestion", lambda lines, day: True)
    heard = phone.says("sim")
    assert not Order.objects.exists() and f"sem horário marcado. {PROMISE}" in heard and heard.endswith("Posso registrar?"), heard
    phone.takes_a_minute()
    phone.says("sim")
    assert Order.objects.get().data["delivery_time_slot"] == "no-set-time"


@pytest.mark.usefixtures("atlas")
def test_outside_the_area_the_place_comes_before_the_day(phone):
    """Treino, c24: "fora da área... Para quando você gostaria?". Sem onde entregar, o dia não é o que falta."""
    world = phone.world
    DeliveryZone.objects.all().delete()
    world.shop.latitude, world.shop.longitude = -23.30, -51.15
    world.shop.save()
    DeliveryDistanceBand.objects.create(shop=world.shop, max_distance_km=1, fee_q=900)
    way_out = "Esse endereço está fora da nossa área de entrega. Gostaria de mandar outro endereço ou prefere a retirada?"
    heard = phone.says("rua goiás 45, um pão", {"calls": [
        *ask("put", sku="PAO", total_in_cart=1)["calls"], *ask("receive", mode="delivery", day="", time="", place="", pay="")["calls"],
        *ask("address", text="Rua Goiás, 45", number="", neighborhood="", complement="")["calls"]]}, say())
    assert heard.count(way_out) == 1 and "Para quando" not in heard, heard
    heard = phone.says("no sábado", ask("receive", mode="", day=_in(3).isoformat(), time="", place="", pay=""), say())
    assert "horário" not in heard and "Fica para" in heard, heard        # dita na mensagem anterior, a saída não se repete
    heard = phone.says("no pix", ask("receive", mode="", day="", time="", place="", pay="pix"), say())
    assert heard.endswith(way_out), heard
    heard = phone.says("então retiro", ask("receive", mode="pickup", day="", time="", place="", pay=""), say())
    assert "fora da nossa área" not in heard and "horário" in heard, heard
