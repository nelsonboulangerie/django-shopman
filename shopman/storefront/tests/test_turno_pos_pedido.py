"""Depois do pedido, pelo WhatsApp, sem identificador de mensagem: acrescentar, tirar, cancelar e o desconto da casa (DEV-2026-2060).

Cada mudança só acontece com o sim à prévia que ele leu, enquanto ela for a mesma, e uma vez só."""
from __future__ import annotations

import pytest
from shopman.offerman.models import Listing, ListingItem, Product
from shopman.orderman.models import Order, Session
from shopman.payman import PaymentService
from shopman.payman.models import PaymentIntent

from shopman.shop.models import Channel
from shopman.shop.services import order_edit, payment
from shopman.shop.services.order_composition import effective_items, effective_total_q
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401
    CHANNEL,
    conversation,
    ctx,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_turno_ligacao import do, say, talk  # noqa: F401
from shopman.storefront.tests.test_turno_oferta import _paid
from shopman.storefront.tests.test_turno_roteiro import CI, _order, _summary, chat  # noqa: F401

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("service_hours_clock")]
YES = do(("confirm_change", {}))


def _change(order, what="add_item", **more):
    return "change_order", {"order": order.ref, "what": what, "item": CI, "quantity": 1, **more}


def _ask(chat, said, *calls):  # noqa: F811
    return "\n".join(chat(said, do(*calls), say(""), say("")))


def _yes(chat, call=YES):  # noqa: F811
    return "\n".join(chat("sim", call, say(""), say("")))


def _items(order):
    order.refresh_from_db()
    return sum(int(item.qty) for item in effective_items(order) if item.sku == CI)


def test_acrescentar_com_o_pix_aberto_troca_o_pix_uma_vez_so(chat):  # noqa: F811
    order = _order(chat)
    old = order.data["payment"]["intent_ref"]
    told = _ask(chat, "põe mais uma ciabatta no pedido", _change(order))
    assert "Entra no pedido: 1 Ciabatta." in told and "Total: R$ 75,00 (era R$ 60,00)." in told and "O código Pix muda para o novo valor." in told, told
    assert _items(order) == 4
    _yes(chat)
    assert _items(order) == 5 and effective_total_q(order) == 7500
    new = PaymentIntent.objects.get(ref=order.data["payment"]["intent_ref"])
    assert new.ref != old and new.amount_q == 7500 and PaymentIntent.objects.get(ref=old).status == "cancelled"
    _yes(chat)  # a mesma mensagem de novo
    assert _items(order) == 5 and order.data["payment"]["intent_ref"] == new.ref


def test_acrescentar_no_pedido_pago_diz_como_a_diferenca_e_cobrada(chat):  # noqa: F811
    order = _order(chat)
    _paid(order)
    told = _ask(chat, "põe mais uma ciabatta no pedido", _change(order))
    assert "A pagar na retirada: R$ 15,00." in told, told
    _yes(chat)
    order.refresh_from_db()
    assert effective_total_q(order) == 7500 and payment.captured_balance_q(order) == 6000 and payment.balance_due_q(order) == 1500


@pytest.mark.parametrize("paid", [False, True], ids=["Pix esperando", "Pix pago"])
def test_o_mesmo_item_duas_vezes_na_fala_sai_e_entra_somado(chat, paid):  # noqa: F811
    order = _order(chat)
    if paid:
        _paid(order)
    told = _ask(chat, "põe uma ciabatta pra mim e uma pra minha mãe", _change(order), _change(order))
    assert "Entra no pedido: 2 Ciabatta." in told and "R$ 90,00" in told and "1 Ciabatta" not in told, told
    _yes(chat)
    assert _items(order) == 6 and effective_total_q(order) == 9000


def test_o_que_entra_e_o_que_sai_na_mesma_fala_saem_na_mesma_previa(chat):  # noqa: F811
    other = Product.objects.create(sku="FOCACCIA", name="Focaccia", base_price_q=2000, is_published=True, is_sellable=True)
    for listing in Listing.objects.all():
        ListingItem.objects.create(listing=listing, product=other, price_q=2000, is_published=True, is_sellable=True)
    from decimal import Decimal

    from shopman.storefront.tests.test_concierge_engine import _seed_stock

    _seed_stock("FOCACCIA", Decimal("3"))
    order = _order(chat)
    told = _ask(chat, "troca as ciabattas por uma focaccia", _change(order, "remove_item", quantity=4), _change(order, item="FOCACCIA"))
    assert "Sai do pedido: 4 Ciabatta." in told and "Entra no pedido: 1 Focaccia." in told and "Total: R$ 20,00" in told, told
    _yes(chat)
    order.refresh_from_db()
    assert [(item.sku, int(item.qty)) for item in effective_items(order)] == [("FOCACCIA", 1)]


def test_a_mudanca_que_nao_cabe_se_diz_e_a_que_cabe_continua_na_previa(chat):  # noqa: F811
    order = _order(chat)
    told = _ask(chat, "põe uma ciabatta e mais cinquenta", _change(order), _change(order, quantity=50))
    assert "51 Ciabatta" in told and "Entra no pedido: 1 Ciabatta." in told and told.endswith("Posso mudar?"), told
    _yes(chat)
    assert _items(order) == 5


def test_o_sim_a_uma_previa_velha_mostra_como_esta_agora(chat):  # noqa: F811
    order = _order(chat)
    _ask(chat, "põe mais uma ciabatta no pedido", _change(order))
    lines = [{"line_id": line["line_id"], "sku": line["sku"], "qty": "3"} for line in order_edit.product_lines(order)]
    order_edit.edit(order, lines=lines, actor="equipe", source=order_edit.CONCIERGE_AMEND_SOURCE, notify_customer=False, reissue_open_pix=True)
    told = _yes(chat)
    assert _items(order) == 3 and "Total: R$ 60,00 (era R$ 45,00)." in told, told
    _yes(chat)
    assert _items(order) == 4


def test_cancelar_diz_o_que_acontece_com_o_dinheiro_e_so_cancela_no_sim(chat):  # noqa: F811
    order = _order(chat)
    told = _ask(chat, "cancela o pedido", ("ask_cancel", {"order": order.ref}))
    assert "R$ 60,00" in told and "Nada foi cobrado até agora." in told, told
    _yes(chat, do(("cancel_order", {"order": order.ref})))
    order.refresh_from_db()
    assert order.status == Order.Status.CANCELLED


def test_cancelar_o_pago_promete_a_devolucao_e_a_faz(chat):  # noqa: F811
    order = _order(chat)
    _paid(order)
    told = _ask(chat, "cancela o pedido", ("ask_cancel", {"order": order.ref}))
    assert "devolvemos os R$ 60,00 do seu Pix para a mesma conta" in told, told
    _yes(chat, do(("cancel_order", {"order": order.ref})))
    order.refresh_from_db()
    assert order.status == Order.Status.CANCELLED and PaymentService.refunded_total(order.data["payment"]["intent_ref"]) == 6000


@pytest.mark.parametrize("late", [False, True], ids=["antes do sim", "durante o sim"])
def test_o_pix_que_cai_depois_da_pergunta_muda_a_pergunta(chat, monkeypatch, late):  # noqa: F811
    from shopman.storefront.concierge import cancellation

    order = _order(chat)
    _ask(chat, "cancela o pedido", ("ask_cancel", {"order": order.ref}))
    if late:
        real = cancellation._execute
        monkeypatch.setattr(cancellation, "_execute", lambda *args: (_paid(order), real(*args))[1] if not PaymentService.captured_total(order.data["payment"]["intent_ref"]) else real(*args))
    else:
        _paid(order)
    told = _yes(chat, do(("cancel_order", {"order": order.ref})))
    order.refresh_from_db()
    assert order.status != Order.Status.CANCELLED and "devolvemos os R$ 60,00" in told, told
    _yes(chat, do(("cancel_order", {"order": order.ref})))
    order.refresh_from_db()
    assert order.status == Order.Status.CANCELLED


def test_no_cartao_a_pergunta_diz_que_o_prazo_e_do_banco(chat, monkeypatch):  # noqa: F811
    from shopman.storefront.concierge import cancellation
    from shopman.storefront.presentation import order_tracking

    order, line = _order(chat), "Cancelamos agora e estornamos os R$ 60,00 no seu cartão."
    monkeypatch.setattr(order_tracking, "_cancel_dialog_money_line", lambda *_: line)
    assert f"{line} O valor volta na fatura no prazo do seu banco." in cancellation.question(order)


def test_com_o_preparo_comecado_nada_se_oferece_nem_se_cancela(chat):  # noqa: F811
    order = _order(chat)
    _paid(order)
    Order.objects.filter(pk=order.pk).update(status=Order.Status.PREPARING)
    told = _ask(chat, "cancela o pedido", ("ask_cancel", {"order": order.ref}))
    order.refresh_from_db()
    assert "Responda sim" not in told and order.status == Order.Status.PREPARING
    assert "O preparo deste pedido já começou" in chat.asked[-1]["messages"][0]["content"]


def test_o_desconto_da_casa_sai_pelo_whatsapp_e_a_mensagem_repetida_nao_da_outro(chat):  # noqa: F811
    channel = Channel.objects.get(ref=CHANNEL)
    channel.config = {**channel.config, "pricing": {"concierge_discount_max_percent": 10}}
    channel.save()
    _summary(chat)
    told = _ask(chat, "tem um desconto?", ("discount", {}))
    assert "de R$ 60,00 para R$ 55,00" in told and "?" not in told.split("R$ 55,00")[0], told
    _ask(chat, "tem um desconto?", ("discount", {}))
    assert Session.objects.filter(state="open").get().pricing["coupon"]["discount_q"] == 500
    chat("sim", do(("place_order", {})))
    assert Order.objects.get().total_q == 5500
