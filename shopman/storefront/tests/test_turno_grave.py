"""A casa escreveu "se for caso de alergia grave, responda sim que eu chamo alguém": quem cumpre é ela, sem esperar a IA pedir (DEV-2026-2070)."""
import pytest
from shopman.orderman.models import Order, Session

from shopman.shop.models import Shop
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 - fixtures
    conversation,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_turno_ligacao import do, say, talk  # noqa: F401 - fixture
from shopman.storefront.tests.test_turno_roteiro import CI, PICKUP, chat, put  # noqa: F401 - fixture

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("service_hours_clock")]
OFFER, CALLED = "responda \"sim\" que eu chamo", "alergia grave, confirmada pelo cliente"


@pytest.fixture
def warned(chat):  # noqa: F811
    """A conversa em que a casa acabou de dar o aviso e fazer a oferta, com uma sacola aberta."""
    store = Shop.load()
    store.food_safety_notice = "Nossa cozinha usa trigo, leite e ovos."
    store.save(update_fields=["food_safety_notice"])
    chat("2 ciabattas pra amanhã", do(put(2)), say("Anotado."))
    assert OFFER in "\n".join(chat("minha filha tem alergia a leite", say("Certo.")))
    return chat


def _called(chat):  # noqa: F811
    chat.conversation.refresh_from_db()
    return CALLED in str(chat.conversation.handoff_reason)


@pytest.mark.parametrize("said, reader", [
    *((said, "recusa") for said in ("sim", "Sim!", "pode", "ok", "quero", "sim, é grave", "sim, é alergia grave", "é grave", "não sei se é grave",
                                    "ela já foi parar no hospital", "não é grave não, é gravíssima", "não é alergia, mas ela já foi parar no hospital", "sim. e põe 1 ciabatta")),
    *((said, "aceita") for said in ("👍", "pode chamar", "por favor")), ("minha alergia é forte", "duvida"), ("minha alergia é forte", "")])
def test_quem_aceita_a_oferta_tem_a_equipe_chamada_mesmo_que_a_ia_nao_peca_nada(warned, said, reader):
    """O sim claro não depende de leitura nenhuma da IA; o resto é a mesma leitura do registro, e a dúvida só chama se a fala trata da alergia."""
    warned.reader = reader
    told = "\n".join(warned(said, say("Certo."), say("Certo.")))
    assert _called(warned), (warned.conversation.handoff_reason, told)
    assert OFFER not in told, told


@pytest.mark.parametrize("said, reader", [("não", "aceita"), ("não é grave", "aceita"), ("Não é caso de alergia grave, pode seguir.", "aceita"), ("não tenho alergia", "aceita"), ("não precisa", "aceita"), ("nada grave", "aceita"), ("não, não é grave", "aceita"),
                                          ("não precisa chamar", "recusa"), ("e a ciabatta, tem leite?", "recusa"),
                                          ("obrigada", "duvida"), ("obrigada", ""), ("entrega", "duvida"), ("entrega", "")])
def test_quem_recusa_ou_fala_de_outra_coisa_segue_com_a_concierge(warned, said, reader):
    warned.reader = reader
    warned(said, say("Certo."), say("Certo."))
    assert not _called(warned), warned.conversation.handoff_reason


def test_a_ia_continua_atendendo_o_resto_da_fala(warned):
    warned("sim. e põe mais 1 ciabatta", do(put(3)), say("Anotado."))
    assert _called(warned) and Session.objects.get(state="open").items[0]["qty"] == 3


def test_a_ia_que_tambem_chama_nao_chama_duas_vezes(warned):
    told = "\n".join(warned("sim, é grave", do(("call_person", {"reason": "alergia grave"})), say("Certo.")))
    assert _called(warned) and told.count("equipe") <= 2, told


@pytest.mark.parametrize("said, called, orders", [("sim", True, 0), ("sim, pode registrar", False, 1), ("sim, é grave", True, 0)])
def test_o_sim_ao_resumo_com_a_oferta_na_mesma_mensagem(chat, said, called, orders):  # noqa: F811
    """O "sim" sozinho a duas perguntas é dúvida para o registro, como sempre foi, e basta para a saúde: quem fecha o pedido com ele é a pessoa."""
    store = Shop.load()
    store.food_safety_notice = "Nossa cozinha usa trigo, leite e ovos."
    store.save(update_fields=["food_safety_notice"])
    shown = chat("4 ciabattas pra amanhã às 15h, retirada, pix. tenho alergia a leite", do(put(4), ("allergy", {}), *PICKUP), say(""), say(""))
    assert OFFER in "\n".join(shown) and "Posso registrar?" in "\n".join(shown), shown
    chat.reader = "aceita" if orders else "recusa"
    chat(said, do(("place_order", {})), say("Certo."), say("Certo."))
    assert (_called(chat), Order.objects.count()) == (called, orders)


def test_a_oferta_antiga_nao_vale_para_um_sim_de_depois(warned):
    warned.reader = "recusa"
    warned("obrigada", say("Nós que agradecemos!"))
    warned("sim", say("Certo."))
    assert not _called(warned)
