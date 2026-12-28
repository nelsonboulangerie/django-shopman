"""As ações da sacola e do registro (DEV-2026-1813): os serviços da Loja, e o recibo que diz quando a cobrança não nasceu."""
import re
from importlib.util import find_spec

import pytest
from django.utils import timezone
from shopman.orderman.models import Order, Session
from shopman.stockman.models import Quant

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


def _reviewed(shop, method="pix", baked=True):
    """A sacola pronta e o resumo na frente do cliente: 4 pães, retirada hoje no último horário da lista."""
    if baked:
        Quant.objects.update(target_date=None)  # a fornada de hoje já saiu: não há fila
    house, today = shop(), timezone.localdate().isoformat()
    assert house.run("set_item", {"item": SKU, "quantity": 4}).ok
    assert house.run("receive", {"mode": "pickup", "day": today}).ok
    hour = next(options for name, options in house.scene().choices.items() if name.startswith("times:")).options[-1].ref
    assert house.run("receive", {"time": hour}).ok
    assert house.run("pay", {"method": method}).ok
    return house, house.run("review", {})


def test_o_resumo_mostra_o_pedido_inteiro_e_prende_o_registro_ao_que_se_viu(shop):
    house, seen = _reviewed(shop)
    [review] = seen.blocks
    assert seen.offer == {"do": "place_order"} and review.asks
    for line in ("4 Pão Francês: R$ 3,60", "Total: R$ 3,60", "Retirada: hoje", "Pagamento: Pix", "Posso registrar?"):
        assert line in review.text, review.text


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
    assert (kept["route"], kept["street_number"], kept["complement"], kept["latitude"]) == ("Rua Santos", "350", "apto 12", -23.31)
    assert "86020-040" in asked[0]  # o mapa procura o endereço do CEP, não o número solto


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


def test_a_ia_rele_o_resumo_sem_o_que_a_observacao_tem_de_pessoal(shop):
    house, _ = _reviewed(shop)
    assert house.run("note", {"item": SKU, "text": "sem fatiar, avisar (43) 99912-3456"}).ok
    assert house.run("note", {"text": "deixar com a dona Marta do 302"}).says == "Observação anotada."
    [review] = house.run("review", {}).blocks
    assert "(sem fatiar, avisar (43) 99912-3456)" in review.text and "dona Marta do 302" in review.text  # o cliente confere inteiro
    assert "4 Pão Francês: R$ 3,60 (sem fatiar, avisar [número 1])" in review.read and "Marta do [número 2]" in review.read


def test_a_restricao_dita_antes_entra_em_cada_pedido_e_nenhuma_substitui_a_outra(shop):
    house, _ = _reviewed(shop)
    house.veil.ref("restrição", "minha filha tem alergia a leite")
    house.veil.ref("restrição", "eu não como amendoim")
    assert house.run("note", {"text": "sem fatiar"}).ok and house.run("note", {"text": "embrulhar separado"}).ok
    [review] = house.run("review", {}).blocks
    assert 'citada pelo cliente: "minha filha tem alergia a leite; eu não como amendoim". embrulhar separado' in review.text
    assert "leite" not in review.read and "a equipe lê qual é no pedido" in review.read


@pytest.mark.django_db(transaction=True)
def test_o_registro_leva_o_codigo_pix_a_parte_e_o_prazo_da_pagina(shop):
    house, _ = _reviewed(shop)
    done = house.run("place_order", {})
    order = Order.objects.get()
    receipt, code = done.blocks
    assert f"Pedido {order.ref} registrado. Total: R$ 3,60." in receipt.text and "O código Pix vai na próxima mensagem." in receipt.text
    assert code.alone and code.text == order.data["payment"]["copy_paste"] and code.text not in code.read
    assert house._until(order.ref) and house._until(order.ref) in receipt.text
    assert not OperatorAlert.objects.filter(type="payment_failed").exists()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("method", ["pix", "card"])
def test_sem_cobranca_o_recibo_diz_e_a_equipe_recebe_o_aviso(shop, method, monkeypatch):
    from shopman.shop.adapters import payment_mock, payment_stripe

    def down(*args, **kwargs):
        raise RuntimeError("provedor fora do ar")

    for adapter in (payment_mock, payment_stripe):
        monkeypatch.setattr(adapter, "create_intent", down)
    house, _ = _reviewed(shop, method)
    done = house.run("place_order", {})
    order = Order.objects.get()
    [receipt] = done.blocks  # nenhum código vazio vai depois
    assert done.ok and f"Pedido {order.ref} registrado." in receipt.text
    assert "Prazo" not in receipt.text and "prazo" not in receipt.text and "Pague até" not in receipt.text
    if method == "pix":
        assert "O pagamento ainda não ficou pronto, e nada foi cobrado. A equipe já recebeu o aviso." in receipt.text and done.offer is None
        assert "o pagamento ainda não ficou pronto" in receipt.read  # a IA também sabe
    else:  # do cartão que falhou se sai por Pix, na mesma mensagem, e um "sim" já faz a troca
        assert "O cartão não está disponível agora, e nada foi cobrado." in receipt.text and receipt.text.endswith("Gostaria de pagar por Pix?")
        assert receipt.asks and done.offer == {"do": "pay_order", "order": order.ref, "method": "pix"} and "Pix" in receipt.read
    assert OperatorAlert.objects.filter(type="payment_failed", order_ref=order.ref).count() == 1


@pytest.mark.django_db(transaction=True)
def test_a_cobranca_que_espera_a_fornada_nao_e_falha(shop):
    house, _ = _reviewed(shop, baked=False)
    [receipt] = house.run("place_order", {}).blocks
    assert "fila de espera da fornada" in receipt.text and "nada foi cobrado" not in receipt.text
    assert not OperatorAlert.objects.filter(type="payment_failed").exists()


def test_com_os_pedidos_desligados_no_gestor_nada_entra_na_sacola(shop):
    from shopman.shop.models import Channel

    Channel.objects.filter(ref=CHANNEL).update(is_active=False)
    refused = shop().run("set_item", {"item": SKU, "quantity": 2})
    assert (refused.ok, refused.says) == (False, "Não estamos recebendo pedidos por aqui agora.")
    assert not Session.objects.exists()
