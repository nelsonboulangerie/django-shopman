"""A reserva responde ao que ele perguntou, e a loja não refaz, não troca e não promete por conta própria (DEV-2026-2074)."""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from shopman.orderman.models import Order
from shopman.stockman.models import Quant

from shopman.shop.models import Conversation
from shopman.storefront.concierge import verification
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 - fixtures
    _seed_stock,
    _tomorrow,
    conversation,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_turno_ligacao import do, say, talk  # noqa: F401 - fixture
from shopman.storefront.tests.test_turno_roteiro import CI, PICKUP, REGISTER, _order, chat, put  # noqa: F401 - fixture

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("service_hours_clock")]


def _one_for_today_and_a_cart(chat):  # noqa: F811
    """O pedido dele é para hoje, e a sacola aberta, para amanhã."""
    order = _order(chat)
    Order.objects.filter(pk=order.pk).update(data={**order.data, "delivery_date": timezone.localdate().isoformat()})
    chat("e 2 ciabattas pra amanhã", do(put(2)), say("Seria para entrega ou retirada?"))
    return order


def test_com_a_sacola_aberta_o_pedido_de_hoje_continua_verdade(chat):  # noqa: F811
    _one_for_today_and_a_cart(chat)
    chat.claims[:] = [{"prazo": "hoje", "pedido": "registrado"}]
    assert "O seu pedido é para hoje." in chat("e o de hoje?", say("O seu pedido é para hoje."))[-1]


def test_a_reserva_traz_o_pedido_de_que_ele_fala_e_a_segunda_igual_chama_uma_pessoa(chat):  # noqa: F811
    order = _one_for_today_and_a_cart(chat)
    lie, soon = say("Chega já já."), {"prazo": "logo"}
    chat.claims[:] = [soon, soon]
    told = "\n".join(chat("e o de hoje?", lie, lie))
    assert f"O pedido {order.ref} está para" in told and "A sacola está para amanhã" in told and "O pedido da sacola ainda não foi registrado." in told
    assert "O seu pedido ainda não foi registrado." not in told
    chat.claims[:] = [soon, soon]
    again = "\n".join(chat("mas e o de hoje?", lie, lie))
    assert "Chamei uma pessoa da equipe" in again and "A sacola está para" not in again


def test_pedido_igual_ao_que_ja_existe_pergunta_se_e_mais_um(chat):  # noqa: F811
    _seed_stock(CI, Decimal("20"))
    Quant.objects.update(target_date=None)
    order = _order(chat)
    told = chat("paguei", do(put(4), *PICKUP))[-1]
    assert f"Você já tem o pedido {order.ref}, com estes mesmos itens" in told and "Posso registrar?" not in told
    chat.reader = "recusa"
    chat("não, é o mesmo", do(REGISTER), say("Certo, fica só um."))
    assert Order.objects.count() == 1
    other = chat("então 3 ciabattas", do(put(3), *PICKUP))[-1]
    assert other.endswith("Posso registrar?")  # não é o mesmo pedido


@pytest.mark.parametrize(("said", "changes"), [("não, quero no cartão mesmo", False), ("pode registrar sim, obrigada", False), ("não quero pix", False), ("tudo bem, manda o pix", True), ("sim, pode trocar", True)])
def test_a_forma_de_pagamento_so_muda_se_ele_pede_ou_aceita(chat, monkeypatch, said, changes):  # noqa: F811
    from shopman.storefront.concierge import tools

    order, called = _order(chat), []
    Order.objects.filter(pk=order.pk).update(data={**order.data, "payment": {**(order.data.get("payment") or {}), "method": "card"}})
    real = tools.execute
    monkeypatch.setattr(tools, "execute", lambda name, args, ctx: called.append(args) or {"ok": False, "message": "Sem cobrança."} if name == "repay_order" else real(name, args, ctx))
    chat("e agora?", say("Gostaria de pagar por Pix?" if said.startswith("sim") else "Está tudo certo."))
    chat(said, do(("pay_order", {"order": order.ref, "method": "pix"}), enough=False), say("Certo."), say("Certo."))
    assert bool(called) is changes


def test_a_hora_prometida_que_passou_se_diz_e_chama_uma_pessoa(chat):  # noqa: F811
    first = "\n".join(chat("vocês fazem bolo de casamento?", do(("ask_team", {"words": "vocês fazem bolo de casamento?"}), enough=False), say("")))
    chat.claims[:] = [{"equipe": "avisada"}]
    assert "te respondo por aqui até" in first and chat("e agora?", say("A equipe já está com a sua pergunta.")) == ["A equipe já está com a sua pergunta."]
    flags = chat.conversation.flags
    late = {**flags[verification.FLAG_KEY], "nudge_due_at": (timezone.now() - timedelta(minutes=1)).isoformat()}
    Conversation.objects.filter(pk=chat.conversation.pk).update(flags={**flags, verification.FLAG_KEY: late})
    told = "\n".join(chat("oi? alguma novidade?", say("Vou ver.")))
    assert "A equipe ainda não me respondeu sobre a sua pergunta. Chamei uma pessoa da equipe" in told and "até" not in told
    chat.conversation.refresh_from_db()
    assert chat.conversation.state == "handoff" and verification.current(chat.conversation) is None


def test_pedido_cancelado_nao_gera_a_pergunta_de_cancelar(talk):  # noqa: F811
    from shopman.storefront.tests.test_turno_ligacao import _ready

    talk("4 pães franceses, retiro amanhã às 15h, pix", _ready(), proven=True)
    talk("sim", do(REGISTER), proven=True)
    ref = Order.objects.get().ref
    ask = ("ask_cancel", {"order": ref})
    assert "Cancelo o pedido" in talk("cancela", do(ask), proven=True)[-1]
    gone = "\n".join(talk("sim", do(ask, ("cancel_order", {"order": ref})), proven=True))
    assert Order.objects.get().status == "cancelled" and "Cancelo o pedido" not in gone
    assert "Cancelo o pedido" not in "\n".join(talk("já cancelou?", do(ask), say("Já, sim."), proven=True))
