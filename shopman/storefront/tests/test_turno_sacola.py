"""As ações da sacola (DEV-2026-1813): os serviços da Loja, e nada se grava quando a vez já não é deste turno."""
import re
from datetime import timedelta
from importlib.util import find_spec

import pytest
from django.utils import timezone
from shopman.orderman.models import Session

from shopman.backstage.models import OperatorAlert
from shopman.shop.models import Shop
from shopman.shop.services.cep_lookup import CepAddress, CepLookupUnavailable, CepNotFound
from shopman.storefront.concierge import service, tools
from shopman.storefront.tests.test_concierge_authority import _located
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 - fixtures
    CHANNEL,
    SKU,
    _create_inbound,
    conversation,
    ctx,
    customer,
    surface,
)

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
    assert house.run("set_item", {"item": SKU, "quantity": 4}).ok
    assert house.run("receive", {"mode": "pickup", "day": today}).ok
    hour = next(options for name, options in house.scene().choices.items() if name.startswith("times:")).options[-1].ref
    assert house.run("receive", {"time": hour}).ok
    assert house.run("pay", {"method": method}).ok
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
    house = shop()
    assert house.run("set_item", {"item": SKU, "quantity": 4, "day": timezone.localdate().isoformat()}).ok
    told = [house.run("receive", {"mode": "delivery", "postal_code": code}).says for code in ("86000-000", "1", "2")]
    assert "Londrina inteira" in told[0] and "conferir os números" in told[1] and "não respondeu" in told[2] and "conferir" not in told[2]
    assert house.run("receive", {"mode": "delivery", "postal_code": "86020-040", "number": "350", "complement": "apto 12"}).ok
    kept = tools._open_session(house.ctx).data["delivery_address_structured"]
    assert (kept["route"], kept["street_number"], kept["complement"], kept["latitude"], "86020-040" in asked[0]) == ("Rua Santos", "350", "apto 12", -23.31, True)


@pytest.mark.parametrize(("then", "whole"), [
    ("bloco b", "apto 12, bloco b"), ("apartamento 14", "apartamento 14"), ("apto 12 bloco b", "apto 12, bloco b"), ("perto da igreja", "apto 12, perto da igreja"),
    ("apto 12, bloco b", "apto 12, bloco b"), ("sem complemento", ""),
    # Os quatro casos de ``test_endereco_certo``: a correção, o telefone, o documento e, no fim do teste, a rua dita sem "rua".
    ("não é 12 não, é apto 5", "apto 5"), ("apto 3, meu telefone é 43 99876-1234", "apto 3"), ("apto 3 cpf 529.982.247-25", "apto 3")])
def test_o_complemento_dito_em_partes_se_soma_na_loja_e_outra_rua_recomeca(shop, monkeypatch, then, whole):
    monkeypatch.setattr("shopman.shop.services.geocoding.forward_geocode_structured", lambda text: _located("Rua Santos", "350", "86020-040"))
    house = shop()
    assert house.run("set_item", {"item": SKU, "quantity": 4, "day": timezone.localdate().isoformat()}).ok
    assert house.run("receive", {"mode": "delivery", "street": "Rua Santos, 350", "complement": "apto 12"}).ok
    assert house.run("receive", {"complement": then}).ok
    kept = lambda: tools._open_session(house.ctx).data["delivery_address_structured"]["complement"]  # noqa: E731
    assert kept() == whole
    monkeypatch.setattr("shopman.shop.services.geocoding.forward_geocode_structured", lambda text: _located("Rua Madre Leônia", "620", "86020-040"))
    assert house.run("receive", {"street": "vou tá na madre leônia, 620 casa 2"}).ok
    assert house.run("receive", {"address": "bloco b"}).ok and kept() == "casa 2, bloco b"  # a resposta escondida inteira chega como endereço
    assert house.run("receive", {"complement": "sem complemento"}).ok and house.run("receive", {"complement": "casa 2"}).ok
    assert kept() == "casa 2" and tools._open_session(house.ctx).data["delivery_address_structured"]["route"] == "Rua Madre Leônia"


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
    house = shop()
    assert house.run("set_item", {"item": SKU, "quantity": 1}).ok
    kept = dict(Session.objects.get().data)
    type(conversation).objects.filter(pk=conversation.pk).update(turn_fence=99)
    for name, args in (("set_item", {"item": SKU, "quantity": 2}), ("receive", {"mode": "pickup"}), ("pay", {"method": "pix"}),
                       ("note", {"text": "sem fatiar"}), ("allergy", {}), ("ask_team", {"words": "tem vaga?"})):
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
    ("receive", {"day": "amanhã"}), ("receive", {"mode": "delivery", "street": "Rua Santos, 350"}), ("pay", {"method": "pix"}),
    ("note", {"text": "sem fatiar"}), ("note", {"item": SKU, "text": "sem fatiar"})])
def test_a_fala_que_chega_durante_a_acao_nada_grava_e_nao_vira_recusa(shop, speaks, name, args):
    house = _ready(shop)
    kept, args = Session.objects.values().get(), {**args, **({"day": str(timezone.localdate() + timedelta(days=1))} if "day" in args else {})}
    speaks()
    with pytest.raises(service.TurnRevoked, match="new_input"):
        house.run(name, args)
    assert Session.objects.values().get() == kept


def test_a_forma_de_pagamento_e_a_que_a_loja_oferece(shop, settings):
    from shopman.shop.models import Channel

    channel = Channel.objects.get(ref=CHANNEL)
    channel.config = {**(channel.config or {}), "payment": {**((channel.config or {}).get("payment") or {}), "method": ["pix", "link", "cash"]}}
    channel.save(update_fields=["config"])
    house = _ready(shop, "link")
    for method in ("cash", "card"):
        refused = house.run("pay", {"method": method})
        assert (refused.ok, refused.says) == (False, "Essa forma de pagamento não está disponível por aqui. Dá para pagar com Pix ou Link de pagamento.")
    assert Session.objects.get().data["payment"] == {"method": "link"}


@pytest.mark.parametrize("told", [True, False])
def test_a_equipe_so_vai_conferir_se_o_aviso_dela_existe(shop, monkeypatch, told):
    house = shop()
    monkeypatch.setattr(house, "_do_place_order", lambda: 1 / 0, raising=False)
    if not told:
        monkeypatch.setattr("shopman.shop.adapters.alert.create", lambda *args, **kwargs: 1 / 0)
    fell = house.run("place_order", {})
    assert not fell.ok and fell.handoff and "parou no meio" in fell.says
    assert ("a equipe vai conferir" in fell.says) is OperatorAlert.objects.filter(type="concierge_effect_unconfirmed").exists() is told
    assert told or tools.public_site_url() in fell.says  # sem a equipe avisada, ele tem por onde conferir


def test_em_so_leitura_a_recusa_nao_diz_que_falta_prova(shop, ctx, settings):  # noqa: F811
    settings.SHOPMAN_CONCIERGE = {**settings.SHOPMAN_CONCIERGE, "read_only": True}
    ctx.conversation._cart_authority = ctx.conversation._commercial_authority = False
    assert [shop().run(name, args).says for name, args in (("set_item", {"item": SKU, "quantity": 1}), ("pay_order", {"order": "X"}))] == ["Não estamos recebendo pedidos por aqui agora."] * 2


def test_com_os_pedidos_desligados_no_gestor_nada_entra_na_sacola(shop):
    from shopman.shop.models import Channel

    Channel.objects.filter(ref=CHANNEL).update(is_active=False)
    refused = shop().run("set_item", {"item": SKU, "quantity": 2})
    assert (refused.ok, refused.says) == (False, "Não estamos recebendo pedidos por aqui agora.")
    assert not Session.objects.exists()


def test_a_etiqueta_do_cadastro_dita_por_ele_escolhe_o_endereco(shop, customer):  # noqa: F811
    from shopman.guestman.models import CustomerAddress

    home = CustomerAddress.objects.create(customer=customer, label="home", formatted_address="Rua Santos, 350 - Centro", route="Rua Santos", street_number="350",
                                          neighborhood="Centro", city="Londrina", state_code="PR", postal_code="86020-040", complement="apto 1",
                                          latitude="-23.31", longitude="-51.16")
    assert (house := shop()).run("set_item", {"item": SKU, "quantity": 4, "day": timezone.localdate().isoformat()}).ok
    assert house.run("receive", {"mode": "delivery", "address": "pode ser em casa"}).ok
    assert tools._open_session(house.ctx).data["saved_address_id"] == home.pk
