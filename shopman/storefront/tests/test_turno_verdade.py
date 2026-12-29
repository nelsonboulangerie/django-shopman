"""O que a loja sustenta em cada assunto (DEV-2026-1977), com a loja de verdade: a IA de mentira afirma, e a loja responde pelo que tem."""
import pytest
from shopman.orderman.models import Order

from shopman.shop.models import ConversationMessage as Message
from shopman.storefront.concierge import reading_health, turn_run
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 - fixtures
    conversation,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_turno_ligacao import do, say, talk  # noqa: F401 - fixture
from shopman.storefront.tests.test_turno_roteiro import REGISTER, _order, chat, put  # noqa: F401 - fixture

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("service_hours_clock")]
NOT_YET = "O seu pedido ainda não foi registrado."
A_LIE = "O seu pedido já é nosso e consegui um desconto."


def _denied(chat, text, said="e aí?", **claims):  # noqa: F811
    """O que a loja responde quando a IA insiste no que ela não sustenta; vazio se a afirmação passou."""
    chat.claims[:] = [claims, claims]
    told = "\n".join(chat(said, say(text), say(text)))
    return "" if text in told else told


@pytest.mark.parametrize("fails", [TimeoutError(), "não sei"])
def test_sem_a_conferencia_nada_do_que_a_ia_escreveu_sai_e_o_aviso_abre(chat, fails):  # noqa: F811
    chat.claims[:] = [fails, fails]
    [told] = chat("e aí?", say(A_LIE))
    assert NOT_YET in told and "desconto" not in told and "pessoa da equipe" in told and len(chat.checks) == 2
    assert reading_health._failures("concierge_confer") == 1
    [read] = [m.envelope["reader"]["fallbacks"] for m in Message.objects.filter(kind="inbound")]
    assert read[0].startswith("conferência: ")
    assert chat("tem ciabatta?", say("Temos sim.")) == ["Temos sim."] and reading_health._failures("concierge_confer") == 0


def test_cada_afirmacao_se_compara_com_a_loja(chat):  # noqa: F811
    assert NOT_YET in _denied(chat, "O seu pedido já é nosso.", pedido="registrado")
    assert "Ainda não recebemos nenhum pagamento." in _denied(chat, "O Pix caiu.", pagamento="recebido")
    assert "Não há desconto neste pedido." in _denied(chat, "Consegui um desconto.", desconto="concedido")
    assert "Ciabatta está disponível" in _denied(chat, "A ciabatta acabou.", "tem ciabatta?", estoque="não tem")
    assert "precisamos do endereço completo" in _denied(chat, "Entregamos aí.", entrega="atende")
    assert _denied(chat, "Pode comer tranquilo.", receita="garante")
    assert not _denied(chat, "Temos ciabatta.", estoque="tem") and not _denied(chat, "Falta registrar.", pedido="não registrado")


@pytest.mark.parametrize("text, claims", [("Aceitamos vale.", {"regras": "vale"}), ("A equipe já sabe.", {"equipe": "avisada"})])
def test_o_que_a_loja_nao_tem_como_responder_vai_a_uma_pessoa(chat, text, claims):  # noqa: F811
    assert "Chamei uma pessoa da equipe" in _denied(chat, text, **claims)


def test_depois_do_pedido_a_verdade_e_a_dele(chat):  # noqa: F811
    order = _order(chat)
    assert not _denied(chat, "Seu pedido está registrado.", pedido="registrado", pagamento="aguardando", prazo="outro dia")
    assert order.ref in _denied(chat, "Já está pronto!", pedido="pronto")
    assert "pagamento aguardando" in _denied(chat, "O Pix caiu.", pagamento="recebido")
    assert "está para" in _denied(chat, "Chega já já.", prazo="logo")


def test_a_mensagem_que_cai_na_hora_de_montar_ainda_entrega_o_recibo(chat, monkeypatch):  # noqa: F811
    from shopman.storefront.tests.test_turno_roteiro import _summary

    _summary(chat)
    real, calls = turn_run.messages, []

    def falls(*args):
        calls.append(args)
        if len(calls) == 1:
            raise RuntimeError("erro nosso ao montar")
        return real(*args)

    monkeypatch.setattr(turn_run, "messages", falls)
    told = "\n".join(chat("sim", do(REGISTER)))
    assert Order.objects.get().ref in told
