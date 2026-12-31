"""O pedido fechado pela conversa é o do site: o mesmo envio, o mesmo cancelamento, e só o que a pessoa leu no resumo."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta

import pytest
from django.utils import timezone
from shopman.offerman.models import ListingItem, Product
from shopman.orderman.exceptions import ValidationError
from shopman.orderman.models import Order, Session
from shopman.payman.service import PaymentService
from shopman.stockman.models import Hold, Quant

from shopman.backstage.models import OperatorAlert
from shopman.shop.conversational.kernel.contracts import Answer, Call, Inbound, Party, Profile, Say
from shopman.shop.conversational.kernel.contracts import Conversation as Talk
from shopman.shop.conversational.kernel.turn import turn
from shopman.shop.models import Channel, Conversation, ConversationMessage
from shopman.shop.services import attributes, checkout, order_view_link
from shopman.shop.services import cart as carts
from shopman.shop.services.business_calendar import DAY_ORDER
from shopman.storefront.conversation import acting, closing, reading
from shopman.storefront.conversation.closing import ClosingStore
from shopman.storefront.conversation.document import typed_document
from shopman.storefront.presentation.legal import order_legal_snapshot
from shopman.storefront.tests.conversation.test_acting import (
    KITCHEN,
    _brings,
    _hears,
    atlas,  # noqa: F401
    avoid,
    forget,
    loose,
    put,
    receive,
    where,
)
from shopman.storefront.tests.conversation.test_reading import PLANTED, _day, _in, _table
from shopman.storefront.tests.e2e import _journey as journey

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("service_hours_clock")]

CPF, SHAPED = "39053344705", "390.533.447-05"


def act(world, *change, slot="m1:1", assurance="verified", rev=0):
    change = change[0] if isinstance(change[0], Answer) else change
    return ClosingStore().act(Party(str(world.talk.pk), assurance, rev), change, slot=slot)


def look(world, ref="", assurance="verified", **args):
    return ClosingStore().look(Party(str(world.talk.pk), assurance, 0), ref, args)


def ready(world, *more, assurance="verified", slot="m0:1"):
    """A sacola pronta para fechar: retirada hoje, Pix."""
    time = journey.today_pickup_slot().partition("-")[0]
    told = act(world, receive(mode="pickup", day=_in(0).isoformat(), time=time, pay="pix"), *more, slot=slot, assurance=assurance)
    assert told.state == "applied", told
    return look(world, assurance=assurance).ask


def answer(world, ask, value=True, **who):
    return act(world, Answer(ask.id, value, ("m1",)), slot=ask.id, **who)


def stranger(world):
    """A mesma loja, com quem não provou o número: sacola nova, sem dono."""
    Session.objects.all().delete()
    Conversation.objects.filter(pk=world.talk.pk).update(customer_ref="", session_key="", phone="+5543988887777")
    world.talk.refresh_from_db()
    return ready(world, put("PAO", 2), assurance="anonymous")


def offers(view) -> dict:
    return {offer.ref: offer for offer in view.offers}


def flags(world) -> dict:
    return Conversation.objects.get(pk=world.talk.pk).flags


def ordered(world, **who) -> Order:
    receipt = answer(world, ready(world, **who), **who)
    assert receipt.state == "applied", receipt
    return Order.objects.get()


# ── o resumo ─────────────────────────────────────────────────────────────────


def test_the_summary_stands_when_nothing_is_missing_and_says_what_is_sealed(world):
    act(world, Call("note", {"about": "pedido", "text": "sem sacola plástica"}), slot="m9:1")
    ask = ready(world)
    assert ask.kind == "consent" and ask.topic == "order" and [value for value, _label in ask.options] == ["yes", "no"]
    for said in ("2 × Pão de campanha: R$ 50,00", "Total: R$ 50,00", "Retirada: ", "Pagamento: Pix",
                 "Observação para a cozinha: sem sacola plástica", "Posso registrar?"):
        assert said in ask.block.text.replace("\u00a0", " "), said
    assert "sem sacola plástica" not in ask.block.read and "Total: R$ 50,00" in ask.block.read.replace("\u00a0", " ")
    assert look(world).ask == ask        # ler de novo não muda a pergunta


@pytest.mark.parametrize("least,chosen,name", [
    (0, {"escolhas_ovo": "com ovo frito", "escolhas_salada": "sem salada"}, "Pão de campanha (+ Ovo frito)"),
    (0, {"escolhas_ovo": "com ovo frito", "escolhas_salada": "com salada"}, "Pão de campanha (+ Ovo frito · + Salada)"),
    (1, {"escolhas": "Salada"}, "Pão de campanha (Salada)"),
], ids=["um adicional", "dois adicionais", "sabor obrigatório"])
def test_the_choices_are_said_once_wherever_the_item_is_named(world, least, chosen, name):
    """Roteiro r8: "Croque Monsieur (+ Ovo frito · + Salada) (+ Ovo frito · + Salada)". O nome da linha já traz as escolhas."""
    Product.objects.filter(sku="PAO").update(metadata={"option_groups": [
        {"ref": "escolhas", "label": "Escolhas", "min": least, "max": 1 if least else 2, "options": [
            {"ref": ref, "label": label, "price_q": 0 if least else 400, "available": True, "consumes": []}
            for ref, label in (("ovo", "Ovo frito"), ("salada", "Salada"))]}]})
    act(world, put("PAO", 0), slot="m8:1")
    put_in = act(world, Call("put:PAO", {"total_in_cart": 1, **chosen}), slot="m9:1")
    ask = ready(world)
    line = next(line for line in ask.block.text.splitlines() if line.startswith("1 × "))
    table = next(line for line in look(world).read.splitlines() if line.startswith("Na sacola, 1 "))
    assert f"1 × {name} na sua sacola" in put_in.block.text
    assert line.startswith(f"1 × {name}: R$") and table.startswith(f"Na sacola, 1 {name}: R$")
    assert answer(world, ask).state == "applied"
    order = Order.objects.get()
    assert [item.name for item in reading._sentence(order)[2].items] == [name]        # a página do pedido
    told = act(world, Call("cancel", {"order": order.ref}), slot="m7:1").block.text + look(world).ask.block.text
    assert told.count(name) == 1 and f"{name} (" not in told


@pytest.mark.usefixtures("atlas")
@pytest.mark.parametrize("complement", ["apto 12", "bloco B, apto 4", "4"])
def test_the_complement_is_said_once_in_the_summary(world, complement):
    ready(world)
    act(world, where("Rua Goiás, 45", complement=complement), Call("note", {"about": "entrega", "text": "portão azul"}), slot="m2:1")
    line = next(line for line in look(world).ask.block.text.splitlines() if line.startswith("Endereço: "))
    assert line == f"Endereço: Rua Goiás, 45 - {complement} - Centro, Londrina - PR, CEP 86010-000, portão azul"


def test_what_is_missing_is_said_and_closing_says_why_it_waits(world):
    act(world, receive(mode="pickup", pay="pix"))
    view = look(world)
    assert view.ask is None and view.missing == "Para quando você gostaria?"
    assert (offers(view)["close"].enabled, offers(view)["close"].reason, offers(view)["close"].asks) == (False, "Para quando você gostaria?", True)


def test_the_address_goes_to_the_person_and_never_to_the_model(world):
    from shopman.shop.services import geocoding  # noqa: F401
    Session.objects.filter(state="open").update(data={**Session.objects.get(state="open").data, "delivery_address_structured": {
        **Session.objects.get(state="open").data["delivery_address_structured"], "city": "Londrina", "state_code": "PR",
        "complement": PLANTED["complemento"]}, "delivery_address": "Rua Plantada, 987"})
    time = journey.today_pickup_slot().partition("-")[0]
    receipt = act(world, receive(day=_in(0).isoformat(), time=time, pay="pix"), slot="m0:1")
    view = look(world)
    assert view.ask and view.ask.kind == "consent", (receipt, view.missing)
    assert "Rua Plantada, 987" in view.ask.block.text and PLANTED["complemento"] in view.ask.block.text
    assert "Taxa de entrega: R$ 6,00" in view.ask.block.text.replace("\u00a0", " ")
    told = _table(view) + view.ask.block.read
    assert not [name for name, value in PLANTED.items() if value in told and name not in ("nome",)]


def test_one_look_reads_the_conversation_and_builds_the_cart_once(world, monkeypatch):
    ready(world)
    reads, builds, get, build = [], [], Conversation.objects.get, reading.build_cart
    monkeypatch.setattr(type(Conversation.objects), "get", lambda self, *args, **by: (reads.append(1), get(*args, **by))[1])
    for module in (reading, closing):
        monkeypatch.setattr(module, "build_cart", lambda **of: (builds.append(1), build(**of))[1], raising=False)
    assert look(world).ask.topic == "order"
    assert (len(reads), len(builds)) == (1, 1)


# ── o sim ────────────────────────────────────────────────────────────────────


def test_yes_registers_the_order_the_person_read(world):
    order = ordered(world)
    assert (order.total_q, order.data["payment"]["method"], order.data["customer"]["ref"]) == (5000, "pix", world.customer.ref)
    sealed = order.snapshot["data"]
    assert sealed["legal"] == order_legal_snapshot() and sealed["save_as_default"] is False
    assert sealed["concierge"] == {"conversation_id": world.talk.pk}
    talk = Conversation.objects.get(pk=world.talk.pk)
    assert (talk.session_key, talk.last_order_ref) == ("", order.ref)
    view = look(world)
    assert view.ask is None and any(order_view_link.url_for(order) in block.text for block in view.blocks)
    assert not any("http" in block.read for block in view.blocks)


def test_the_same_yes_twice_and_another_yes_get_the_order_that_was_born(world):
    ask = ready(world)
    first = answer(world, ask)
    assert answer(world, ask) == first and first.state == "applied"
    assert answer(world, replace(ask, id=ask.id + "9")).block.text == first.block.text
    assert Order.objects.count() == 1


def test_a_fall_in_the_middle_leaves_no_order_and_the_turn_runs_again(world, monkeypatch):
    ask, real = ready(world), acting._keep
    monkeypatch.setattr(acting, "_keep", lambda *args: (_ for _ in ()).throw(RuntimeError("caiu")))
    assert answer(world, ask).state == "unknown"
    assert Order.objects.count() == 0 and Session.objects.filter(state="open").count() == 1
    monkeypatch.setattr(acting, "_keep", real)
    assert answer(world, ask).state == "applied" and Order.objects.count() == 1


def _dearer(world):
    ListingItem.objects.filter(product__sku="PAO").update(price_q=2600)
    session = Session.objects.get(state="open")
    carts.reprice(session_key=session.session_key, channel_ref="web")


def _dearer_unseen(world):
    ListingItem.objects.filter(product__sku="PAO").update(price_q=2600)


def _sold_out(world):
    from shopman.stockman import stock
    Hold.objects.all().delete()
    for quant in Quant.objects.filter(sku="PAO"):
        stock.adjust(quant, 0, reason="acabou")


def _day_gone(world):
    session = Session.objects.get(state="open")
    session.data = {**session.data, "delivery_date": _in(-1).isoformat()}
    session.save(update_fields=["data"])


def _allergic(world):
    act(world, avoid("castanhas", words=""), slot="m5:1")


def _more(world):
    carts.set_item_qty(session_key=Session.objects.get(state="open").session_key, channel_ref="web", origin_channel="web", sku="PAO", qty=3)


@pytest.mark.parametrize("change", [_dearer, _dearer_unseen, _sold_out, _day_gone, _allergic, _more])
def test_what_changes_between_the_summary_and_the_yes_does_not_close(world, change):
    ask = ready(world)
    change(world)
    receipt = answer(world, ask)
    assert receipt.state == "refused" and Order.objects.count() == 0, receipt
    view = look(world)
    assert (view.ask.id != ask.id and view.ask.kind == "consent") if change not in (_sold_out, _day_gone) else (view.ask is None and view.missing)
    if view.ask:
        assert view.ask.block.text != ask.block.text
        assert answer(world, view.ask).state == "applied" and Order.objects.count() == 1


def test_a_refused_summary_and_a_refused_seal_never_keep_the_same_question(world, monkeypatch):
    ask, real = ready(world), checkout.process_ops

    def refuse(**_kwargs):
        raise ValidationError(code="insufficient_supply", message="interno", context={"sku": "PAO"})

    monkeypatch.setattr(checkout, "process_ops", refuse)
    told = answer(world, ask)
    assert told.state == "refused" and "Pão de campanha não está disponível agora" in told.block.text and "interno" not in told.block.text
    monkeypatch.setattr(checkout, "process_ops", real)
    assert look(world).ask.id != ask.id and answer(world, ask).state == "refused" and Order.objects.count() == 0


def test_no_only_takes_the_question_down(world):
    ask, before = ready(world), Session.objects.get(state="open").items
    told = answer(world, ask, False)
    view = look(world)
    assert told.state == "applied" and "não registrei" in told.block.text
    assert view.ask is None and view.missing and Session.objects.get(state="open").items == before and not Order.objects.exists()
    assert offers(view)["close"].enabled and offers(view)["close"].asks
    act(world, Call("close", {}), slot="m2:1")
    again = look(world).ask
    assert again.id != ask.id and again.block == ask.block
    assert answer(world, ask).block == told.block and not Order.objects.exists()        # a mesma vaga, o mesmo recibo
    act(world, Call("close", {}), slot="m3:1")
    assert answer(world, again, "yes").state == "applied"


def test_a_change_of_the_cart_asks_again_after_a_no(world):
    answer(world, ready(world), "no")
    act(world, put("PAO", 3), slot="m2:1")
    assert "3 × Pão de campanha" in look(world).ask.block.text


@pytest.mark.parametrize("moved", [{"turn_fence": 5}, {"state": "handoff"}])
def test_a_conversation_that_moved_on_registers_nothing(world, moved):
    ask = ready(world)
    Conversation.objects.filter(pk=world.talk.pk).update(**moved)
    assert answer(world, ask).state == "refused" and not Order.objects.exists()


def test_the_model_asking_to_close_opens_the_question_and_registers_nothing(world):
    answer(world, ready(world), False)
    assert act(world, Call("close", {}), slot="m2:1").state == "applied"
    assert look(world).ask and not Order.objects.exists()


def test_without_a_phone_the_order_does_not_close_here(world):
    ready(world)
    Conversation.objects.filter(pk=world.talk.pk).update(phone="")
    view = look(world)
    assert view.ask is None and view.missing == closing.NO_PHONE


# ── a alergia chega à cozinha ────────────────────────────────────────────────


def test_the_allergy_goes_in_the_note_of_the_order_and_the_summary_shows_it(world):
    _hears(world, "tenho choque com castanhas")
    act(world, avoid("castanhas", words="choque com castanhas"), avoid("soja", "meu filho"),
        Call("note", {"about": "pedido", "text": "sem sacola"}), slot="m9:1")
    ask = ready(world)
    note = 'Alergia avisada pelo cliente: castanhas, soja (meu filho). Nas palavras do cliente: "choque com castanhas". sem sacola'
    assert f"Observação para a cozinha: {note}" in ask.block.text
    assert answer(world, ask).state == "applied"
    order = Order.objects.get()
    assert order.data["order_notes"] == note
    assert flags(world)["avoids"] == [] and not world.customer.metadata.get("avoids")
    assert not world.customer.preferences.exists()


def test_a_conflict_holds_the_yes(world):
    attributes.set(Product.objects.get(sku="PAO"), "alergenos", ["glúten"], source="manual", reviewed=True)
    ready(world)
    act(world, avoid("glúten"), slot="m2:1")
    view = look(world)
    assert view.ask is None
    assert view.missing == ("Pão de campanha leva glúten, e você comentou da alergia. Gostaria de trocar por outro item ou tirar da sacola? "
                            "Se preferir, chamo alguém da equipe para ajudar.")
    assert offers(view)["close"].reason == view.missing


def test_an_allergy_told_after_the_order_reaches_the_kitchen_and_leaving_it_out_asks(world):
    order = ordered(world)
    told = act(world, avoid("castanhas"), slot="m2:1")
    order.refresh_from_db()
    assert told.state == "applied" and order.ref in told.block.text and order.data["order_notes"].startswith("Alergia avisada pelo cliente: castanhas.")
    asked = act(world, forget("alergia a castanhas"), slot="m3:1")
    order.refresh_from_db()
    ask = look(world).ask
    assert asked.state == "applied" and "castanhas" in order.data["order_notes"] and ask.kind == "consent" and "castanhas" in ask.block.text
    assert answer(world, ask).state == "applied"
    order.refresh_from_db()
    assert not order.data.get("order_notes") and look(world).ask is None


def test_the_allergy_told_again_takes_down_the_question_of_leaving_it_out(world):
    order = ordered(world)
    act(world, avoid("castanhas"), slot="m2:1")
    act(world, forget("alergia a castanhas"), slot="m3:1")
    old = look(world).ask
    _hears(world, "é choque com castanhas")
    act(world, avoid("castanhas", words="choque com castanhas"), slot="m4:1")
    assert look(world).ask is None        # reafirmar já respondeu
    assert answer(world, old).state == "refused"
    order.refresh_from_db()
    assert "castanhas" in order.data["order_notes"] and "choque" in order.data["order_notes"]
    act(world, forget("alergia a castanhas"), slot="m5:1")
    assert look(world).ask.id.rpartition(":")[0] != old.id.rpartition(":")[0]        # nem só pela contagem: o aviso é outro


def test_the_notice_that_only_the_order_keeps_can_be_forgotten(world):
    """O pedido leva o aviso com ele, e a conversa recomeça sem: a lista do que se desfaz mostra os dois."""
    def noted():
        return next((offer.args["noted"]["enum"] for offer in look(world).offers if offer.ref == "forget_allergy"), None)

    ready(world)
    act(world, avoid("castanhas"), slot="m9:1")
    order_ref = (answer(world, look(world).ask), Order.objects.get().ref)[1]
    assert flags(world)["avoids"] == [] and noted() == ["alergia a castanhas"]
    act(world, avoid("soja", "meu filho"), put("PAO", 1), slot="m2:1")
    assert sorted(noted()) == ["alergia a castanhas", "alergia a soja (meu filho)"]        # o mesmo aviso não sai duas vezes
    told = act(world, forget("alergia a castanhas"), slot="m3:1")
    ask = look(world).ask
    assert "Não havia" not in told.block.text and ask.id.startswith(f"untell:{order_ref}") and "castanhas" in ask.block.text
    assert answer(world, ask).state == "applied" and noted() == ["alergia a soja (meu filho)"]
    late = act(world, forget("alergia a castanhas"), slot="m4:1")        # a mesa era a de antes
    assert late.block.text.startswith("Não havia aviso de alergia a castanhas.")


def test_who_warns_with_the_order_made_also_hears_about_the_kitchen_once(world):
    ordered(world)
    block = act(world, avoid("castanhas"), slot="m2:1").block
    assert block.text.count("compartilhada") == block.read.count("compartilhada") == 1 and KITCHEN in block.text and reading.SAYS in block.read


def test_no_offer_of_closing_has_a_loose_yes_or_no(world):
    act(world, receive(mode="pickup", pay="pix"), slot="m9:1")
    offers = [*look(world).offers]
    ordered(world)
    act(world, avoid("castanhas"), put("PAO", 1), slot="m2:1")
    act(world, Call("document", {}), slot="m3:1")
    offers += look(world).offers
    assert {"close", "cancel", "document", "no_document", "forget_allergy"} <= {offer.ref for offer in offers} and loose(offers) == []


def test_an_allergy_told_when_the_order_is_ready_goes_to_the_team_and_is_not_said_to_be_noted(world):
    order = ordered(world)
    Order.objects.filter(pk=order.pk).update(status="ready")
    told = act(world, avoid("castanhas"), slot="m2:1")
    alert = OperatorAlert.objects.filter(order_ref=order.ref, audience="orders").latest("pk")
    assert told.block.text.startswith(f"O pedido {order.ref} já não muda por aqui. Avisei a equipe da alergia a castanhas, e ela fala com você.")
    assert "castanhas" in alert.message and "Anotei" not in told.block.text
    order.refresh_from_db()
    assert not order.data.get("order_notes")


# ── o pedido desta conversa ──────────────────────────────────────────────────


def test_who_did_not_prove_the_number_sees_and_cancels_only_what_was_born_here(world):
    other = world.buy(fulfillment_type="pickup", delivery_address="", delivery_address_structured={})
    ask = stranger(world)
    assert answer(world, ask, assurance="anonymous").state == "applied"
    mine = Order.objects.exclude(pk=other.pk).get()
    for assurance in ("anonymous", "transported"):
        view = look(world, assurance=assurance)
        assert offers(view)["order"].args["order"]["enum"] == [mine.ref] == offers(view)["cancel"].args["order"]["enum"]
        assert other.ref not in _table(view) + "".join(block.text for block in view.blocks)
        shown = look(world, "order", assurance=assurance, order=mine.ref, send="link")
        assert order_view_link.url_for(mine) in shown.blocks[0].text
        assert "Não encontrei" in look(world, "order", assurance=assurance, order=other.ref).read
        assert act(world, Call("cancel", {"order": other.ref}), slot=f"x{assurance}:1", assurance=assurance).state == "refused"
    act(world, Call("cancel", {"order": mine.ref}), slot="m2:1", assurance="anonymous")
    assert answer(world, look(world, assurance="anonymous").ask, assurance="anonymous").state == "applied"
    mine.refresh_from_db()
    other.refresh_from_db()
    assert mine.status == "cancelled" != other.status


def test_an_order_of_the_account_neither_opens_nor_cancels_to_who_did_not_prove_the_number(world):
    """O endereço do canal só conta o estado do pedido da conta, mesmo recém-encerrado: sem link, sem cancelar."""
    order = world.buy(fulfillment_type="pickup", delivery_address="", delivery_address_structured={})
    for status in ("new", "cancelled"):
        Order.objects.filter(pk=order.pk).update(status=status, cancelled_at=timezone.now() if status == "cancelled" else None)
        view, one = look(world, assurance="transported"), look(world, "order", assurance="transported", order=order.ref, send="link")
        assert offers(view)["order"].args["order"]["enum"] == [order.ref] and "cancel" not in offers(view)
        assert "/pedido/" not in "".join(block.text for block in (*view.blocks, *one.blocks))
        assert act(world, Call("cancel", {"order": order.ref}), slot=f"{status}:1", assurance="transported").state == "refused"


def test_the_order_of_a_cart_brought_from_the_site_is_born_here(world, settings):
    """A sacola do site, trazida para a conversa e fechada nela: o pedido é desta conversa, mesmo a quem deixou de provar o número."""
    settings.SHOPMAN_CONCIERGE = {**getattr(settings, "SHOPMAN_CONCIERGE", {}), "transfer_enabled": True}
    journey.seed_channel("whatsapp", "WhatsApp", config=journey.WEB_CHANNEL_CONFIG)
    listing = journey.seed_listing("whatsapp", "WhatsApp")
    for row in ListingItem.objects.filter(listing__ref="web"):
        ListingItem.objects.create(listing=listing, product=row.product, price_q=row.price_q)
    Conversation.objects.filter(pk=world.talk.pk).update(channel_ref="whatsapp", session_key="")
    assert act(world, _brings(world), slot="m8:1").state == "applied"
    order = ordered(world)
    assert order.snapshot["data"]["concierge"] == {"conversation_id": world.talk.pk}
    for assurance in ("transported", "anonymous"):
        assert order_view_link.url_for(order) in look(world, "order", assurance=assurance, order=order.ref, send="link").blocks[0].text
        assert offers(look(world, assurance=assurance))["cancel"].args["order"]["enum"] == [order.ref]


def test_an_order_closed_for_more_than_the_link_lives_is_not_shown(world):
    ask = stranger(world)
    answer(world, ask, assurance="anonymous")
    Order.objects.update(status="completed", completed_at=timezone.now() - timedelta(days=8))
    view = look(world, assurance="anonymous")
    assert "order" not in offers(view) and Order.objects.get().ref not in _table(view)


def test_the_open_pix_is_in_the_root_and_its_code_never_reaches_the_model(world):
    order = ordered(world)
    Order.objects.filter(pk=order.pk).update(status="accepted", data={**order.data, "payment": {
        **order.data["payment"], "copy_paste": PLANTED["pix"], "expires_at": (timezone.now() + timedelta(minutes=9)).isoformat()}})
    for view in (look(world), look(world, "order", order=order.ref, send="link")):
        told = [block.text for block in view.blocks]
        assert told[-1] == PLANTED["pix"] and reading.PIX_NEXT in told[-2] and "abaixo" not in told[-2] and PLANTED["pix"] not in _table(view)


CHECKING = "Estamos conferindo a disponibilidade. Se não conseguirmos confirmar, devolvemos o valor."
CLOSED = "Estamos fechados agora. Conferimos seu pedido quando abrirmos, hoje às 14h."


@pytest.mark.parametrize("mode, opens, days, waits", [
    ("manual", "08:00", 0, CHECKING), ("auto_cancel", "08:00", 0, CHECKING), ("manual", "14:00", 0, CLOSED),
    ("manual", "08:00", 1, "A loja confirma e avisa por aqui. Se não puder, devolvemos o valor. Sua encomenda é para amanhã"),
    ("immediate", "08:00", 0, ""), ("auto_confirm", "14:00", 0, ""),
])
def test_the_order_to_pay_says_the_shop_still_has_to_accept_it(world, mode, opens, days, waits):
    """31/12: sem o aviso de pedido recebido, ninguém dizia que a loja ainda confirma. A frase é a da página depois de pago."""
    order, channel = ordered(world), Channel.objects.get(ref=world.talk.channel_ref)
    Hold.objects.all().delete()        # o pão desta loja é da fornada: aqui ele já está na prateleira, fora da fila
    channel.config = {**(channel.config or {}), "confirmation": {"mode": mode, "timeout_minutes": 5}}
    channel.save()
    world.shop.opening_hours = {day: {"open": opens, "close": "19:00"} for day in DAY_ORDER}
    world.shop.save()
    data = {**order.data, "delivery_date": _in(days).isoformat(), "delivery_time_slot": "slot-09" if days else order.data["delivery_time_slot"], "payment": {
        **order.data["payment"], "copy_paste": PLANTED["pix"], "expires_at": (timezone.now() + timedelta(minutes=9)).isoformat()}}
    Order.objects.filter(pk=order.pk).update(data=data)
    said = look(world).blocks[-2].text
    assert "Falta só o pagamento." in said
    assert (waits in said) if waits else not any(word in said for word in ("conferi", "Conferi", "confirma ")), said
    assert not waits or waits in look(world, "order", order=order.ref, send="").read        # quem responde depois também sabe
    Order.objects.filter(pk=order.pk).update(status="accepted")
    assert not waits or waits.partition(".")[0] not in look(world).blocks[-2].text


def test_the_table_says_the_open_cart_is_not_an_order_yet(world):
    """Treino, c19: "a sacola fica registrada para retirada", sem pedido nenhum, e a revisão aprovou: nada na mesa a desmentia."""
    def table():
        return look(world).read.splitlines()

    assert table()[[line.startswith("Sacola inteira: ") for line in table()].index(True) + 1] == reading.NOT_AN_ORDER
    order = ordered(world)
    assert reading.NOT_AN_ORDER not in table() and any(line.startswith(f"Pedido em andamento {order.ref}: ") for line in table())
    act(world, put("PAO", 1), slot="m7:1")        # outra sacola, com o pedido de pé: cada linha fala do seu
    assert table().count(reading.NOT_AN_ORDER) == 1 and any(line.startswith(f"Pedido em andamento {order.ref}: ") for line in table())
    act(world, put("PAO", 0), slot="m8:1")
    assert reading.NOT_AN_ORDER not in table()


# ── cancelar ─────────────────────────────────────────────────────────────────


def test_cancelling_asks_says_what_happens_with_the_money_and_leaves_a_trace(world):
    order = ordered(world)
    _hears(world, "cancela, mudei de ideia")
    asked = act(world, Call("cancel", {"order": order.ref}), slot="m2:1")
    order.refresh_from_db()
    assert asked.state == "applied" and order.status != "cancelled"
    ask = look(world).ask
    assert ask.kind == "consent" and order.ref in ask.block.text and "Pão de campanha" in ask.block.text
    told = answer(world, ask)
    order.refresh_from_db()
    assert told.state == "applied" and order.status == "cancelled" and order.data["cancelled_by"] == "concierge"
    event = order.events.get(type="concierge_cancelled")
    assert event.payload["conversation_id"] == world.talk.pk and "cancela, mudei de ideia" in event.payload["note"]
    assert answer(world, ask) == told and look(world).ask is None


def test_not_cancelling_keeps_the_order(world):
    order = ordered(world)
    act(world, Call("cancel", {"order": order.ref}), slot="m2:1")
    told = answer(world, look(world).ask, False)
    order.refresh_from_db()
    assert "segue como está" in told.block.text and order.status != "cancelled" and look(world).ask is None


def test_a_pix_that_falls_between_the_question_and_the_yes_asks_again_with_the_money(world):
    order = ordered(world)
    intent = PaymentService.create_intent(order.ref, order.total_q, "pix")
    Order.objects.filter(pk=order.pk).update(status="accepted", data={**order.data, "payment": {**order.data["payment"], "intent_ref": intent.ref}})
    act(world, Call("cancel", {"order": order.ref}), slot="m2:1")
    ask = look(world).ask
    PaymentService.authorize(intent.ref, gateway_id="g1")
    PaymentService.capture(intent.ref)
    assert answer(world, ask).state == "refused"
    order.refresh_from_db()
    again = look(world).ask
    assert order.status == "accepted" and again.id != ask.id and "R$ 50,00 do seu Pix" in again.block.text.replace("\u00a0", " ")
    assert answer(world, again).state == "applied"


def _leaves_the_list(world, order):
    """O pedido sai da conversa entre a leitura e o gesto: o cancelamento recusa."""
    Order.objects.filter(pk=order.pk).update(status="completed")


def test_when_the_cancel_is_refused_the_cart_does_not_change_either(world):
    """Uma fala, uma transação: ou tudo, ou só o aviso de alergia, que é um fato sobre a pessoa."""
    order = ordered(world)
    _leaves_the_list(world, order)
    told = act(world, put("PAO", 1), avoid("castanhas"), Call("cancel", {"order": order.ref}), slot="m2:1")
    talk = Conversation.objects.get(pk=world.talk.pk)
    assert told.state == "refused" and not talk.session_key and not Session.objects.filter(state="open").exists()
    assert "Coloquei" not in told.block.text and "coloquei" not in told.block.text
    assert "castanhas" in told.block.text and [one["about"] for one in talk.flags["avoids"]] == ["castanhas"]
    assert "m2:1" not in str(talk.flags["receipts"])        # recusado não ocupa a vaga


def test_the_allergy_reaches_the_kitchen_even_when_the_cart_refuses(world):
    order = ordered(world)
    told = act(world, put("PAO", 9999), avoid("castanhas"), slot="m2:1")
    order.refresh_from_db()
    assert told.state == "refused" and "castanhas" in order.data["order_notes"] and "Avisei a cozinha" in told.block.text
    assert not Session.objects.filter(state="open").exists()


def test_the_cart_and_the_cancel_of_one_message_are_one_receipt(world):
    order = ordered(world)
    told = act(world, put("PAO", 1), avoid("castanhas"), Call("cancel", {"order": order.ref}), slot="m2:1")
    assert told.state == "applied" and "oloquei" in told.block.text and "Avisei a cozinha" in told.block.text
    assert look(world).ask.id.startswith(f"cancel:{order.ref}")
    assert [slot for slot, *_told in flags(world)["receipts"] if slot.startswith("m2:1")] == ["m2:1"]
    assert act(world, put("PAO", 1), avoid("castanhas"), Call("cancel", {"order": order.ref}), slot="m2:1") == told


def test_when_the_kitchen_has_started_the_order_stays_and_the_person_in_charge_is_offered(world):
    order = ordered(world)
    act(world, Call("cancel", {"order": order.ref}), slot="m2:1")
    ask = look(world).ask
    Order.objects.filter(pk=order.pk).update(status="preparing")
    assert answer(world, ask).state == "refused"
    offered = look(world).ask
    assert offered.block.text == "O preparo já começou, e o pedido não pode mais ser cancelado. Quer que o responsável fale com você?"
    assert "O responsável pela casa vai te chamar" in answer(world, offered).block.text
    order.refresh_from_db()
    assert order.status == "preparing" and order.events.filter(type="customer_contact_requested").exists()
    assert "cancel" not in offers(look(world))


# ── CPF na nota ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize("text, asked, found", [
    (f"cpf na nota {SHAPED}", False, (CPF, "cpf na nota [CPF informado]", True)),
    (f"{SHAPED}, por favor", False, (CPF, "[CPF informado], por favor", True)),
    (f"meu CPF: {CPF}", False, (CPF, "meu CPF: [CPF informado]", True)),
    ("390 533 447 05", True, (CPF, "[CPF informado]", True)),
    (CPF, True, (CPF, "[CPF informado]", True)),
    (CPF, False, ("", "[número informado]", False)),        # dígitos soltos: pergunta, não adivinha
    ("390.533.447-06", False, ("39053344706", "[CPF informado]", True)),        # a forma é de CPF: a loja diz que não confere
    ("CNPJ 11.222.333/0001-81", False, ("11222333000181", "CNPJ [CPF informado]", True)),
    ("meu telefone é 43991234567", False, None), ("quero 12 pães às 10", True, None), ("meu telefone, não o cpf: 43991234567", False, None),
])
def test_the_document_is_recognized_before_the_model_reads(text, asked, found):
    assert typed_document(text, asked=asked) == found


OTHER, OTHER_SHAPED = "11144477735", "111.444.777-35"


@pytest.mark.parametrize("text, asked, found", [
    (f"{SHAPED} ou {OTHER_SHAPED}", False, (f"{CPF} {OTHER}", "[CPF informado] ou [CPF informado]", True)),
    (f"cpf {CPF} {OTHER}", False, (f"{CPF} {OTHER}", "cpf [CPF informado] [CPF informado]", True)),
    ("cpf 390 533 447 05 111 444 777 35", False, (f"{CPF} {OTHER}", "cpf [CPF informado] [CPF informado]", True)),
    (f"{CPF}/{OTHER}", True, (f"{CPF} {OTHER}", "[CPF informado]/[CPF informado]", True)),
    (f"{SHAPED}, repito, {CPF}", False, (CPF, "[CPF informado], repito, [CPF informado]", True)),        # o mesmo, duas vezes
    (f"390.533.447-06, digo, {SHAPED}", False, (CPF, "[CPF informado], digo, [CPF informado]", True)),        # só um confere
    ("cpf: nota 05 390 533 447 05", False, (CPF, "cpf: nota 05 [CPF informado]", True)),        # o número ao lado não o esconde de nós
    (f"{CPF} e {OTHER}", False, ("", "[número informado] e [número informado]", False)),
    (f"cpf {CPF}, celular 43991234567", True, (CPF, "cpf [CPF informado], celular 43991234567", True)),        # o celular segue na fala
])
def test_every_document_of_the_message_is_hidden(text, asked, found):
    assert typed_document(text, asked=asked) == found


def test_two_documents_ask_which_and_none_is_guessed(world):
    ready(world)
    told = act(world, Answer(closing.TAX_ID, f"{CPF} {OTHER}", ("m2",)), slot="m2")
    ask = look(world).ask
    assert told.state == "applied" and ask.kind == "sealed:tax_id" and ask.block.text == closing.WHICH_DOCUMENT
    assert not Session.objects.get(state="open").data.get("fiscal") and OTHER not in str(told) + str(flags(world))


def _nowhere(world, *told) -> None:
    """O número não está em nada que a IA lê nem em nada que a conversa guarda."""
    kept = str(flags(world)) + str(list(ConversationMessage.objects.values_list("text", "envelope")))
    everything = _table(look(world)) + str(look(world).ask) + str(told) + kept
    assert not [part for part in (CPF, SHAPED, CPF[:-2]) if part in everything]


def test_the_document_is_asked_only_when_wanted_and_goes_to_the_order(world):
    assert "CPF" not in ready(world).block.text
    opened = act(world, Call("document", {}), slot="m2:1")
    ask = look(world).ask
    assert ask.kind == "sealed:tax_id"
    wrong = act(world, Answer(ask.id, "39053344706", ("m3",)), slot="m3")
    assert wrong.state == "refused" and look(world).ask.id != ask.id and look(world).ask.kind == "sealed:tax_id"
    told = act(world, Answer(look(world).ask.id, CPF, ("m4",)), slot="m4")
    assert told.state == "applied" and "final 05" in told.block.text and "05" not in told.block.read
    summary = look(world).ask
    assert "CPF na nota: final 05" in summary.block.text and "05" not in summary.block.read.replace(f"{_in(0):%d/%m}", "")
    _nowhere(world, opened, wrong, told)
    assert answer(world, summary).state == "applied" and Order.objects.get().data["fiscal"] == {"tax_id": CPF}
    _nowhere(world)


def test_a_document_nobody_asked_for_is_taken_and_can_be_left_out(world):
    ready(world)
    told = act(world, Answer(closing.TAX_ID, CPF, ("m2",)), slot="m2")
    assert told.state == "applied" and "final 05" in look(world).ask.block.text
    assert act(world, Call("no_document", {}), slot="m3:1").state == "applied"
    assert "final 05" not in look(world).ask.block.text and not Session.objects.get(state="open").data["fiscal"]


def test_loose_digits_only_open_the_question(world):
    ready(world)
    told = act(world, Answer(closing.TAX_ID, "", ("m2",)), slot="m2")
    assert told.state == "applied" and look(world).ask.kind == "sealed:tax_id" and not Session.objects.get(state="open").data.get("fiscal")


def test_the_document_of_the_account_is_offered_only_to_who_proved_the_number(world):
    world.customer.document = CPF
    world.customer.save()
    ready(world)
    act(world, Call("document", {}), slot="m2:1")
    ask = look(world).ask
    assert ask.kind == "consent" and "final 05" in ask.block.text and "05" not in ask.block.read
    told = answer(world, ask)
    assert told.state == "applied" and Session.objects.get(state="open").data["fiscal"] == {"tax_id": CPF}
    _nowhere(world, told)
    act(world, Call("no_document", {}), Call("document", {}), slot="m3:1")
    answer(world, look(world).ask, False)
    assert look(world).ask.kind == "sealed:tax_id"        # não quer o do cadastro: qual, então?


def test_the_document_of_the_account_is_not_known_to_who_did_not_prove_it(world):
    world.customer.document = CPF
    world.customer.save()
    stranger(world)
    Conversation.objects.filter(pk=world.talk.pk).update(phone=world.customer.phone, customer_ref=world.customer.ref)
    act(world, Call("document", {}), slot="m2:1", assurance="transported")
    assert look(world, assurance="transported").ask.kind == "sealed:tax_id"


def test_after_the_order_the_document_goes_to_the_team(world):
    order = ordered(world)
    told = act(world, Answer(closing.TAX_ID, CPF, ("m2",)), slot="m2")
    alert = OperatorAlert.objects.filter(order_ref=order.ref, audience="orders").latest("pk")
    assert told.block.text == f"O pedido {order.ref} já não muda por aqui. Avisei a equipe do CPF ou CNPJ na nota, e ela fala com você."
    assert "CPF" in alert.message and CPF not in alert.message + str(told) + str(flags(world))


# ── o turno inteiro ──────────────────────────────────────────────────────────


class _Shelf:
    def __init__(self, talk):
        self.talk, self.saved = talk, []

    def load(self, _key):
        return self.talk

    def save(self, _rev, _consumed, out, record):
        self.saved.append((out, record))
        return True


def _turn(world, said, *steps, armed=None, readers=(), shown="", at="m7"):
    now = datetime(2026, 1, 5, 12, tzinfo=timezone.get_current_timezone())
    shelf = _Shelf(Talk(0, "auto", (Inbound(at, now, "text", said),), armed.id if armed else "", now - timedelta(seconds=30),
                        armed.block.read if armed else shown, (), "verified", ()))
    model = type("Script", (), {"step": lambda self, table, left=list(steps): left.pop(0)})()
    turn(str(world.talk.pk), store=ClosingStore(), model=model, shelf=shelf, clock=lambda: now, checks=(), readers=readers,
         profile=Profile(max_steps=4, deadline_s=99, settle_s=3, fallback="Tive um tropeço."))
    return shelf.saved[-1]


def test_who_asks_for_an_hour_that_does_not_fit_and_closes_is_asked_the_hour_and_not_the_yes(world):
    """"Tira um pão, marca às 19h e fecha", com outra hora já na sacola: o resumo com a hora antiga pediria um sim que ela não deu."""
    ready(world)
    act(world, receive(day=_in(1).isoformat()), slot="m8:1")
    act(world, receive(time="15:00"), slot="m9:1")
    before = look(world).ask
    answer(world, before, value=False)        # deixou para depois: fechar volta a ser um pedido dela
    step = (put("PAO", 1), receive(time="19:00"), Call("close", {}))
    out, _record = _turn(world, "tira um pão, marca às 19h e fecha", step, Say(()))
    session = Session.objects.get(state="open")
    assert [item["qty"] for item in session.items if item["sku"] == "PAO"] == [1] and not session.data["delivery_time_slot"]
    heard = "\n".join(out.parts)
    assert out.ask is None and look(world).ask is None and "Posso registrar?" not in heard and "com estes itens, temos: " in heard, heard
    _turn(world, "sim", Say(()), armed=out.ask, readers=(lambda _shown, _said: (True, False),) * 2)
    answer(world, before)        # nem o sim ao resumo de antes, cuja vaga já é do "deixa para depois"
    assert not Order.objects.exists()


def test_a_yes_in_the_turn_answers_with_the_receipt_and_the_link_and_nothing_twice(world):
    ask = ready(world)
    out, record = _turn(world, "sim", armed=ask, readers=(lambda _shown, _said: (True, False),) * 2)
    order = Order.objects.get()
    message = "\n".join(out.parts)
    assert record.reasons == () and message.count(f"Pedido {order.ref} registrado") == 1 and message.count(order_view_link.url_for(order)) == 1
    assert out.ask is None and "http" not in out.read
    assert message.count(order.ref) == 1 + order_view_link.url_for(order).count(order.ref) and "Pedido recebido" not in message


def test_a_yes_to_what_is_gone_says_so_once(world, monkeypatch):
    """O item acaba na hora do sim, e a IA cala: a recusa já disse o que falta e o que se pode fazer."""
    def gone(**_):
        _sold_out(world)
        raise ValidationError(code="insufficient_supply", message="interno", context={"sku": "PAO"})

    ask = ready(world)
    monkeypatch.setattr(checkout, "process_ops", gone)
    out, _record = _turn(world, "sim", armed=ask, readers=(lambda _shown, _said: (True, False),) * 2)
    assert out.parts == (f"Ainda não registrei o seu pedido. Pão de campanha não está disponível agora. {closing.SWAP}",)


def test_what_is_gone_on_another_day_is_said_with_the_day(world, monkeypatch):
    """A sacola é de outro dia: "agora" responderia outra pergunta. Vale para a recusa do envio e para o que falta."""
    Product.objects.filter(sku="PAO").update(shelf_life_days=None)
    ready(world)
    hour = "09:00"
    moved = act(world, receive(day=_in(3).isoformat(), time=hour), slot="m2:1")
    assert moved.state == "applied", moved
    view, gone = look(world), f"Pão de campanha não está disponível para {_day(3)}."
    ask = view.ask
    assert ask and ask.kind == "consent", view.missing

    def refuse(**_):
        raise ValidationError(code="insufficient_supply", message="interno", context={"sku": "PAO"})

    monkeypatch.setattr(checkout, "process_ops", refuse)
    assert answer(world, ask).block.text == f"Ainda não registrei o seu pedido. {gone} {closing.SWAP}"
    _sold_out(world)
    view = look(world)
    assert (view.ask, view.missing) == (None, gone)


@pytest.mark.parametrize("days, said", [(0, "De Pão de campanha, consigo até 2 unidades."), (3, "Para {day}, consigo até 2 Pão de campanha.")])
def test_what_is_there_in_part_is_said_with_how_many(world, monkeypatch, days, said):
    """5 na sacola e 2 no dia: "não está disponível" seria mentira. Na recusa do envio, no que falta e no que a IA lê, igual."""
    Product.objects.filter(sku="PAO").update(shelf_life_days=None)
    ask, said = ready(world, put("PAO", 5)), said.format(day=_day(days))
    if days:
        hour = "09:00"
        moved = act(world, receive(day=_in(days).isoformat(), time=hour), slot="m2:1")
        assert moved.state == "applied", moved
        ask = look(world).ask

    def less(**_):
        """A reserva venceu e outra pessoa levou uma parte."""
        Hold.objects.all().delete()
        Quant.objects.filter(sku="PAO").update(_quantity=2, _allow_quantity_update=True)
        raise ValidationError(code="insufficient_supply", message="interno", context={"sku": "PAO"})

    monkeypatch.setattr(checkout, "process_ops", less)
    out, _record = _turn(world, "sim", armed=ask, readers=(lambda _shown, _said: (True, False),) * 2)
    assert out.parts == (f"Ainda não registrei o seu pedido. {said} {closing.LESS}",)
    view = look(world)
    assert (view.ask, view.missing) == (None, said)
    listed = next(line for line in view.read.splitlines() if line.startswith("Na sacola, 5 Pão de campanha: "))
    assert said.rstrip(".") in listed and "não está disponível" not in listed


def test_what_left_the_cart_while_the_order_was_sent_is_a_change_not_a_shortage(world, monkeypatch):
    """A sacola é a mesma do site: outra aba tira o item entre o envio e a recusa."""
    ask = ready(world)

    def gone(**_):
        Session.objects.get(state="open").update_items([])
        raise ValidationError(code="insufficient_supply", message="interno", context={"sku": "PAO"})

    monkeypatch.setattr(checkout, "process_ops", gone)
    told = answer(world, ask)
    assert (told.state, told.block.text) == ("refused", closing.CHANGED[0])


def test_with_two_orders_the_one_of_the_receipt_comes_first_and_the_other_keeps_its_name(world):
    old = ordered(world)
    answer(world, ready(world, put("PAO", 1), slot="m5:1"))
    new = Order.objects.exclude(pk=old.pk).get()
    act(world, Call("cancel", {"order": old.ref}), slot="m6:1")
    out, _record = _turn(world, "sim", armed=look(world).ask, readers=(lambda _shown, _said: (True, False),) * 2)
    done, mine, other = out.parts
    assert old.ref in done and mine.startswith("Nada foi cobrado.\nAcompanhe") and old.ref in mine and other.startswith(f"Pedido {new.ref}: ")
    store, who = ClosingStore(), Party(str(world.talk.pk), "verified", 0)
    act(world, put("PAO", 1), slot="m7:1")
    answer(world, ready(world, slot="m8:1"))
    store.act(who, (avoid("castanhas"),), slot="m9:1")        # o recibo fala dos dois: nenhum fica sem nome
    told = [block.text for block in store.look(who, "", {}).blocks if "Acompanhe" in block.text]
    assert len(told) == 3 and all(text.startswith("Pedido ") for text in told)


def test_a_cancelled_order_is_said_once_with_the_money(world):
    order = ordered(world)
    act(world, Call("cancel", {"order": order.ref}), slot="m2:1")
    out, _record = _turn(world, "sim", armed=look(world).ask, readers=(lambda _shown, _said: (True, False),) * 2)
    message = "\n".join(out.parts)
    assert message.lower().count("cancel") == 1 and message.startswith(f"Pronto, cancelei o pedido {order.ref}") and "Acompanhe" in message
    assert "Cancelado. Pedido cancelado" not in "".join(block.text for block in look(world).blocks)


def test_a_question_in_the_middle_is_answered_and_the_total_with_the_question_comes_back(world):
    ask = ready(world)
    out, _record = _turn(world, "até que horas dá para retirar?", Say(("Até as 19h.",)), armed=ask)
    assert [part.replace("\u00a0", " ") for part in out.parts] == ["Até as 19h.", "Total: R$ 50,00. Posso registrar?"] and out.ask == ask


def test_the_question_to_cancel_comes_back_too_and_its_yes_cancels(world):
    order = ordered(world)
    act(world, Call("cancel", {"order": order.ref}), slot="m2:1")
    ask = look(world).ask
    out, _record = _turn(world, "vocês abrem amanhã?", Say(("Abrimos.",)), armed=ask)
    assert out.parts == ("Abrimos.", ask.block.text.split("\n")[-1]) and out.ask == ask and order.ref in out.parts[-1]
    _turn(world, "sim", armed=out.ask, readers=(lambda _shown, _said: (True, False),) * 2)
    order.refresh_from_db()
    assert order.status == "cancelled"


def test_a_no_in_the_turn_says_once_that_nothing_was_registered(world):
    out, _record = _turn(world, "não", armed=ready(world), readers=(lambda _shown, _said: (False, False),) * 2)
    assert out.parts == ("Tudo bem, não registrei nada. A sua sacola continua como está.", "Quando quiser fechar o pedido, é só dizer.")


def test_the_refusal_of_a_yes_stands_alone_when_the_model_speaks_after_it(world):
    """A loja conta, a IA fala, a loja pergunta: a recusa não pode apontar para "a pergunta a seguir"."""
    ask = ready(world)
    _dearer_unseen(world)
    out, _record = _turn(world, "sim, e abre amanhã?", Say(("Abrimos às 8h.",)), armed=ask, readers=(lambda _shown, _said: (True, True),) * 2)
    assert out.parts == ("Algo mudou desde a minha pergunta, então ainda não fiz nada.", "Abrimos às 8h.", out.ask.block.text)
    assert "R$ 52,00" in out.ask.block.text.replace("\u00a0", " ")


@pytest.mark.parametrize("mode, said", [("pickup", "O cliente disse que vem às 10h30."), ("delivery", "O cliente pediu por volta das 10h30.")])
def test_the_kitchen_reads_the_exact_hour_once(world, mode, said):
    """A hora dita não é da observação: a casa a escreve no resumo, com o aviso na frente, e ela sai se a hora muda."""
    Product.objects.filter(sku="PAO").update(shelf_life_days=None)
    ready(world, Call("note", {"about": "pedido", "text": "sem sacola"}))
    desk = lambda: closing._Desk(reading.open_page(Conversation.objects.get(pk=world.talk.pk), Party(str(world.talk.pk), "verified", 0)))        # noqa: E731
    act(world, receive(day=_in(1).isoformat(), time="10:30"), slot="m2:1")
    Session.objects.filter(state="open").update(data={**Session.objects.get(state="open").data, "fulfillment_type": mode})
    assert desk().hour == said
    if mode == "delivery":
        return
    ask = look(world).ask
    assert f"Observação para a cozinha: {said} sem sacola" in ask.block.text and "10h30" not in ask.block.read, ask
    assert answer(world, ask).state == "applied"
    assert Order.objects.get().data["order_notes"] == f"{said} sem sacola" and "delivery_time_said" not in Order.objects.get().data


def test_the_exact_hour_written_in_a_try_that_failed_does_not_double(world, monkeypatch):
    Product.objects.filter(sku="PAO").update(shelf_life_days=None)
    ready(world, Call("note", {"about": "pedido", "text": "sem sacola"}))
    act(world, receive(day=_in(1).isoformat(), time="10:30"), slot="m2:1")
    process = checkout.process_ops

    def fails(**given):
        session = Session.objects.get(state="open")
        session.data = {**session.data, **{op["path"]: op["value"] for op in given["ops"]}}
        session.save(update_fields=["data"])
        raise ValidationError(code="total_changed", message="interno")

    monkeypatch.setattr(checkout, "process_ops", fails)
    answer(world, look(world).ask)
    monkeypatch.setattr(checkout, "process_ops", process)
    assert "cozinha: O cliente disse que vem às 10h30. sem sacola\n" in look(world).ask.block.text
    act(world, receive(time="11:00"), slot="m4:1")
    assert "cozinha: O cliente disse que vem às 11h. sem sacola\n" in look(world).ask.block.text


def test_an_hour_refused_with_everything_ready_does_not_ask_for_the_yes(world):
    """Com 10h30 já na sacola, "às 19h" se recusa sozinho: o resumo com a hora antiga não vai junto."""
    ready(world)
    out, _record = _turn(world, "às 19h", (receive(time="19:00"),), Say(()))
    heard = "\n".join(out.parts)
    assert out.ask is None and "Posso registrar?" not in heard and heard.count("Qual horário você prefere?") == 1, heard


@pytest.mark.parametrize("choice", [{"pay": "pix"}, {"mode": "pickup", "day": 1}])
def test_a_choice_with_the_cart_empty_asks_what_the_person_wants(world, choice):
    """31/12: a pessoa tirou tudo, disse "pix então" e ouviu só "Fica com pagamento Pix.", sem saber o que fazer."""
    choice = {name: _in(value).isoformat() if name == "day" else value for name, value in choice.items()}
    act(world, receive(mode="pickup"), slot="m9:1")
    out, _record = _turn(world, "tira tudo", (put("PAO", 0),), Say(()))
    assert out.parts == ("Tirei 2 × Pão de campanha, e a sua sacola ficou vazia.",), out.parts        # quem tirou tudo pode estar desistindo
    out, _record = _turn(world, "então", (receive(**choice),), Say(()), at="m8")
    assert out.parts[-1] == closing.WANTED and len(out.parts) == 2, out.parts
    out, _record = _turn(world, "até que horas abrem?", Say(("Até as 19h.",)), at="m9")
    assert out.parts == ("Até as 19h.",)        # quem só pergunta o horário, ou se despede, não ouve nada disso


@pytest.mark.parametrize("steps", [
    [(receive(mode="pickup"),), (put("PAO", 2),)], [(put("PAO", 2),), (receive(mode="pickup"),)], [(receive(mode="pickup"), put("PAO", 2))],
])
def test_who_just_asked_for_an_item_is_not_asked_what_she_wants(world, steps):
    """Treino r19, seis conversas: "2 croissants pra retirar", em dois passos, ouvia "O que você gostaria de pedir?" e o item logo abaixo."""
    act(world, put("PAO", 0), slot="m9:1")
    out, _record = _turn(world, "quero 2 pães pra retirar", *steps, Say(()))
    heard = "\n".join(out.parts)
    assert "gostaria de pedir" not in heard and "oloquei 2 × Pão de campanha" in heard and heard.count("?") == 1, heard


def test_an_item_that_is_not_there_does_not_ask_what_she_already_said(world):
    """Treino r19, D4: a sacola fica vazia porque o item não há, e não porque ela não disse o que quer."""
    act(world, put("PAO", 0), slot="m9:1")
    _sold_out(world)
    out, _record = _turn(world, "2 pães pra retirar", (receive(mode="pickup"),), (put("PAO", 2),), Say(("Gostaria de encomendar para amanhã?",)))
    heard = "\n".join(out.parts)
    assert "gostaria de pedir" not in heard and heard.startswith("Fica para retirada.") and "não está disponível agora" in heard, heard


@pytest.mark.usefixtures("atlas")
def test_who_wants_delivery_with_the_cart_empty_is_asked_where_and_then_what(world):
    act(world, receive(mode="pickup"), put("PAO", 0), slot="m9:1")
    out, _record = _turn(world, "quero entrega", (receive(mode="delivery"),), Say(()))
    assert out.parts[-1].startswith("Qual é o endereço da entrega?") and "gostaria de pedir" not in "".join(out.parts)
    out, _record = _turn(world, "Rua Goiás, 45", (where("Rua Goiás, 45"),), Say(()), at="m8")
    assert out.parts[-1] == closing.WANTED, out.parts


def test_the_greeting_that_asked_does_not_silence_the_question_of_the_empty_cart(world):
    """F1: "vou retirar", logo depois de "O que você gostaria de pedir?"."""
    act(world, put("PAO", 0), slot="m9:1")
    out, _record = _turn(world, "vou retirar", (receive(mode="pickup"),), Say(()), shown="Oi! O que você gostaria de pedir?")
    assert out.parts == ("Fica para retirada.", closing.WANTED)


@pytest.mark.usefixtures("atlas")
def test_the_place_of_the_map_without_number_asks_the_number_before_the_day(world):
    """31/12, na página: o ponto do mapa não diz o número da casa. A casa perguntou o dia, e o pedido fecharia sem ele."""
    act(world, put("PAO", 2), receive(mode="delivery"))
    session = Session.objects.get(state="open")
    session.data = {**session.data, "delivery_address": "", "delivery_address_structured": {}}
    session.save(update_fields=["data"])
    noted = answer(world, look(world).ask, value={"latitude": -23.31, "longitude": -51.16})
    asks = "Para a entrega, falta o número (ou S/N). Pode me dizer?"
    assert "Rua Goiás" in noted.block.text and look(world).missing == asks
    act(world, receive(day=_in(0).isoformat(), time="15:00", pay="pix"), slot="m3:1")
    view = look(world)
    assert (view.ask, view.missing) == (None, asks)        # nem com o resto pronto o resumo abre
    act(world, Call("address", {"text": "", "number": "s/n", "neighborhood": "", "complement": ""}), slot="m4:1")
    assert look(world).ask.block.text.count("S/N") == 1
