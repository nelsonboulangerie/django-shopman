"""Na resposta do endereço some só o endereço: a hora, a opção, a quantidade, o pagamento e a reclamação chegam à IA, e nada disso vira complemento (DEV-2026-2037)."""
import random
import re
from importlib.util import find_spec

import pytest
from shopman.orderman.models import Session

from shopman.storefront.concierge.turn_veil import ADDRESS, KNOWN, SECRET, Veil
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 - fixtures
    conversation,
    ctx,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_turno_ligacao import do, say, talk  # noqa: F401 - fixture
from shopman.storefront.tests.test_turno_roteiro import chat, put  # noqa: F401 - fixture

pytestmark = pytest.mark.usefixtures("service_hours_clock")
#: O pedaço do endereço, e o que dele a IA não pode ler.
PLACES = {"apto 12": "apto|12", "bloco b": "bloco", "o número é 455": "455", "numero 455": "455", "nº 98": "98", "Rua Piauí 900": "piau|900", "av. Brasil, 1200": "brasil|1200", "rua das flores": "flores",
          "86020-060": "86020|060", "casa dos fundos": "fundos", "portão azul": "port|azul", "perto da igreja": "igreja", "3º andar": "andar", "sala 7, torre 2": "sala|7|torre", "é na pernambuco": "pernambuco",
          "Higienópolis": "higien", "Edifício Itália": "it[áa]lia|edif", "jardim botânico": "bot|jardim", "no 455": "455", "quadra 9 lote 41": "quadra|41", "Vila Nova": "vila|nova"}
#: O resto: a IA lê como ele escreveu.
REST = ["a partir das 9h", "às 15h", "às 10:30", "amanhã", "hoje às 11h", "sexta-feira", "já falei", "já falei isso", "que demora", "não entendi", "põe mais 2 croissants", "quero 4 croissants", "tira o croissant",
        "pago no pix", "no cartão", "qual o valor da taxa?", "é para hoje", "obrigada", "pode ser", "dia 30"]
HELD = " (há um trecho que a loja não mostrou)"
GLUE = [", ", ". ", "; ", "\n", "! ", "? ", " e "]


@pytest.fixture
def menu(monkeypatch):
    from shopman.storefront.concierge import effect_site
    monkeypatch.setattr(effect_site, "_product_words", lambda: frozenset({"croissant"}))  # o cardápio, sem o banco


def _read(said, listed=0):
    """O que a IA lê e o que a sacola pode gravar da mesma fala."""
    assert find_spec("shopman.storefront.concierge.turn_address"), "a fala inteira ainda some quando a casa espera o endereço"
    from shopman.storefront.concierge import turn_address
    return Veil().hide_talk([said], awaiting_address=True, listed=listed)[0], turn_address.told(said)


def test_nenhum_pedaco_do_endereco_chega_a_ia_e_nada_do_resto_se_perde(menu):
    draw, mixed = random.Random(2037), 0
    for _ in range(4000):
        places, rest = draw.sample(sorted(PLACES), draw.randint(1, 3)), draw.sample(REST, draw.randint(1, 3))
        rest = [each for each in rest if each != "no cartão" or "pago no pix" not in rest]  # com as duas formas, a redação de hoje não diz qual
        parts = [*places, *rest]
        draw.shuffle(parts)
        said = "".join(part + draw.choice(GLUE) for part in parts).strip(" ,;\n")
        read, written = _read(said)
        if read == SECRET:  # "no cartão 86020-060": parece número de cartão, e a mensagem inteira sai, como sempre
            continue
        seen = re.sub("|".join(map(re.escape, sorted([HELD, ADDRESS, *rest], key=len, reverse=True))), "", read)
        for place in places:
            assert not re.search(rf"(?i)(?<!\w)(?:{PLACES[place]})", seen), (said, read)
        for each in rest:
            assert each.rstrip("?") in read or "a loja leu: forma de pagamento" in read, (said, read, each)
        assert not any(each in written for each in rest), (said, written)
        mixed += 1
    assert mixed > 3900


@pytest.mark.parametrize(("said", "listed", "read", "written"), [
    ("1, a partir das 9h. e o numero é 455", 3, f"1, a partir das 9h. e {ADDRESS}", "o numero é 455"),
    ("1, a partir das 9h. e o numero é 455", 0, f"{ADDRESS}, a partir das 9h. e {ADDRESS}{HELD}", "o numero é 455"),
    ("1, já falei, a partir das 9h", 3, "1, já falei, a partir das 9h", ""), ("1, já falei, a partir das 9h", 0, f"{ADDRESS}, já falei, a partir das 9h{HELD}", ""),
    ("Itália, às 9h", 0, f"{ADDRESS}, às 9h{HELD}", ""), ("Itália", 0, ADDRESS, "Itália"), ("455", 3, ADDRESS, "455"), ("2", 3, "2", "2"),
    ("não é 12, é apto 5", 0, f"não é {ADDRESS}{HELD}", "apto 5"), ("o complemento é apto 12, bloco b", 0, f"o complemento {ADDRESS}", "apto 12, bloco b"), ("fica na esquina", 0, ADDRESS, "na esquina"), ("rua santos 350 sexta às 15h no pix", 0, f"{ADDRESS} sexta às 15h no pix", "rua santos 350"),
    ("manda na pernambuco às 15h", 0, f"manda {ADDRESS} às 15h{HELD}", ""), ("rua sexta 45", 0, ADDRESS, "rua sexta 45")])
def test_o_que_a_ia_le_e_o_que_a_sacola_grava(menu, said, listed, read, written):
    assert _read(said, listed) == (read, written)


def _place():
    return Session.objects.get(state="open").data.get("delivery_address_structured") or {}


@pytest.mark.django_db(transaction=True)
def test_a_hora_na_resposta_do_numero_chega_e_a_sobra_nao_vira_complemento(chat):  # noqa: F811
    chat("4 ciabattas pra amanhã, entrega na Rua Belo Horizonte, pix", do(put(4), ("receive", {"mode": "delivery", "street": ADDRESS}), ("pay", {"method": "pix"}), enough=False), say("Qual o número?"))
    chat("1, a partir das 9h. e o numero é 900", do(("receive", {"number": ADDRESS, "time": "09:00"}), enough=False), say("Tem complemento?"))
    assert "a partir das 9h" in chat.asked[-1]["messages"][0]["content"] and "900" not in chat.asked[-1]["messages"][0]["content"]
    assert _place()["street_number"] == "900" and "complement" not in _place(), _place()
    chat("1, já falei, a partir das 9h", do(("receive", {"complement": ADDRESS}), enough=False), say("Tem complemento?"))
    assert not _place().get("complement"), _place()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("mark", [ADDRESS, KNOWN, "[nome omitido]"])
def test_qualquer_marca_no_endereco_manda_a_loja_ler_a_fala(chat, mark):  # noqa: F811
    chat("4 ciabattas pra amanhã, entrega", do(put(4), ("receive", {"mode": "delivery"}), enough=False), say("Qual é o endereço?"))
    told = "\n".join(chat("entregam na Rua Belo Horizonte 900?", do(("receive", {"mode": "delivery", "address": mark}), enough=False), say(""), say("")))
    assert (_place()["route"], _place()["street_number"]) == ("Rua Belo Horizonte", "900"), told
    chat("e tem croissant?", do(("receive", {"mode": "delivery", "address": mark}), enough=False), say(""), say(""))
    assert (_place()["route"], _place()["street_number"]) == ("Rua Belo Horizonte", "900")
