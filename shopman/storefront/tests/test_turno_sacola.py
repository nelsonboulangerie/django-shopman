"""As ações da sacola (DEV-2026-1813): os serviços da Loja, e nada se grava quando a vez já não é deste turno."""
import re
from datetime import timedelta
from importlib.util import find_spec

import pytest
from django.utils import timezone
from shopman.orderman.models import Session

from shopman.shop.models import Shop
from shopman.shop.services.cep_lookup import CepAddress, CepLookupUnavailable, CepNotFound
from shopman.storefront.concierge import service, tools
from shopman.storefront.tests.test_concierge_authority import _located
from shopman.storefront.tests.test_concierge_engine import SKU, conversation, ctx, customer, surface  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("service_hours_clock")]
DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


@pytest.fixture
def shop(ctx, surface):  # noqa: F811
    store = Shop.load()
    store.opening_hours = {day: {"open": "07:00", "close": "19:00"} for day in DAYS}
    store.save(update_fields=["opening_hours"])

    def build(*said):
        assert find_spec("shopman.storefront.concierge.turn_cart"), "as ações do turno ainda não moram no repositório"
        from shopman.storefront.concierge.turn_cart import CartActions

        house = CartActions(ctx, list(said) or ["oi"])
        house.scene()  # o turno mostra a tela antes de qualquer ação
        return house

    return build


def _raised(found):
    if isinstance(found, Exception):
        raise found
    return found


def _ready(shop, method="pix"):
    """A sacola pronta: 4 pães, retirada hoje no último horário da lista."""
    house, today = shop(), timezone.localdate().isoformat()
    assert house.run("set_item", {"item": SKU, "quantity": 4}).ok and house.run("receive", {"mode": "pickup", "day": today}).ok
    hour = next(options for name, options in house.scene().choices.items() if name.startswith("times:")).options[-1].ref
    assert house.run("receive", {"time": hour}).ok and house.run("pay", {"method": method}).ok
    return house


def test_a_hora_sem_janela_volta_com_as_da_loja_e_nada_se_grava(shop):
    house, today = shop(), timezone.localdate().isoformat()
    assert house.run("set_item", {"item": SKU, "quantity": 4}).ok and house.run("receive", {"mode": "pickup", "day": today}).ok
    late = house.run("receive", {"time": "3h"})
    assert not late.ok and late.says.startswith("Às 3h não há retirada hoje") and "Os horários são: " in late.says
    assert not (tools._open_session(house.ctx).data or {}).get("delivery_time_slot")
    assert house.still_open("place_order") == "Posso registrar?" and house.still_open("") == "O seu pedido ainda não foi registrado. Que horário fica melhor?"


def test_o_cep_sozinho_traz_a_rua_e_a_coordenada_e_cada_falta_tem_a_sua_frase(shop, monkeypatch):
    lookup, asked = {"86020-040": CepAddress("Rua Santos", "Centro", "Londrina", "PR", "86020-040", "Rua Santos, Centro, Londrina/PR"),
                     "86000-000": CepAddress("", "", "Londrina", "PR", "86000-000", "Londrina/PR"), "99999-991": CepNotFound(), "99999-992": CepLookupUnavailable()}, []
    known = {re.sub(r"\D", "", code): found for code, found in lookup.items()}
    monkeypatch.setattr("shopman.shop.services.cep_lookup.lookup_cep", lambda code: _raised(known[code]))
    monkeypatch.setattr("shopman.shop.services.geocoding.forward_geocode_structured", lambda text: asked.append(text) or _located("Rua Santos", "", "86020-040"))
    assert (house := shop()).run("set_item", {"item": SKU, "quantity": 4, "day": timezone.localdate().isoformat()}).ok
    told = [house.run("receive", {"mode": "delivery", "postal_code": code}).blocks[0].text for code in ("86000-000", "99999-991", "99999-992")]
    assert "Londrina inteira" in told[0] and "conferir os números" in told[1] and "não respondeu" in told[2] and "conferir" not in told[2]
    assert house.run("receive", {"mode": "delivery", "postal_code": "86020-040", "number": "350", "complement": "apto 12"}).ok
    kept = tools._open_session(house.ctx).data["delivery_address_structured"]
    assert (kept["route"], kept["street_number"], kept["complement"], kept["latitude"], "86020-040" in asked[0]) == ("Rua Santos", "350", "apto 12", -23.31, True)


@pytest.fixture
def bound(shop, monkeypatch):
    """Quatro pães para hoje; ``say(fala, campos)`` é uma mensagem dele, com os campos em que a IA a pôs, e devolve a resposta da loja e o endereço que ficou."""
    streets = {"avenida santos": "Avenida Santos", "santos": "Rua Santos", "leônia": "Avenida Madre Leônia Milito", "pernambuco": "Rua Pernambuco", "goiás": "Rua Goiás", "bahia": "Rua Bahia"}

    def located(text):
        route, number = next((route for word, route in streets.items() if word in text.lower()), ""), re.search(r"\b\d{2,4}\b(?!-)", text)
        return _located(route or "Rua Inventada", number[0] if number else "", "86020-040") if route or "apto" in text else None  # o mapa também chuta

    def lookup(code):
        return _raised(CepAddress("Rua Pernambuco", "Centro", "Londrina", "PR", code, "Rua Pernambuco, Centro, Londrina/PR") if code[-3:] == "120" else CepNotFound() if code[-1] == "1" else CepLookupUnavailable())

    monkeypatch.setattr("shopman.shop.services.geocoding.forward_geocode_structured", located)
    monkeypatch.setattr("shopman.shop.services.cep_lookup.lookup_cep", lookup)
    assert (house := shop()).run("set_item", {"item": SKU, "quantity": 4, "day": timezone.localdate().isoformat()}).ok

    def say(said, *fields, **args):
        house.said, house.asked = [said], False
        told = house.run("receive", args or {"mode": "delivery", **dict.fromkeys(fields or ("address",), said)})
        kept = tools._open_session(house.ctx).data.get("delivery_address_structured") or {}
        return told, (kept.get("route"), kept.get("street_number"), kept.get("complement"))
    return house, say


NOWHERE, SANTOS, PERNAMBUCO = (None, None, None), ("Rua Santos", "350", "apto 12"), ("Rua Pernambuco", None, None)
#: O que ele escreve, e o endereço que fica, conforme a sacola: sem endereço, com a Rua Pernambuco sem número, e com a Rua Santos, 350, apto 12.
SAID = {
    "Rua Pernambuco, 455, apto 5": [("Rua Pernambuco", "455", "apto 5")] * 3, "vou tá na madre leônia, 620": [("Avenida Madre Leônia Milito", "620", None)] * 3,
    "Rua Santos, 12": [("Rua Santos", "12", None)] * 3, "Avenida Santos, 350": [("Avenida Santos", "350", None)] * 3, "rua santos 350": [("Rua Santos", "350", None)] * 2 + [SANTOS],
    "ops, o número é 98": [NOWHERE, ("Rua Pernambuco", "98", None), ("Rua Santos", "98", "apto 12")], "350": [NOWHERE, ("Rua Pernambuco", "350", None), ("Rua Santos", "350", None)],
    "nº 45, casa azul": [NOWHERE, ("Rua Pernambuco", "45", "casa azul"), ("Rua Santos", "45", "casa azul")], "apto 350": [NOWHERE, ("Rua Pernambuco", None, "apto 350"), ("Rua Santos", "350", "apto 350")],
    "apto 5, bloco b": [NOWHERE, ("Rua Pernambuco", None, "apto 5, bloco b"), ("Rua Santos", "350", "apto 5, bloco b")], "perto da igreja": [NOWHERE, ("Rua Pernambuco", None, "perto da igreja"), ("Rua Santos", "350", "perto da igreja")],
    "86020-120": [PERNAMBUCO] * 3, "99999-991": [NOWHERE] * 3, "99999-992": [NOWHERE] * 3, "Rua Goiás, 10 ou Rua Bahia, 20": [NOWHERE] * 3, "Rua Que Não Existe, 9": [NOWHERE] * 3}


@pytest.mark.parametrize("fields", [("address",), ("street",), ("number",), ("complement",), ("postal_code",), ("street", "complement")], ids="+".join)
@pytest.mark.parametrize("before", [0, 1, 2], ids=["sem endereço", "sem número", "completo"])
def test_vale_o_que_ele_disse_por_ultimo_ou_a_casa_pergunta(bound, before, fields):
    house, say = bound
    for said, after in SAID.items():
        house.veil.known.clear()
        house.run("receive", {"mode": "pickup"})
        assert not before or say(["", "rua pernambuco", "Rua Santos, 350, apto 12"][before])[1] == (NOWHERE, PERNAMBUCO, SANTOS)[before]
        told, kept = say(said, *fields)
        assert kept == after[before] and tools._open_session(house.ctx).data["fulfillment_type"] == "delivery", (said, kept, told)
        asks = after[before] == NOWHERE or said == "350" and before == 2
        assert bool(told.blocks and told.blocks[0].asks) is asks, (said, told)
        if asks and said != "350" and fields == ("address",):
            assert say(said, *fields)[0].handoff, said  # a segunda vez vai a uma pessoa


def test_a_rua_que_ele_escreveu_vence_o_campo_e_o_endereco_que_a_ia_escolheu(bound):
    _, say = bound
    assert say("Rua Pernambuco, 455", street="Rua Santos, 350", complement="Rua Pernambuco, 455")[1] == ("Rua Pernambuco", "455", None)
    assert say("86020-120", mode="delivery", address="address:1")[1][0] == "Rua Pernambuco" and say("sim", address="endereço proposto")[1][2] is None
    assert say("é na Rua Santos, 350, apto 12", mode="delivery", address="address:1")[1] == SANTOS and say("Rua Pernambuco, 455", mode="delivery")[1][0] == "Rua Pernambuco"
    assert say("Rua Santos, 350, Centro, às 15h")[1] == ("Rua Santos", "350", None)  # a hora e o bairro não são complemento
    assert say("não tem complemento não", complement="sem complemento")[1][2] == "" and say("não é 12 não, é apto 5", complement="apto 5")[1][2] == "apto 5"
    assert say("350")[0].blocks[0].text == "É o número da casa ou o complemento?" and say("é o complemento", complement="350")[1] == ("Rua Santos", "350", "350")
    assert say("20")[1][2] is None and say("é o da casa", number="20")[1] == ("Rua Santos", "20", None)


def test_a_quantidade_que_nao_ha_volta_com_o_numero_da_loja(shop):
    refused = shop().run("set_item", {"item": SKU, "quantity": 20})
    assert not refused.ok and refused.facts == {"name": "Pão Francês", "asked": "20", f"quantity@{timezone.localdate()}": "10"}


def test_numero_nao_provado_nao_abre_sacola_e_ouve_o_caminho(shop, ctx):  # noqa: F811
    ctx.conversation._cart_authority = ctx.conversation._commercial_authority = False
    for name, args in (("set_item", {"item": SKU, "quantity": 1}), ("pay", {"method": "pix"}), ("review", {}), ("place_order", {})):
        refused = shop().run(name, args)
        assert not refused.ok and "ainda não foi confirmado" in refused.says and tools.public_site_url() in refused.says
    assert not Session.objects.exists()


def test_a_fala_nova_no_meio_para_a_acao_em_vez_de_virar_recusa(shop, conversation):  # noqa: F811
    assert (house := shop()).run("set_item", {"item": SKU, "quantity": 1}).ok
    kept = dict(Session.objects.get().data)
    type(conversation).objects.filter(pk=conversation.pk).update(turn_fence=99)
    for name, args in (("set_item", {"item": SKU, "quantity": 2}), ("receive", {"mode": "pickup"}), ("pay", {"method": "pix"}),
                       ("allergy", {}), ("ask_team", {"words": "tem vaga?"})):
        with pytest.raises(service.TurnRevoked, match="new_input"):
            house.run(name, args)
    assert Session.objects.get().data == kept and int(Session.objects.get().items[0]["qty"]) == 1


@pytest.fixture
def speaks(conversation, monkeypatch):  # noqa: F811
    """O cliente escreve logo depois da primeira conferência da ação: o começo dela passa, e a gravação já não é deste turno."""
    def arm(after=1):
        check, seen = service.assert_turn_authority, []

        def checked(*args, **kwargs):
            current = check(*args, **kwargs)
            seen.append(1)
            if len(seen) == after:
                type(conversation).objects.filter(pk=conversation.pk).update(turn_fence=99)
            return current

        monkeypatch.setattr(service, "assert_turn_authority", checked)

    return arm


@pytest.mark.parametrize(("name", "args"), [
    ("set_item", {"item": SKU, "quantity": 2}), ("set_item", {"item": SKU, "quantity": 2, "day": "amanhã"}), ("receive", {"mode": "pickup"}),
    ("receive", {"day": "amanhã"}), ("receive", {"mode": "delivery", "street": "Rua Santos, 350"}), ("pay", {"method": "pix"})])
def test_a_fala_que_chega_durante_a_acao_nada_grava_e_nao_vira_recusa(shop, speaks, name, args):
    house = _ready(shop)
    kept, args = Session.objects.values().get(), {**args, **({"day": str(timezone.localdate() + timedelta(days=1))} if "day" in args else {})}
    speaks()
    with pytest.raises(service.TurnRevoked, match="new_input"):
        house.run(name, args)
    assert Session.objects.values().get() == kept


def test_a_forma_de_pagamento_e_a_que_a_loja_oferece(shop, settings):
    from shopman.shop.models import Channel

    channel = Channel.objects.get(ref=shop().ctx.channel_ref)
    channel.config = {**(channel.config or {}), "payment": {**((channel.config or {}).get("payment") or {}), "method": ["pix", "link", "cash"]}}
    channel.save(update_fields=["config"])
    house = _ready(shop, "link")
    for method in ("cash", "card"):
        refused = house.run("pay", {"method": method})
        assert (refused.ok, refused.says) == (False, "Essa forma de pagamento não está disponível por aqui. Dá para pagar com Pix ou Link de pagamento.")
    assert Session.objects.get().data["payment"] == {"method": "link"}


def test_em_so_leitura_a_recusa_nao_diz_que_falta_prova(shop, ctx, settings):  # noqa: F811
    settings.SHOPMAN_CONCIERGE = {**settings.SHOPMAN_CONCIERGE, "read_only": True}
    ctx.conversation._cart_authority = ctx.conversation._commercial_authority = False
    assert [shop().run(name, args).says for name, args in (("set_item", {"item": SKU, "quantity": 1}), ("pay_order", {"order": "X"}))] == ["Não estamos recebendo pedidos por aqui agora."] * 2


def test_com_os_pedidos_desligados_no_gestor_nada_entra_na_sacola(shop):
    from shopman.shop.models import Channel

    Channel.objects.filter(ref=shop().ctx.channel_ref).update(is_active=False)
    refused = shop().run("set_item", {"item": SKU, "quantity": 2})
    assert (refused.ok, refused.says) == (False, "Não estamos recebendo pedidos por aqui agora.")
    assert not Session.objects.exists()
