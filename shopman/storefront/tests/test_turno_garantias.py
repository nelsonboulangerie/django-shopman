"""O que o atendimento garantia e o turno novo tem de garantir: o "sim" só vale para o que o cliente viu, e a sacola do site é dele.

Refaz, com a IA roteirizada e a mensagem como chega do WhatsApp, os casos de ``test_concierge_troca_no_turno.py`` e
``test_ponte_da_nice.py`` que protegem dinheiro, identidade e entrega. Confere o fato gravado e o que o cliente recebeu.
"""
import json
from urllib.parse import parse_qs, urlparse

import pytest
from django.test import Client
from django.utils import timezone
from shopman.doorman.models import AccessLink
from shopman.guestman.models import Customer
from shopman.guestman.services import customer as customer_service
from shopman.offerman.models import ListingItem
from shopman.orderman.models import Order, Session
from shopman.stockman import Hold

from shopman.backstage.models import OperatorAlert
from shopman.shop.models import Conversation, ConversationBinding, DeliveryZone, Shop
from shopman.shop.models import ConversationMessage as Message
from shopman.shop.services import sessions
from shopman.storefront.concierge import service, tools
from shopman.storefront.tests.test_concierge_authority import _located
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 - fixtures
    CHANNEL,
    SKU,
    _binding,
    _create_inbound,
    _saved_address,
    _tomorrow,
    conversation,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_turno_ligacao import do, say, talk  # noqa: F401 - fixtures

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("service_hours_clock")]
WEB = "web"
YES = do(("place_order", {}))
SITE_CART = "Há uma sacola dele aberta no site"


def _bag(talk) -> Session:  # noqa: F811
    talk.conversation.refresh_from_db()
    return Session.objects.get(session_key=talk.conversation.session_key, channel_ref=CHANNEL)


def _items(session) -> list[tuple[str, int]]:
    return [(item["sku"], int(item["qty"])) for item in session.items]


def _change(talk, **op) -> None:  # noqa: F811
    """A sacola muda por fora da conversa, pela porta que o site e o PDV usam."""
    bag = _bag(talk)
    if op["op"] == "set_qty":
        op["line_id"] = bag.items[0]["line_id"]
    sessions.modify_session(session_key=bag.session_key, channel_ref=CHANNEL, ops=[op])


def _ready(review=True):
    """Para amanhã: a retirada de hoje se combina de meia em meia hora, e os turnos (às 15h) valem de amanhã em diante."""
    day = _tomorrow()
    return do(("set_item", {"item": SKU, "quantity": 4, "day": day}), ("receive", {"mode": "pickup", "day": day, "time": "15:00"}),
              ("pay", {"method": "pix"}), *([("review", {})] if review else []))


# ── O "sim" só vale para o que o cliente viu ─────────────────────────


@pytest.mark.parametrize("change,shows,total_q", [
    (lambda t: _change(t, op="set_qty", qty=3), ("3 Pão Francês", "Total: R$ 2,70"), 270),
    (lambda t: ListingItem.objects.filter(product__sku=SKU).update(price_q=120), ("Total: R$ 4,80",), 480),
    (lambda t: _change(t, op="set_data", path="delivery_time_slot", value="slot-12"), ("a partir das 12h",), 360),
], ids=["sacola", "preco", "horario"])
def test_o_que_mudou_depois_do_resumo_se_mostra_de_novo_antes_de_registrar(talk, change, shows, total_q):  # noqa: F811
    talk("4 pães franceses, retiro amanhã às 15h, pix", _ready())
    change(talk)
    [shown] = talk("sim", YES)
    assert not Order.objects.exists()
    assert all(text in shown for text in shows) and shown.endswith("Posso registrar?"), shown
    receipt, _ = talk("sim", YES)
    order = Order.objects.get()
    assert order.ref in receipt and order.total_q == total_q


def test_o_resumo_sai_sem_a_ia_pedir_e_nada_se_registra(talk):  # noqa: F811
    [shown] = talk("4 pães franceses, retiro amanhã às 15h, pix", _ready(review=False))
    assert shown.endswith("Posso registrar?") and not Order.objects.exists()


def test_o_resumo_que_nao_chegou_nao_vale_e_vai_de_novo(talk):  # noqa: F811
    talk("4 pães franceses, retiro amanhã às 15h, pix", _ready())
    Message.objects.filter(kind="reply").update(transport_state="not_applied")
    [shown] = talk("sim", YES)
    assert shown.endswith("Posso registrar?") and not Order.objects.exists()


def test_o_sim_depois_da_volta_da_equipe_nao_registra_o_resumo_de_antes(talk, settings):  # noqa: F811
    settings.SHOPMAN_CONCIERGE = {**settings.SHOPMAN_CONCIERGE, "human_return_enabled": True}
    talk("4 pães franceses, retiro amanhã às 15h, pix", _ready())
    service.mark_handoff(talk.conversation, _binding(talk.conversation), "a equipe assumiu", notify_team=False)
    talk.conversation.refresh_from_db()
    assert talk.conversation.state == "handoff" and service.return_to_concierge(talk.conversation)
    [shown] = talk("sim", YES)
    assert shown.endswith("Posso registrar?") and not Order.objects.exists()


# ── O que foi feito se diz; o turno que perdeu a vez se cala ─────────


def test_a_ia_que_cai_depois_do_registro_nao_esconde_o_pedido(talk):  # noqa: F811
    talk("4 pães franceses, retiro amanhã às 15h, pix", _ready())
    down = TimeoutError("demorou")
    receipt, code = talk("sim", do(("place_order", {}), enough=False), down, down)
    order = Order.objects.get()
    assert order.ref in receipt and code == order.data["payment"]["copy_paste"]


@pytest.mark.parametrize("meanwhile", ["escreveu", "equipe"])
def test_o_turno_que_perdeu_a_vez_nao_envia_nada(talk, meanwhile):  # noqa: F811
    def loses_the_turn():
        if meanwhile == "escreveu":
            _create_inbound(talk.conversation, "tem pão?", "no-meio")
        state = "active" if meanwhile == "escreveu" else "handoff"
        Conversation.objects.filter(pk=talk.conversation.pk).update(turn_fence=99, claim_until=None, state=state)
        return say("Bom dia!")

    assert talk("oi", loses_the_turn) == []
    assert Message.objects.get(kind="inbound", text="oi").consumed_by is None  # ninguém respondeu: segue por atender


def test_pedir_uma_pessoa_duas_vezes_e_um_cartao_e_uma_frase(talk):  # noqa: F811
    person = do(("call_person", {"reason": "pediu uma pessoa"}))
    told = [*talk("atendente, por favor", person), *talk("atendente, por favor", person)]
    assert len([text for text in told if "Chamei uma pessoa da equipe" in text]) == 1
    assert OperatorAlert.objects.filter(type="concierge_handoff").count() == 1


# ── Entrega: a taxa uma vez, no endereço que o cliente leu ───────────


@pytest.fixture
def delivery(talk, monkeypatch):  # noqa: F811
    monkeypatch.setattr("shopman.shop.services.geocoding.forward_geocode_structured",
                        lambda text: _located("Rua das Flores", "120", "86010-000"))
    return DeliveryZone.objects.create(shop=Shop.load(), name="Centro", zone_type=DeliveryZone.ZONE_TYPE_CEP_PREFIX,
                                       match_value="860", fee_q=800, is_active=True)


def _to_the_door(talk) -> str:  # noqa: F811
    day = _tomorrow()
    [summary] = talk(
        "4 pães para entrega amanhã às 15h na Rua das Flores 120, bairro Centro, cep 86010-000, sem complemento, pix",
        do(("set_item", {"item": SKU, "quantity": 4, "day": day}),
           ("receive", {"mode": "delivery", "day": day, "time": "15:00", "street": "[endereço omitido]", "neighborhood": "Centro",
                        "postal_code": "[telefone omitido]", "complement": "sem complemento"}),
           ("pay", {"method": "pix"}), ("review", {})))
    return summary


def test_a_taxa_de_entrega_conta_uma_vez_no_resumo_e_no_pedido(talk, delivery):  # noqa: F811
    summary = _to_the_door(talk)
    assert summary.count("Taxa de entrega: R$ 8,00") == 1 and "Total: R$ 11,60" in summary, summary
    assert "Rua das Flores, 120" in summary and summary.endswith("Posso registrar?")
    talk("sim", YES)
    order = Order.objects.get()
    assert order.total_q == 360 + 800 and order.items.filter(sku="__DELIVERY_FEE__").count() == 1
    assert order.data["payment"]["amount_q"] == 1160
    assert "Rua das Flores" not in json.dumps([r["messages"] for r in talk.asked], ensure_ascii=False)


def test_a_taxa_que_mudou_depois_do_resumo_se_mostra_antes_de_registrar(talk, delivery):  # noqa: F811
    _to_the_door(talk)
    DeliveryZone.objects.filter(pk=delivery.pk).update(fee_q=1200)
    [shown] = talk("sim", YES)
    assert not Order.objects.exists() and "Taxa de entrega: R$ 12,00" in shown and "Total: R$ 15,60" in shown, shown


@pytest.mark.parametrize("edited", [False, True], ids=["igual", "mudou"])
def test_o_endereco_do_cadastro_so_vai_no_pedido_como_o_cliente_leu(talk, delivery, customer, edited):  # noqa: F811
    saved, day = _saved_address(customer), _tomorrow()
    kept = f"address:{saved.pk}"
    asked = talk("4 pães para entrega amanhã, pix",
                 do(("set_item", {"item": SKU, "quantity": 4, "day": day}), ("receive", {"mode": "delivery", "day": day}),
                    ("pay", {"method": "pix"}), enough=False),
                 say(f"Seria para entrega em {{{kept}.line}}?", offer={"do": "receive", "address": kept}))
    assert "Rua Pará, 120" in "\n".join(asked) and not _bag(talk).data.get("delivery_address")
    number = "120"
    if edited:  # ele editou o cadastro no site entre a pergunta e o "sim"
        number = saved.street_number = "12"
        saved.formatted_address = "Rua Pará, 12 - Centro, Londrina - PR, 86010-100"
        saved.save()
    pick = do(("receive", {"mode": "delivery", "address": kept, "time": "15:00"}), ("review", {}))
    # Neste degrau a casa pergunta com o do cadastro, mude ele ou não; o DEV-2026-2055 dispensa a pergunta quando ele já o leu igual.
    assert f"A entrega seria em Rua Pará, {number}?" in talk("sim", pick, say(""), say(""))[-1] and not _bag(talk).data.get("delivery_address")
    [summary] = talk("sim", pick, say(""), say(""))
    assert f"Rua Pará, {number} -" in summary and summary.endswith("Posso registrar?"), summary
    talk("sim", YES)
    assert f"Rua Pará, {number} -" in Order.objects.get().data["delivery_address"]
    assert "Rua Pará" not in json.dumps([r["messages"] for r in talk.asked], ensure_ascii=False)


def test_o_endereco_de_outra_pessoa_nao_entra_nem_se_a_ia_pedir(talk, delivery, customer):  # noqa: F811
    stranger = customer_service.create(ref=Customer.generate_ref(), first_name="Bia", phone="+5543988887777", source_system="test")
    theirs, day = _saved_address(stranger), _tomorrow()
    told = talk("4 pães para entrega amanhã", do(
        ("set_item", {"item": SKU, "quantity": 4, "day": day}), ("receive", {"mode": "delivery", "day": day, "address": f"address:{theirs.pk}"})),
        say("Para qual endereço seria a entrega?"))
    assert "Rua Pará" not in "\n".join(told) and not _bag(talk).data.get("delivery_address")
    assert "Rua Pará" not in json.dumps([r["messages"] for r in talk.asked], ensure_ascii=False)


# ── A sacola entre a conversa e o site ───────────────────────────────


@pytest.fixture
def bridge(talk, settings):  # noqa: F811
    """A ponte ligada e dois pães na sacola da conversa."""
    settings.RATELIMIT_ENABLE = False
    settings.SHOPMAN_CONCIERGE = {**settings.SHOPMAN_CONCIERGE, "transfer_enabled": True}
    talk("2 pães", do(("set_item", {"item": SKU, "quantity": 2})))
    return talk


def _link(talk) -> str:  # noqa: F811
    [told] = talk("quero ver as fotos no site", do(("send_link", {"page": "checkout"})))
    return told


def _token(told: str) -> str:
    return parse_qs(urlparse(next(word for word in told.split() if word.startswith("http"))).query)["t"][0]


def _open(told: str, browser=None):
    return (browser or Client()).post("/api/v1/auth/access/", {"token": _token(told)})


def _to_the_site(talk) -> Session:  # noqa: F811
    browser = Client()
    assert _open(_link(talk), browser).status_code == 200
    return Session.objects.get(session_key=browser.session["cart_session_key"], channel_ref=WEB)


def _holds(session) -> int:
    held = Hold.objects.filter(metadata__reference=session.session_key, status__in=["pending", "confirmed"])
    return int(sum(held.values_list("quantity", flat=True)))


def _tela(talk) -> str:  # noqa: F811
    return talk.asked[-1]["messages"][0]["content"]


def test_a_sacola_vai_ao_site_so_quando_o_link_abre_e_uma_vez(bridge):
    chat, told = _bag(bridge), _link(bridge)
    assert tools.CART_GOES_ALONG in told
    chat.refresh_from_db()
    assert chat.state == "open" and not Session.objects.filter(channel_ref=WEB).exists()  # oferecer não leva
    link = AccessLink.objects.latest("created_at")
    assert link.metadata["cart_only"] is True and link.metadata["conversation_id"] == bridge.conversation.pk
    browser = Client()
    assert _open(told, browser).status_code == 200
    web = Session.objects.get(session_key=browser.session["cart_session_key"], channel_ref=WEB)
    chat.refresh_from_db()
    assert _items(web) == [(SKU, 2)] and (chat.state, _holds(chat), _holds(web)) == ("abandoned", 0, 2)
    assert _open(told).status_code == 400  # uso único
    bridge("obrigado", say("Nós que agradecemos!"))
    assert _token(told) not in _tela(bridge)  # a IA nunca lê o link de acesso


def test_o_link_vencido_nao_leva_a_sacola(bridge):
    told = _link(bridge)
    AccessLink.objects.update(expires_at=timezone.now() - timezone.timedelta(seconds=1))
    assert _open(told).status_code == 400 and _bag(bridge).state == "open"


def test_o_link_da_sacola_nao_leva_a_pessoa(bridge):
    personal = {"delivery_address": "Rua das Flores, 100", "recipient": {"name": "Maria"}, "order_notes": "Apto 3, falar com a Maria",
                "payment": {"method": "pix"}, "fulfillment_type": "delivery"}
    for path, value in personal.items():
        _change(bridge, op="set_data", path=path, value=value)
    browser = Client()
    body = _open(_link(bridge), browser).json()
    assert (body["is_authenticated"], body["customer_name"], body["customer_phone"], body["customer_ref"]) == (False, "", "", "")
    web = Session.objects.get(session_key=browser.session["cart_session_key"], channel_ref=WEB)
    assert _items(web) == [(SKU, 2)] and not {"customer", *personal} & set(web.data)
    page = browser.get("/api/v1/storefront/cart/").content.decode()
    assert not [secret for secret in ("Ana", "Maria", "Rua das Flores", bridge.conversation.phone[-8:]) if secret in page]


def test_a_sacola_volta_do_site_uma_vez_e_soma_com_a_daqui(bridge):
    web = _to_the_site(bridge)
    bridge("1 pão", do(("set_item", {"item": SKU, "quantity": 1})))
    assert SITE_CART in _tela(bridge)
    [told] = bridge("traz a sacola pra cá", do(("bring_site_cart", {})))
    web.refresh_from_db()
    here = _bag(bridge)
    assert "3 Pão Francês" in told and _items(here) == [(SKU, 3)]
    assert (web.state, _holds(web), _holds(here)) == ("abandoned", 0, 3)
    bridge("traz a sacola pra cá", do(("bring_site_cart", {})), say("Já está tudo aqui."))
    assert _items(_bag(bridge)) == [(SKU, 3)] and SITE_CART not in _tela(bridge)
    assert Session.objects.filter(state="open").count() == 1


def test_a_sacola_do_site_que_fechou_nao_se_oferece(bridge):
    sessions.abandon_session(session_key=_to_the_site(bridge).session_key, channel_ref=WEB)
    bridge("oi", say("Oi!"))
    assert SITE_CART not in _tela(bridge)


def test_o_pedido_feito_no_site_e_o_que_a_conversa_mostra(bridge):
    web = _to_the_site(bridge)
    Session.objects.filter(pk=web.pk).update(state="committed")
    Order.objects.create(ref="SITE-OC18", channel_ref=WEB, session_key=web.session_key, total_q=180, data={
        "customer_ref": bridge.conversation.customer_ref, "fulfillment_type": "pickup", "transferred_from": web.data["transferred_from"]})
    bridge("cadê meu pedido?", say("Um instante."))
    assert "Pedido do cliente SITE-OC18" in _tela(bridge) and SITE_CART not in _tela(bridge)


def test_numero_nao_provado_nao_ve_nem_traz_a_sacola_do_site(bridge):
    web = _to_the_site(bridge)
    ConversationBinding.objects.update(identity_assurance="unverified")
    told = bridge("traz a sacola pra cá", do(("bring_site_cart", {})), say("Dá para seguir pelo site: {site.link}"))
    web.refresh_from_db()
    assert SITE_CART not in _tela(bridge) and "Pão Francês" not in "\n".join(told)
    assert web.state == "open" and "transferred_to" not in web.data
    assert not Session.objects.filter(channel_ref=CHANNEL, state="open").exists()


def test_com_a_ponte_desligada_a_sacola_fica_aqui_e_o_site_nao_se_oferece(bridge, settings):
    settings.SHOPMAN_CONCIERGE = {**settings.SHOPMAN_CONCIERGE, "transfer_enabled": False}
    links = AccessLink.objects.count()
    [told] = bridge("quero ver as fotos no site", do(("send_link", {"page": "checkout"})), do(("send_link", {"page": "menu"})))
    assert tools.public_site_url("menu") in told and tools.CART_GOES_ALONG not in told
    assert AccessLink.objects.count() == links and _items(_bag(bridge)) == [(SKU, 2)]


def test_sem_poder_trazer_a_sacola_do_site_a_ia_nao_a_oferece(bridge, settings):
    _to_the_site(bridge)
    settings.SHOPMAN_CONCIERGE = {**settings.SHOPMAN_CONCIERGE, "transfer_enabled": False}  # desligada depois da passagem
    bridge("oi", say("Oi!"))
    assert "`bring_site_cart` a traz para cá" not in _tela(bridge)
