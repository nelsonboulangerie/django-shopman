"""Os fatos do pedido que faltavam na tela (DEV-2026-1981): o que já entrou, o que falta, até quando, se está confirmado, e para onde vai."""
import pytest
from shopman.guestman.models import CustomerAddress
from shopman.orderman.models import Order, Session

from shopman.shop.services import payment
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 - fixtures
    conversation,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_turno_ligacao import do, say, talk  # noqa: F401 - fixture
from shopman.storefront.tests.test_turno_roteiro import _order, chat, put  # noqa: F401 - fixture
from shopman.storefront.tests.test_turno_verdade import _denied

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("service_hours_clock")]


def _read(chat, call=-1):  # noqa: F811
    """O que a IA leu naquela chamada."""
    return chat.asked[call]["messages"][0]["content"]


def test_a_tela_diz_ate_quando_vale_o_pix_e_confirmado_so_depois_de_pago(chat, monkeypatch):  # noqa: F811
    order = _order(chat)
    assert order.ref in _denied(chat, "Seu pedido está confirmado!", pedido="confirmado")
    assert "Total R$ 60,00." in _read(chat)  # o pedido por pagar também tem total
    assert "Pagamento: aguardando até hoje às" in _read(chat) and "solta a reserva" in _read(chat)
    Order.objects.filter(pk=order.pk).update(status="confirmed")
    monkeypatch.setattr("shopman.shop.services.payment_status.has_sufficient_captured_payment", lambda made: True)
    assert not _denied(chat, "Seu pedido está confirmado!", pedido="confirmado", pagamento="recebido")


def test_pago_em_parte_a_loja_diz_quanto_entrou_e_quanto_falta(chat, monkeypatch):  # noqa: F811
    order = _order(chat)
    monkeypatch.setattr(payment, "captured_balance_q", lambda made: 2600)
    monkeypatch.setattr(payment, "balance_due_q", lambda made: 3400)
    assert "já pago R$ 26,00, falta R$ 34,00" in _denied(chat, "O pagamento caiu.", pagamento="recebido")
    assert chat("quanto falta?", say(f"Falta {{{order.ref}.due}}.")) == ["Falta R$ 34,00."]


def test_o_endereco_escrito_agora_vence_o_do_cadastro(chat, customer):  # noqa: F811
    saved = CustomerAddress.objects.create(customer=customer, label="home", formatted_address="Rua Belo Horizonte, 900 - Centro", route="Rua Belo Horizonte",
                                           street_number="900", neighborhood="Centro", city="Londrina", state_code="PR", postal_code="86020-060")
    chat("4 ciabattas pra amanhã", do(put(4)))
    chat("entrega na Rua Santos, 350", do(("receive", {"mode": "delivery", "address": f"address:{saved.pk}"})), say("Falta o horário."))
    assert Session.objects.get(state="open").data["delivery_address_structured"]["route"] == "Rua Santos"
    assert "Santos" not in _read(chat) and "Belo Horizonte" not in _read(chat)


def test_a_frase_que_nega_se_confere_com_o_item_negado(chat):  # noqa: F811
    assert "Ciabatta está disponível" in _denied(chat, "Pão tem, mas ciabatta não.", "tem ciabatta?", estoque="não tem")


@pytest.mark.parametrize(("said", "line", "same"), [
    ("Rua Santos 350, Centro, sem complemento", "Rua Santos, 350 - Centro", True), ("rua santos 350 cep 86020-040", "Rua Santos, 350 - Centro", True),
    ("Rua Santos 350 apto 12", "Rua Bahia, 350 - Centro", False), ("Rua Santos 10", "Rua Santos, 350 - Centro", False), ("350", "Rua Santos, 350", True)])
def test_o_trecho_escrito_e_o_endereco_anotado_se_comparam_pela_rua_e_pelo_numero(said, line, same):
    from shopman.storefront.concierge.turn_screen import _is_there, _street

    assert _is_there(said, line) is same and not _street("no trabalho") and not _street("apto 12, bloco b")
