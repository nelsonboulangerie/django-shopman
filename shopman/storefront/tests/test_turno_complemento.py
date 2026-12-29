"""O complemento guarda só o que sobra do endereço e se reconhece; "corrigi" só com o endereço corrigido; e o resumo recusado duas vezes vai a uma pessoa (DEV-2026-2078)."""
import pytest
from shopman.orderman.models import Session

from shopman.storefront.concierge import turn_address
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 - fixtures
    conversation,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_turno_ligacao import do, say, talk  # noqa: F401 - fixture
from shopman.storefront.tests.test_turno_roteiro import REVIEW, chat, put  # noqa: F401 - fixture

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("service_hours_clock")]
MARK, PERSON = "[endereço omitido]", "Chamei uma pessoa da equipe"
PLACE = {"route": "Rua Adhemar Pereira de Barros", "street_number": "340", "neighborhood": "Bela Suíça", "city": "Londrina", "state_code": "PR", "postal_code": "86050-190"}
#: O que já saiu no resumo de alguma conversa de prova, ou que um cliente escreveria, e o que o entregador deve ler.
UNITS = {
    "ap 902 torre 1. Fora isso tá certo": "ap 902 torre 1", "ap 902 torre 1 - Bela Suíça": "ap 902 torre 1", "ap 902 torre 1, o bairro, aí vocês colocam o Bela Suíça uma vez só": "ap 902 torre 1",
    "trezentos e quarenta": "", "ih, escrevi errado, o número é 1005, bloco B ap 33, e ih, escrevi errado, o número é 1005, bloco B ap 33": "bloco B ap 33", "1 e o complemento é apto 12, bloco b": "apto 12, bloco b",
    "Pernambuco": "", "ja falei, é numero 455. agora falta o apto, é apto 12, bloco b": "apto 12, bloco b", "a partir das 9h. e o numero é 455": "", "1, já falei": "", "o apto, apto 12, bloco b": "apto 12, bloco b",
    "o pedido ta certo. A taxa de 5 reais ja ta valendo": "", "apto 12, bloco b.": "apto 12, bloco b", "casa dos fundos": "casa dos fundos", "sala 12, 3º andar, torre 2": "sala 12, 3º andar, torre 2",
    "perto da igreja, apto 12, bloco b": "perto da igreja, apto 12, bloco b", "apto 12. Bloco b": "apto 12. Bloco b", "casa": "casa", "casa 2, portão azul": "casa 2, portão azul", "na esquina": "na esquina",
    "ap 902 torre 1 Bela Suíça": "ap 902 torre 1", "ap 902 torre 1 fora isso ta certo pode registrar": "ap 902 torre 1", "condomínio Bela Vista, casa 12": "condomínio Bela Vista, casa 12", "Edifício Bom Jesus": "Edifício Bom Jesus",
    "perto da Rua Adhemar": "perto da Rua Adhemar", "torre das flores ap 3": "torre das flores ap 3", "não tem complemento não": "sem complemento", "apto 12-B": "apto 12-B", "bloco 3 apto 41, interfone 41": "bloco 3 apto 41, interfone 41",
    "350": "350", "apto 71 falar com o porteiro": "apto 71", "bairro Bela Suíça": "", "ap 902, torre 1, Bela Suíça, Londrina - PR": "ap 902, torre 1", "quadra 9 lote 41": "quadra 9 lote 41",
    "Residencial Itália, bloco 2 e apto 3": "Residencial Itália, bloco 2 e apto 3"}


@pytest.mark.parametrize("text", UNITS)
def test_o_complemento_e_so_o_que_se_reconhece_e_nao_e_do_endereco(text):
    assert turn_address.complement(text, PLACE) == UNITS[text]


def test_so_a_resposta_a_pergunta_do_complemento_vale_com_um_nome_desconhecido():
    assert [turn_address.complement(said, PLACE, whole=True) for said in ("Itália", "trezentos e quarenta", "Bela Suíça", "já falei")] == ["Itália", "", "", ""]


def _place():
    kept = Session.objects.get(state="open").data.get("delivery_address_structured") or {}
    return kept.get("route"), kept.get("street_number"), kept.get("complement") or None


@pytest.fixture
def at(chat):  # noqa: F811
    """A sacola com entrega na rua dita, e a pergunta do complemento."""
    def start(street="Rua Belo Horizonte 900", asks="Tem complemento?"):
        chat(f"4 ciabattas pra amanhã às 15h, entrega na {street}, pix", do(put(4), ("receive", {"mode": "delivery", "street": MARK, "time": "15:00"}), ("pay", {"method": "pix"}), enough=False), say(asks))
        return chat
    return start


@pytest.mark.parametrize("said, field, unit", [
    ("Tá faltando o complemento no endereço: é ap 902 torre 1. Fora isso tá certo.", "complement", "ap 902 torre 1"),
    ("O certo é: Rua Belo Horizonte, 900, ap 902 torre 1 - Centro. Tira esse trecho.", "street", "ap 902 torre 1"),
    ("Tenta mandar só como: Rua Belo Horizonte, 900, ap 902 torre 1. Sem o bairro, aí vocês colocam o Centro uma vez só.", "street", "ap 902 torre 1"),
    ("Itália", "complement", "Itália"), ("ap 902 torre 1 - Centro", "complement", "ap 902 torre 1")])
def test_a_frase_dele_nao_entra_no_endereco(at, said, field, unit):
    at()(said, do(("receive", {field: MARK}), enough=False), say(""), say(""))
    assert _place() == ("Rua Belo Horizonte", "900", unit)


def test_o_numero_por_extenso_a_casa_pergunta_e_na_segunda_vez_chama_uma_pessoa(at):
    chat = at("Rua Belo Horizonte", "Qual é o número?")  # noqa: F811
    told = "\n".join(chat("trezentos e quarenta", do(("receive", {"number": MARK}), enough=False), say("Anotado o número."), say("")))
    assert "com algarismos" in told and "Anotado o número" not in told and _place() == ("Rua Belo Horizonte", None, None), told
    assert PERSON in "\n".join(chat("trezentos e quarenta!", do(("receive", {"number": MARK}), enough=False), say(""), say("")))


@pytest.mark.parametrize("text", ["Corrigi o endereço.", "Atualizei o endereço com o complemento.", "Corrigi o bairro, ficou só uma vez.", "Corrigi."])
def test_corrigi_so_sai_com_o_endereco_mudado_nesta_fala(at, text):
    chat = at("Rua Belo Horizonte 900, apto 3")  # noqa: F811
    assert text not in "\n".join(chat("o bairro ficou estranho", do(("receive", {"neighborhood": "Centro"}), enough=False), say(text), say("")))
    assert text in "\n".join(chat("é apto 5", do(("receive", {"complement": MARK}), enough=False), say(text), say("")))


def test_o_endereco_do_resumo_recusado_duas_vezes_chama_uma_pessoa(at):
    chat = at()  # noqa: F811
    chat.reader = "recusa"
    unit = ("receive", {"complement": MARK}), ("review", {})
    shown = chat("apto 3", do(*unit), REVIEW)
    assert shown[-1].endswith("Posso registrar?"), shown
    told = "\n".join(chat("o endereço está errado, é apto 5", do(*unit), REVIEW))
    assert PERSON not in told and "apto 5" in told and told.endswith("Posso registrar?"), told
    assert PERSON in "\n".join(chat("o endereço continua errado, é apto 6", do(*unit), REVIEW))
    chat.conversation.refresh_from_db()
    assert "endereço" in chat.conversation.handoff_reason


def test_mudar_de_ideia_sobre_outra_coisa_nao_e_recusar_o_endereco(at):
    chat = at()  # noqa: F811
    chat.reader = "recusa"
    chat("apto 3", do(("receive", {"complement": MARK}), ("review", {})), REVIEW)
    for said, quantity in (("ainda falta 1 ciabatta, são 5", 5), ("errei, são 4 mesmo", 4)):
        assert PERSON not in "\n".join(chat(said, do(put(quantity), ("review", {})), REVIEW))
