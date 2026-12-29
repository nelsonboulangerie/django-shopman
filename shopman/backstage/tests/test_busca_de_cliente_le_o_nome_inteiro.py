"""DEV-2026-2035: buscar "Maria Santos" acha a Maria Santos, no PDV e na tela Clientes, pela mesma função.
Os testes com nome em português são os casos das leituras do PR #6430; o da "Ana" fixa a ordem."""

from __future__ import annotations

import pytest
from django.contrib.auth.models import User
from django.test import override_settings
from shopman.guestman.models import Customer

from shopman.backstage.projections.customers import build_customer_candidates, build_customer_list
from shopman.backstage.projections.pos import build_pos_customer_search

pytestmark = pytest.mark.django_db


def _customer(ref: str, first: str, last: str = "", **fields) -> None:
    Customer.objects.create(ref=ref, first_name=first, last_name=last, **fields)


def _pos(query: str, limit: int = 8) -> list[str]:
    return [row.ref for row in build_pos_customer_search(query, limit=limit)]


#: Nome, sobrenome, telefone, CPF e e-mail de cada um; as respostas abaixo foram escritas à mão.
PEOPLE = {
    "ANA": ("Ana", "Lima", "+5543999120001", "", ""),
    "MARI": ("Mariana", "Silva", "+5543999120002", "", "mari@x.com"),
    "JOAO": ("João", "da Silva", "+5543999120003", "87650000001", ""),
    "JOAOP": ("João Pedro", "Silva Sá", "", "", "jp@x.com"),
    "CONC": ("Conceição", "Araújo", "+5543999128765", "", ""),
    "BIA": ("Bia", "", "", "", "joana@x.com"),
    "TAB": ("José\xa0Antônio", "\tLima", "", "", ""),
}
ANSWERS = [
    ("joao silva", ["JOAO", "JOAOP"]),  # palavra pulada no meio, sem acento
    ("Silva João", ["JOAO", "JOAOP"]),  # ordem trocada
    ("JOÃO\t SILVA", ["JOAO", "JOAOP"]),
    ("jo si", ["JOAO", "JOAOP"]),  # começo das palavras
    ("Joao Pedro Sa", ["JOAOP"]),
    ("João Lima", []),
    ("silva", ["JOAO", "MARI", "JOAOP"]),  # nome mais curto primeiro
    ("ana", ["ANA", "MARI", "BIA"]),  # palavra inteira, trecho do nome, e-mail
    ("ANA LIMA", ["ANA"]),
    ("lima", ["ANA", "TAB"]),
    ("jose lima", ["TAB"]),
    ("antonio jose", ["TAB"]),
    ("conceicao", ["CONC"]),
    ("Araújo Conc", ["CONC"]),
    ("ceic", ["CONC"]),  # trecho, com uma palavra só
    ("ceic ara", []),  # com duas, só o começo
    ("8765", ["JOAO", "CONC"]),  # no CPF e no telefone: o nome mais curto primeiro
    ("(43) 99912-0002", ["MARI"]),
    ("876.500.000-01", ["JOAO"]),
    ("99912-000", ["ANA", "JOAO", "MARI"]),
    ("@x.com", ["BIA", "MARI", "JOAOP"]),
    ("joa", ["JOAO", "JOAOP", "BIA"]),
    ("\u0301\u0301", []),  # só acento solto: não é palavra nenhuma
]


@pytest.mark.parametrize(("query", "expected"), ANSWERS)
def test_answers_written_by_hand_on_both_screens(query, expected):
    for ref, (first, last, phone, document, email) in PEOPLE.items():
        _customer(ref, first, last, phone=phone, document=document, email=email)
    _customer("SUMIU", "João", "Silva", is_active=False)
    assert _pos(query) == expected
    assert [row.ref for row in build_customer_list(query, sort="match").items] == expected
    listing = build_customer_list(query, sort="name")
    assert (listing.total, {row.ref for row in listing.items}) == (len(expected), set(expected))


def test_the_customer_screen_pages_and_filters_the_search():
    """A página 2 continua a ordem da busca, e o recorte "sem telefone" vale antes dela."""
    for index in range(60):
        _customer(f"CLI-{index:02d}", "Rita", "Souza", phone="" if index % 2 else f"+55439{index:08d}")
    pages = [build_customer_list("rita", sort="match", page=page) for page in (1, 2, 3)]
    assert [row.ref for page in pages for row in page.items] == [f"CLI-{index:02d}" for index in range(60)]
    assert build_customer_list("rita", filter_ref="no_phone").total == 30


@pytest.mark.parametrize("variation", [
    "Maria\tSouza", "Maria  Souza", " Maria Souza ", "Maria\xa0Souza", "MARIA souza", "Mária Soúza", "Maria\r\nSouza", "Mari Souza",
])
def test_same_name_for_the_search_is_a_duplicate_everywhere(variation):
    """Quem a busca trata como o mesmo nome, o filtro, o aviso da linha e os candidatos a unir também tratam."""
    _customer("CLI-A", "Maria", "Souza")
    _customer("CLI-B", variation)
    _customer("CLI-C", "Maria", "Souza Lima")
    pair = ["CLI-A", "CLI-B"] if variation != "Mari Souza" else []
    for query in ("", "maria souza"):
        listing = build_customer_list(query, filter_ref="possible_duplicates")
        assert (listing.total, [row.ref for row in listing.items]) == (len(pair), pair), query
    assert sorted(row.ref for row in build_customer_list().items if row.duplicate_hint) == pair
    assert [row.ref for row in build_customer_candidates(Customer.objects.get(ref="CLI-A"))] == pair[1:]


def test_palavra_interna():
    _customer("CLI-X", "Mariana", "Silva")
    assert _pos("Ana Silva") == []


def test_espacos():
    for index in range(8):
        _customer(f"CLI-A{index}", "Maria Clara", "Silva")
    _customer("CLI-Z", "Maria  Silva")
    assert _pos("Maria Silva")[:1] == ["CLI-Z"]


def test_palavras_repetidas():
    _customer("CLI-A", "João", "Silva")  # a repetida conta uma vez: os mesmos, na mesma ordem
    _customer("CLI-Z", "João Paulo", "João Silva")
    assert _pos("João João Silva") == _pos("João Silva") == ["CLI-A", "CLI-Z"]


def test_ultima_palavra_e_repeticao():
    _customer("CLI-X", "Maria", "Silva")
    assert _pos("Maria " * 20 + "Oliveira") == []
    assert _pos("Maria " * 60 + "Silva") == ["CLI-X"]


def test_prefixos_distintos_da_mesma_palavra_acima_do_limite():
    name = "Maria Aparecida Oliveira Silva Santos Pereira Fernandes Gomes"
    _customer("CLI-Y", name)
    query = " ".join(dict.fromkeys(word[:size] for word in name.split() for size in range(2, len(word) + 1)))
    assert _pos(query) == _pos(query[3:]) == ["CLI-Y"]
    assert _pos(f"{query} sobra") == []
    for pasted in ("x" * 5000, "1" * 5000, "Maria Souza " * 420):  # texto colado: responde, e não acha ninguém
        assert _pos(pasted) == [], pasted[:12]


def test_decima_terceira_palavra():
    for index in range(8):
        _customer(f"CLI-{index}", "Maria Aparecida Oliveira")
    _customer("CLI-Z", "Maria Aparecida Oliveira", "Silva")
    assert _pos("Ma Mar Mari Maria Ap Apa Apar Apare Aparec Oli Oliv Oliveira Silva") == ["CLI-Z"]


def test_documento_e_palavra_longa():
    _customer("CLI-X", "Maria" * 12, document="12345678901")
    assert _pos("1234" + " " * 250 + "9999999") == _pos("Maria" * 12 + "x") == []


def test_telefone_formatado_nao_casa_com_digitos_do_email():
    for index in range(8):
        _customer(f"CLI-A{index}", "Outra", email=f"ana1234{index}@teste.com")
    _customer("CLI-Z", "Vera", phone="+5543988881234", document="11122233344", email="vera@teste.com")
    assert build_customer_list("(12) 34").total == 1
    for query in ("(12) 34", "88881", "111.222.333-44", "vera@teste", "CLI-Z"):
        assert _pos(query) == ["CLI-Z"], query


def test_codigo_exato_sobrevive_ao_corte():
    for index in range(8):
        _customer(f"AAA-{index}", "Ana", phone=f"+554398765{index:04d}")
    _customer("CLI-8765", "Vera", "Lima")
    assert _pos("CLI-8765")[:1] == ["CLI-8765"]


def test_ana_vem_antes_de_quem_so_tem_ana_no_email():
    for index in range(8):
        _customer(f"AAA-{index}", "Bia", email=f"{('joana', 'mariana')[index % 2]}{index}@teste.com")
    _customer("CLI-ANA", "Ana", "Lima")
    assert _pos("Ana")[:1] == ["CLI-ANA"]


def test_nome_colado_com_tabulacao():
    _customer("CLI-Z", "Maria\tSilva")
    assert _pos("Maria Silva") == ["CLI-Z"]


@override_settings(SHOPMAN_SURFACE_URLS={"gestor": "https://gestor.example.test/"})
def test_the_suite_search_shows_the_best_match_among_the_few_it_lists(client):
    _customer("CLI-CERTA", "Maria", "Santos")
    for index in range(6):
        _customer(f"CLI-NOVA{index}", "Maria Clara", "Santos")
    client.force_login(User.objects.create_superuser("operador", password="pw"))
    (group,) = client.get("/api/v1/backstage/search/", {"q": "maria santos"}).json()["search"]["groups"]
    assert group["results"][0]["key"] == "customer:CLI-CERTA"
