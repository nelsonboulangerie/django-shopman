"""O resumo e o registro do turno (DEV-2026-2001): o recibo diz quando a cobrança não nasceu, e o pedido não nasce duas vezes."""
import pytest
from shopman.orderman.models import Order, Session
from shopman.stockman.models import Quant

from shopman.backstage.models import OperatorAlert
from shopman.storefront.concierge import service, tools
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


def test_o_resumo_mostra_o_pedido_inteiro_e_prende_o_registro_ao_que_se_viu(shop):  # noqa: F811
    house, seen = _reviewed(shop)
    [review] = seen.blocks
    assert seen.offer == {"do": "place_order"} and review.asks
    for line in ("4 Pão Francês: R$ 3,60", "Total: R$ 3,60", "Retirada: hoje", "Pagamento: Pix", "Posso registrar?"):
        assert line in review.text, review.text


@pytest.mark.django_db(transaction=True)
def test_o_pedido_que_nasceu_quando_ele_escreveu_volta_como_feito_e_nao_nasce_de_novo(shop, conversation, monkeypatch):  # noqa: F811
    house, _ = _reviewed(shop)
    place = tools.place_order
    monkeypatch.setattr(tools, "place_order", lambda *args: (place(*args), type(conversation).objects.filter(pk=conversation.pk).update(turn_fence=99))[0])
    done = house.run("place_order", {})
    assert done.ok and f"Pedido {Order.objects.get().ref} registrado." in done.blocks[0].text
    with pytest.raises(service.TurnRevoked, match="new_input"):
        house.run("place_order", {})
    house.ctx.conversation._turn_fence = 99  # o turno da fala nova vê o pedido, e a sacola que ele levou não existe mais
    later = shop()
    assert Order.objects.get().ref in later.scene().text and not later.run("place_order", {}).handoff and Order.objects.count() == 1


def test_a_ia_rele_o_resumo_sem_o_que_a_observacao_tem_de_pessoal(shop):  # noqa: F811
    house, _ = _reviewed(shop)
    assert house.run("note", {"item": SKU, "text": "sem fatiar, avisar (43) 99912-3456"}).ok
    assert house.run("note", {"text": "deixar com a dona Marta do 302"}).says == "Observação anotada."
    [review] = house.run("review", {}).blocks
    assert "(sem fatiar, avisar (43) 99912-3456)" in review.text and "dona Marta do 302" in review.text  # o cliente confere inteiro
    assert "4 Pão Francês: R$ 3,60 (sem fatiar, avisar [número 1])" in review.read and "Marta do [número 2]" in review.read


def test_a_restricao_dita_antes_entra_em_cada_pedido_e_nenhuma_substitui_a_outra(shop):  # noqa: F811
    house, _ = _reviewed(shop)
    house.veil.ref("restrição", "minha filha tem alergia a leite")
    house.veil.ref("restrição", "eu não como amendoim")
    assert house.run("note", {"text": "sem fatiar"}).ok and house.run("note", {"text": "embrulhar separado"}).ok
    [review] = house.run("review", {}).blocks
    assert 'citada pelo cliente: "minha filha tem alergia a leite; eu não como amendoim". embrulhar separado' in review.text
    assert "leite" not in review.read and "a equipe lê qual é no pedido" in review.read


@pytest.mark.django_db(transaction=True)
def test_o_registro_leva_o_codigo_pix_a_parte_e_o_prazo_da_pagina(shop):  # noqa: F811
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
def test_sem_cobranca_o_recibo_diz_e_a_equipe_recebe_o_aviso(shop, method, monkeypatch):  # noqa: F811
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
def test_a_cobranca_que_espera_a_fornada_nao_e_falha(shop):  # noqa: F811
    house, _ = _reviewed(shop, baked=False)
    [receipt] = house.run("place_order", {}).blocks
    assert "fila de espera da fornada" in receipt.text and "nada foi cobrado" not in receipt.text
    assert not OperatorAlert.objects.filter(type="payment_failed").exists()


@pytest.mark.parametrize("name", ["review", "place_order"])
def test_a_fala_que_chega_no_resumo_ou_no_registro_nada_grava_e_nao_vira_recusa(shop, speaks, name):  # noqa: F811
    house, _ = _reviewed(shop)
    kept = Session.objects.values().get()
    speaks()
    with pytest.raises(service.TurnRevoked, match="new_input"):
        house.run(name, {})
    assert Session.objects.values().get() == kept and not Order.objects.exists()


def test_a_forma_nova_do_canal_aparece_no_resumo_pelo_nome_da_loja(shop, monkeypatch):  # noqa: F811
    monkeypatch.setattr("shopman.shop.policies.order_payment.conversation_payment_methods", lambda channel: ["pix", "link"])
    monkeypatch.setattr("shopman.storefront.concierge.turn_screen.conversation_payment_methods", lambda channel: ["pix", "link"])
    _, seen = _reviewed(shop, "link")
    assert seen.ok and "Pagamento: Link de pagamento" in seen.blocks[0].text
