"""O total que mudou entre o resumo e o sim: a casa avisa por quê, e o sim seguinte registra uma vez (DEV-2026-2037)."""
from datetime import timedelta

import pytest
from django.utils import timezone
from shopman.offerman.models import ListingItem, Product
from shopman.orderman.models import Order, Session

from shopman.shop.models import Channel, Coupon, DeliveryZone, Promotion
from shopman.storefront.concierge import tools
from shopman.storefront.concierge.turn_cart import _what_moved
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 - fixtures
    conversation,
    ctx,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_turno_ligacao import do, say, talk  # noqa: F401 - fixture
from shopman.storefront.tests.test_turno_roteiro import CI, PICKUP, REGISTER, REVIEW, chat, put  # noqa: F401 - fixture

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("service_hours_clock")]
DELIVERY = [("receive", {"mode": "delivery", "street": "[endereço omitido]", "time": "15:00"}), ("receive", {"complement": "casa"}), ("pay", {"method": "pix"}), ("review", {})]


def _promotion(percent, **how):
    now = timezone.now()
    return Promotion.objects.create(name=f"Dia de {percent}", type="percent", value=percent, valid_from=now - timedelta(days=1), valid_until=now + timedelta(days=30), **how)


def _price(talks):
    Product.objects.filter(sku=CI).update(base_price_q=1700)
    ListingItem.objects.filter(product__sku=CI).update(price_q=1700)


def _promotion_ends(talks):
    Promotion.objects.update(valid_until=timezone.now() - timedelta(hours=1))


def _promotion_starts(talks):
    _promotion(50, ref="p")


def _coupon(talks):
    Coupon.objects.create(code="AMIGO10", promotion=_promotion(10))
    return talks("tenho o cupom AMIGO10", do(("discount", {"code": "AMIGO10"})), say(""))


def _discount(talks):
    channel = Channel.objects.get(ref=talks.conversation.channel_ref)
    channel.config = {**channel.config, "pricing": {"concierge_discount_max_percent": 10}}
    channel.save()
    return talks("consegue um desconto?", do(("discount", {})), say(""), proven=True)


def _discount_leaves(talks):
    return talks("prefiro sem o desconto", do(("discount", {"code": "nenhum"})), say(""))


def _fee(talks):
    DeliveryZone.objects.update(fee_q=900)


def _nothing(talks):
    pass


CASES = {
    "preço": (_nothing, PICKUP, _price, "de R$ 60,00 para R$ 68,00: o preço de Ciabatta mudou."),
    "a promoção terminou": (_promotion_starts, PICKUP, _promotion_ends, "de R$ 30,00 para R$ 60,00: a promoção terminou."),
    "entrou promoção": (_nothing, PICKUP, _promotion_starts, "de R$ 60,00 para R$ 30,00: entrou uma promoção."),
    "cupom": (_nothing, PICKUP, _coupon, "de R$ 60,00 para R$ 54,00: entrou o cupom."),
    "desconto e preço": (_nothing, PICKUP, lambda talks: (_discount(talks), _price(talks))[1], ": o preço de Ciabatta mudou."),
    "saiu o desconto": (_discount, PICKUP, _discount_leaves, "para R$ 60,00: saiu o desconto."),
    "taxa": (_nothing, DELIVERY, _fee, "de R$ 65,00 para R$ 69,00: a taxa de entrega agora é R$ 9,00."),
    "item": (_nothing, PICKUP, lambda talks: talks("põe mais uma", do(put(5)), say("")), ""),
    "sem entrega": (_nothing, DELIVERY, lambda talks: talks("prefiro retirar", do(("receive", {"mode": "pickup", "time": "15:00"})), say("")), "de R$ 65,00 para R$ 60,00: não há mais taxa de entrega."),
}


@pytest.mark.parametrize("by", ["o sim", "outro resumo"])
@pytest.mark.parametrize("case", CASES)
def test_depois_do_aviso_o_sim_registra_uma_vez(chat, case, by):  # noqa: F811
    before, how, change, why = CASES[case]
    where = "entrega na Rua Belo Horizonte 900, casa" if how is DELIVERY else "retirada"
    chat("4 ciabattas", do(put(4)), say(""))
    before(chat)
    [first] = chat(f"amanhã às 15h, {where}, pix", do(*how), REVIEW, REVIEW)
    assert first.endswith("Posso registrar?") and "O total mudou" not in first, first
    told = change(chat)  # o que ele muda na conversa, a casa já mostra; o que muda por fora, só aparece quando ele volta
    said, answer = ("sim", REGISTER) if by == "o sim" else ("como ficou?", ("review", {}))
    told = "\n\n".join(told or chat(said, do(answer), REVIEW, REVIEW))
    assert not Order.objects.exists() and told.endswith("Posso registrar?") and told.count("O total mudou") == bool(why), told
    if why:
        notice, _, summary = told[told.index("O total mudou de "):].partition("Seu pedido:")
        assert notice.strip().endswith(why) and summary and notice.count("mudou") == 1 + ("preço" in why), told
    chat("sim", do(REGISTER))
    assert Order.objects.count() == 1, chat.result
    chat("sim", do(REGISTER), REVIEW, REVIEW)
    assert Order.objects.count() == 1


def test_o_desconto_da_casa_se_diz_uma_vez_e_o_sim_registra(chat):  # noqa: F811
    chat("4 ciabattas pra amanhã às 15h, retirada, pix", do(put(4), *PICKUP), REVIEW)
    told = "\n\n".join(_discount(chat))
    assert told.count("de R$ 60,00 para R$ 55,00") == 1 and "O total mudou" not in told and told.endswith("Posso registrar?"), told
    chat("sim", do(REGISTER))
    assert Order.objects.get().total_q == 5500


def test_o_desconto_dado_antes_e_o_motivo_e_nao_o_preco(chat):  # noqa: F811
    chat("4 ciabattas pra amanhã às 15h, retirada, pix", do(put(4), *PICKUP), REVIEW)
    before = dict(chat.conversation.quote)
    _discount(chat)
    chat.conversation.refresh_from_db()
    assert _what_moved(before, chat.conversation.quote) == "O total mudou de R$ 60,00 para R$ 55,00: entrou o desconto."
    assert _what_moved(chat.conversation.quote, before) == "O total mudou de R$ 55,00 para R$ 60,00: saiu o desconto."


def test_o_retrato_do_preco_mora_no_orcamento(chat):  # noqa: F811
    chat("4 ciabattas pra amanhã às 15h, retirada, pix", do(put(4), *PICKUP))
    quote = chat.conversation.quote
    assert quote["pricing"] == {"coupon": "", "given": False, "list_q": {CI: 1500}, "promotion": {CI: ""}} and tools._quote_token(Session.objects.get()) == quote["token"]
