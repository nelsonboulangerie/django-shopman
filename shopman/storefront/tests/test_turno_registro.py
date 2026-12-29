"""O resumo e o registro do turno (DEV-2026-2001): o recibo diz quando a cobrança não nasceu, e o pedido não nasce duas vezes."""
import random

import pytest
from django.utils import timezone
from shopman.orderman.models import Order, Session
from shopman.stockman.models import Quant

from shopman.backstage.models import OperatorAlert
from shopman.storefront.concierge import service, tools
from shopman.storefront.tests.test_concierge_authority import _located
from shopman.storefront.tests.test_concierge_engine import SKU, conversation, ctx, customer, surface  # noqa: F401
from shopman.storefront.tests.test_turno_sacola import _ready, shop, speaks  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("service_hours_clock")]


def _reviewed(shop, method="pix", baked=True):  # noqa: F811
    """A sacola pronta e o resumo na frente do cliente."""
    from shopman.storefront.concierge.turn_cart import CartActions

    assert hasattr(CartActions, "_do_place_order"), "o registro do turno ainda não mora no repositório"
    if baked:
        Quant.objects.update(target_date=None)  # a fornada de hoje já saiu: não há fila
    house = _ready(shop, method)
    return house, house.run("review", {})


def yes(seen):
    """O "sim" ao resumo mostrado: o turno devolve a proposta como ela veio, com a prova."""
    return {key: value for key, value in seen.offer.items() if key != "do"}


def test_o_resumo_mostra_o_pedido_inteiro_e_prende_o_registro_ao_que_se_viu(shop):  # noqa: F811
    house, seen = _reviewed(shop)
    [review] = seen.blocks
    assert seen.offer == {"do": "place_order", "proof": house.ctx.conversation.quote["token"]} and review.asks
    for line in ("4 Pão Francês: R$ 3,60", "Total: R$ 3,60", "Retirada: hoje", "Pagamento: Pix", "Posso registrar?"):
        assert line in review.text, review.text


@pytest.mark.django_db(transaction=True)
def test_o_pedido_que_nasceu_quando_ele_escreveu_volta_como_feito_e_nao_nasce_de_novo(shop, conversation, monkeypatch):  # noqa: F811
    house, seen = _reviewed(shop)
    place = tools.place_order
    monkeypatch.setattr(tools, "place_order", lambda *args: (place(*args), type(conversation).objects.filter(pk=conversation.pk).update(turn_fence=99))[0])
    done = house.run("place_order", yes(seen))
    assert done.ok and f"Pedido {Order.objects.get().ref} registrado." in done.blocks[0].text
    with pytest.raises(service.TurnRevoked, match="new_input"):
        house.run("place_order", yes(seen))
    house.ctx.conversation._turn_fence = 99  # o turno da fala nova vê o pedido, e a sacola que ele levou não existe mais
    later = shop()
    assert Order.objects.get().ref in later.scene().text and not later.run("place_order", yes(seen)).handoff and Order.objects.count() == 1


def test_a_ia_rele_o_resumo_sem_o_que_a_observacao_tem_de_pessoal(shop):  # noqa: F811
    house, _ = _reviewed(shop)
    assert house.run("note", {"item": SKU, "text": "sem fatiar, avisar (43) 99912-3456"}).ok
    assert house.run("note", {"text": "deixar com a dona Marta do 302"}).says == "Observação anotada."
    [review] = house.run("review", {}).blocks
    assert "(sem fatiar, avisar (43) 99912-3456)" in review.text and "dona Marta do 302" in review.text  # o cliente confere inteiro
    assert "4 Pão Francês: R$ 3,60 (sem fatiar, avisar [telefone omitido])" in review.read and "Marta do 302" in review.read


def test_a_restricao_dita_antes_entra_em_cada_pedido_e_nenhuma_substitui_a_outra(shop):  # noqa: F811
    house, _ = _reviewed(shop)
    house._restrict("minha filha tem alergia a leite")
    house._restrict("eu não como amendoim")
    assert house.run("note", {"text": "sem fatiar"}).ok and house.run("note", {"text": "embrulhar separado"}).ok
    [review] = house.run("review", {}).blocks
    assert 'citada pelo cliente: "minha filha tem alergia a leite; eu não como amendoim". embrulhar separado' in review.text
    assert "leite" not in review.read and "a equipe lê qual é no pedido" in review.read


@pytest.mark.django_db(transaction=True)
def test_o_registro_leva_o_codigo_pix_a_parte_e_o_prazo_da_pagina(shop):  # noqa: F811
    house, seen = _reviewed(shop)
    done = house.run("place_order", yes(seen))
    order = Order.objects.get()
    receipt, code = done.blocks
    assert f"Pedido {order.ref} registrado. Total: R$ 3,60." in receipt.text and "O código Pix vai na próxima mensagem." in receipt.text
    assert code.alone and code.text == order.data["payment"]["copy_paste"] and code.text not in code.read
    assert house._until(order.ref) and house._until(order.ref) in receipt.text
    assert not OperatorAlert.objects.filter(type="payment_failed").exists()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("method", ["pix", "card"])
def test_sem_cobranca_o_recibo_diz_e_a_equipe_recebe_o_aviso(shop, method, monkeypatch):  # noqa: F811
    from shopman.shop.adapters import payment_mock, payment_stripe

    def down(*args, **kwargs):
        raise RuntimeError("provedor fora do ar")

    for adapter in (payment_mock, payment_stripe):
        monkeypatch.setattr(adapter, "create_intent", down)
    house, seen = _reviewed(shop, method)
    done = house.run("place_order", yes(seen))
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
def test_a_cobranca_que_espera_a_fornada_nao_e_falha(shop):  # noqa: F811
    house, seen = _reviewed(shop, baked=False)
    [receipt] = house.run("place_order", yes(seen)).blocks
    assert "fila de espera da fornada" in receipt.text and "nada foi cobrado" not in receipt.text
    assert not OperatorAlert.objects.filter(type="payment_failed").exists()


@pytest.mark.parametrize("name", ["review", "place_order"])
def test_a_fala_que_chega_no_resumo_ou_no_registro_nada_grava_e_nao_vira_recusa(shop, speaks, name):  # noqa: F811
    house, seen = _reviewed(shop)
    kept = Session.objects.values().get()
    speaks()
    with pytest.raises(service.TurnRevoked, match="new_input"):
        house.run(name, yes(seen) if name == "place_order" else {})
    assert Session.objects.values().get() == kept and not Order.objects.exists()


def test_a_forma_nova_do_canal_aparece_no_resumo_pelo_nome_da_loja(shop, monkeypatch):  # noqa: F811
    monkeypatch.setattr("shopman.shop.policies.order_payment.conversation_payment_methods", lambda channel: ["pix", "link"])
    monkeypatch.setattr("shopman.storefront.concierge.turn_screen.conversation_payment_methods", lambda channel: ["pix", "link"])
    _, seen = _reviewed(shop, "link")
    assert seen.ok and "Pagamento: Link de pagamento" in seen.blocks[0].text


def breaks(*_):
    raise RuntimeError("a montagem caiu")


def test_o_resumo_que_nao_saiu_nao_autoriza_pedido(shop, monkeypatch):  # noqa: F811
    house, seen = _reviewed(shop)
    assert house.run("set_item", {"item": SKU, "quantity": 5}).ok
    with monkeypatch.context() as patch:
        patch.setattr(house, "_where", breaks)
        fell = house.run("review", {})
    assert not fell.ok and fell.offer is None
    for said in (yes(seen), {}):  # com a prova do resumo antigo, e sem prova nenhuma
        now = house.run("place_order", said)
        assert not now.ok and "5 Pão Francês" in now.blocks[0].text and now.offer["proof"] != seen.offer["proof"] and not Order.objects.exists()
    assert house.run("place_order", yes(now)).facts["total"] == "R$ 4,50"


def test_a_sacola_nova_nao_recebe_o_recibo_do_pedido_anterior(shop):  # noqa: F811
    house, seen = _reviewed(shop)
    assert house.run("place_order", yes(seen)).ok
    later = _ready(shop)
    assert later.run("set_item", {"item": SKU, "quantity": 5}).ok
    now = later.run("place_order", yes(seen))
    assert not now.ok and "5 Pão Francês" in now.blocks[0].text and now.offer and Order.objects.count() == 1


def test_linhas_total_e_prova_sao_de_uma_leitura_so(shop, monkeypatch):  # noqa: F811
    house, _ = _reviewed(shop)
    review = tools.review_order
    monkeypatch.setattr(tools, "review_order", lambda context: (review(context), house.run("set_item", {"item": SKU, "quantity": 5}))[0])
    seen = house.run("review", {})
    assert not seen.ok and seen.offer is None and "nada foi registrado" in seen.says
    once = iter([3])  # a própria leitura muda a sacola uma vez (a taxa de entrega de agora): lê-se de novo, já com ela
    monkeypatch.setattr(tools, "review_order", lambda context: (review(context), [house.run("set_item", {"item": SKU, "quantity": n}) for n in once])[0])
    seen = house.run("review", {})
    assert seen.ok and "\n3 Pão" in seen.blocks[0].text and house.run("place_order", yes(seen)).facts["total"] in seen.blocks[0].text


def test_pedir_o_resumo_duas_vezes_da_o_mesmo_texto_e_a_restricao_fica(shop):  # noqa: F811
    house, _ = _reviewed(shop)
    house._restrict("não posso leite. nem ovos")
    assert house.run("note", {"text": "sem fatiar. avisar antes"}).ok
    one, two = (house.run("review", {}).blocks[0] for _ in range(2))
    assert one.text == two.text and 'citada pelo cliente: "não posso leite nem ovos". sem fatiar. avisar antes' in one.text and "leite" not in one.read
    house._restrict("nem castanha")
    assert '"não posso leite nem ovos; nem castanha". sem fatiar. avisar antes' in house.run("review", {}).blocks[0].text
    house.veil.known.clear()  # a conversa ficou longa e já não sabe: o que a sacola diz da restrição fica
    assert house.run("note", {"text": "pode fatiar"}).ok
    assert "nem castanha" in (text := house.run("review", {}).blocks[0].text) and "pode fatiar" in text


def test_por_sorteio_o_total_registrado_e_sempre_o_do_ultimo_resumo_que_ele_viu(shop, monkeypatch):  # noqa: F811
    house, seen = _reviewed(shop)
    Quant.objects.update(_quantity=500, _allow_quantity_update=True)
    draw, done = random.Random(2001), 0
    for _ in range(40):
        what = draw.choice(["muda", "falha", "ve", "registra", "registra"])
        if house._session() is None:
            house = _ready(shop)  # outra sacola; o último resumo que ele viu ainda é o do pedido anterior
        if what == "muda":
            house.run("set_item", {"item": SKU, "quantity": draw.randint(1, 3)})
        elif what == "falha":
            with monkeypatch.context() as patch:
                patch.setattr(house, "_where", breaks)
                assert house.run("review", {}).offer is None
        else:
            now = house.run("review", {}) if what == "ve" else house.run("place_order", yes(seen))
            if now.offer:
                seen = now
            else:
                done += 1
                assert now.ok and f"Total: {now.facts['total']}" in seen.blocks[0].text and Order.objects.count() == done, now.says
    assert done > 3


def test_a_marca_que_nao_se_sabe_qual_e_vira_pergunta_e_o_resumo_nao_pede_o_sim(shop, customer, monkeypatch):  # noqa: F811
    from shopman.guestman.models import CustomerAddress

    monkeypatch.setattr("shopman.shop.services.geocoding.forward_geocode_structured", lambda text: _located("Rua Santos" if "Santos" in text else "Rua Goiás", "350" if "350" in text else "10", "86020-040"))

    saved = CustomerAddress.objects.create(customer=customer, label="home", formatted_address="Rua Santos, 350 - Centro", route="Rua Santos", street_number="350", complement="",
                                           neighborhood="Centro", city="Londrina", state_code="PR", postal_code="86020-040", latitude="-23.31", longitude="-51.16")
    house, _ = _reviewed(shop)
    house.said = ["manda pra casa"]
    hour = next(options for name, options in house.scene().choices.items() if name.startswith("times:")).options[-1].ref
    assert house.run("receive", {"mode": "delivery", "address": f"address:{saved.pk}", "time": hour}).ok and house.run("review", {}).ok
    house.said = ["é Rua Goiás 10 ou Rua Bahia 20, avise no (43) 99912-3456\nou (43) 99876-1234, tenho diabetes\ndeixa no primeiro mesmo"]  # as mensagens seguidas dele chegam juntas
    house.veil.hide_talk(house.said)
    [phone] = house.unclear("note", {"text": "avisar [telefone omitido]"}).blocks
    assert phone.asks and "qual telefone usar" in phone.text and house.run("review", {}).ok
    lost = house.unclear("receive", {"street": "[endereço omitido]"})
    assert not lost.ok and "qual é o da entrega?" in lost.blocks[0].text and lost.blocks[0].asks
    later = house.run("review", {})
    assert not later.ok and not later.offer and "endereço" in later.says
    house.said = ["Rua Santos, 350, 86020-040, fone (43) 99912-3456"]
    house.veil.hide_talk(house.said)
    assert house.unclear("receive", {"mode": "delivery", "address": f"address:{saved.pk}", "postal_code": "[telefone omitido]"}).ok
    assert house.unclear("receive", {"street": "[endereço 9]"}).internal and house.unclear("note", {"text": "[condição de saúde omitida]"}).internal
    assert house.unclear("call_person", {"reason": "[condição de saúde omitida]"}) is None  # a equipe lê a conversa


def test_enquanto_a_casa_pergunta_o_endereco_o_resumo_nao_oferece_nem_o_antigo_nem_a_retirada(shop, monkeypatch):  # noqa: F811
    monkeypatch.setattr("shopman.shop.services.geocoding.forward_geocode_structured", lambda text: _located("Rua Santos", "350" if "350" in text else "12", "86020-040"))
    house, _ = _reviewed(shop)
    doubt = ["Rua Goiás 10\nRua Bahia 20\ndeixa no primeiro mesmo"]
    house.said = doubt
    house.veil.hide_talk(doubt)
    assert house.unclear("receive", {"mode": "delivery", "street": "[endereço omitido]"}).blocks[0].asks
    assert not (seen := house.run("review", {})).offer and "retirada" not in seen.says.lower(), seen
    hour = next(options for name, options in house.scene().choices.items() if name.startswith("times:")).options[-1].ref
    house.said = ["Rua Santos, 350, apto 12"]
    assert house.run("receive", {"mode": "delivery", "street": "Rua Santos, 350", "complement": "apto 12", "time": hour}).ok and house.run("review", {}).offer
    house.said = ["Rua Santos, 12"]
    assert house.run("receive", {"address": "Rua Santos, 12"}).ok and not house.run("review", {}).offer  # falta o complemento da casa 12
    house.said = ["fundos"]
    assert house.run("receive", {"complement": "fundos"}).ok and "Rua Santos, 12 - fundos" in house.run("review", {}).blocks[-1].text
    house.said = doubt
    house.veil.hide_talk(doubt)
    assert house.unclear("receive", {"complement": "[endereço omitido], bloco b"}).blocks[0].asks and not house.run("review", {}).offer


def test_a_etiqueta_do_cadastro_dita_por_ele_escolhe_o_endereco(shop, customer):  # noqa: F811
    from shopman.guestman.models import CustomerAddress

    home = CustomerAddress.objects.create(customer=customer, label="home", formatted_address="Rua Santos, 350 - Centro", route="Rua Santos", street_number="350",
                                          neighborhood="Centro", city="Londrina", state_code="PR", postal_code="86020-040", complement="apto 1",
                                          latitude="-23.31", longitude="-51.16")
    assert (house := shop()).run("set_item", {"item": SKU, "quantity": 4, "day": timezone.localdate().isoformat()}).ok
    house.said = ["pode ser em casa"]
    assert house.run("receive", {"mode": "delivery", "address": "pode ser em casa"}).ok
    assert tools._open_session(house.ctx).data["saved_address_id"] == home.pk


def test_o_resumo_mostra_o_endereco_inteiro_e_outro_endereco_derruba_o_sim(shop, monkeypatch):  # noqa: F811
    monkeypatch.setattr("shopman.shop.services.geocoding.forward_geocode_structured", lambda text: _located(*(
        ("Rua Madre Leônia", "620") if "leônia" in text else ("Rua Santos", "350")), "86020-040"))
    house, _ = _reviewed(shop)
    hour = next(options for name, options in house.scene().choices.items() if name.startswith("times:")).options[-1].ref
    text = "Rua Santos, 350, apto 12, bloco b"  # uma marca só: a IA a repete nos dois campos
    assert house.run("receive", {"mode": "delivery", "street": text, "complement": text, "time": hour}).ok
    seen = house.run("review", {})
    assert seen.ok and "Rua Santos, 350 - apto 12, bloco b" in seen.blocks[-1].text, seen
    assert house.run("receive", {"address": "avenida madre leônia, 620", "complement": "casa 2"}).ok
    stale = house.run("place_order", yes(seen))
    assert not stale.ok and not Order.objects.exists() and "Rua Madre Leônia, 620 - casa 2" in stale.blocks[-1].text, stale


@pytest.mark.parametrize("told", [True, False])
def test_a_equipe_so_vai_conferir_se_o_aviso_dela_existe(shop, monkeypatch, told):  # noqa: F811
    house = shop()
    monkeypatch.setattr(house, "_do_place_order", lambda: 1 / 0, raising=False)
    if not told:
        monkeypatch.setattr("shopman.shop.adapters.alert.create", lambda *args, **kwargs: 1 / 0)
    fell = house.run("place_order", {})
    assert not fell.ok and fell.handoff and "parou no meio" in fell.says
    assert ("a equipe vai conferir" in fell.says) is OperatorAlert.objects.filter(type="concierge_effect_unconfirmed").exists() is told
    assert told or tools.public_site_url() in fell.says  # sem a equipe avisada, ele tem por onde conferir
