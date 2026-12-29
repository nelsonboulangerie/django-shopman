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
    assert house.still_open("place_order") == "Posso registrar?" and house.still_open("") == "O seu pedido ainda não foi registrado."


def test_o_cep_sozinho_traz_a_rua_e_a_coordenada_e_cada_falta_tem_a_sua_frase(shop, monkeypatch):
    lookup, asked = {"86020-040": CepAddress("Rua Santos", "Centro", "Londrina", "PR", "86020-040", "Rua Santos, Centro, Londrina/PR"),
                     "86000-000": CepAddress("", "", "Londrina", "PR", "86000-000", "Londrina/PR"), "1": CepNotFound(), "2": CepLookupUnavailable()}, []
    known = {re.sub(r"\D", "", code): found for code, found in lookup.items()}
    monkeypatch.setattr("shopman.shop.services.cep_lookup.lookup_cep", lambda code: _raised(known[code]))
    monkeypatch.setattr("shopman.shop.services.geocoding.forward_geocode_structured", lambda text: asked.append(text) or _located("Rua Santos", "", "86020-040"))
    assert (house := shop()).run("set_item", {"item": SKU, "quantity": 4, "day": timezone.localdate().isoformat()}).ok
    told = [house.run("receive", {"mode": "delivery", "postal_code": code}).says for code in ("86000-000", "1", "2")]
    assert "Londrina inteira" in told[0] and "conferir os números" in told[1] and "não respondeu" in told[2] and "conferir" not in told[2]
    assert house.run("receive", {"mode": "delivery", "postal_code": "86020-040", "number": "350", "complement": "apto 12"}).ok
    kept = tools._open_session(house.ctx).data["delivery_address_structured"]
    assert (kept["route"], kept["street_number"], kept["complement"], kept["latitude"], "86020-040" in asked[0]) == ("Rua Santos", "350", "apto 12", -23.31, True)


@pytest.fixture
def bound(shop, monkeypatch):
    """Quatro pães para hoje, com entrega em ``start``; cada fala é uma mensagem dele, e o que ela deixou na sacola."""
    known = {"santos": "Rua Santos", "leônia": "Avenida Madre Leônia Milito", "pernambuco": "Rua Pernambuco"}

    def located(text):
        route, number = next((route for word, route in known.items() if word in text.lower()), ""), re.search(r"\b\d{2,4}\b(?!-)", text)
        return _located(route or "Rua Inventada", number[0] if number else "", "86020-040") if route or "apto" in text else None  # o mapa também chuta

    monkeypatch.setattr("shopman.shop.services.geocoding.forward_geocode_structured", located)

    def build(**start):
        assert (house := shop()).run("set_item", {"item": SKU, "quantity": 4, "day": timezone.localdate().isoformat()}).ok
        assert house.run("receive", {"mode": "delivery", **start}).ok

        def say(said, *fields, **args):
            house.said, house.asked, house.placed = [said], False, False
            told = house.run("receive", args or dict.fromkeys(fields or ("address",), said))
            kept = tools._open_session(house.ctx).data.get("delivery_address_structured") or {}
            return told, (kept.get("route"), kept.get("street_number"), kept.get("complement"))
        return house, say
    return build


@pytest.mark.parametrize(("said", "number", "complement"), [
    ("455", "455", None), ("é 455", "455", None), ("nº 455", "455", None), ("número 455, apto 12", "455", "apto 12"), ("455 fundos", "455", "fundos"), ("s/n, casa azul", "S/N", "casa azul")])
@pytest.mark.parametrize("field", ["address", "complement"])
def test_faltando_o_numero_ele_vem_no_comeco_e_o_resto_e_o_complemento(bound, said, number, complement, field):
    house, say = bound(street="rua pernambuco")
    assert not house.run("receive", {"address": "rua pernambuco"}).blocks[0].asks  # a IA repetiu na mesma mensagem: ele ainda não respondeu nada
    assert say(said, field)[1] == ("Rua Pernambuco", number, complement)
    assert "Endereço: Rua Pernambuco, " + number in house._cart_block()[0].text and (complement or "") in house._cart_block()[0].text  # quem confere é ele


def test_o_que_nao_traz_o_numero_vira_pergunta_e_na_segunda_vez_uma_pessoa(bound):
    _, say = bound(street="rua pernambuco")
    assert say("é na rua pernambuco", address="rua pernambuco")[0].blocks[0].text == "Para a entrega, me diga o número (ou S/N)."
    assert say("na esquina da padaria")[0].handoff  # e não a mesma pergunta outra vez
    for number, kept in (("455", "455"), ("numero 455", "455"), ("nº 455A", "455A"), ("n. 455, apto 12", "455")):  # em campos separados, cada um vai para o seu
        assert say("x", number=number, complement="apto 12")[1][1:] == (kept, "apto 12")
    assert say("455, apto 12", address="455", complement="apto 12")[1][1:] == ("455", "apto 12")


@pytest.mark.parametrize("field", ["address", "complement"])
def test_o_complemento_e_a_resposta_inteira_e_a_nova_fica_no_lugar_da_antiga(bound, field):
    _, say = bound(street="Rua Santos, 350", complement="apto 12")
    for said in ("apt 14", "sem apto", "apto 12 e bloco b", "apto 12", "perto da igreja", "não é 12 não, é apto 5"):
        assert say(said, field)[1] == ("Rua Santos", "350", said)
    assert say("não tem", field)[1][2] == "" and say("Rua Santos, 350, fundos", "street", "complement")[1][2] == "fundos"  # a mesma marca nos dois campos
    assert say("Rua Santos, 350, perto da igreja", street="Rua Santos, 350", complement="perto da igreja")[1][2] == "perto da igreja"


def test_outro_lugar_so_troca_com_o_sim_e_a_rua_dita_troca_na_hora(bound):
    _, say = bound(street="Rua Santos, 350", complement="apto 12")
    assert say("Rua Santos, 350, Centro, às 15h")[1] == ("Rua Santos", "350", "apto 12")  # a hora não é complemento
    told, kept = say("vou tá na madre leônia, 620", "complement")
    assert told.blocks[0].text == "Gostaria de trocar a entrega para Avenida Madre Leônia Milito, 620?" and kept == ("Rua Santos", "350", "apto 12") and "Leônia" not in str(told.offer)
    assert say("sim", **{key: value for key, value in told.offer.items() if key != "do"})[1] == ("Avenida Madre Leônia Milito", "620", None)
    assert say("Rua Pernambuco")[1] == ("Rua Pernambuco", None, None) and say("455")[1] == ("Rua Pernambuco", "455", None)  # o destino antigo não sobrevive
    assert say("na verdade é Rua Que Não Existe")[0].blocks[0].asks and say("455")[1] == (None, None, None)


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
