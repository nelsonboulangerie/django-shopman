"""O pedido vencido volta com o dia que ele tinha escolhido, e quem tem sacola no site fica sabendo (DEV-2026-2065)."""
from datetime import timedelta

import pytest
from django.utils import timezone
from shopman.orderman.models import Order, Session
from shopman.payman.models import PaymentIntent

from shopman.shop.services.sessions import abandon_session
from shopman.storefront.services.orders import resolve_timeouts_if_due
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 - fixtures
    SKU,
    conversation,
    ctx,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_turno_garantias import (  # noqa: F401 - fixture
    WEB,
    _bag,
    _items,
    _to_the_site,
    bridge,
)
from shopman.storefront.tests.test_turno_ligacao import do, say, talk  # noqa: F401 - fixture
from shopman.storefront.tests.test_turno_roteiro import CI, _order, chat, put  # noqa: F401 - fixture

MARK = "[endereço omitido]"
pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("service_hours_clock")]


def _expired(chat, **changes):  # noqa: F811
    order, late = _order(chat), timezone.now() - timedelta(minutes=5)
    PaymentIntent.objects.update(expires_at=late)
    data = {**order.data, **changes, "payment": {**order.data["payment"], "expires_at": late.isoformat()}}
    Order.objects.filter(pk=order.pk).update(data=data)
    order.refresh_from_db()
    resolve_timeouts_if_due(order)
    order.refresh_from_db()
    assert order.status == Order.Status.CANCELLED
    return order


def _again(chat, order):  # noqa: F811
    return "\n".join(chat("quero aquele pedido de novo", do(("repeat_order", {"order": order.ref})), say(""), say("")))


def _day():
    return (Session.objects.get(state="open").data or {}).get("delivery_date")


def test_o_pedido_vencido_volta_para_o_dia_que_ele_tinha(chat):  # noqa: F811
    told = _again(chat, order := _expired(chat))
    assert "Na sua sacola, para amanhã" in told and "4 Ciabatta" in told, told
    assert _day() == order.data["delivery_date"]


def test_o_dia_que_nao_serve_mais_vira_pergunta_e_nunca_troca_calado(chat):  # noqa: F811
    told = _again(chat, _expired(chat, delivery_date=(timezone.localdate() - timedelta(days=1)).isoformat()))
    assert "esse dia não dá mais. Para que dia seria?" in told and "4 Ciabatta" in told and "para hoje" not in told, told
    assert not _day()


def test_a_sacola_que_ele_ja_montou_fica_no_dia_dela(chat):  # noqa: F811
    order, today = _expired(chat), timezone.localdate().isoformat()
    chat("1 ciabatta pra hoje", do(("set_item", {"item": CI, "quantity": 1, "day": today})), say(""), say(""))
    before = _day()
    _again(chat, order)
    assert before == _day() == today


def test_quem_pede_mais_um_com_a_sacola_no_site_ouve_uma_vez_que_a_outra_esta_la(bridge):  # noqa: F811
    web = _to_the_site(bridge)
    told = "\n".join(bridge("mais 1 pão", do(("set_item", {"item": SKU, "quantity": 1}))))
    assert _items(_bag(bridge)) == [(SKU, 1)] and "Sua sacola está no site, com" in told and "Posso trazer os itens para cá" in told, told
    assert "no site" not in "\n".join(bridge("mais um", do(("set_item", {"item": SKU, "quantity": 2}))))
    abandon_session(session_key=web.session_key, channel_ref=WEB)
    bridge("tira tudo", do(("set_item", {"item": SKU, "quantity": 0})))
    assert "no site" not in "\n".join(bridge("1 pão", do(("set_item", {"item": SKU, "quantity": 1}))))


def test_a_resposta_de_reserva_termina_com_a_pergunta_do_que_falta(chat):  # noqa: F811
    """A IA fez e não escreveu nada: a casa diz o que fez e pergunta o primeiro que falta, sem beco."""
    empty = say("")
    assert "\n".join(chat("4 ciabattas pra amanhã", do(put(4)), empty, empty)).endswith("Seria para entrega ou retirada?")
    assert "\n".join(chat("entrega", do(("receive", {"mode": "delivery"})), empty, empty)).endswith("?")
    told = "\n".join(chat("Rua Belo Horizonte, às 15h, pix", do(("receive", {"street": MARK, "time": "15:00"}), ("pay", {"method": "pix"})), empty, empty))
    assert "Para a entrega, me diga" in told and "número" in told.splitlines()[-1], told


def test_o_pedaco_do_endereco_que_a_ia_nao_anotou_volta_para_ela_uma_vez(chat):  # noqa: F811
    chat("4 ciabattas pra amanhã às 15h, entrega na Rua Belo Horizonte 900, pix",
         do(put(4), ("receive", {"mode": "delivery", "street": MARK, "time": "15:00"}), ("pay", {"method": "pix"}), enough=False), say("Tem complemento?"))
    chat("apto 12, bloco b", say("Qual é o complemento?"), do(("receive", {"complement": MARK})), say(""))
    assert Session.objects.get(state="open").data["delivery_address_structured"]["complement"] == "apto 12, bloco b"
    before = len(chat.asked)
    chat("obrigada", say("Nós que agradecemos!"))
    assert len(chat.asked) == before + 1
