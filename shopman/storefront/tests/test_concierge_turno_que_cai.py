# ruff: noqa: F401, F811
"""O processo cai em cada ponto do turno, a recuperação de sempre roda, e o turno anda de novo (DEV-2026-1798).

Nunca: efeito em dobro, cliente sem resposta em silêncio, equipe chamada à toa ou prometida que não vem.
"""

from __future__ import annotations

import re
from datetime import timedelta
from types import SimpleNamespace

import pytest
from conversational_commerce.engine import Engine
from django.test import override_settings
from django.utils import timezone
from shopman.orderman.models import Order
from shopman.payman.models import PaymentIntent

from shopman.backstage.models import OperatorAlert
from shopman.shop.conversational.commerce_execute import ShopmanCommerceExecute
from shopman.shop.conversational.store import ShopmanStore
from shopman.shop.models import Conversation, ConversationBinding
from shopman.storefront.concierge import model_reader, service, transport, turn_framework
from shopman.storefront.tests import test_concierge_engine as engine
from shopman.storefront.tests.test_concierge_engine import conversation, customer, outbox, surface
from shopman.storefront.tests.test_concierge_muda_de_ideia import CLOSING, _cart, _pay, _units, deliver, talk
from shopman.storefront.tests.test_concierge_troca_no_turno import order_on_air

pytestmark = pytest.mark.django_db(transaction=True)

SAYINGS = {"sacola": ("mais 1 pão francês", _cart(1, "add")),
           "pergunta": ("tem pão francês?", {"act": "ask_item", "product": "pão francês"}),
           "pedido": ("sim", {"act": "affirm"}),
           "equipe": ("quero falar com alguém", {"act": "request_human"})}
EVERY, EFFECT = tuple(SAYINGS), ("sacola", "pedido")
#: Onde o processo cai: o alvo, se a chamada chega a acontecer antes da queda, e as falas que passam por ali.
POINTS = {
    "lendo a fala": (model_reader.NiceReader, "interpret", False, EVERY),
    "antes do efeito": (ShopmanCommerceExecute, "execute", False, EFFECT),
    "depois do efeito": (ShopmanCommerceExecute, "execute", True, EFFECT),
    "resposta por preparar": (service, "_prepare_out_of_turn", False, EVERY),
    "resposta por enviar": (service, "_dispatch_reply", False, EVERY),
    "envio em curso": (transport, "send_for", False, EVERY),
    "fala aceita, marca por gravar": (transport, "send_for", True, EVERY),
    "no meio da fala em partes": (turn_framework, "send_house_extras", False, EVERY),
    "tudo dito, turno por fechar": (service, "_close_turn", False, ("sacola", "pergunta", "pedido")),
    "equipe por chamar": (service, "mark_handoff", False, ("equipe",)),
    "conversa passada, cartão por criar": (transport, "handoff_for", False, ("equipe",)),
    "equipe avisada, cartão por criar": (transport, "handoff_for", True, ("equipe",)),
}
CASES = [(point, saying) for point, (*_, sayings) in POINTS.items() for saying in sayings]


@pytest.fixture
def crash(monkeypatch):
    def at(where, name, happens=False):
        """O processo morre uma vez nesta chamada; a próxima já é de outro processo."""
        real, fell = getattr(where, name), []

        def fall(*args, **kwargs):
            if fell:
                return real(*args, **kwargs)
            fell.append(name)
            if happens:
                real(*args, **kwargs)
            raise SystemExit("processo morto")

        monkeypatch.setattr(where, name, fall)
        return fell

    return at


@pytest.fixture
def recover(deliver):
    def again():
        """Passa o prazo do processo morto, e a recuperação de sempre roda, com o turno que ela agenda."""
        old = timezone.now() - timedelta(minutes=5)
        Conversation.objects.update(claim_until=old)
        ConversationBinding.objects.update(updated_at=old)
        with override_settings(SHOPMAN_CONCIERGE=engine.CONCIERGE_SETTINGS):
            service.recover_pending()
        deliver.turn()

    return again


def _team_cards():
    return OperatorAlert.objects.filter(type="concierge_handoff").count()


def _ready(talk, saying):
    talk("quero 2 pão francês", _cart(2, "add"))
    if saying == "pedido":
        for step in (*CLOSING, ("pix", _pay("pix"))):
            talk(*step)


@pytest.mark.parametrize(("point", "saying"), CASES, ids=[f"{point}: {saying}" for point, saying in CASES])
def test_the_turn_that_fell_is_finished_once(talk, recover, crash, outbox, order_on_air, point, saying):
    _ready(talk, saying)
    before = len(outbox.sent)
    fell = crash(*POINTS[point][:3])
    with pytest.raises(SystemExit):
        talk(*SAYINGS[saying])
    recover()
    recover()  # a recuperação que roda de novo não acha mais nada a fazer
    heard = outbox.sent[before:]
    order_on_air.refresh_from_db()
    assert fell and heard, "o cliente ficou sem resposta"
    # Só a fala aceita pelo provedor sem a marca gravada pode se repetir; nas outras quedas ela sai uma vez.
    repeats = 2 if point == "fala aceita, marca por gravar" else 1
    if saying == "equipe":
        assert (order_on_air.state, _team_cards()) == ("handoff", 1)
        assert len(heard) == repeats and all("Solicitei atendimento" in text for text in heard)
        return
    assert (order_on_air.state, _team_cards()) == ("active", 0)
    if saying == "pergunta":
        assert _units() == 2 and len(heard) == repeats and all("Pão Francês" in text for text in heard)
    elif saying == "sacola":
        assert _units() == 3 and len(heard) == repeats and all("3 × “Pão Francês”" in text for text in heard)
    else:
        if point == "antes do efeito":
            assert "Posso registrar?" in heard[-1]  # o "sim" não valeu: ela pergunta de novo, sem registrar sozinha
            talk("sim", {"act": "affirm"})
        assert (Order.objects.count(), PaymentIntent.objects.count(), _units()) == (1, 1, 2)
        assert any(Order.objects.get().ref in text for text in outbox.sent[before:])
        # O Pix do pedido novo vai pelo aviso de cobrança; a retomada depois do efeito o diz de novo, uma vez.
        told_again = point not in ("lendo a fala", "antes do efeito")
        assert sum("br.gov.bcb.pix" in text for text in outbox.sent[before:]) == told_again
    talk("quero 2 pão francês", _cart(2, "add"))
    assert Conversation.objects.get().state == "active", "a venda não seguiu"


@pytest.mark.parametrize("point", ["conversa passada, cartão por criar", "resposta por enviar", "envio em curso",
                                   "fala aceita, marca por gravar"])
def test_who_was_handed_to_the_team_is_told_so(talk, recover, crash, outbox, order_on_air, monkeypatch, point):
    """O motor não respondeu e a conversa vai à equipe: o cliente ouve isso mesmo que o processo caia no caminho."""
    _ready(talk, "sacola")
    before = len(outbox.sent)
    monkeypatch.setattr(turn_framework, "run", lambda *args, **kwargs: None)
    crash(*POINTS[point][:3])
    with pytest.raises(SystemExit):
        talk(*SAYINGS["sacola"])
    recover()
    recover()
    heard = outbox.sent[before:]
    order_on_air.refresh_from_db()
    assert (order_on_air.state, _team_cards()) == ("handoff", 1)
    assert len(heard) == (2 if point == "fala aceita, marca por gravar" else 1), "o cliente ficou no escuro"
    assert all("Solicitei atendimento humano" in text for text in heard)


def test_the_retry_that_also_falls_does_not_do_it_again(talk, recover, crash, outbox):
    """Cai depois do efeito, e cai de novo já na retomada, antes de a mensagem voltar à leitura."""
    _ready(talk, "sacola")
    before = len(outbox.sent)
    crash(ShopmanCommerceExecute, "execute", True)
    with pytest.raises(SystemExit):
        talk(*SAYINGS["sacola"])
    crash(ShopmanStore, "record_event_once")
    with pytest.raises(SystemExit):
        recover()
    recover()
    assert _units() == 3 and len(outbox.sent) == before + 1 and "3 × “Pão Francês”" in outbox.sent[-1]


def test_what_was_said_after_the_crash_is_also_done(talk, deliver, recover, crash, outbox):
    """A segunda mensagem chegou com o processo morto: a primeira não soma de novo, e a segunda soma."""
    _ready(talk, "sacola")
    crash(ShopmanCommerceExecute, "execute", True)
    with pytest.raises(SystemExit):
        talk(*SAYINGS["sacola"])
    deliver.receive("mais 1 pão francês", "depois-da-queda")
    recover()
    assert _units() == 4 and "4 × “Pão Francês”" in outbox.sent[-1]


def test_the_effect_nobody_can_confirm_goes_to_the_team(talk, recover, crash, order_on_air, monkeypatch):
    """Sem saber se o efeito aconteceu, ela não refaz nem afirma: uma pessoa confere."""
    _ready(talk, "sacola")
    crash(ShopmanCommerceExecute, "execute")
    with pytest.raises(SystemExit):
        talk(*SAYINGS["sacola"])
    monkeypatch.setattr(Engine, "reconcile", lambda *args: SimpleNamespace(receipt=None))
    recover()
    order_on_air.refresh_from_db()
    assert (order_on_air.state, _team_cards(), _units()) == ("handoff", 1, 2)


def _read_lines(request):
    said = request["messages"][0]["content"].split("<<<\n", 1)[1].split("\n>>>", 1)[0]
    return [_cart(int(number), "add") for number in re.findall(r"mais (\d+)", said)]


@pytest.mark.parametrize("second", [2, 1], ids=["diferentes", "iguais"])
@pytest.mark.parametrize("when", ["lendo", "mudou"])
def test_two_messages_almost_together_are_both_done(talk, deliver, monkeypatch, second, when):
    """A segunda chega com a primeira sendo lida, ou já na sacola e sem resposta: as duas valem, uma vez cada."""
    talk("quero 1 pão francês", _cart(1, "add"))
    arrived, execute = [], ShopmanCommerceExecute.execute

    def arrive():
        if not arrived:
            arrived.append(deliver.receive(f"mais {second} pão francês", "volta-atras-junto"))

    def read(request):
        if when == "lendo":
            arrive()
        return _read_lines(request)

    def change(self, *args):
        done = execute(self, *args)
        arrive()
        return done

    if when == "mudou":
        monkeypatch.setattr(ShopmanCommerceExecute, "execute", change)
    talk("mais 1 pão francês", read)
    deliver.turn(), deliver.turn()  # o trabalho que a segunda mensagem agendou
    assert _units() == 2 + second
