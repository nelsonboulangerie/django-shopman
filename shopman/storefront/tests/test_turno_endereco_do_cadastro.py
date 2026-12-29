"""O endereço do cadastro só vai na entrega se ele o apontou, e nada do que escreveu diz outro lugar (DEV-2026-2027).

Veio de uma prova paga: "é na pernambuco", a IA escolheu o endereço do cadastro (Rua Santos, 350), "número 455" o editou, e o pedido
foi registrado para a Rua Santos, 455. Quem confere é a loja, seja qual for a IA: ela não lê endereço, então a escolha dela não prova nada.
"""
import pytest
from shopman.guestman.models import CustomerAddress
from shopman.orderman.models import Session

from shopman.shop.models import ConversationMessage as Message
from shopman.shop.models import OutboundAttempt
from shopman.shop.services import geocoding
from shopman.shop.services.cep_lookup import CepAddress
from shopman.storefront.concierge.address import _fold
from shopman.storefront.tests.test_concierge_authority import _located
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 - fixtures
    conversation,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_turno_ligacao import do, say, talk  # noqa: F401 - fixture
from shopman.storefront.tests.test_turno_roteiro import chat, put  # noqa: F401 - fixture

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("service_hours_clock")]
OURS, WHOLE = "A entrega seria em Rua Santos, 350, apto 31?", "qual é o da entrega?"
SAVED, NOWHERE = ("Rua Santos", "350", "apto 31"), (None, None, None)


@pytest.fixture
def home(chat, customer, monkeypatch):  # noqa: F811
    """O cliente com a Casa no cadastro, quatro ciabattas na sacola, e um mapa que acha a rua mesmo escrita pela metade."""
    streets = {"pernambuco": ("Rua Pernambuco", "86020-120"), "santos": ("Rua Santos", "86020-040")}

    def found(text):
        text = _fold(text)
        street = next((street for name, street in streets.items() if name in text), None)
        return _located(street[0], next((n for n in ("350", "455") if n in text), ""), street[1]) if street else None

    monkeypatch.setattr(geocoding, "forward_geocode_structured", found)
    monkeypatch.setattr("shopman.shop.services.cep_lookup.lookup_cep", lambda code: CepAddress("Rua Pernambuco", "Centro", "Londrina", "PR", code, "Rua Pernambuco, Centro, Londrina/PR"))
    saved = CustomerAddress.objects.create(customer=customer, label="home", formatted_address="Rua Santos, 350 - Centro, Londrina - PR, 86020-040", route="Rua Santos", street_number="350",
                                           complement="apto 31", neighborhood="Centro", city="Londrina", state_code="PR", postal_code="86020-040", latitude="-23.31", longitude="-51.16")
    chat("4 ciabattas pra amanhã, pra entrega", do(put(4), ("receive", {"mode": "delivery"}), enough=False), say("Qual é o endereço?"))
    chat.pick = lambda said, **call: "\n".join(chat(said, do(("receive", {"mode": "delivery", **call}), enough=False), say(""), say("")))
    chat.saved = f"address:{saved.pk}"
    return chat


def _place():
    data = Session.objects.get(state="open").data
    place = data.get("delivery_address_structured") or {}
    return tuple(place.get(part) for part in ("route", "street_number", "complement")), data.get("saved_address_id")


@pytest.mark.parametrize(("said", "new", "by_saved", "by_new"), [
    # o que ele escreveu; o que a IA manda se não escolhe o do cadastro; (endereço na sacola, o que a casa diz) em cada caso
    ("rua santos 350", {"address": "[endereço omitido]"}, (("Rua Santos", "350", None), ""), (("Rua Santos", "350", None), "")),
    ("é na pernambuco", {"address": "é na pernambuco"}, (("Rua Pernambuco", None, None), ""), (("Rua Pernambuco", None, None), "")),
    ("rua pernambuco 455", {"address": "[endereço omitido]"}, (("Rua Pernambuco", "455", None), ""), (("Rua Pernambuco", "455", None), "")),
    ("número 455", {"number": "455"}, (NOWHERE, "A entrega seria em Rua Santos, 455?"), (NOWHERE, WHOLE)),
    ("86020-120", {"postal_code": "86020-120"}, (("Rua Pernambuco", None, None), ""), (("Rua Pernambuco", None, None), "")),
    ("o de sempre", {"address": "o de sempre"}, (NOWHERE, OURS), (NOWHERE, WHOLE)),
    ("pra amanhã mesmo", {}, (NOWHERE, OURS), (NOWHERE, "")),
    ("em casa", {"address": "em casa"}, (SAVED, ""), (SAVED, "")),
], ids=["rua igual", "rua diferente", "rua e número diferentes", "só número", "CEP", "o de sempre", "nada", "a etiqueta"])
@pytest.mark.parametrize("picks", ["o do cadastro", "um novo"])
def test_a_escolha_da_ia_nao_decide_o_endereco(home, said, new, by_saved, by_new, picks):
    told = home.pick(said, **({"address": home.saved} if picks == "o do cadastro" else new))
    place, asks = by_saved if picks == "o do cadastro" else by_new
    assert _place()[0] == place and asks in told, (told, _place())
    assert ("Rua Santos, 350" in told) is (asks == OURS or place[0] == "Rua Santos"), told


MARKED = "[endereço omitido]"
SECOND = [{}, {"number": "455"}, {"number": MARKED}, {"number": "12"}, {"street": MARKED}]
THIRD = [{}, {"complement": MARKED}, {"complement": "apto 12, bloco b"}, {"number": MARKED, "complement": MARKED}, {"number": "12", "complement": "bloco b"}, {"number": "12"}, {"street": MARKED, "number": "12"}]


@pytest.mark.parametrize("picks", range(8), ids=lambda bits: f"{bits:03b}")
def test_a_conversa_da_prova_paga_nao_termina_na_rua_errada(home, picks):
    """A IA escolhe o do cadastro em qualquer das três falas, manda a marca como valor, ou o apartamento no lugar do número: vale a fala, lida pela loja."""
    before, bag = Message.objects.latest("pk").pk, Session.objects.get(state="open")
    for n in range(3):  # o que a IA pode mandar em cada fala, distribuído entre as oito escolhas
        second, third = SECOND[(picks + n) % len(SECOND)], THIRD[(3 * picks + n) % len(THIRD)]
        OutboundAttempt.objects.filter(message__pk__gt=before).delete()
        Message.objects.filter(pk__gt=before).delete()  # a mesma conversa, de novo, com outra escolha da IA
        Session.objects.filter(pk=bag.pk).update(data=bag.data)
        for at, (said, call) in enumerate((("é na pernambuco", {}), ("numero 455", second), ("apto 12, bloco b", third))):
            chosen = {"address": home.saved} if picks >> at & 1 else {} if call else {"address": MARKED}
            told = home.pick(said, **chosen, **call)
            assert "Santos" not in told and _place()[0][0] == "Rua Pernambuco", (said, chosen, call, told)
        assert _place() == (("Rua Pernambuco", "455", "apto 12, bloco b"), None), (second, third)


@pytest.mark.parametrize("field", ["address", "street", "number", "complement"])
def test_a_marca_numa_fala_sem_endereco_nao_muda_o_que_ja_estava(home, field):
    """Dois endereços na conversa, e a IA manda a marca numa fala que não traz nenhum: a loja segue com o último, sem perguntar."""
    home.pick("rua santos 350", address="[endereço omitido]")
    home.pick("não, é na rua pernambuco 455, apto 12", address="[endereço omitido]")
    before = _place()
    for said in ("tem croissant?", "quero mais 2 ciabattas", "obrigado"):
        told = home.pick(said, **{field: "[endereço omitido]"})
        assert _place() == before == (("Rua Pernambuco", "455", "apto 12"), None) and "endereço" not in told, (said, told)


def test_o_do_cadastro_so_troca_o_que_ele_vinha_dizendo_com_a_escolha_dele(home):
    home.pick("rua pernambuco 455", address="[endereço omitido]")
    assert OURS in home.pick("o de sempre", address=home.saved) and _place()[0] == ("Rua Pernambuco", "455", None)
    home.pick("não, deixa esse", address=home.saved)
    assert _place()[0] == ("Rua Pernambuco", "455", None)
    home.pick("em casa", address=home.saved)
    assert _place()[0] == SAVED


@pytest.mark.parametrize(("said", "call", "asks", "place"), [
    ("número 455", {"number": "455"}, "A entrega seria em Rua Santos, 455?", ("Rua Santos", "455", None)),
    ("apto 12, bloco b", {"complement": "apto 12, bloco b"}, "A entrega seria em Rua Santos, 350, apto 12, bloco b?", ("Rua Santos", "350", "apto 12, bloco b"))])
@pytest.mark.parametrize("again", [False, True], ids=["o sim", "ele repete"])
def test_numero_ou_complemento_novo_so_muda_o_do_cadastro_com_o_sim(home, said, call, asks, place, again):
    home.pick("em casa", address=home.saved)
    assert asks in home.pick(said, **call) and _place()[0] == SAVED
    home.pick(said, **call) if again else home.pick("sim", address=home.saved, **call)
    assert _place()[0][:2] == place[:2] and (_place()[0][2] or None) == place[2] and not _place()[1], _place()


def test_a_casa_pergunta_uma_vez_e_o_sim_basta(home):
    assert OURS in home.pick("o de sempre", address=home.saved)
    assert "Santos" not in home.asked[-1]["messages"][0]["content"]
    assert OURS not in home.pick("isso", address=home.saved) and _place()[0] == SAVED and _place()[1]
    home.pick("e a taxa, já tá nesse valor?", address=home.saved)
    assert _place()[0] == SAVED


def test_texto_que_a_ia_inventou_nao_vira_complemento(home):
    home.pick("em casa", address=home.saved)
    home.pick("sim", address="endereço proposto")
    assert _place()[0] == SAVED


def test_o_nao_a_pergunta_da_casa_nao_entra_como_sim(home):
    assert OURS in home.pick("o de sempre", address=home.saved)
    assert WHOLE in home.pick("não", address=home.saved) and _place()[0] == NOWHERE


def test_ele_leu_o_do_cadastro_e_disse_outro_lugar(home):
    home.pick("o de sempre", address=home.saved)
    assert WHOLE in home.pick("não, na chácara do meu tio", address=home.saved) and _place()[0] == NOWHERE


@pytest.mark.parametrize("said", ["não, é outro endereço. é na pernambuco", "não é o do cadastro não, é na pernambuco", "é outro lugar, na pernambuco", "não, na pernambuco", "não, é em outro. é na pernambuco, 455"])
@pytest.mark.parametrize("before", ["a casa mostrou o do cadastro", "o do cadastro na sacola", "outra rua na sacola", "nada"])
@pytest.mark.parametrize("call", [{"address": MARKED}, {"street": MARKED}, {"street": MARKED, "address": "outro"}], ids=["address", "street", "os dois"])
def test_a_fala_que_nega_o_cadastro_e_traz_a_rua_vale_a_rua(home, said, before, call):
    """Um "não" que nega o do cadastro não é um segundo endereço: a rua dita vale, sem número nem complemento do de antes."""
    if before == "a casa mostrou o do cadastro":
        assert OURS in home.pick("o de sempre", address=home.saved)
    elif before != "nada":
        home.pick("em casa" if before == "o do cadastro na sacola" else "rua santos 350, apto 3", address=home.saved if before == "o do cadastro na sacola" else MARKED)
        assert _place()[0][0] == "Rua Santos"
    told = home.pick(said, **call)
    assert _place() == (("Rua Pernambuco", "455" if "455" in said else None, None), None) and "do cadastro" not in told, (told, _place())


def test_anotei_o_endereco_so_sai_com_o_endereco_na_sacola(home):
    """A sacola em modo entrega não é endereço anotado; e quem pede o que falta não diz que anotou."""
    def says(text, said="pra amanhã mesmo", **call):
        return "\n".join(home(said, do(("receive", {"mode": "delivery", **call}), enough=False), say(text), say("Falta o endereço.")))
    assert "Anotei o endereço" not in says("Anotei o endereço da entrega.")
    assert "falta o endereço" in says("Entrega anotada, falta o endereço.")
    assert "Anotei o endereço" in says("Anotei o endereço da entrega.", "rua pernambuco 455", street=MARKED)
    assert "Anotei o complemento" not in says("Anotei o complemento.")
    assert "Anotei o complemento" in says("Anotei o complemento.", "apto 12", complement=MARKED) and _place()[0] == ("Rua Pernambuco", "455", "apto 12")
