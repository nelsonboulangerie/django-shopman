"""Quem nega a alergia segue com o pedido: nem aviso de novo, nem equipe (DEV-2026-2077)."""
import pytest
from shopman.orderman.models import Session

from shopman.shop.models import Shop
from shopman.storefront.presentation.allergen_language import undenied
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 - fixtures
    conversation,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_turno_ligacao import do, say, talk  # noqa: F401 - fixture
from shopman.storefront.tests.test_turno_roteiro import PICKUP, chat, put  # noqa: F401 - fixture

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("service_hours_clock")]
PERSON, NOTICE = "Chamei uma pessoa da equipe", "Nossa cozinha usa trigo"
#: O que nega, e o que sobra da fala. As marcadas com "grave" só valem depois do aviso.
CLEAR = ("não tenho alergia", "Não tenho alergia, pode fechar", "ninguém tem alergia aqui", "não tem ninguém com alergia aqui em casa", "não é alergia não", "alergia nenhuma",
         "sem alergia, pode seguir", "não é por causa de alergia, é gosto", "não tenho alergia a leite", "não sou alérgica a nada", "não temos nenhuma restrição alimentar",
         "não tenho alergia mas quero 2 ciabattas", "alergia não", "nao eh alergia", "não se trata de alergia", "não tenho nenhum tipo de alergia, obrigada", "não tem problema de alergia")
AFTER = ("Não é caso de alergia grave, pode seguir.", "não é grave", "nada grave, pode seguir", "Não, não é grave. Pode registrar", "não é nada grave", "não precisa", "não, obrigada")
#: Não é negativa: a fala fica inteira, ou o que sobra dela ainda fala da alergia.
DOUBT = ("não é só alergia, é grave", "não sei se é alergia", "não é alergia leve", "não posso por causa da alergia", "não posso porque tenho alergia", "não posso, sou alérgica",
         "não tenho alergia, minha filha tem", "eu não tenho alergia, mas meu filho tem", "não tenho alergia minha filha tem", "não é intolerância, é alergia", "não é intolerância é alergia",
         "não tenho alergia a leite, é a ovo", "não é alergia grave", "tenho alergia a leite, não é grave", "não tenho certeza se é alergia", "não tenho alergia, só intolerância a lactose",
         "não tenho alergia mas não posso comer leite")


@pytest.fixture
def warned(chat):  # noqa: F811
    store = Shop.load()
    store.food_safety_notice = f"{NOTICE}, leite e ovos."
    store.save(update_fields=["food_safety_notice"])
    chat("2 ciabattas pra amanhã às 15h, retirada, pix", do(put(2), *PICKUP), say(""))
    return chat


def _called(chat):  # noqa: F811
    chat.conversation.refresh_from_db()
    return bool(chat.conversation.handoff_reason)


@pytest.mark.parametrize("said", [*CLEAR, *AFTER])
def test_a_negativa_clara_segue_com_o_pedido_mesmo_que_a_ia_peca_o_aviso_e_a_equipe(warned, said):
    assert NOTICE in "\n".join(warned("minha filha tem alergia a leite", do(("allergy", {})), say("")))
    told = "\n".join(warned(said, do(("allergy", {}), ("call_person", {"reason": "alergia grave"})), do(("review", {})), say("")))
    assert not _called(warned) and PERSON not in told and NOTICE not in told, told


@pytest.mark.parametrize("said", CLEAR)
def test_a_negativa_de_quem_nunca_contou_alergia_nada_anota(warned, said):
    told = "\n".join(warned(said, do(("allergy", {})), do(("review", {})), say("")))
    assert not _called(warned) and PERSON not in told and NOTICE not in told, told
    assert "lergia" not in str((Session.objects.get(state="open").data or {}).get("order_notes") or "")


def test_a_cozinha_le_o_que_ele_contou_e_a_negativa(warned):
    warned("minha filha tem alergia a leite", do(("allergy", {})), say(""))
    warned("não é grave", do(("allergy", {})), do(("review", {})), say(""))
    notes = Session.objects.get(state="open").data["order_notes"]
    assert "alergia a leite" in notes and "depois escreveu: não é grave" in notes


@pytest.mark.parametrize("said", DOUBT)
def test_a_duvida_continua_sendo_alergia(warned, said):
    assert NOTICE in "\n".join(warned(said, say(""), say(""))) or _called(warned)


@pytest.mark.parametrize("said", ["não é grave não, é gravíssima", "não é alergia comum, é grave", "não, é grave", "não é alergia, mas ela já foi parar no hospital"])
def test_a_negativa_com_a_gravidade_na_mesma_fala_nao_segue_sem_a_equipe(warned, said):
    warned("minha filha tem alergia a leite", do(("allergy", {})), say(""))
    warned(said, do(("call_person", {"reason": "alergia grave"})), say(""))
    assert _called(warned)


@pytest.mark.parametrize("said, left", [("Não tenho alergia, pode fechar", " pode fechar"), ("não é grave", "não é grave"), ("quero 2 pães", "quero 2 pães"), ("não tem risco de alergia?", "não tem risco de alergia?")])
def test_so_sai_da_fala_a_oracao_que_nega(said, left):
    assert undenied(said) == left
