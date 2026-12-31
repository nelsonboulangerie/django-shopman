"""A conversa inteira, da porta de fora ao WhatsApp: a IA é de roteiro, e o resto é o do ar."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone
from shopman.orderman.models import Directive, Order, Session

from shopman.shop.conversational.kernel.contracts import Answer, Party
from shopman.shop.models import Conversation, ConversationMessage, OutboundAttempt
from shopman.shop.services import business_calendar as calendar
from shopman.storefront.concierge import service
from shopman.storefront.conversation.acting import ASKS
from shopman.storefront.conversation.closing import ClosingStore
from shopman.storefront.conversation.shelf import ShopShelf, _messages
from shopman.storefront.tests.conversation._phone import CONNECTION, ask, say
from shopman.storefront.tests.conversation.test_acting import receive
from shopman.storefront.tests.conversation.test_closing import ready
from shopman.storefront.tests.conversation.test_reading import _in, _options

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("service_hours_clock")]


def items(phone) -> dict[str, int]:
    session = Session.objects.get(session_key=phone.talk.session_key)
    return {line["sku"]: int(line["qty"]) for line in session.items if line["sku"] != "__DELIVERY_FEE__"}


def test_a_message_is_answered_and_changes_the_cart(phone):
    heard = phone.says("quero mais um pão", ask("put", sku="PAO", total_in_cart=3), say("Que bom ter você aqui!"))
    assert heard.partition("\n\n")[2].startswith("Que bom ter você aqui!\n\n") and "Pão de campanha" in heard
    assert items(phone)["PAO"] == 3
    assert not ConversationMessage.objects.filter(kind="inbound", consumed_by__isnull=True).exists()


def test_what_the_mind_reads_is_the_talk_so_far(phone):
    phone.says("oi", say("Boas-vindas!"))
    phone.says("tem pão?", say("Tem, sim."))
    before = phone.mind.read[-2]
    assert '"before": ["a pessoa: oi", "você: Boas-vindas!' in before and '"said": ["tem pão?"]' in before


def test_what_comes_split_is_answered_together(phone):
    phone.writes("quero")
    phone.writes("mais um pão")
    assert phone.says("por favor", say("Claro!")) and len(phone.heard) == 1
    assert '"said": ["quero", "mais um pão", "por favor"]' in phone.mind.read[0]


def test_the_turn_is_recorded_with_what_the_mind_asked_and_never_with_the_text_of_the_house(phone):
    phone.says("quero mais um pão", ask("put", sku="PAO", total_in_cart=3), say("Que bom!"))
    kept = phone.replies[-1].envelope
    assert kept["record"]["steps"] == [ask("put", sku="PAO", total_in_cart=3), say("Que bom!")]
    assert kept["record"]["acts"] == [[f"{phone.talk.messages.filter(kind='inbound').first().pk}:1", "applied"]]


def test_it_is_one_message_and_only_the_code_to_copy_goes_apart():
    code = "00020126" + "A" * 60
    assert _messages(("Oi!", "Tudo bem?", code, "Pague até as 10h.", "", "Obrigada!")) == ["Oi!\n\nTudo bem?", code, "Pague até as 10h.\n\nObrigada!"]


# ── a pergunta armada ────────────────────────────────────────────────────────


@pytest.fixture
def asked(phone):
    """A loja perguntou alguma coisa: aqui, uma pergunta de mentira gravada como a estante a grava."""
    phone.says("oi", say("Oi!"))
    last = phone.replies[-1]
    ConversationMessage.objects.filter(pk=last.pk).update(envelope={**last.envelope, "ask": "order:1", "read": "Posso registrar?"})
    return phone


def armed(phone) -> str:
    binding = phone.talk.transport_bindings.get()
    phone.writes("sim")
    return ShopShelf(phone.talk, binding, service.unanswered_inbound(phone.talk, binding)).load(phone.talk.pk).armed


def test_the_question_that_closes_what_the_person_received_is_armed(asked):
    assert armed(asked) == "order:1"


def test_a_notice_after_the_question_disarms_it(asked):
    asked.talk.messages.create(role="assistant", kind="note", text="Seu pedido saiu", envelope={"kind": "order_notice", "order_ref": "P1"})
    assert armed(asked) == ""


def test_a_question_that_may_not_have_arrived_is_not_armed(asked):
    asked.replies[-1].outbound_attempts.update(state="unknown")
    assert armed(asked) == ""


@pytest.fixture
def receipts(settings, monkeypatch):
    """Um canal que confirma entrega e leitura. O ManyChat de hoje não confirma."""
    settings.SHOPMAN_CONCIERGE["connections"][CONNECTION]["options"]["delivery_receipts"] = True


def is_read(phone):
    """A pessoa leu tudo o que saiu até agora, e o canal conta."""
    for sent in OutboundAttempt.objects.filter(state="accepted"):
        OutboundAttempt.objects.filter(pk=sent.pk).update(provider_receipt_ref=f"r{sent.pk}")
        assert service.apply_delivery_receipt(sent.binding, f"r{sent.pk}", "read")


def test_reading_the_question_later_does_not_disarm_it(asked, receipts):
    before = OutboundAttempt.objects.get().completed_at
    asked.writes("sim")
    is_read(asked)
    binding = asked.talk.transport_bindings.get()
    talk = ShopShelf(asked.talk, binding, service.unanswered_inbound(asked.talk, binding)).load(asked.talk.pk)
    assert (talk.armed, talk.armed_at) == ("order:1", before)


def test_reading_the_first_part_does_not_hold_the_code_that_comes_after(phone, receipts, monkeypatch):
    send = service._dispatch_reply
    monkeypatch.setattr(service, "_dispatch_reply", lambda *args: (send(*args), is_read(phone))[0])
    phone.says("oi", say("Copie:", "COPIE" * 12))
    assert "COPIE" * 12 in phone.heard


def test_a_yes_the_sweep_brought_late_does_not_answer_what_was_asked_after_it(asked):
    """A fala entrou agora, mas a pessoa a escreveu antes de ler a pergunta."""
    asked.writes("sim")
    late = asked.talk.messages.filter(kind="inbound").last()
    long_ago = OutboundAttempt.objects.get().completed_at - timedelta(minutes=2)
    late.envelope |= {"correlation_ref": service.LATE_SOURCE, "occurred_at": long_ago.isoformat()}
    late.save()
    binding = asked.talk.transport_bindings.get()
    talk = ShopShelf(asked.talk, binding, [late]).load(asked.talk.pk)
    assert talk.armed == "" and talk.pending[0].at == long_ago


def test_what_was_written_before_the_question_arrived_does_not_answer_it(asked):
    asked.writes("e tem bolo?")
    asked.replies[-1].outbound_attempts.update(completed_at=timezone.now())
    assert armed(asked) == ""


# ── o que cai no meio ────────────────────────────────────────────────────────


def test_a_new_message_while_the_mind_thinks_redoes_the_turn_with_both(phone):
    heard = phone.says("quero mais um pão", lambda: phone.writes("aliás, dois") and say("Um, então."), say("Dois, então."))
    assert heard == ""
    phone.works()
    assert len(phone.heard) == 1 and phone.heard[0].startswith("Dois, então.")


def test_a_turn_that_falls_after_the_change_tells_the_change_and_does_not_repeat_it(phone, monkeypatch):
    save, falls = ShopShelf.save, [True]
    monkeypatch.setattr(ShopShelf, "save", lambda *args: (_ for _ in ()).throw(OSError("caiu")) if falls.pop(0) else save(*args))
    falls.append(False)
    assert phone.says("quero mais um pão", ask("put", sku="PAO", total_in_cart=3), say("Que bom!")) == ""
    monkeypatch.setattr(ShopShelf, "save", save)
    phone.mind.will(say("Pronto!"))
    phone.works()
    assert "Pão de campanha" in phone.heard[-1] and items(phone)["PAO"] == 3
    assert len(phone.talk.flags["receipts"]) == 1


def test_a_turn_that_always_falls_goes_to_the_team_and_the_person_knows(phone, monkeypatch):
    monkeypatch.setattr(ShopShelf, "save", lambda *args: (_ for _ in ()).throw(OSError("caiu")))
    phone.mind.will(*[say("Oi!")] * 3)
    phone.writes("oi")
    for _ in range(3):
        phone.works()
    assert phone.talk.state == "handoff" and phone.heard == [service.copy_message("CONCIERGE_HANDOFF_ACK")]


def test_without_the_voice_of_the_house_the_team_attends(phone):
    phone.world.shop.ai_routes = {"conversation": {"voice": " "}}
    phone.world.shop.save()
    phone.says("oi")
    assert phone.talk.state == "handoff" and phone.heard == [service.copy_message("CONCIERGE_HANDOFF_ACK")]


def test_what_was_written_down_goes_out_even_if_another_message_came_first(phone, monkeypatch):
    send = service._dispatch_reply

    def and_a_message_arrives(talk, part):
        if len(phone.talk.messages.filter(kind="inbound")) == 1:
            phone.writes("e um bolo")
        return send(talk, part)
    monkeypatch.setattr(service, "_dispatch_reply", and_a_message_arrives)
    phone.says("quero mais um pão", ask("put", sku="PAO", total_in_cart=3), say("Que bom!"), say("Bolo também, claro."))
    assert "Que bom!" in phone.heard[0] and phone.heard[1].startswith("Bolo também, claro.")


@pytest.mark.parametrize("meanwhile", [None, "e um bolo"])
def test_what_was_written_down_and_not_sent_goes_out_when_the_house_recovers(phone, monkeypatch, meanwhile):
    send = service._dispatch_reply
    monkeypatch.setattr(service, "_dispatch_reply", lambda *args: (_ for _ in ()).throw(SystemExit))
    with pytest.raises(SystemExit):
        phone.says("oi", say("Oi!"))
    monkeypatch.setattr(service, "_dispatch_reply", send)
    if meanwhile:
        phone.writes(meanwhile)
    service.recover_pending()
    service.recover_pending()
    assert len(phone.heard) == 1 and phone.heard[0].startswith("Oi!")


def test_what_was_written_down_and_not_sent_goes_out_before_the_next_answer(phone, monkeypatch):
    send = service._dispatch_reply
    monkeypatch.setattr(service, "_dispatch_reply", lambda *args: (_ for _ in ()).throw(SystemExit))
    with pytest.raises(SystemExit):
        phone.says("oi", say("Oi!"))
    monkeypatch.setattr(service, "_dispatch_reply", send)
    Directive.objects.all().delete()
    phone.says("e um bolo", say("Bolo também."))
    assert [one.partition("\n")[0] for one in phone.heard] == ["Oi!", "Bolo também."]


# ── as portas que não são conversa, e quem não é atendido ────────────────────


def test_media_alone_gets_the_phrase_of_the_house_and_no_mind(phone):
    assert phone.says("https://arquivo/1.ogg", message_type="audio") == service.copy_message("CONCIERGE_MEDIA_UNSUPPORTED")
    assert phone.mind.read == []


def test_the_apology_for_being_late_opens_the_same_message(phone):
    heard = phone.says("oi", say("Tudo bem?"), correlation_ref=service.LATE_SOURCE)
    assert heard.startswith(service.copy_message(service.LATE_REPLY_COPY_KEY) + "\n\nTudo bem?") and len(phone.heard) == 1


def test_a_stranger_starts_no_turn_and_hears_nothing(phone):
    phone.writes("oi", subject="999")
    phone.works()
    assert phone.heard == phone.mind.read == [] and not Directive.objects.filter(topic=service.TURN_TOPIC).exists()


def test_the_old_engine_never_runs_in_this_talk(phone, monkeypatch):
    monkeypatch.setattr(service, "_framework_turn", lambda *args: pytest.fail("o motor antigo atendeu"))
    assert phone.says("oi", say("Oi!"))


def test_without_the_mark_the_old_engine_attends(phone, monkeypatch):
    Conversation.objects.update(flags={})
    monkeypatch.setattr(service, "_framework_turn", lambda *args: None)
    phone.says("oi")
    assert phone.mind.read == [] and phone.talk.state == "handoff"


def _for(day):
    return ask("receive", mode="", day=day.isoformat(), time="", place="", pay="")


def test_the_year_the_mind_got_wrong_is_fixed_in_the_turn_and_nobody_reads_the_mistake(phone):
    meant = timezone.localdate() + timedelta(days=3)
    heard = phone.says("é para sábado", _for(meant - timedelta(days=365)), _for(meant), say())
    assert "Recebi " in phone.mind.read[-2] and f"{meant:%d/%m}" in heard and "passada" not in heard and heard.startswith("Fica para ")


@pytest.mark.parametrize("cart", ["com sacola", "sem sacola"])
def test_who_really_asks_for_a_past_day_is_answered_even_if_the_mind_is_silent(phone, cart):
    if cart == "sem sacola":
        Conversation.objects.filter(pk=phone.talk.pk).update(session_key="")
    heard = phone.says("pra ontem", _for(timezone.localdate() - timedelta(days=1)), say(), say(), say(), say(), say(), say())
    assert heard.endswith("CEP." if cart == "com sacola" else "chamo alguém da equipe.") and "passada" not in heard
    assert any("A pessoa não leu isto" in table for table in phone.mind.read)


def test_one_without_the_egg_repeated_in_the_turn_leaves_the_other_with_it(phone):
    """Trocada, a linha muda de nome. A fala continua na mesa, e obedecê-la outra vez tiraria o ovo dos dois."""
    _options(("adicional", 0, {"ovo": ["ovos"]}))
    phone.says("2 pães com ovo", ask("put", sku="PAO", total_in_cart=0), ask("product", sku="PAO"), ask("put:PAO", total_in_cart=2, adicional="ovo"), say())
    phone.says("melhor um sem o ovo", ask("change:PAO", how_many=1, adicional="sem adicional"),
               ask("change:PAO", which="PAO: + ovo", how_many=1, adicional="sem adicional"), say())
    session = Session.objects.get(session_key=phone.talk.session_key)
    assert {line["name"]: int(line["qty"]) for line in session.items if line["sku"] == "PAO"} == {"Pão de campanha": 1, "Pão de campanha (+ ovo)": 1}


def test_a_yes_after_the_wait_does_not_answer_the_question_from_before(phone, world):
    """O resumo ficou armado; a pessoa muda o dia, falta a hora, e ela deixa para depois. O "sim" seguinte não registra nada."""
    ready(world)
    phone.says("e aí?", say("Tudo certo por aqui."))
    old = phone.replies[-1].envelope["ask"]
    assert old.startswith("order:") and "Posso registrar?" in phone.heard[-1]
    day = next(day for day in calendar.available_dates() if day > _in(0)).isoformat()
    heard = phone.says("troca o dia, a hora eu vejo depois", ask("receive", **receive(day=day).args), ask("later"), say("Sem pressa."))
    assert heard.endswith("\n\nSem pressa.") and phone.replies[-1].envelope["ask"] == ""
    phone.takes_a_minute()
    phone.mind.verdicts["sim"] = "yes"
    heard = phone.says("sim", say("Certo."))
    assert not Order.objects.exists() and heard.endswith(ASKS["delivery_time_slot"])        # e a pergunta voltou sozinha
    told = ClosingStore().act(Party(str(phone.talk.pk), "verified", phone.talk.turn_fence), Answer(old, "yes", ("m9",)), slot=old)
    assert told.state == "refused" and not Order.objects.exists()
