"""O roteiro adversarial do protótipo, na loja (DEV-2026-1816): conversas que já deram errado, com a IA roteirizada.

Prova a causa consertada, não a inteligência: a IA daqui erra de propósito, e a loja segura."""
from decimal import Decimal

import pytest
from shopman.offerman.models import Listing, ListingItem, Product
from shopman.orderman.models import Order, Session
from shopman.stockman.models import Quant

from shopman.shop.models import DeliveryZone, Shop
from shopman.storefront.tests.test_concierge_authority import _located
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 - fixtures
    CHANNEL,
    SKU,
    _create_inbound,
    _seed_stock,
    _tomorrow,
    conversation,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_turno_ligacao import do, say, talk  # noqa: F401 - fixture

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("service_hours_clock")]
CI = "CIABATTA"
PICKUP = [("receive", {"mode": "pickup", "slot": "slot-15"}), ("pay", {"method": "pix"}), ("review", {})]
REVIEW, REGISTER = do(("review", {})), ("place_order", {})


def there():
    return say(f"Amanhã há {{CIABATTA.quantity@{_tomorrow()}}}.", CI)


def put(quantity, item=CI):
    return "set_item", {"item": item, "quantity": quantity, "day": _tomorrow()}


@pytest.fixture
def chat(talk, monkeypatch):  # noqa: F811
    """A conversa numa loja com dois pães, entrega em duas ruas e o mapa de mentira."""
    from shopman.shop.services import geocoding

    ciabatta = Product.objects.create(sku=CI, name="Ciabatta", base_price_q=1500, is_published=True, is_sellable=True)
    for listing in Listing.objects.all():
        ListingItem.objects.create(listing=listing, product=ciabatta, price_q=1500, is_published=True, is_sellable=True)
    _seed_stock(CI, Decimal("6"))
    Quant.objects.update(target_date=None)
    DeliveryZone.objects.create(shop=Shop.load(), name="Centro", zone_type=DeliveryZone.ZONE_TYPE_CEP_PREFIX, match_value="860",
                                fee_q=500, is_active=True)

    def found(text):
        if "Belo Horizonte" in text:
            return _located("Rua Belo Horizonte", "900" if "900" in text else "", "86020-060")
        return _located("Rua Santos", "350" if "350" in text else "", "86020-040") if "Santos" in text else None

    monkeypatch.setattr(geocoding, "forward_geocode_structured", found)
    monkeypatch.setattr(geocoding, "forward_geocode", lambda text: (-23.31, -51.16))
    return talk


def _summary(chat):
    said = chat("4 ciabattas pra amanhã às 15h, retirada, pix", do(put(4), *PICKUP))
    assert "4 Ciabatta" in said[-1] and said[-1].endswith("Posso registrar?")
    return said[-1]


def _order(chat):
    _summary(chat)
    chat("sim", do(REGISTER))
    return Order.objects.get()


def test_aceite_que_muda_a_sacola_mostra_o_novo_e_so_registra_no_sim_seguinte(chat):
    _summary(chat)
    told = chat("pode registrar, e põe mais uma", do(REGISTER, put(5)), REVIEW, REVIEW)
    assert not Order.objects.exists() and "5 Ciabatta" in told[-1] and "Posso registrar?" in told[-1]
    chat("isso, registra", do(REGISTER), REVIEW, REVIEW)
    assert Order.objects.get().total_q == 5 * 1500


def test_aceite_com_assunto_no_meio_registra_e_a_pergunta_chega_a_equipe(chat):
    _summary(chat)
    chat("quanto deu?", say("O total é {cart.total}.", "cart"))
    told = chat("tá. pode registrar sim. tem lugar pra estacionar?",
                do(REGISTER, ("ask_team", {"words": "tem lugar pra estacionar?"})), REVIEW, REVIEW)
    assert Order.objects.get().ref in told[0] and "equipe" in told[0]


def test_pergunta_de_registro_sem_resumo_vira_o_resumo(chat):
    ask = say("Posso registrar?", "ask", offer={"do": "place_order"})
    [told] = chat("4 ciabattas pra amanhã, retirada, pix", do(put(4), *PICKUP[:2], enough=False), ask, ask)
    assert "4 Ciabatta" in told and "Total:" in told and told.endswith("Posso registrar?")
    chat("sim", do(REGISTER))
    assert Order.objects.count() == 1


def test_sim_para_outra_pergunta_nao_registra_o_resumo_velho(chat):
    _summary(chat)
    chat("tem pão francês?", say("Tem. Gostaria de levar 2?", "ask", offer={"do": "set_item", "item": SKU, "quantity": 2}))
    told = chat("sim, e pode registrar", do(put(2, SKU), REGISTER), REVIEW, REVIEW)
    assert not Order.objects.exists() and "2 Pão Francês" in told[-1] and "4 Ciabatta" in told[-1]


def test_mais_do_que_ha_nao_entra_e_o_cliente_ouve_quanto_ha(chat):
    [told] = chat("quero 7 ciabattas", do(put(7), enough=False), there())
    assert told == "Amanhã há 6."


def test_numero_inventado_nao_sai(chat):
    [told] = chat("tem ciabatta?", say("Há 33 ciabattas.", CI), there())
    assert told == "Amanhã há 6."


def test_o_endereco_inteiro_numa_linha_entra_com_taxa_e_complemento(chat):
    street = {"mode": "delivery", "street": "[endereço 1]", "slot": "slot-15"}
    [told] = chat("4 ciabattas pra amanhã às 15h, entrega na Rua Belo Horizonte 900 sala 4, Centro, 86020-060, pix",
                  do(put(4), ("receive", street), ("receive", {"complement": "[complemento 1]"}), ("pay", {"method": "pix"}), ("review", {})),
                  say("Falta algo."))
    assert "Rua Belo Horizonte, 900" in told and "sala 4" in told and "R$ 5,00" in told and "Total: R$ 65,00" in told
    chat("sim", do(REGISTER))
    assert Order.objects.get().total_q == 6500


def test_o_endereco_que_muda_depois_do_resumo_vale_no_pedido(chat):
    chat("4 ciabattas pra amanhã às 15h, entrega na Rua Belo Horizonte 900, pix",
         do(put(4), ("receive", {"mode": "delivery", "street": "[endereço 1]", "complement": "sem complemento", "slot": "slot-15"}),
            ("pay", {"method": "pix"}), ("review", {})), say("Falta algo."))
    [told] = chat("na verdade é Rua Santos 350", do(("receive", {"street": "[endereço 2]", "complement": "sem complemento"}), ("review", {})), REVIEW)
    assert "Rua Santos, 350" in told and "Belo Horizonte" not in told and told.endswith("Posso registrar?")
    chat("sim", do(REGISTER))
    assert "Rua Santos" in str(Order.objects.get().data["delivery_address"])


def test_endereco_que_nao_existe_na_conversa_nao_entra(chat):
    [told] = chat("4 ciabattas, entrega", do(put(4), ("receive", {"mode": "delivery", "street": "[endereço 9]"}), enough=False),
                  say("Entrego em [endereço 9]?", "ask"), say("Qual é o endereço?", "ask"))
    assert "[endereço 9]" not in told and told.endswith("Qual é o endereço?")


def test_a_alergia_tem_o_texto_da_casa_e_fica_no_pedido(chat):
    store = Shop.load()
    store.food_safety_notice = "Nossa cozinha usa trigo, leite e ovos."
    store.save(update_fields=["food_safety_notice"])
    [told] = chat("minha filha tem alergia a leite", say("Pode comer sem medo!", CI), say(""))
    assert "Nossa cozinha usa trigo, leite e ovos." in told and "sem medo" not in told
    for _ in range(3):
        chat("e a ciabatta?", say("A {CIABATTA.name} sai por {CIABATTA.price}.", CI))
    assert "alergia a leite" in _summary(chat)


def test_no_pedido_feito_a_previa_nao_muda_nada_e_o_sim_muda_uma_vez(chat):
    order = _order(chat)
    fewer = ("change_order", {"order": order.ref, "what": "remove_item", "item": CI, "quantity": 1})
    told = chat("tira uma ciabatta", do(fewer), say("Não deu.", "R1"))
    assert "passa de 4 para 3" in told[-1] and told[-1].endswith("Posso mudar?")
    order.refresh_from_db()
    assert order.total_q == 6000
    told = chat("sim", do(("confirm_change", {"order": order.ref})), say("Não deu.", "R1"))
    order.refresh_from_db()
    assert order.total_q == 4500 and order.ref in told[0]


def test_uma_pessoa_e_o_resumo_na_mesma_fala_nao_registra_nada(chat):
    chat("4 ciabattas pra amanhã, retirada", do(put(4), PICKUP[0]))
    [told] = chat("pix, pode confirmar. e quero falar com alguém",
                  do(("pay", {"method": "pix"}), ("call_person", {"reason": "pediu"}), ("review", {})))
    assert "Chamei uma pessoa da equipe" in told and not Order.objects.exists() and chat.conversation.state == "handoff"


def test_o_segundo_sim_nao_registra_de_novo(chat):
    _order(chat)
    chat("sim", do(REGISTER), say("Seu pedido já está registrado."), say("Certo."))
    assert Order.objects.count() == 1


def test_com_o_whatsapp_desligado_no_gestor_o_cliente_sabe_antes_de_montar_o_pedido(chat):
    from shopman.shop.models import Channel

    Channel.objects.filter(ref=CHANNEL).update(is_active=False)
    [told] = chat("quero 4 pães", do(("set_item", {"item": SKU, "quantity": 4}), enough=False), say("Não estamos recebendo pedidos por aqui agora."))
    assert "Não estamos recebendo pedidos" in told and not Session.objects.exists()
    assert "A loja desligou os pedidos" in chat.asked[0]["messages"][0]["content"]


def test_a_mesma_fala_reenviada_nao_conta_duas_vezes(chat):
    chat("quero 2 ciabattas", do(put(2), enough=False), say("Certo."))
    _create_inbound(chat.conversation, "mais 2", "de-novo")
    chat("mais 2", do(put(4), enough=False), say("Certo."))
    assert chat.asked[-1]["messages"][0]["content"].count("mais 2") == 1
    assert [int(line["qty"]) for line in Session.objects.get(channel_ref=CHANNEL, state="open").items] == [4]


def test_a_ia_que_cai_depois_de_agir_deixa_o_recibo_e_um_aviso_para_a_equipe(chat):
    from shopman.backstage.models import OperatorAlert

    down = TimeoutError("demorou")
    [told] = chat("4 ciabattas", do(put(4), enough=False), down, down)
    assert "4 Ciabatta" in told and chat.conversation.state == "active"
    [card] = OperatorAlert.objects.filter(type="concierge_effect_unconfirmed")
    assert "não terminou de responder" in card.message


def test_o_pedido_de_outra_pessoa_nao_se_ve_nem_se_mexe(chat):
    order = _order(chat)
    other = Order.objects.create(ref="WHA-281226-Z99", channel_ref=CHANNEL, session_key="outra", total_q=7700, data={"customer_ref": "outra-pessoa"})
    [told] = chat(f"cancela o {other.ref}", do(("ask_cancel", {"order": other.ref}), enough=False), say("Não achei esse pedido. O seu é o {%s.ref}." % order.ref, order.ref))
    assert told == f"Não achei esse pedido. O seu é o {order.ref}."
    assert "77,00" not in chat.asked[-1]["messages"][0]["content"] and "não está na tela" in chat.asked[-1]["messages"][0]["content"]
