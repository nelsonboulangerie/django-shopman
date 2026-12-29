"""A casa escreve "se preferir falar com uma pessoa da equipe, é só pedir": pediu, a loja chama, mesmo que a IA não peça (DEV-2026-2071)."""
import pytest
from shopman.orderman.models import Session

from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 - fixtures
    conversation,
    ctx,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_turno_ligacao import do, say, talk  # noqa: F401 - fixture
from shopman.storefront.tests.test_turno_loja import shop  # noqa: F401 - fixture
from shopman.storefront.tests.test_turno_roteiro import chat, put  # noqa: F401 - fixture

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("service_hours_clock")]


@pytest.mark.parametrize("said", [
    "quero falar com alguém da equipe", "Quero falar com um atendente", "Quero falar com uma pessoa, mas antes: vocês abrem amanhã?", "chama o gerente",
    "pode passar para a equipe?", "não quero falar com robô, quero falar com um humano", "prefiro atendimento humano"])
def test_quem_pede_uma_pessoa_e_lido_pela_regra_da_casa(shop, said):  # noqa: F811
    assert "call_person" in {call["do"] for call in shop(said).always()}


@pytest.mark.parametrize("said", [
    "alguém da minha casa busca", "a equipe recomenda qual pão?", "vou querer um pain perdu, vcs entregam?", "quero 10 pães para a equipe",
    "quero um lanche pra minha equipe", "quero o que a equipe recomenda", "vou falar com alguém aqui em casa e já respondo", "não precisa chamar a equipe",
    "meu pedido veio queimado"])
def test_quem_fala_de_outra_pessoa_segue_com_a_concierge(shop, said):  # noqa: F811
    assert "call_person" not in {call["do"] for call in shop(said).always()}


def test_a_loja_chama_a_pessoa_e_a_ia_segue_com_o_resto(chat):  # noqa: F811
    told = "\n".join(chat("põe 2 ciabattas pra amanhã. e quero falar com uma pessoa", do(put(2)), say("Anotado."), say("Anotado.")))
    chat.conversation.refresh_from_db()
    assert "pedido do cliente" in chat.conversation.handoff_reason, told
    assert told.count("Chamei uma pessoa da equipe") == 1 and Session.objects.get(state="open").items[0]["qty"] == 2, told


def test_a_ia_que_tambem_chama_nao_chama_duas_vezes(chat):  # noqa: F811
    told = "\n".join(chat("quero falar com uma pessoa", do(("call_person", {"reason": "ele pediu"})), say("")))
    assert told.count("Chamei uma pessoa da equipe") == 1, told
