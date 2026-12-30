"""Do resumo ao pedido, pelo telefone: a loja pergunta, a pessoa diz sim, e o pedido nasce uma vez."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.core.management import call_command
from django.utils import timezone
from shopman.orderman.models import Order

from shopman.shop.adapters import notification_manychat
from shopman.shop.conversational.kernel.contracts import Call, Party
from shopman.shop.services import order_view_link, waitlist
from shopman.storefront.conversation import reading, shell
from shopman.storefront.conversation.shelf import ShopShelf
from shopman.storefront.tests.conversation._phone import CPF, SUBJECT, ask, say
from shopman.storefront.tests.conversation.test_acting import avoid, put
from shopman.storefront.tests.conversation.test_closing import act, ordered, ready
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


def test_the_yes_repeated_makes_no_other_order(asked):
    asked.says("sim")
    asked.takes_a_minute()
    asked.says("sim", say("Já está tudo certo."))
    assert Order.objects.count() == 1 and len(asked.talk.flags["receipts"]) == 2        # a sacola pronta e o pedido


def test_the_yes_in_a_hurry_or_that_is_not_only_yes_makes_no_order(asked):
    assert "ainda não foi registrado" in asked.says("sim, mas com três", say("Um momento."))
    asked.says("quero fechar", ask("close"), say())
    assert "ainda não foi registrado" in asked.says("sim", say("Um momento."))        # em cima da pergunta: ela não leu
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
